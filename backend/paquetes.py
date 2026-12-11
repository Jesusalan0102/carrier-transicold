"""
paquetes.py — contenido opcional de terceros que NO forma parte del producto.

El núcleo de JASS Trace no incluye material de Carrier (logo, formato oficial de PDI, textos y figuras de manuales).
Quien tenga derecho a usarlo (por ejemplo, un taller autorizado) lo coloca en `backend/paquetes/carrier/` —o en
la carpeta que indique PAQUETE_CARRIER_DIR— y los módulos "PDI pre-entrega" y "Alarm troubleshooting" se activan
solos. Sin esa carpeta, esos módulos no existen para el usuario: sus rutas responden 404 y los enlaces se ocultan.

Contenido esperado:
    pdi_templates.py            definición de los formatos de PDI
    alarmas.json                catálogo de alarmas
    alarmas_figuras/*.png       figuras de las alarmas
    assets/carrier_logo.png     logo en el PDF generado
    assets/templates/pdi_x4_oficial.pdf   formato oficial sobre el que se imprime el PDI
"""
import importlib.util
import os
import pathlib
import re
import sys

_BASE = pathlib.Path(__file__).parent / "paquetes" / "carrier"

# Rutas que solo existen si el paquete está instalado.
RUTAS_DEL_PAQUETE = ("/api/pdi", "/app/pdi", "/api/alarmas", "/app/alarmas")

_RE_ENLACES = re.compile(r"\{\s*href:\s*'/app/(?:pdi|alarmas)'[^{}]*\}\s*,?")
_cache_modulo = {"ruta": None, "mod": None}


def dir_carrier() -> pathlib.Path:
    return pathlib.Path(os.getenv("PAQUETE_CARRIER_DIR") or _BASE)


def carrier_disponible() -> bool:
    return (dir_carrier() / "pdi_templates.py").is_file()


def ruta_alarmas_json() -> pathlib.Path:
    return dir_carrier() / "alarmas.json"


def ruta_figuras() -> pathlib.Path:
    return dir_carrier() / "alarmas_figuras"


def ruta_assets() -> pathlib.Path:
    return dir_carrier() / "assets"


def cargar_pdi_templates():
    """Importa pdi_templates desde el paquete (y lo registra como `pdi_templates`). None si no está instalado."""
    ruta = dir_carrier() / "pdi_templates.py"
    if not ruta.is_file():
        return None
    if _cache_modulo["ruta"] == str(ruta) and _cache_modulo["mod"] is not None:
        return _cache_modulo["mod"]
    spec = importlib.util.spec_from_file_location("pdi_templates", ruta)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sys.modules["pdi_templates"] = mod
    _cache_modulo.update(ruta=str(ruta), mod=mod)
    return mod


def es_ruta_del_paquete(path: str) -> bool:
    return any(path == p or path.startswith(p + "/") for p in RUTAS_DEL_PAQUETE)


def ocultar_enlaces(html: str) -> str:
    """Quita del menú de navegación las entradas de PDI y alarmas."""
    return _RE_ENLACES.sub("", html)


async def middleware_paquetes(request, call_next):
    """Sin el paquete de Carrier: 404 en sus rutas y sin enlaces a ellas en el menú."""
    from fastapi.responses import HTMLResponse, JSONResponse, Response
    if carrier_disponible():
        return await call_next(request)
    path = request.url.path
    if es_ruta_del_paquete(path):
        msg = "Este módulo no está instalado en esta versión."
        if path.startswith("/api/"):
            return JSONResponse(status_code=404, content={"detail": msg, "codigo": "PAQUETE_NO_INSTALADO"})
        return HTMLResponse(f"<!doctype html><meta charset=utf-8><title>No disponible</title>"
                            f"<body style='font-family:system-ui;max-width:480px;margin:15vh auto;text-align:center'>"
                            f"<h2>Módulo no disponible</h2><p>{msg}</p><p><a href='/app'>Volver al inicio</a></p>",
                            status_code=404)
    resp = await call_next(request)
    if (request.method != "GET" or path.startswith(("/static/", "/api/", "/brand/"))
            or "text/html" not in resp.headers.get("content-type", "")):
        return resp
    cuerpo = b"".join([c async for c in resp.body_iterator])
    try:
        nuevo = ocultar_enlaces(cuerpo.decode("utf-8")).encode("utf-8")
    except UnicodeDecodeError:
        nuevo = cuerpo
    cabeceras = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    return Response(nuevo, status_code=resp.status_code, headers=cabeceras)
