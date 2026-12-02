"""Autoasignación: el técnico toma una tarea y queda asignada al instante (sin aprobación)."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from routers import asignaciones_router as ar


@pytest.fixture
def ctx(monkeypatch):
    estado = {"completadas": [], "activas": [], "nuevo_id": 77, "inserts": [], "escrituras": [], "eventos": [],
              "n_activas": 0, "ocupadas": [], "soltables": [], "fila": [], "borradas": 1}

    def read(sql, p=None):
        if "SELECT COUNT(*) AS n FROM asignaciones" in sql:
            return [{"n": estado["n_activas"]}]
        if "SELECT a.id FROM asignaciones a" in sql:
            return [{"id": i} for i in estado["soltables"] if p is None or len(p) < 3 or p[2] == i]
        if "SELECT actividad_id, estado, tecnico FROM asignaciones" in sql:
            return estado["ocupadas"]
        if "SELECT unidad, actividad_id, tecnico, estado FROM asignaciones WHERE id" in sql:
            return estado["fila"]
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
    def write(sql, p=None):
        estado["escrituras"].append((sql, p))
        return estado["borradas"] if sql.startswith("DELETE FROM asignaciones") else 1

    monkeypatch.setattr(ar, "execute_write", write)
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


# ── Mejora 9: límite de tareas activas ─────────────────────────────────────
def test_limite_de_tareas_activas_al_tomar(ctx, monkeypatch):
    como, st = ctx
    monkeypatch.setattr(ar, "MAX_TAREAS_ACTIVAS", 3)
    st["n_activas"] = 3
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 409 and "límite es 3" in r.json()["detail"]
    assert not st["inserts"]
    st["n_activas"] = 2
    assert como("tecnico").post("/api/asignaciones/tomar", json=BODY).status_code == 200


def test_limite_cero_significa_sin_limite(ctx, monkeypatch):
    como, st = ctx
    monkeypatch.setattr(ar, "MAX_TAREAS_ACTIVAS", 0)
    st["n_activas"] = 999
    assert como("tecnico").post("/api/asignaciones/tomar", json=BODY).status_code == 200


def test_el_limite_no_afecta_la_asignacion_directa_del_admin(ctx, monkeypatch):
    como, st = ctx
    monkeypatch.setattr(ar, "MAX_TAREAS_ACTIVAS", 1)
    st["n_activas"] = 50
    assert como("admin", "jefe").post("/api/asignaciones/", json=BODY).status_code == 200


# ── Mejora 8: disponibilidad por unidad ────────────────────────────────────
def test_disponibilidad_devuelve_ocupadas_carga_y_soltables(ctx, monkeypatch):
    como, st = ctx
    monkeypatch.setattr(ar, "MAX_TAREAS_ACTIVAS", 10)
    st["n_activas"] = 4
    st["ocupadas"] = [{"actividad_id": "Cableado", "estado": "en_proceso", "tecnico": "pedro"}]
    st["soltables"] = [5]
    d = como("tecnico").get("/api/asignaciones/disponibilidad", params={"unidad": "CW1"}).json()
    assert d["ocupadas"][0]["tecnico"] == "pedro"
    assert d["mis_activas"] == 4 and d["limite"] == 10 and d["soltables"] == [5]


def test_disponibilidad_sin_unidad_no_consulta_ocupadas(ctx):
    como, st = ctx
    st["ocupadas"] = [{"actividad_id": "X", "estado": "pendiente", "tecnico": "a"}]
    assert como("tecnico").get("/api/asignaciones/disponibilidad").json()["ocupadas"] == []


# ── Mejora 9: soltar tarea ─────────────────────────────────────────────────
def _fila(tecnico="luis", estado="pendiente"):
    return [{"unidad": "CW1", "actividad_id": "Cableado", "tecnico": tecnico, "estado": estado}]


def test_soltar_tarea_propia_sin_avance(ctx):
    como, st = ctx
    st["fila"] = _fila(); st["soltables"] = [5]
    r = como("tecnico").post("/api/asignaciones/5/soltar")
    assert r.status_code == 200
    sqls = [s for s, _ in st["escrituras"]]
    assert sqls[0].startswith("DELETE FROM asignaciones") and "estado='pendiente'" in sqls[0]
    assert sqls[1].startswith("DELETE FROM comentarios_actividades")
    assert st["eventos"][0][0] == "actividad_soltada"


def test_soltar_ajena_403(ctx):
    como, st = ctx
    st["fila"] = _fila(tecnico="pedro"); st["soltables"] = [5]
    assert como("tecnico").post("/api/asignaciones/5/soltar").status_code == 403
    assert not st["escrituras"]


def test_soltar_en_proceso_se_rechaza(ctx):
    como, st = ctx
    st["fila"] = _fila(estado="en_proceso"); st["soltables"] = [5]
    r = como("tecnico").post("/api/asignaciones/5/soltar")
    assert r.status_code == 400 and "en proceso" in r.json()["detail"]
    assert not st["escrituras"]


def test_soltar_asignada_por_admin_o_con_avance_se_rechaza(ctx):
    como, st = ctx
    st["fila"] = _fila(); st["soltables"] = []          # no cumple: asignada por admin o con evidencias/comentarios
    r = como("tecnico").post("/api/asignaciones/5/soltar")
    assert r.status_code == 409 and "no se puede soltar" in r.json()["detail"]
    assert not st["escrituras"]


def test_soltar_si_cambio_de_estado_justo_antes(ctx):
    como, st = ctx
    st["fila"] = _fila(); st["soltables"] = [5]; st["borradas"] = 0     # alguien la inició entre la revisión y el borrado
    r = como("tecnico").post("/api/asignaciones/5/soltar")
    assert r.status_code == 409
    assert not st["eventos"] and len(st["escrituras"]) == 1             # no borró comentarios ni avisó


def test_soltar_inexistente_404(ctx):
    como, st = ctx
    st["fila"] = []
    assert como("tecnico").post("/api/asignaciones/9/soltar").status_code == 404


# ── Mejora 10: eventos en vivo al borrar ───────────────────────────────────
def test_eliminar_y_rechazar_avisan_por_websocket(ctx):
    como, st = ctx
    c = como("admin", "jefe")
    assert c.delete("/api/asignaciones/5").status_code == 200
    assert c.delete("/api/asignaciones/6/rechazar").status_code == 200
    assert [e for e, _ in st["eventos"]] == ["asignacion_eliminada", "asignacion_eliminada"]


# ── Arbitraje por si el motor de BD dejó pasar a dos a la vez (TiDB, aislamiento por instantáneas) ──
def test_si_dos_la_insertaron_a_la_vez_gana_el_id_menor_y_el_otro_se_retira(ctx):
    como, st = ctx
    st["nuevo_id"] = 77
    st["activas"] = [{"id": 70, "tecnico": "pedro"}]            # pedro insertó primero (id menor)
    r = como("tecnico").post("/api/asignaciones/tomar", json=BODY)
    assert r.status_code == 409 and "pedro" in r.json()["detail"]
    assert st["escrituras"][0][0].startswith("DELETE FROM asignaciones") and st["escrituras"][0][1] == (77, "luis")
    assert not st["eventos"] and len(st["escrituras"]) == 1     # no deja comentario ni avisa


def test_si_el_id_menor_es_el_propio_se_conserva(ctx):
    como, st = ctx
    st["nuevo_id"] = 77
    st["activas"] = [{"id": 77, "tecnico": "luis"}]
    assert como("tecnico").post("/api/asignaciones/tomar", json=BODY).status_code == 200
