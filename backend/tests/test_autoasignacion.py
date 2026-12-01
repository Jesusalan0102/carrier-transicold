"""Autoasignación: el técnico toma una tarea y queda asignada al instante (sin aprobación)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import asignaciones_router as ar


@pytest.fixture
def ctx(monkeypatch):
    estado = {"completadas": [], "activas": [], "nuevo_id": 77, "inserts": [], "escrituras": [], "eventos": []}

    def read(sql, p=None):
        if "estado='completada'" in sql:
            return estado["completadas"]
        if "estado IN ('solicitado','pendiente','en_proceso')" in sql:
            return estado["activas"]
        if "FROM users" in sql:
            return [{"username": "jefe"}]
        return []

    def write_id(sql, p=None):
        estado["inserts"].append((sql, p))
        return estado["nuevo_id"]

    monkeypatch.setattr(ar, "execute_read", read)
    monkeypatch.setattr(ar, "execute_write_with_id", write_id)
    monkeypatch.setattr(ar, "execute_write", lambda sql, p=None: estado["escrituras"].append((sql, p)) or 1)
    monkeypatch.setattr(ar, "_notify", lambda ev, payload=None: estado["eventos"].append((ev, payload)))

    app = FastAPI(); app.include_router(ar.router)

    def como(rol, user="luis"):
        app.dependency_overrides[ar.verify_token] = lambda: {"username": user, "role": rol}
        return TestClient(app)

    return como, estado


BODY = {"unidad": "CW1", "actividad_id": "Cableado", "tecnico": "otro_tecnico"}


def test_tecnico_se_asigna_directo_en_pendiente(ctx):
    como, st = ctx
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 200 and r.json()["id"] == 77
    sql, params = st["inserts"][0]
    assert "'pendiente'" in sql and "NOT EXISTS" in sql      # directo a pendiente, atómico
    assert params[2] == "luis"                               # a nombre de quien lo toma, NO del body
    assert "luis" in st["escrituras"][0][1] and "autoasignación" in st["escrituras"][0][1][2]
    ev, payload = st["eventos"][0]
    assert ev == "actividad_tomada" and payload["usernames"] == ["jefe"]


def test_solicitar_antiguo_tambien_autoasigna(ctx):
    como, st = ctx
    assert como("tecnico").post("/api/asignaciones/solicitar", json=BODY).status_code == 200
    assert "'pendiente'" in st["inserts"][0][0]


def test_si_otro_tecnico_ya_la_tiene_se_rechaza(ctx):
    como, st = ctx
    st["nuevo_id"] = 0
    st["activas"] = [{"tecnico": "pedro", "estado": "en_proceso"}]
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 409 and "pedro" in r.json()["detail"]
    assert not st["eventos"] and not st["escrituras"]


def test_si_ya_la_tiene_el_mismo_tecnico(ctx):
    como, st = ctx
    st["nuevo_id"] = 0
    st["activas"] = [{"tecnico": "luis", "estado": "pendiente"}]
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 400 and "Ya tienes" in r.json()["detail"]


def test_si_ya_esta_completada_se_rechaza(ctx):
    como, st = ctx
    st["completadas"] = [{"tecnico": "pedro"}]
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 409 and "completada" in r.json()["detail"]
    assert not st["inserts"]


def test_visor_no_puede_tomar(ctx):
    como, st = ctx
    assert como("visor").post("/api/asignaciones/tomar", json=BODY).status_code == 403
    assert not st["inserts"]


def test_campos_vacios(ctx):
    como, _ = ctx
    r = como("tecnico").post("/api/asignaciones/tomar", json={"unidad": " ", "actividad_id": "X", "tecnico": "a"})
    assert r.status_code == 400


def test_asignacion_directa_del_admin_sigue_igual(ctx):
    como, st = ctx
    assert como("tecnico").post("/api/asignaciones/", json=BODY).status_code == 403   # técnico no asigna a otros
    r = como("admin", "jefe").post("/api/asignaciones/", json=BODY)
    assert r.status_code == 200
    sql, params = st["escrituras"][0]
    assert params[2] == "otro_tecnico" and params[3] == "pendiente"                   # asigna al técnico indicado
    assert st["eventos"][0][0] == "asignacion_nueva"
