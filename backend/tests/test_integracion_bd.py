"""
Integración con una base MySQL/MariaDB REAL: instalación nueva de punta a punta.

Se omite sola si no hay base de pruebas. Para correrla:
    JASS_TEST_DB=1 DB_HOST=127.0.0.1 DB_PORT=3307 DB_USER=jass DB_PASSWORD=pw DB_NAME=jass pytest tests/test_integracion_bd.py
(usa una base VACÍA y desechable: crea y borra tablas).
"""
import os

import pytest

pytestmark = pytest.mark.skipif(os.getenv("JASS_TEST_DB") != "1", reason="define JASS_TEST_DB=1 con una base de pruebas")

BASE_SQL = """
SET FOREIGN_KEY_CHECKS=0;
CREATE TABLE IF NOT EXISTS `users` (
  `id` int NOT NULL AUTO_INCREMENT, `username` varchar(50) NOT NULL, `password` varchar(255) NOT NULL,
  `role` varchar(20) NOT NULL DEFAULT 'tecnico', `nombre_completo` varchar(100) DEFAULT NULL,
  `foto_url` mediumtext, `puesto` varchar(100) DEFAULT NULL,
  PRIMARY KEY (`id`), UNIQUE KEY `username` (`username`)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
SET FOREIGN_KEY_CHECKS=1;
"""


@pytest.fixture(scope="module")
def app_real(tmp_path_factory):
    import db
    import esquema
    import marca
    import setup_inicial
    ruta = tmp_path_factory.mktemp("sql") / "base.sql"
    ruta.write_text(BASE_SQL, encoding="utf-8")
    esquema.RUTA_BASE = ruta
    db.pool = None
    db.init_db()                                   # aplica el esquema (BD vacía) y luego las migraciones
    conn = db.pool.connection()
    with conn.cursor() as cur:
        cur.execute("DELETE FROM users")
        cur.execute("DROP TABLE IF EXISTS marca_config")
    conn.commit(); conn.close()
    marca._tabla_lista = False
    os.environ["SETUP_TOKEN"] = "token-integracion"
    os.environ["LICENSE_REQUIRED"] = "0"
    setup_inicial.reiniciar_cache(); marca.invalidar_cache()
    import main
    from fastapi.testclient import TestClient
    return TestClient(main.app, follow_redirects=False)


def test_el_esquema_se_creo_en_la_base_vacia(app_real):
    import db
    assert db.execute_read("SELECT COUNT(*) AS n FROM information_schema.TABLES "
                           "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users'")[0]["n"] == 1


def test_flujo_completo_de_instalacion(app_real):
    c = app_real
    assert c.get("/app").headers["location"] == "/setup"
    est = c.get("/api/setup/estado").json()
    assert est["esquema_ok"] and est["necesita_setup"]
    malo = {"codigo": "x", "empresa": "Frío del Norte", "username": "jefe", "password": "Clave-Muy-Larga-1"}
    assert c.post("/api/setup", json=malo).status_code == 403
    ok = c.post("/api/setup", json={**malo, "codigo": "token-integracion", "nombre_completo": "Ana Ñ"})
    assert ok.status_code == 200, ok.text
    assert c.post("/api/setup", json={**malo, "codigo": "token-integracion", "username": "otro"}).status_code == 409

    import db
    fila = db.execute_read("SELECT username, role, nombre_completo, password FROM users")
    assert len(fila) == 1 and fila[0]["role"] == "admin" and fila[0]["nombre_completo"] == "Ana Ñ"
    assert fila[0]["password"].startswith("$2")
    assert c.get("/app").status_code == 200                                   # ya no redirige
    assert c.get("/api/marca").json()["nombre"] == "Frío del Norte"           # marca_config creada y leída


def test_login_y_administracion_con_la_base_real(app_real):
    c = app_real
    r = c.post("/api/auth/login", json={"username": "jefe", "password": "Clave-Muy-Larga-1"})
    assert r.status_code == 200, r.text
    h = {"Authorization": "Bearer " + r.json()["access_token"]}
    assert c.post("/api/auth/login", json={"username": "jefe", "password": "incorrecta"}).status_code == 401
    r = c.post("/api/usuarios/", headers=h, json={"username": "tec1", "password": "ClaveTec-12345", "role": "tecnico"})
    assert r.status_code == 200, r.text
    r = c.put("/api/admin/marca", headers=h, json={"nombre": "Otro Nombre", "color_primario": "#112233"})
    assert r.status_code == 200, r.text
    pagina = c.get("/app/dashboard").text
    assert "Otro Nombre" in pagina and "--brand-blue:#112233" in pagina


def test_tope_de_usuarios_con_la_base_real(app_real, monkeypatch):
    import licencia
    monkeypatch.setattr(licencia, "limite_usuarios", lambda est=None: 2)      # ya existen 2 (jefe y tec1)
    c = app_real
    h = {"Authorization": "Bearer " + c.post("/api/auth/login", json={"username": "jefe", "password": "Clave-Muy-Larga-1"}).json()["access_token"]}
    r = c.post("/api/usuarios/", headers=h, json={"username": "tec2", "password": "ClaveTec-12345", "role": "tecnico"})
    assert r.status_code == 403 and "2 usuarios" in r.json()["detail"]
