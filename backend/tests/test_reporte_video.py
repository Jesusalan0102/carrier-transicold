"""'Video liberación' sale de la actividad del catálogo, no de los videos subidos como evidencia."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from routers import reporte_mensual_router as r


def _datos(monkeypatch, asignaciones):
    def fake(sql, params=None):
        if "actividades_catalogo" in sql:
            return [{"nombre": "Evidencia", "activo": 1}, {"nombre": "Video de liberación", "activo": 1}]
        if "FROM users" in sql:
            return [{"username": "luis", "role": "tecnico", "nombre": "Luis"}]
        if "FROM asignaciones" in sql:
            return asignaciones
        raise AssertionError("no debe consultar evidencias: " + sql)
    monkeypatch.setattr(r, "execute_read", fake)
    return r.datos_reporte_mensual(mes="2026-11", current_user={"role": "admin"})


def test_videos_de_evidencia_no_cuentan_como_video_liberacion(monkeypatch):
    d = _datos(monkeypatch, [{"tecnico": "luis", "actividad_id": "Evidencia", "n": 5}])
    etiquetas = {c["etiqueta"]: c["total"] for c in d["categorias"]}
    assert etiquetas == {"Evidencia": 5}


def test_actividad_video_de_liberacion_se_cuenta(monkeypatch):
    d = _datos(monkeypatch, [{"tecnico": "luis", "actividad_id": "Video de liberación", "n": 3},
                             {"tecnico": "luis", "actividad_id": "Evidencia", "n": 5}])
    etiquetas = {c["etiqueta"]: c["total"] for c in d["categorias"]}
    assert etiquetas == {"Evidencia": 5, "Video liberación": 3}
    assert "Video liberación" not in d.get("sin_registros", [])
