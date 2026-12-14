"""Marca configurable: nombre, logo y colores por cliente."""
import base64
import io
import json

import pytest
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient
from PIL import Image
from starlette.middleware.base import BaseHTTPMiddleware

import licencia
import marca
from auth import verify_token

PAGINA = ("<html><head><title>Panel – JASS Trace</title></head><body>"
          "<img src=\"/static/jass-logo.png\" alt=\"JASS Trace\"><img src=\"/static/jass-logo.png\">"
          "<img src=\"/static/jass-solutions-logo.png\" alt=\"JASS Solutions\" width=\"34\">"
          "<footer>© 2026 JASS Solutions — JASS Trace</footer>"
          "<script>document.title='x – JASS Trace';</script></body></html>")


def png(lado=64, color=(10, 90, 160, 255), formato="PNG"):
    b = io.BytesIO()
    Image.new("RGBA" if formato == "PNG" else "RGB", (lado, lado), color if formato == "PNG" else color[:3]).save(b, formato)
    return b.getvalue()


@pytest.fixture
def almacen(monkeypatch):
    """BD en memoria para marca_config y licencia no obligatoria."""
    datos = {}
    monkeypatch.setattr(marca, "_leer_todo", lambda: dict(datos))
    monkeypatch.setattr(marca, "_guardar", lambda k, v: datos.__setitem__(k, v))
    monkeypatch.setattr(marca, "_borrar", lambda k: datos.pop(k, None))
    monkeypatch.setenv("LICENSE_REQUIRED", "0")
    marca.invalidar_cache()
    licencia.invalidar_cache()
    yield datos
    marca.invalidar_cache()


def cfg(**kw):
    base = {"nombre": "Taller Ñandú", "logo": b"x", "logo_version": "7", "color_primario": "",
            "color_acento": "", "sin_powered_by": False, "personalizada": True}
    base.update(kw)
    return base


# ── aplicar_marca ────────────────────────────────────────────────────────────
def test_sin_personalizar_no_toca_nada():
    assert marca.aplicar_marca(PAGINA, cfg(personalizada=False)) == PAGINA


def test_reemplaza_nombre_logo_y_pie():
    r = marca.aplicar_marca(PAGINA, cfg())
    assert "<title>Panel – Taller Ñandú</title>" in r
    assert "document.title='x – Taller Ñandú';" in r
    assert r.count("/brand/logo?v=7") == 2                      # las dos imágenes de la app
    assert 'src="/static/jass-solutions-logo.png" alt="JASS Solutions"' in r   # la firma de JASS se conserva
    assert "© 2026 Taller Ñandú · Powered by JASS Trace" in r
    assert "JASS Solutions — " not in r


def test_marca_completa_quita_powered_by_y_pone_colores():
    r = marca.aplicar_marca(PAGINA, cfg(sin_powered_by=True, color_primario="#112233", color_acento="#AABBCC"))
    assert "Powered by" not in r and "© 2026 Taller Ñandú</footer>" in r
    assert ":root{--brand-blue:#112233;--brand-accent:#AABBCC;}</style></head>" in r


def test_solo_nombre_sin_logo_deja_la_imagen_original():
    r = marca.aplicar_marca(PAGINA, cfg(logo=None))
    assert "/brand/logo" not in r and r.count("/static/jass-logo.png") == 2


def test_el_nombre_se_escapa_en_html():
    r = marca.aplicar_marca("<b>JASS Trace</b>", cfg(nombre="A<script>"))
    assert "<script>" not in r and "A&lt;script&gt;" in r


# ── validación ───────────────────────────────────────────────────────────────
@pytest.mark.parametrize("malo", ["", "a", "x" * 41, "Mi <b>", "D'Angelo", 'Co"mp', "a&b", "a\\b", "a`b"])
def test_nombres_invalidos(malo):
    with pytest.raises(ValueError):
        marca.validar_nombre(malo)


def test_nombre_valido_y_colores():
    assert marca.validar_nombre("  Taller D’Angelo  ") == "Taller D’Angelo"
    assert marca.validar_color("#0057a8") == "#0057A8"
    for malo in ("0057A8", "#05A", "#GGGGGG", "red", "#0057A8; x"):
        with pytest.raises(ValueError):
            marca.validar_color(malo)


# ── endpoints ────────────────────────────────────────────────────────────────
def app_con(rol="admin"):
    app = FastAPI()
    app.include_router(marca.router_manifest)
    app.include_router(marca.router)
    app.add_middleware(BaseHTTPMiddleware, dispatch=marca.middleware_marca)
    app.dependency_overrides[verify_token] = lambda: {"username": "u", "role": rol}

    @app.get("/app/demo")
    def demo():
        return HTMLResponse(PAGINA)

    @app.get("/api/demo")
    def api():
        return {"texto": "JASS Trace"}
    return TestClient(app)


def test_marca_por_defecto(almacen):
    j = app_con().get("/api/marca").json()
    assert j["nombre"] == "JASS Trace" and j["logo"] is None and j["personalizada"] is False
    r = app_con().get("/brand/logo")
    assert r.status_code == 200 and r.content == marca.LOGO_POR_DEFECTO.read_bytes()


