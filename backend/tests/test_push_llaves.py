import importlib

import pytest


def recargar(monkeypatch, **env):
    for k in ("VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY", "JASS_ENFORCE_SECRETS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    import routers.push_router as pr
    return importlib.reload(pr)


def test_instalacion_antigua_conserva_el_comportamiento(monkeypatch):
    pr = recargar(monkeypatch)
    assert pr.VAPID_PRIVATE and pr.VAPID_PUBLIC


def test_docker_sin_llaves_propias_desactiva_push(monkeypatch):
    pr = recargar(monkeypatch, JASS_ENFORCE_SECRETS="1")
    assert pr.VAPID_PRIVATE == "" and pr.VAPID_PUBLIC == ""
    pr.send_push_to_all("t", "b")                                              # sin llaves: no hace nada ni lanza


def test_docker_con_llaves_propias_las_usa(monkeypatch):
    pr = recargar(monkeypatch, JASS_ENFORCE_SECRETS="1", VAPID_PRIVATE_KEY="priv", VAPID_PUBLIC_KEY="pub")
    assert (pr.VAPID_PRIVATE, pr.VAPID_PUBLIC) == ("priv", "pub")


def test_valor_vacio_en_el_entorno_no_pisa_el_respaldo(monkeypatch):
    pr = recargar(monkeypatch, VAPID_PRIVATE_KEY="", VAPID_PUBLIC_KEY="")
    assert pr.VAPID_PRIVATE and pr.VAPID_PUBLIC


@pytest.fixture(autouse=True)
def _restaurar():
    yield
    import routers.push_router as pr
    for k in ("VAPID_PRIVATE_KEY", "VAPID_PUBLIC_KEY", "JASS_ENFORCE_SECRETS"):
        import os; os.environ.pop(k, None)
    importlib.reload(pr)
