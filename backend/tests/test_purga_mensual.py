"""Limpieza mensual automática: corte, salvaguardas y que solo borre cuando todo está en regla."""
import os, sys
from datetime import date
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import purga_mensual as pm
import salud_evidencias as sv
import liberar_espacio as le


def test_corte_conserva_mes_anterior_y_actual():
    assert pm.corte_mensual(date(2026, 11, 28)) == date(2026, 10, 1)
    assert pm.corte_mensual(date(2026, 12, 1)) == date(2026, 11, 1)
    assert pm.corte_mensual(date(2027, 1, 15)) == date(2026, 12, 1)   # cruce de año


class _Estado:
    def __init__(self, **kw): self.d = dict(kw)
    def leer(self, clave): return self.d.get(clave)
    def guardar(self, clave, v): self.d[clave] = v


def _preparar(monkeypatch, estado, respaldo=True, sin_copia=0):
    monkeypatch.setattr(sv, "leer_estado", estado.leer)
    monkeypatch.setattr(sv, "guardar_estado", estado.guardar)
    monkeypatch.setattr(sv, "_avisar_admins", lambda *a, **k: estado.d.setdefault("avisos", []).append(a))
    monkeypatch.setattr(le, "respaldo_reciente", lambda *a, **k: respaldo)
    borrados = []

    class Cur:
        def execute(self, sql, params=()):
            if sql.startswith("DELETE"):
                borrados.append(sql.split("`")[1]); return 0
            self._r = {"n": 1}; return 0
        def fetchone(self): return self._r

    class Conn:
        def commit(self): pass
        def close(self): pass

    monkeypatch.setattr(pm, "_con", lambda: (Conn(), Cur()))
    monkeypatch.setattr(pm, "tiene_col", lambda *a: True)
    monkeypatch.setattr(pm, "tabla_existe", lambda *a: True)
    monkeypatch.setattr(pm, "evidencias_sin_respaldo", lambda *a: sin_copia)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra", lambda *a: {"ok": True, "archivo": "purga_test.zip"})
    return borrados


def test_apagada_por_defecto_no_borra(monkeypatch):
    b = _preparar(monkeypatch, _Estado())
    assert pm.ejecutar_si_toca() == {"omitida": "desactivada"} and not b


def test_sin_respaldo_no_borra_y_avisa(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True}})
    b = _preparar(monkeypatch, e, respaldo=False)
    r = pm.ejecutar_si_toca()
    assert r["ok"] is False and not b and e.d["avisos"]


def test_evidencias_sin_copia_no_borra(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True}})
    b = _preparar(monkeypatch, e, sin_copia=3)
    r = pm.ejecutar_si_toca()
    assert r["ok"] is False and "sin copia" in r["motivo"] and not b


def test_borra_una_vez_por_corte(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True}})
    b = _preparar(monkeypatch, e)
    r = pm.ejecutar_si_toca()
    assert r["ok"] and r["completo"] and "asignaciones" in b and b.index("evidencias") < b.index("asignaciones")
    b.clear()
    assert pm.ejecutar_si_toca() == {"omitida": "ya aplicada para este corte"} and not b


def test_fotos_sin_enlace_cuentan_como_respaldadas_si_el_respaldo_nocturno_las_verifico(monkeypatch):
    import time
    consultas = []

    class Cur:
        def execute(self, sql, params=()):
            consultas.append(sql); self._r = {"n": 2 if "NOT (tipo" in sql else 1}
        def fetchone(self): return self._r

    monkeypatch.setattr(pm, "tiene_col", lambda *a: True)
    ok = {"ok": True, "completo": True, "ts": time.time()}
    monkeypatch.setattr(sv, "leer_estado", lambda k: ok)
    assert pm.evidencias_sin_respaldo(Cur(), date(2026, 10, 1)) == 1          # solo el video sin enlace
    monkeypatch.setattr(sv, "leer_estado", lambda k: {"ok": True, "completo": False, "ts": time.time()})
    assert pm.evidencias_sin_respaldo(Cur(), date(2026, 10, 1)) == 3          # video + fotos sin verificar


def test_respaldar_antes_por_defecto_y_se_puede_cambiar_aparte(monkeypatch):
    e = _Estado()
    monkeypatch.setattr(sv, "leer_estado", e.leer)
    monkeypatch.setattr(sv, "guardar_estado", e.guardar)
    assert pm.estado()["respaldar_antes"] is True and pm.estado()["activa"] is False
    pm.configurar(activa=True)
    assert pm.estado()["activa"] and pm.estado()["respaldar_antes"] is True
    pm.configurar(respaldar_antes=False)
    assert pm.estado()["activa"] and pm.estado()["respaldar_antes"] is False


def test_si_falla_el_respaldo_previo_no_borra(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True, "respaldar_antes": True}})
    b = _preparar(monkeypatch, e)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra", lambda *a: {"ok": False, "error": "OneDrive caído"})
    r = pm.ejecutar_si_toca()
    assert r["ok"] is False and "respaldar" in r["motivo"] and not b


