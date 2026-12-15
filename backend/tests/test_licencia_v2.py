"""Serial v2 (emitido por el JASS Master) y compatibilidad: los seriales v1 siguen funcionando igual."""
import base64
import json
import pathlib
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

import licencia
from routers import licencia_router
from test_licencia import emitir as emitir_v1, entorno, _pub  # noqa: F401  (fixture 'entorno')

DIA = 86400


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def emitir_v2(priv, **cambios):
    """Construye un serial v2 'a mano' (sin usar el código del master): es el contrato del formato."""
    p = {"v": 2, "id": "0a1b2c3d", "pr": "jass-trace", "k": "k1", "c": "Taller Ejemplo", "iat": int(time.time()), "exp": 0}
    p.update(cambios)
    p = {k: v for k, v in p.items() if v is not None}
    crudo = json.dumps(p, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    return f"JL2.{_b64(crudo)}.{_b64(priv.sign(crudo))}"


@pytest.fixture
def con_kid(entorno, monkeypatch):
    """Además de la llave principal, LICENSE_PUBLIC_KEYS con el kid k1."""
    priv, bd = entorno
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k1:{_pub(priv)}")
    return priv, bd


# ── verificación ─────────────────────────────────────────────────────────────
def test_v2_se_decodifica_con_todos_los_campos(con_kid):
    priv, _ = con_kid
    d = licencia.decodificar(emitir_v2(priv, pl="profesional", u=30, m=["tickets", "asistencia"], x={"video_gb": 50},
                                        i="inst123abc45", exp=int(time.time()) + DIA))
    assert d["id"] == "0a1b2c3d" and d["cliente"] == "Taller Ejemplo" and d["plan"] == "profesional"
    assert d["usuarios_max"] == 30 and d["modulos"] == ["asistencia", "tickets"] and d["limites"] == {"video_gb": 50}
    assert d["instancia"] == "inst123abc45" and d["producto"] == "jass-trace" and d["kid"] == "k1"


def test_v2_funciona_solo_con_la_llave_principal_como_comodin(entorno):
    priv, _ = entorno                                   # solo LICENSE_PUBLIC_KEY, sin LICENSE_PUBLIC_KEYS
    assert licencia.decodificar(emitir_v2(priv, k="cualquier-kid"))["id"] == "0a1b2c3d"


def test_v2_producto_equivocado_firma_mala_y_kid_desconocido(con_kid, monkeypatch):
    priv, _ = con_kid
    with pytest.raises(licencia.LicenciaError, match="otro producto|no de"):
        licencia.decodificar(emitir_v2(priv, pr="otra-app"))
    monkeypatch.setenv("LICENSE_PRODUCT", "otra-app")
    assert licencia.decodificar(emitir_v2(priv, pr="otra-app"))["producto"] == "otra-app"
    monkeypatch.setenv("LICENSE_PRODUCT", "jass-trace")
    ajena = Ed25519PrivateKey.generate()
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(emitir_v2(ajena))
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")             # sin comodín, un kid que no está listado no se acepta
    with pytest.raises(licencia.LicenciaError, match="no conoce"):
        licencia.decodificar(emitir_v2(priv, k="k9"))


def test_v2_alterado_se_rechaza(con_kid):
    priv, _ = con_kid
    s = emitir_v2(priv, u=5)
    prefijo, payload, firma = s.split(".")
    d = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    d["u"] = 5000
    nuevo = _b64(json.dumps(d, separators=(",", ":"), sort_keys=True).encode())
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(f"{prefijo}.{nuevo}.{firma}")


def test_v2_con_saltos_de_linea_de_un_correo(con_kid):
    priv, _ = con_kid
    s = emitir_v2(priv)
    assert licencia.decodificar("\n ".join(s[i:i + 30] for i in range(0, len(s), 30)))["id"] == "0a1b2c3d"


def test_rotacion_de_llaves(entorno, monkeypatch):
    """El master rota la llave: los seriales de la llave vieja y de la nueva valen a la vez."""
    vieja, _ = entorno
    nueva = Ed25519PrivateKey.generate()
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k1:{_pub(vieja)},k2:{_pub(nueva)}")
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")
    assert licencia.decodificar(emitir_v2(vieja, k="k1"))["kid"] == "k1"
    assert licencia.decodificar(emitir_v2(nueva, k="k2", id="bbbb2222"))["kid"] == "k2"
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(emitir_v2(vieja, k="k2"))               # firmado con una llave y declarando otra


def test_v1_sigue_igual_y_acepta_llaves_de_rotacion(entorno, monkeypatch):
    priv, _ = entorno
    assert licencia.decodificar(emitir_v1(priv))["id"] == "a1b2c3d4"                       # como siempre
    otra = Ed25519PrivateKey.generate()
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(emitir_v1(otra))
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k2:{_pub(otra)}")                          # llave añadida por el master
    assert licencia.decodificar(emitir_v1(otra))["id"] == "a1b2c3d4"
    assert licencia.decodificar(emitir_v1(priv))["id"] == "a1b2c3d4"


def test_sin_ninguna_llave_configurada_el_mensaje_es_el_de_siempre(entorno, monkeypatch):
    priv, _ = entorno
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")
    monkeypatch.delenv("LICENSE_PUBLIC_KEYS", raising=False)
    with pytest.raises(licencia.LicenciaError, match="LICENSE_PUBLIC_KEY"):
        licencia.decodificar(emitir_v1(priv))
    with pytest.raises(licencia.LicenciaError, match="clave pública"):
        licencia.decodificar(emitir_v2(priv))
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", "k1:esto-no-es-una-llave")
    with pytest.raises(licencia.LicenciaError, match="no es válida"):
        licencia.decodificar(emitir_v1(priv))


def test_v2_con_contenido_invalido_firmado(con_kid):
    priv, _ = con_kid
    for malo in ({"u": -3}, {"m": ["Bad Name"]}, {"exp": "mañana"}, {"x": {"a b": 1}}, {"id": "ZZ"}):
        with pytest.raises(licencia.LicenciaError):
            licencia.decodificar(emitir_v2(priv, **malo))


# ── de punta a punta: activar, planes y módulos ──────────────────────────────
def test_activar_un_v2_aplica_plan_modulos_y_usuarios(con_kid):
    priv, bd = con_kid
    serial = emitir_v2(priv, pl="profesional", u=30, m=["asistencia", "video"], exp=int(time.time()) + 30 * DIA)
    licencia.activar(serial, "1.2.3.4")
    est = licencia.calcular_estado()
    assert est["permitido"] and est["plan"] == "profesional" and est["usuarios_max"] == 30
    assert est["modulos"] == ["asistencia", "video"]
    assert licencia.modulo_incluido("asistencia", est) and not licencia.modulo_incluido("inventario", est)
    assert licencia.limite_usuarios(est) == 30


def test_un_v2_sin_modulos_deja_solo_el_nucleo(con_kid):
    priv, bd = con_kid
    licencia.activar(emitir_v2(priv, m=[]), "1.2.3.4")
    est = licencia.calcular_estado()
    assert est["permitido"] and est["modulos"] == []
    assert not any(licencia.modulo_incluido(m, est) for m in licencia.MODULOS)


def test_v2_vencido_revocado_y_de_otra_instalacion(con_kid, monkeypatch):
    priv, bd = con_kid
    ya = int(time.time())
    assert licencia.evaluar(licencia.decodificar(emitir_v2(priv, exp=ya - 20 * DIA)), "inst123abc45")["estado"] == "vencida"
    assert licencia.evaluar(licencia.decodificar(emitir_v2(priv, exp=ya - 2 * DIA)), "inst123abc45")["estado"] == "en_gracia"
    assert licencia.evaluar(licencia.decodificar(emitir_v2(priv, i="otra-instalacion")), "inst123abc45")["estado"] == "invalida"
    monkeypatch.setenv("LICENSE_REVOKED_IDS", "0A1B2C3D")
    assert licencia.evaluar(licencia.decodificar(emitir_v2(priv)), "inst123abc45")["estado"] == "revocada"


def test_el_middleware_bloquea_un_modulo_fuera_de_la_licencia_v2(con_kid):
    priv, bd = con_kid
    app = FastAPI()
    app.add_middleware(BaseHTTPMiddleware, dispatch=licencia.middleware_licencia)
    app.include_router(licencia_router.router)
    app.get("/api/inventario/x")(lambda: {"ok": True})
    app.get("/api/asistencia/hoy")(lambda: {"ok": True})
    c = TestClient(app, follow_redirects=False)
    licencia.activar(emitir_v2(priv, m=["asistencia"]), "1.2.3.4")
    assert c.get("/api/asistencia/hoy").status_code == 200
    r = c.get("/api/inventario/x")
    assert r.status_code == 403 and r.json()["codigo"] == "MODULO_NO_INCLUIDO"


def test_el_endpoint_de_activacion_acepta_v2_y_rechaza_basura(con_kid):
    priv, bd = con_kid
    app = FastAPI(); app.include_router(licencia_router.router)
    c = TestClient(app)
    ok = c.post("/api/licencia/activar", json={"serial": emitir_v2(priv, pl="esencial")})
    assert ok.status_code == 200, ok.text
    assert c.get("/api/licencia/estado").json()["plan"] == "esencial"
    assert c.post("/api/licencia/activar", json={"serial": "JL2.abc.def"}).status_code in (400, 422)


# ── la copia de la librería no se desvía del master ──────────────────────────
def test_la_copia_coincide_con_el_master():
    aqui = pathlib.Path(__file__).resolve().parents[1] / "jass_licensing"
    master = pathlib.Path(__file__).resolve().parents[3] / "jass-master" / "libs" / "jass_licensing" / "jass_licensing"
    if not master.is_dir():
        pytest.skip("el repositorio jass-master no está junto a este")
    for f in ("__init__.py", "errores.py", "codec.py", "verificar.py", "estado.py", "crl.py"):
        assert (aqui / f).read_text(encoding="utf-8") == (master / f).read_text(encoding="utf-8"), f
    assert not (aqui / "emitir.py").exists()           # el producto nunca lleva el código que firma
