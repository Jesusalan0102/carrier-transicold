"""Asistente de instalación (/setup) y creación del esquema base en una BD nueva."""
import importlib.util
import pathlib

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

import esquema
import licencia
import marca
import setup_inicial as st

_ruta = pathlib.Path(__file__).resolve().parents[2] / "herramientas" / "exportar_esquema.py"
_spec = importlib.util.spec_from_file_location("exportar_esquema", _ruta)
exportador = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(exportador)

CODIGO = "codigo-de-prueba"
BUENO = dict(codigo=CODIGO, empresa="Taller Ejemplo", username="admin.jefe", password="Contr4seña-Larga",
             nombre_completo="Ana Pérez")


@pytest.fixture
def bd(monkeypatch):
    """BD simulada: lista de usuarios; execute_read/execute_write de setup_inicial apuntan a ella."""
    estado = {"usuarios": [], "esquema": True, "marca": {}}

    def leer(sql, params=None):
        if not estado["esquema"]:
            raise RuntimeError("Table 'users' doesn't exist")
        return [{"n": len(estado["usuarios"])}]

    def escribir(sql, params=None):
        assert "WHERE NOT EXISTS" in sql                      # la creación debe ser atómica
        if estado["usuarios"]:
            return 0
        estado["usuarios"].append({"username": params[0], "password": params[1], "nombre": params[2]})
        return 1
    monkeypatch.setattr(st, "execute_read", leer)
    monkeypatch.setattr(st, "execute_write", escribir)
    monkeypatch.setattr(marca, "_guardar", lambda k, v: estado["marca"].__setitem__(k, v))
    monkeypatch.setattr(marca, "_borrar", lambda k: estado["marca"].pop(k, None))
    monkeypatch.setenv("SETUP_TOKEN", CODIGO)
    monkeypatch.setenv("LICENSE_REQUIRED", "0")
    st.reiniciar_cache(); st._intentos.clear(); marca.invalidar_cache(); licencia.invalidar_cache()
    yield estado
    st.reiniciar_cache(); st._intentos.clear()


@pytest.fixture
def http(bd):
    app = FastAPI()
    app.add_middleware(BaseHTTPMiddleware, dispatch=st.middleware_setup)
    app.include_router(st.router)
    app.get("/app")(lambda: {"app": True})
    app.get("/")(lambda: {"portada": True})
    app.get("/api/otra")(lambda: {"x": 1})
    return TestClient(app, follow_redirects=False)


# ── redirección ──────────────────────────────────────────────────────────────
def test_sin_usuarios_la_portada_y_la_app_llevan_al_asistente(http):
    for ruta in ("/", "/app"):
        r = http.get(ruta)
        assert r.status_code == 302 and r.headers["location"] == "/setup", ruta
    assert http.get("/api/otra").status_code == 200           # la API no se redirige


def test_con_usuarios_ya_no_redirige_y_setup_vuelve_a_la_app(http, bd):
    bd["usuarios"].append({"username": "x"})
    st.reiniciar_cache()
    assert http.get("/app").status_code == 200
    r = http.get("/setup")
    assert r.status_code == 302 and r.headers["location"] == "/app"


def test_si_la_bd_no_responde_no_atrapa_a_nadie_en_el_asistente(http, bd):
    bd["esquema"] = False
    st.reiniciar_cache()
    assert http.get("/app").status_code == 200
    r = http.get("/setup")
    assert r.status_code == 200 and "Bienvenido" in r.text
    e = http.get("/api/setup/estado").json()
    assert e["esquema_ok"] is False and e["necesita_setup"] is False


# ── creación ─────────────────────────────────────────────────────────────────
def test_crea_administrador_con_bcrypt_y_guarda_la_empresa(http, bd):
    r = http.post("/api/setup", json=BUENO)
    assert r.status_code == 200 and r.json() == {"ok": True, "usuario": "admin.jefe", "empresa": "Taller Ejemplo"}
    u = bd["usuarios"][0]
    assert u["password"].startswith("$2") and u["password"] != BUENO["password"]
    import bcrypt
    assert bcrypt.checkpw(BUENO["password"].encode(), u["password"].encode())
    assert bd["marca"]["nombre"] == "Taller Ejemplo"
    assert http.get("/app").status_code == 200                # ya no redirige


def test_segunda_vez_se_rechaza(http, bd):
    assert http.post("/api/setup", json=BUENO).status_code == 200
    r = http.post("/api/setup", json={**BUENO, "username": "otro.admin"})
    assert r.status_code == 409 and len(bd["usuarios"]) == 1


