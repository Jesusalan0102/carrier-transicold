"""El material de Carrier es un paquete opcional: sin él, la app funciona y esos módulos no existen."""
import os
import pathlib
import subprocess
import sys

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from starlette.middleware.base import BaseHTTPMiddleware

import paquetes

NAV = ("const items = [ { href: '/app/dashboard', icon: 'home', label: 'Inicio' }, "
       "{ href: '/app/pdi', icon: 'clipboard-check', label: 'PDI pre-entrega' }, "
       "{ href: '/app/alarmas', icon: 'bell', label: 'Alarm troubleshooting' }, "
       "{ href: '/app/inventario', icon: 'box', label: 'Inventario' } ];")


@pytest.fixture
def sin_paquete(tmp_path, monkeypatch):
    monkeypatch.setenv("PAQUETE_CARRIER_DIR", str(tmp_path / "vacio"))
    return tmp_path / "vacio"


@pytest.fixture
def con_paquete(tmp_path, monkeypatch):
    d = tmp_path / "pk"; d.mkdir()
    (d / "pdi_templates.py").write_text("TEMPLATES = {'x4': {'nombre': 'demo'}}\n", encoding="utf-8")
    monkeypatch.setenv("PAQUETE_CARRIER_DIR", str(d))
    paquetes._cache_modulo.update(ruta=None, mod=None)
    return d


def cliente():
    app = FastAPI()
    app.add_middleware(BaseHTTPMiddleware, dispatch=paquetes.middleware_paquetes)
    app.get("/app/dashboard")(lambda: HTMLResponse(f"<html><script>{NAV}</script></html>"))
    for ruta in ("/app/pdi", "/app/pdi/ABC", "/app/alarmas", "/api/pdi/lotes", "/api/alarmas/buscar"):
        app.get(ruta)(lambda: {"ok": True})
    app.get("/app/pdifalso")(lambda: {"ok": True})
    return TestClient(app)


def test_sin_paquete_las_rutas_dan_404_y_el_menu_no_las_muestra(sin_paquete):
    c = cliente()
    assert not paquetes.carrier_disponible()
    for ruta in ("/app/pdi", "/app/pdi/ABC", "/app/alarmas", "/api/pdi/lotes", "/api/alarmas/buscar"):
        assert c.get(ruta).status_code == 404, ruta
    j = c.get("/api/pdi/lotes").json()
    assert j["codigo"] == "PAQUETE_NO_INSTALADO"
    assert "no está instalado" in c.get("/app/pdi").text
    nav = c.get("/app/dashboard").text
    assert "/app/pdi" not in nav and "/app/alarmas" not in nav
    assert "/app/dashboard" in nav and "/app/inventario" in nav           # el resto del menú queda intacto
    assert c.get("/app/pdifalso").status_code == 200                       # coincidencia exacta de prefijo


def test_con_paquete_todo_se_comporta_como_antes(con_paquete):
    c = cliente()
    assert paquetes.carrier_disponible()
    for ruta in ("/app/pdi", "/app/alarmas", "/api/pdi/lotes"):
        assert c.get(ruta).status_code == 200, ruta
    assert "/app/pdi" in c.get("/app/dashboard").text


def test_cargar_pdi_templates_desde_la_carpeta_del_paquete(con_paquete):
    mod = paquetes.cargar_pdi_templates()
    assert mod.TEMPLATES["x4"]["nombre"] == "demo"
    assert sys.modules["pdi_templates"] is mod
    assert paquetes.cargar_pdi_templates() is mod                           # cacheado


def test_sin_paquete_cargar_devuelve_none(sin_paquete):
    assert paquetes.cargar_pdi_templates() is None
    assert paquetes.ruta_alarmas_json() == sin_paquete / "alarmas.json"


def test_ocultar_enlaces_respeta_la_coma_y_las_llaves():
    r = paquetes.ocultar_enlaces(NAV)
    assert r.count("href:") == 2 and r.endswith("];") and "PDI" not in r


def test_el_repositorio_no_trae_material_de_carrier():
    """Lo que está versionado en git no incluye el logo, el formato oficial, las alarmas ni sus figuras."""
    raiz = pathlib.Path(__file__).resolve().parents[2]
    r = subprocess.run(["git", "ls-files"], cwd=raiz, capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("no es un repositorio git")
    prohibidos = ("carrier_logo", "pdi_x4_oficial", "alarmas.json", "alarmas_figuras", "pdi_templates.py")
    versionados = [f for f in r.stdout.splitlines() if any(p in f for p in prohibidos)]
    assert versionados == []


def test_la_app_arranca_sin_el_paquete(tmp_path):
    """Importa main con una carpeta de paquete inexistente y revisa que PDI/alarmas desaparezcan y lo demás siga."""
    codigo = (
        "import os\n"
        "from fastapi.testclient import TestClient\n"
        "import main\n"
        "c = TestClient(main.app)\n"
        "assert c.get('/api/pdi/lotes').status_code == 404\n"
        "assert c.get('/app/alarmas').status_code == 404\n"
        "t = c.get('/app/dashboard').text\n"
        "assert \"href: '/app/pdi'\" not in t and \"href: '/app/alarmas'\" not in t, 'menu'\n"
        "assert \"href: '/app/inventario'\" in t\n"
        "assert c.get('/api/health').status_code == 200\n"
        "print('OK')\n")
    env = {**os.environ, "PAQUETE_CARRIER_DIR": str(tmp_path / "nada"), "SECRET_KEY": "x", "DB_HOST": "x",
           "LICENSE_REQUIRED": "0"}
    r = subprocess.run([sys.executable, "-c", codigo], cwd=pathlib.Path(__file__).resolve().parents[1],
                       env=env, capture_output=True, text=True, timeout=120)
    assert r.returncode == 0 and "OK" in r.stdout, r.stderr[-1500:]