def test_respaldar_antes_apagado_no_sube_nada(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True, "respaldar_antes": False}})
    b = _preparar(monkeypatch, e)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra", lambda *a: (_ for _ in ()).throw(AssertionError("no debía respaldar")))
    assert pm.ejecutar_si_toca()["ok"] and b


def test_con_respaldo_previo_ok_borra_y_lo_registra(monkeypatch):
    e = _Estado(**{pm.CLAVE_CONFIG: {"activa": True}})
    b = _preparar(monkeypatch, e)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra", lambda *a: {"ok": True, "archivo": "purga_x.zip"})
    r = pm.ejecutar_si_toca()
    assert r["ok"] and r["respaldo"]["archivo"] == "purga_x.zip" and b


# ───────── borrado solo de fotos ─────────
def _prep_fotos(monkeypatch, respaldo=True, sin_copia=0, resp_ok=True):
    e = _Estado()
    b = _preparar(monkeypatch, e, respaldo=respaldo)
    monkeypatch.setattr(pm, "fotos_sin_respaldo", lambda *a: sin_copia)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra",
                        lambda *a, **k: {"ok": resp_ok, "archivo": "purga_fotos.zip", "error": "x"})
    return b


def test_plan_fotos_solo_toca_evidencias_y_partes_sin_videos():
    plan = pm.plan_fotos(date(2026, 10, 1))
    assert [t for t, *_ in plan] == ["evidencia_partes", "evidencias"]
    assert all("NOT (tipo = 'video'" in w for _, w, _, _ in plan)


def test_fotos_simula_por_defecto_no_borra(monkeypatch):
    b = _prep_fotos(monkeypatch)
    r = pm.purgar_fotos()
    assert r["ok"] and r["aplicado"] is False and not b


def test_fotos_sin_respaldo_db_no_borra(monkeypatch):
    b = _prep_fotos(monkeypatch, respaldo=False)
    assert pm.purgar_fotos(aplicar=True)["ok"] is False and not b


def test_fotos_sin_copia_en_onedrive_no_borra(monkeypatch):
    b = _prep_fotos(monkeypatch, sin_copia=5)
    r = pm.purgar_fotos(aplicar=True)
    assert r["ok"] is False and "sin copia" in r["error"] and not b


def test_fotos_si_falla_respaldo_previo_no_borra(monkeypatch):
    b = _prep_fotos(monkeypatch, resp_ok=False)
    assert pm.purgar_fotos(aplicar=True)["ok"] is False and not b


def test_fotos_aplica_hijos_primero_y_solo_esas_tablas(monkeypatch):
    b = _prep_fotos(monkeypatch)
    r = pm.purgar_fotos(aplicar=True)
    assert r["ok"] and r["aplicado"] and b == ["evidencia_partes", "evidencias"]


# ───────── modo manual con "ya tengo respaldo" ─────────
def test_fotos_ya_respaldado_omite_onedrive_y_zip_pero_exige_respaldo_db(monkeypatch):
    b = _prep_fotos(monkeypatch, sin_copia=99)
    monkeypatch.setattr(pm, "respaldar_lo_que_se_borra", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no zip")))
    r = pm.purgar_fotos(aplicar=True, ya_respaldado=True)
    assert r["ok"] and b == ["evidencia_partes", "evidencias"]
    b.clear()
    monkeypatch.setattr(le, "respaldo_reciente", lambda *a, **k: False)
    assert pm.purgar_fotos(aplicar=True, ya_respaldado=True)["ok"] is False and not b


def test_todo_simula_por_defecto_y_bloquea_sin_confirmar(monkeypatch):
    e = _Estado(); b = _preparar(monkeypatch, e, sin_copia=5)
    assert pm.purgar_todo()["aplicado"] is False and not b
    r = pm.purgar_todo(aplicar=True)
    assert r["ok"] is False and "sin copia" in r["error"] and not b


def test_todo_ya_respaldado_borra_en_orden_y_registra_corte(monkeypatch):
    e = _Estado(); b = _preparar(monkeypatch, e, sin_copia=5)
    r = pm.purgar_todo(aplicar=True, ya_respaldado=True)
    assert r["ok"] and r["completo"] and b.index("evidencias") < b.index("asignaciones")
    assert e.d[pm.CLAVE_ESTADO]["corte"] == str(pm.corte_mensual()) and e.d[pm.CLAVE_ESTADO]["completo"]
    # la purga automática ya no repite este corte
    e.d[pm.CLAVE_CONFIG] = {"activa": True}; b.clear()
    assert pm.ejecutar_si_toca() == {"omitida": "ya aplicada para este corte"} and not b


def test_todo_sin_respaldo_db_no_borra(monkeypatch):
    e = _Estado(); b = _preparar(monkeypatch, e, respaldo=False)
    assert pm.purgar_todo(aplicar=True, ya_respaldado=True)["ok"] is False and not b