def test_codigo_incorrecto(http, bd):
    r = http.post("/api/setup", json={**BUENO, "codigo": "adivinando"})
    assert r.status_code == 403 and not bd["usuarios"]


def test_sin_token_configurado_usa_el_generado_y_nunca_acepta_vacio(http, bd, monkeypatch):
    monkeypatch.delenv("SETUP_TOKEN")
    assert st.token_instalacion() == st._token_generado and len(st._token_generado) >= 10
    assert http.post("/api/setup", json={**BUENO, "codigo": ""}).status_code == 403
    assert http.post("/api/setup", json={**BUENO, "codigo": st._token_generado}).status_code == 200


@pytest.mark.parametrize("campo,valor", [
    ("password", "corta1"), ("password", "aaaaaaaaaaaa"), ("password", "xx-admin.jefe-xx9"),
    ("username", "a b"), ("username", "ab"), ("username", "x" * 33),
    ("empresa", "<b>"), ("empresa", "a"),
])
def test_datos_invalidos(http, bd, campo, valor):
    r = http.post("/api/setup", json={**BUENO, campo: valor})
    assert r.status_code == 400 and not bd["usuarios"]


def test_sin_esquema_da_503_con_ayuda(http, bd):
    bd["esquema"] = False
    r = http.post("/api/setup", json=BUENO)
    assert r.status_code == 503 and "README" in r.json()["detail"]


def test_limite_de_intentos(http, bd):
    for _ in range(st.INTENTOS_MAX):
        assert http.post("/api/setup", json={**BUENO, "codigo": "mal"}).status_code == 403
    assert http.post("/api/setup", json=BUENO).status_code == 429 and not bd["usuarios"]


def test_condicion_de_carrera_solo_una_se_acepta(http, bd, monkeypatch):
    """Si entre la comprobación y el INSERT alguien más crea un usuario, el INSERT atómico devuelve 0 filas."""
    original = st.consultar_estado
    monkeypatch.setattr(st, "consultar_estado", lambda: (bd["usuarios"].append({"username": "ganador"}) or
                                                          {"esquema_ok": True, "hay_usuarios": False}))
    r = http.post("/api/setup", json=BUENO)
    assert r.status_code == 409 and [u["username"] for u in bd["usuarios"]] == ["ganador"]


# ── licencia obligatoria ─────────────────────────────────────────────────────
def test_con_licencia_obligatoria_pide_y_activa_el_serial(http, bd, monkeypatch):
    monkeypatch.setenv("LICENSE_REQUIRED", "1")
    guardado = {"s": None}
    activadas = []
    monkeypatch.setattr(licencia, "estado_cacheado", lambda: {"permitido": bool(guardado["s"]), "instance_id": "inst1"})

    def activar(serial, ip=""):
        if serial != "SERIAL-BUENO":
            raise licencia.LicenciaError("Formato de serial no válido.")
        guardado["s"] = serial; activadas.append(serial)
    monkeypatch.setattr(licencia, "activar", activar)

    e = http.get("/api/setup/estado").json()
    assert e["licencia_requerida"] and not e["licencia_vigente"] and e["instance_id"] == "inst1"
    assert http.post("/api/setup", json=BUENO).status_code == 400            # falta el serial
    r = http.post("/api/setup", json={**BUENO, "serial": "malo"})
    assert r.status_code == 400 and "Formato" in r.json()["detail"] and not bd["usuarios"]
    assert http.post("/api/setup", json={**BUENO, "serial": "SERIAL-BUENO"}).status_code == 200
    assert activadas == ["SERIAL-BUENO"] and len(bd["usuarios"]) == 1


# ── rutas exentas de licencia ────────────────────────────────────────────────
def test_setup_y_marca_publica_no_exigen_licencia():
    assert "/setup" in licencia._EXENTAS and "/api/setup" in licencia._EXENTAS and "/api/marca" in licencia._EXENTAS
    assert any("/api/setup/".startswith(p) for p in licencia._EXENTAS_PREFIJO)


# ═══ esquema base ═════════════════════════════════════════════════════════════
SQL = """
-- Estructura de prueba; el ';' dentro de comillas no corta
SET FOREIGN_KEY_CHECKS=0;
CREATE TABLE IF NOT EXISTS `users` (id INT PRIMARY KEY, nombre VARCHAR(10) DEFAULT 'a;b'); /* otro; comentario */
CREATE TABLE IF NOT EXISTS `unidades` (id INT);
INSERT IGNORE INTO `unidades` (id) VALUES (1);
SET FOREIGN_KEY_CHECKS=1;
"""


