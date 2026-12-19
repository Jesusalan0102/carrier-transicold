"""Compatibilidad con el JASS Master: los seriales JL2 que emite se aceptan con el licencia.py de producción.
(El master escribe LICENSE_PUBLIC_KEYS como «k1:llave»; el código de producción acepta «k1:llave» y «k1=llave».)"""
import base64
import json
import time

import pytest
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


def serial_master(priv, **cambios):
    """Serial JL2 construido como lo hace el master (contrato: docs/FORMATO_SERIAL.md del proyecto jass-master)."""
    p = {"v": 2, "id": "0a1b2c3d", "pr": "jass-trace", "k": "k1", "c": "Taller Ejemplo", "iat": int(time.time()), "exp": 0}
    p.update(cambios)
    crudo = json.dumps({k: v for k, v in p.items() if v is not None}, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode()
    return f"JL2.{_b64(crudo)}.{_b64(priv.sign(crudo))}"


@pytest.fixture(params=[":", "="])
def con_kid(request, entorno, monkeypatch):
    """LICENSE_PUBLIC_KEYS con el kid k1, en las dos sintaxis aceptadas."""
    priv, bd = entorno
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k1{request.param}{_pub(priv)}")
    return priv, bd


def test_serial_del_master_se_decodifica_con_plan_modulos_y_usuarios(con_kid):
    priv, _ = con_kid
    d = licencia.decodificar(serial_master(priv, pl="profesional", u=30, m=["tickets", "asistencia"], i="inst123abc45",
                                           exp=int(time.time()) + DIA))
    assert d["id"] == "0a1b2c3d" and d["cliente"] == "Taller Ejemplo" and d["plan"] == "profesional"
    assert d["usuarios_max"] == 30 and d["modulos"] == ["asistencia", "tickets"] and d["instancia"] == "inst123abc45"


def test_funciona_solo_con_la_llave_principal_como_comodin(entorno):
    priv, _ = entorno
    assert licencia.decodificar(serial_master(priv, k="kid-sin-listar"))["id"] == "0a1b2c3d"


def test_producto_equivocado_firma_mala_y_alterado(con_kid):
    priv, _ = con_kid
    with pytest.raises(licencia.LicenciaError, match="otro producto"):
        licencia.decodificar(serial_master(priv, pr="otra-app"))
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(serial_master(Ed25519PrivateKey.generate()))
    s = serial_master(priv, u=5)
    prefijo, payload, firma = s.split(".")
    d = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    d["u"] = 5000
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(f"{prefijo}.{_b64(json.dumps(d, separators=(',', ':'), sort_keys=True).encode())}.{firma}")


def test_rotacion_de_llaves_k1_y_k2(entorno, monkeypatch):
    vieja, _ = entorno
    nueva = Ed25519PrivateKey.generate()
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k1:{_pub(vieja)},k2={_pub(nueva)}")     # mezcla de sintaxis
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")
    assert licencia.decodificar(serial_master(vieja, k="k1"))["id"] == "0a1b2c3d"
    assert licencia.decodificar(serial_master(nueva, k="k2"))["id"] == "0a1b2c3d"
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(serial_master(vieja, k="k2"))


def test_los_v1_de_siempre_no_se_ven_afectados(entorno):
    priv, _ = entorno
    assert licencia.decodificar(emitir_v1(priv))["id"] == "a1b2c3d4"
    with pytest.raises(licencia.LicenciaError, match="firma"):
        licencia.decodificar(emitir_v1(Ed25519PrivateKey.generate()))


def test_activar_aplica_plan_modulos_y_tope_de_usuarios(con_kid):
    priv, bd = con_kid
    licencia.activar(serial_master(priv, pl="profesional", u=30, m=["asistencia", "video"], exp=int(time.time()) + 30 * DIA), "1.2.3.4")
    est = licencia.calcular_estado()
    assert est["permitido"] and est["plan"] == "profesional" and est["modulos"] == ["asistencia", "video"]
    assert licencia.modulo_incluido("asistencia", est) and not licencia.modulo_incluido("inventario", est)
    assert licencia.limite_usuarios(est) == 30


def test_vencida_gracia_revocada_y_otra_instalacion(con_kid, monkeypatch):
    priv, _ = con_kid
    ya = int(time.time())
    ev = lambda s: licencia.evaluar(licencia.decodificar(s), "inst123abc45")["estado"]
    assert ev(serial_master(priv, exp=ya - 20 * DIA)) == "vencida"
    assert ev(serial_master(priv, exp=ya - 2 * DIA)) == "en_gracia"
    assert ev(serial_master(priv, i="otra-instalacion")) == "invalida"
    monkeypatch.setenv("LICENSE_REVOKED_IDS", "0A1B2C3D")
    assert ev(serial_master(priv)) == "revocada"


def test_el_middleware_bloquea_un_modulo_fuera_de_la_licencia(con_kid):
    priv, _ = con_kid
    app = FastAPI()
    app.add_middleware(BaseHTTPMiddleware, dispatch=licencia.middleware_licencia)
    app.include_router(licencia_router.router)
    app.get("/api/inventario/x")(lambda: {"ok": True})
    app.get("/api/asistencia/hoy")(lambda: {"ok": True})
    c = TestClient(app, follow_redirects=False)
    licencia.activar(serial_master(priv, m=["asistencia"]), "1.2.3.4")
    assert c.get("/api/asistencia/hoy").status_code == 200
    r = c.get("/api/inventario/x")
    assert r.status_code == 403 and r.json()["codigo"] == "MODULO_NO_INCLUIDO"


def test_el_separador_dos_puntos_y_el_igual_son_equivalentes_y_toleran_espacios(entorno, monkeypatch):
    priv, _ = entorno
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")
    for valor in (f"k1:{_pub(priv)}", f"k1={_pub(priv)}", f"  k1 : {_pub(priv)} ", f"k0=otra,k1:{_pub(priv)}"):
        monkeypatch.setenv("LICENSE_PUBLIC_KEYS", valor)
        assert licencia.decodificar(serial_master(priv))["id"] == "0a1b2c3d", valor
