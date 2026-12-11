"""Juegos y Verificar videos se retiraron del producto: sin rutas, sin menú y sin referencias rotas."""
import asyncio

import pytest
from fastapi.testclient import TestClient

import main
from routers import web_router as wr

RETIRADAS = ("/app/juegos", "/api/juegos/puntajes", "/app/verificar-videos", "/api/evidencias/verificar-videos")


@pytest.fixture(scope="module")
def c():
    return TestClient(main.app)


def test_las_rutas_ya_no_existen(c):
    rutas = {getattr(r, "path", "") for r in main.app.routes}
    for r in RETIRADAS:
        assert r not in rutas, r
        assert c.get(r).status_code in (401, 403, 404, 405), r


def test_el_menu_no_ofrece_las_secciones_retiradas():
    html = wr.pagina_con_menu("Prueba", "<p>x</p>", "dashboard")
    for texto in ("/app/juegos", "device-gamepad-2", "Juegos", "/app/verificar-videos", "Verificar videos"):
        assert texto not in html, texto


def test_el_panel_no_enlaza_al_verificador():
    for pagina in (asyncio.run(wr.admin()), asyncio.run(wr.dashboard())):
        assert "verificar-videos" not in pagina.body.decode("utf-8")


def test_no_se_pierde_la_subida_ni_las_herramientas_de_evidencia(c):
    """Lo que NO se retira: subir/ver evidencias y las herramientas de administración de video por API."""
    rutas = {getattr(r, "path", "") for r in main.app.routes}
    for esperada in ("/api/evidencias/reparar", "/api/evidencias/descargar-videos", "/api/evidencias/salud",
                     "/api/evidencias/respaldo-ahora", "/api/evidencias/onedrive-estado"):
        assert esperada in rutas, esperada
    assert any(r.startswith("/api/evidencias/video") for r in rutas)


def test_ningun_modulo_de_licencia_apunta_a_una_pagina_retirada():
    import licencia
    for prefijos in licencia.MODULOS.values():
        assert not any("verificar-videos" in p or "juegos" in p for p in prefijos)


def test_la_purga_mensual_ya_no_toca_la_tabla_de_marcadores():
    import inspect
    import purga_mensual
    assert "juegos_puntajes" not in inspect.getsource(purga_mensual)
