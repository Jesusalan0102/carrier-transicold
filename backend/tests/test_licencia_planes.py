"""Planes de licencia: usuarios máximos, módulos por plan y compatibilidad con seriales anteriores."""
import importlib.util
import pathlib
import time

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

import licencia
from routers import licencia_router
from test_licencia import emitir as emitir_antiguo, entorno, _pub  # noqa: F401  (fixture 'entorno')

_ruta = pathlib.Path(__file__).resolve().parents[2] / "herramientas" / "emitir_serial.py"
_spec = importlib.util.spec_from_file_location("emitir_serial", _ruta)
herramienta = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(herramienta)


def serial(priv, **kw):
    kw.setdefault("cliente", "ACME")
    return herramienta.construir_serial(priv, **kw)[0]


def test_serial_antiguo_sin_campos_no_restringe_nada(entorno):
    priv, bd = entorno
    d = licencia.decodificar(emitir_antiguo(priv))
    assert d["plan"] == "" and d["usuarios_max"] == 0 and d["modulos"] is None
    assert licencia.modulos_efectivos(d) is None
    bd["serial"] = emitir_antiguo(priv)
    est = licencia.calcular_estado()
    assert est["permitido"] and est["modulos"] is None and est["usuarios_max"] == 0
    assert licencia.modulo_incluido("asistencia", est) and licencia.limite_usuarios(est) == 0


def test_plan_esencial_excluye_asistencia_inventario_y_tickets(entorno):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="esencial", usuarios=10)
    est = licencia.calcular_estado()
    assert est["plan"] == "esencial" and est["usuarios_max"] == 10
    for m in ("asistencia", "inventario", "tickets", "schedule", "marca", "marca_completa"):
        assert not licencia.modulo_incluido(m, est), m
    assert licencia.modulo_incluido("video", est)


def test_plan_profesional_y_empresarial(entorno):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="profesional")
    est = licencia.calcular_estado()
    assert licencia.modulo_incluido("asistencia", est) and licencia.modulo_incluido("marca", est)
    assert not licencia.modulo_incluido("marca_completa", est)
    bd["serial"] = serial(priv, plan="empresarial")
    assert licencia.modulo_incluido("marca_completa", licencia.calcular_estado())


def test_lista_explicita_de_modulos_anula_al_plan(entorno):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="empresarial", modulos=["Inventario"])
    est = licencia.calcular_estado()
    assert est["modulos"] == ["inventario"]
    assert licencia.modulo_incluido("inventario", est) and not licencia.modulo_incluido("asistencia", est)


def test_sin_licencia_obligatoria_todo_esta_disponible(monkeypatch):
    monkeypatch.setenv("LICENSE_REQUIRED", "0")
    licencia.invalidar_cache()
    assert licencia.modulo_incluido("asistencia") and licencia.limite_usuarios() == 0


def test_modulo_de_ruta():
    assert licencia.modulo_de_ruta("/api/asistencia/registrar") == "asistencia"
    assert licencia.modulo_de_ruta("/api/horarios") == "asistencia"
    assert licencia.modulo_de_ruta("/app/inventario") == "inventario"
    assert licencia.modulo_de_ruta("/api/evidencias/video/x") == "video"
    assert licencia.modulo_de_ruta("/api/evidencias/lote") is None      # núcleo
    assert licencia.modulo_de_ruta("/api/inventarios-falso") is None    # no coincide por prefijo parcial


@pytest.fixture
def http(entorno):
    app = FastAPI()
    app.add_middleware(BaseHTTPMiddleware, dispatch=licencia.middleware_licencia)
    app.include_router(licencia_router.router)
    for ruta in ("/api/asistencia/hoy", "/api/unidades/", "/app/inventario"):
        app.get(ruta)(lambda: {"ok": True})
    return TestClient(app, follow_redirects=False)


def test_middleware_bloquea_modulo_fuera_del_plan(entorno, http):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="esencial")
    licencia.invalidar_cache()
    r = http.get("/api/asistencia/hoy")
    assert r.status_code == 403 and r.json()["codigo"] == "MODULO_NO_INCLUIDO" and r.json()["modulo"] == "asistencia"
    r = http.get("/app/inventario")
    assert r.status_code == 403 and "no está incluido" in r.text and "text/html" in r.headers["content-type"]
    assert http.get("/api/unidades/").status_code == 200          # núcleo: siempre disponible


def test_middleware_permite_modulo_del_plan(entorno, http):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="profesional")
    licencia.invalidar_cache()
    assert http.get("/api/asistencia/hoy").status_code == 200


def test_estado_publico_muestra_plan_y_limites(entorno, http):
    priv, bd = entorno
    bd["serial"] = serial(priv, plan="profesional", usuarios=30)
    licencia.invalidar_cache()
    j = http.get("/api/licencia/estado").json()
    assert j["plan"] == "profesional" and j["usuarios_max"] == 30 and "asistencia" in j["modulos"]


def test_herramienta_rechaza_plan_desconocido_y_firma_es_verificable(entorno):
    priv, _ = entorno
    with pytest.raises(ValueError):
        herramienta.construir_serial(priv, "X", plan="platino")
    s, p = herramienta.construir_serial(priv, "Cliente", dias=0, plan="esencial", usuarios=5, instalacion="inst123abc45")
    assert p["exp"] == 0 and p["u"] == 5 and p["i"] == "inst123abc45"
    assert licencia.decodificar(s)["instancia"] == "inst123abc45"


# ── tope de usuarios al crear ────────────────────────────────────────────────
def _crear(monkeypatch, usuarios_actuales, maximo):
    from routers import usuarios_router as ur
    escrituras = []

    def leer(sql, params=None):
        if "COUNT" in sql:
            return [{"n": usuarios_actuales}]
        return []
    monkeypatch.setattr(ur, "execute_read", leer)
    monkeypatch.setattr(ur, "execute_write", lambda sql, params=None: escrituras.append(params))
    monkeypatch.setattr(licencia, "limite_usuarios", lambda est=None: maximo)
    u = ur.UserCreate(username="nuevo", password="x" * 8, role="tecnico")
    return ur, u, escrituras


def test_crear_usuario_respeta_el_maximo(monkeypatch):
    from fastapi import HTTPException
    ur, u, escrituras = _crear(monkeypatch, usuarios_actuales=10, maximo=10)
    with pytest.raises(HTTPException) as e:
        ur.crear_usuario(u, current_user={"username": "a", "role": "admin"})
    assert e.value.status_code == 403 and "10 usuarios" in e.value.detail and not escrituras


def test_crear_usuario_con_cupo_o_sin_limite(monkeypatch):
    ur, u, escrituras = _crear(monkeypatch, usuarios_actuales=9, maximo=10)
    assert ur.crear_usuario(u, current_user={"username": "a", "role": "admin"})["username"] == "nuevo"
    ur, u, escrituras = _crear(monkeypatch, usuarios_actuales=500, maximo=0)
    assert ur.crear_usuario(u, current_user={"username": "a", "role": "admin"})["username"] == "nuevo"