def test_admin_cambia_nombre_y_colores_y_se_ve_en_paginas_y_manifest(almacen):
    c = app_con()
    r = c.put("/api/admin/marca", json={"nombre": "Frío del Norte", "color_primario": "#123456", "color_acento": "#654321"})
    assert r.status_code == 200 and r.json()["nombre"] == "Frío del Norte"
    pagina = c.get("/app/demo").text
    assert "Frío del Norte" in pagina and "--brand-blue:#123456" in pagina
    assert c.get("/api/demo").json()["texto"] == "JASS Trace"            # la API nunca se reescribe
    m = c.get("/static/manifest.json").json()
    assert m["name"] == m["short_name"] == "Frío del Norte" and m["theme_color"] == "#123456"


def test_vaciar_el_nombre_restaura_el_original(almacen):
    c = app_con()
    c.put("/api/admin/marca", json={"nombre": "Otro Nombre"})
    c.put("/api/admin/marca", json={"nombre": ""})
    assert c.get("/api/marca").json()["nombre"] == "JASS Trace" and "nombre" not in almacen


def test_solo_admin_puede_cambiar(almacen):
    c = app_con(rol="tecnico")
    assert c.put("/api/admin/marca", json={"nombre": "X Y"}).status_code == 403
    assert c.post("/api/admin/marca/logo", files={"archivo": ("l.png", png(), "image/png")}).status_code == 403
    assert c.delete("/api/admin/marca/logo").status_code == 403
    assert almacen == {}


def test_entradas_invalidas_dan_400(almacen):
    c = app_con()
    assert c.put("/api/admin/marca", json={"nombre": "<img>"}).status_code == 400
    assert c.put("/api/admin/marca", json={"color_primario": "azul"}).status_code == 400


def test_subir_logo_png_jpg_y_se_normaliza(almacen):
    c = app_con()
    r = c.post("/api/admin/marca/logo", files={"archivo": ("l.png", png(900), "image/png")})
    assert r.status_code == 200 and r.json()["logo"].startswith("/brand/logo?v=")
    guardado = Image.open(io.BytesIO(base64.b64decode(almacen["logo"])))
    assert guardado.format == "PNG" and max(guardado.size) == 512
    assert Image.open(io.BytesIO(c.get("/brand/logo").content)).size == guardado.size
    r = c.post("/api/admin/marca/logo", files={"archivo": ("l.jpg", png(80, formato="JPEG"), "image/jpeg")})
    assert r.status_code == 200
    assert "/brand/logo?v=" in c.get("/app/demo").text


def test_logo_invalido_o_demasiado_grande(almacen):
    c = app_con()
    assert c.post("/api/admin/marca/logo", files={"archivo": ("x.png", b"no es imagen", "image/png")}).status_code == 400
    gif = io.BytesIO(); Image.new("P", (8, 8)).save(gif, "GIF")
    assert c.post("/api/admin/marca/logo", files={"archivo": ("x.gif", gif.getvalue(), "image/gif")}).status_code == 400
    grande = b"\x89PNG" + b"0" * (marca.MAX_LOGO_BYTES + 10)
    assert c.post("/api/admin/marca/logo", files={"archivo": ("x.png", grande, "image/png")}).status_code == 413
    assert "logo" not in almacen


def test_quitar_logo(almacen):
    c = app_con()
    c.post("/api/admin/marca/logo", files={"archivo": ("l.png", png(), "image/png")})
    assert c.delete("/api/admin/marca/logo").status_code == 200
    assert "logo" not in almacen and c.get("/api/marca").json()["logo"] is None


# ── permisos por plan ───────────────────────────────────────────────────────
def con_plan(monkeypatch, modulos):
    monkeypatch.setattr(licencia, "modulo_incluido", lambda nombre, est=None: nombre in modulos)


def test_plan_sin_marca_no_puede_ni_se_aplica(almacen, monkeypatch):
    almacen.update(nombre="Guardado Antes", color_primario="#111111")
    con_plan(monkeypatch, set())
    marca.invalidar_cache()
    c = app_con()
    assert c.put("/api/admin/marca", json={"nombre": "Nuevo Nombre"}).status_code == 403
    assert c.post("/api/admin/marca/logo", files={"archivo": ("l.png", png(), "image/png")}).status_code == 403
    assert c.get("/api/marca").json()["nombre"] == "JASS Trace"
    assert "Guardado Antes" not in c.get("/app/demo").text


def test_plan_profesional_nombre_si_colores_no(almacen, monkeypatch):
    con_plan(monkeypatch, {"marca"})
    c = app_con()
    assert c.put("/api/admin/marca", json={"nombre": "Mi Taller"}).status_code == 200
    r = c.put("/api/admin/marca", json={"color_primario": "#123456"})
    assert r.status_code == 403 and "colores" in r.json()["detail"]
    assert "Powered by JASS Trace" in c.get("/app/demo").text


def test_plan_empresarial_todo(almacen, monkeypatch):
    con_plan(monkeypatch, {"marca", "marca_completa"})
    c = app_con()
    assert c.put("/api/admin/marca", json={"nombre": "Mi Taller", "color_primario": "#123456"}).status_code == 200
    p = c.get("/app/demo").text
    assert "Powered by" not in p and "--brand-blue:#123456" in p


def test_si_la_bd_falla_las_paginas_siguen_funcionando(monkeypatch):
    def roto():
        raise RuntimeError("BD caída")
    monkeypatch.setattr(marca, "_leer_todo", roto)
    monkeypatch.setenv("LICENSE_REQUIRED", "0")
    marca.invalidar_cache()
    r = app_con().get("/app/demo")
    assert r.status_code == 200 and "JASS Trace" in r.text
    marca.invalidar_cache()


def test_pagina_de_administracion_carga(almacen):
    r = app_con().get("/app/marca")
    assert r.status_code == 200 and "Marca de tu empresa" in r.text