def test_dividir_sentencias_respeta_comillas_y_comentarios():
    s = esquema.dividir_sentencias(SQL)
    assert len(s) == 5 and "DEFAULT 'a;b'" in s[1] and "comentario" not in " ".join(s)


@pytest.mark.parametrize("peligrosa", ["DROP TABLE users", "DELETE FROM users", "ALTER TABLE users ADD x INT",
                                       "CREATE TABLE users (id INT)", "TRUNCATE users", "UPDATE users SET role='admin'"])
def test_solo_se_permiten_sentencias_seguras(peligrosa):
    with pytest.raises(ValueError):
        esquema.validar_sentencias([peligrosa])
    esquema.validar_sentencias(esquema.dividir_sentencias(SQL))


class Cursor:
    def __init__(self, conn): self.c = conn
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def execute(self, sql, params=None):
        if "information_schema" in sql:
            self.c.consultas += 1
            self._fila = (1 if self.c.existe else 0,)
        else:
            self.c.ejecutadas.append(sql)
    def fetchone(self): return self._fila


class Conexion:
    def __init__(self, existe): self.existe, self.ejecutadas, self.consultas, self.cerrada, self.commit_n = existe, [], 0, False, 0
    def cursor(self): return Cursor(self)
    def commit(self): self.commit_n += 1
    def close(self): self.cerrada = True


def test_bd_nueva_aplica_el_esquema(tmp_path):
    f = tmp_path / "base.sql"; f.write_text(SQL, encoding="utf-8")
    c = Conexion(existe=False)
    assert esquema.aplicar_si_hace_falta(lambda: c, f) == "aplicado"
    assert len(c.ejecutadas) == 5 and c.commit_n == 1 and c.cerrada


def test_bd_existente_no_se_toca(tmp_path):
    f = tmp_path / "base.sql"; f.write_text(SQL, encoding="utf-8")
    c = Conexion(existe=True)
    assert esquema.aplicar_si_hace_falta(lambda: c, f) == "ya_existia" and c.ejecutadas == [] and c.cerrada


def test_sin_archivo_o_con_sql_peligroso_no_rompe_el_arranque(tmp_path):
    c = Conexion(existe=False)
    assert esquema.aplicar_si_hace_falta(lambda: c, tmp_path / "no_existe.sql") == "sin_base_sql"
    mal = tmp_path / "mal.sql"; mal.write_text("DROP TABLE users;", encoding="utf-8")
    c2 = Conexion(existe=False)
    assert esquema.aplicar_si_hace_falta(lambda: c2, mal) == "error" and c2.ejecutadas == [] and c2.cerrada
    assert esquema.aplicar_si_hace_falta(lambda: (_ for _ in ()).throw(OSError("sin conexión")), mal) == "error"


# ── exportador ───────────────────────────────────────────────────────────────
def test_limpiar_ddl_quita_auto_increment_definer_y_agrega_if_not_exists():
    ddl = "CREATE TABLE `t` (\n `id` int NOT NULL AUTO_INCREMENT,\n PRIMARY KEY (`id`)\n) ENGINE=InnoDB AUTO_INCREMENT=482 DEFAULT CHARSET=utf8mb4"
    r = exportador.limpiar_ddl(ddl)
    assert r.startswith("CREATE TABLE IF NOT EXISTS `t`") and "AUTO_INCREMENT=482" not in r
    assert "`id` int NOT NULL AUTO_INCREMENT," in r and r.endswith(";")
    assert exportador.limpiar_ddl("CREATE TABLE IF NOT EXISTS `t` (id int);").count("IF NOT EXISTS") == 1


def test_el_exportador_ordena_por_claves_foraneas_y_su_salida_pasa_la_validacion():
    ddls = {"hijos": "CREATE TABLE IF NOT EXISTS `hijos` (padre INT, FOREIGN KEY (padre) REFERENCES `padres` (id));",
            "padres": "CREATE TABLE IF NOT EXISTS `padres` (id INT);",
            "otra": "CREATE TABLE IF NOT EXISTS `otra` (id INT, x INT, FOREIGN KEY (x) REFERENCES `externa` (id));"}
    orden = exportador.ordenar_por_dependencias(ddls)
    assert orden.index("padres") < orden.index("hijos") and "otra" in orden
    esquema.validar_sentencias(esquema.dividir_sentencias("\n".join(ddls[n] for n in orden)))
    assert {"licencia_activa", "licencia_instalacion", "marca_config"} <= exportador.EXCLUIR
