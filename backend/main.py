from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, JSONResponse
import uvicorn
import os
from dotenv import load_dotenv
import logging
load_dotenv()

# Si JASS_ENFORCE_SECRETS=1 (Docker), no arranca con una SECRET_KEY de ejemplo o corta.
from arranque import verificar_secretos
verificar_secretos()
logging.basicConfig(level=logging.INFO, format='%(levelname)s [%(name)s]: %(message)s')
logger = logging.getLogger(__name__)

# ── Sentry (monitoreo de errores) ─────────────────────────────────────────────
# Se activa solo si existe SENTRY_DSN en el entorno; en local sin la variable
# simplemente no hace nada (no truena, no manda datos a ningún lado).
SENTRY_DSN = os.getenv("SENTRY_DSN")
if SENTRY_DSN:
    import sentry_sdk
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        environment=os.getenv("SENTRY_ENVIRONMENT", "production"),
        release=os.getenv("SENTRY_RELEASE"),  # opcional: p.ej. el SHA del commit
        # % de requests para las que se guarda traza de performance.
        # 0.2 = 20% es un punto de partida razonable para no gastar cuota gratis
        # de un proyecto de este tamaño; se puede subir/bajar desde el .env.
        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.2")),
        send_default_pii=False,  # no mandar datos personales de usuarios por defecto
    )
    logger.info("Sentry inicializado (environment=%s)", os.getenv("SENTRY_ENVIRONMENT", "production"))
else:
    sentry_sdk = None
    logger.info("SENTRY_DSN no configurado — monitoreo de errores desactivado")

# ── Autenticación ────────────────────────────────────────────────────────────
from routers.auth_router import router as auth_router
from routers.auth_router import refresh_router

# ── Licencia / activación por serial (ver licencia.py) ────────────────────────
from routers.licencia_router import router as licencia_router
from licencia import middleware_licencia

# ── Páginas web /app/* ────────────────────────────────────────────────────────
from routers.web_router import router as web_router

# ── Routers de API ────────────────────────────────────────────────────────────
from routers.dashboard_router   import router as dashboard_router
from routers.reporte_router     import router as reporte_router
from routers.tickets_router     import router as tickets_router
from routers.unidades_router    import router as unidades_router
from routers.usuarios_router    import router as usuarios_router
from routers.inventario_router  import router as inventario_router
from routers.asignaciones_router import router as asignaciones_router
from routers.evidencias_router  import router as evidencias_router
from routers.evidencias_video_router import router as evidencias_video_router
from routers.toma_valores_router import router as toma_valores_router
from routers.pdi_router         import router as pdi_router
from routers.comentarios_router import router as comentarios_router
from routers.alarmas_router     import router as alarmas_router
from routers.juegos_router      import router as juegos_router
from routers.schedule_router    import router as schedule_router
from routers.respaldo_router    import router as respaldo_router
from routers.ws                 import router as ws_router
from routers.push_router        import router as push_router
from routers.search_router      import router as search_router
from routers.reportes_unidad_router import router as reportes_unidad_router
from routers.reporte_mensual_router import router as reporte_mensual_router
from routers.series_lector_router import router as series_lector_router

# ── Asistencia / QR ──────────────────────────────────────────────────────────
from asistencia.routes          import router as asistencia_router
from asistencia.horarios_routes import router as horarios_router

# ── DB ───────────────────────────────────────────────────────────────────────
from db import init_db

app = FastAPI(
    title="JASS Trace API",
    version="2.1",
    description="JASS Trace — API REST"
)

# La licencia se revisa dentro de CORS: así incluso las respuestas 403 de "licencia requerida"
# llevan los encabezados CORS. Solo actúa si LICENSE_REQUIRED=1 (por defecto no hace nada).
from starlette.middleware.base import BaseHTTPMiddleware
app.add_middleware(BaseHTTPMiddleware, dispatch=middleware_licencia)
# Marca del cliente (nombre, logo, colores) aplicada a las páginas HTML. Ver marca.py.
from marca import middleware_marca
app.add_middleware(BaseHTTPMiddleware, dispatch=middleware_marca)
# Contenido opcional de Carrier (PDI y alarmas): sin la carpeta del paquete esas rutas no existen. Ver paquetes.py.
import paquetes
app.add_middleware(BaseHTTPMiddleware, dispatch=paquetes.middleware_paquetes)
# Instalación nueva (sin usuarios): la portada y /app llevan al asistente /setup. Ver setup_inicial.py.
from setup_inicial import middleware_setup
app.add_middleware(BaseHTTPMiddleware, dispatch=middleware_setup)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Manejador global de errores ───────────────────────────────────────────────
# Sin esto, cualquier excepción no controlada (p.ej. la BD rechaza un INSERT
# por un tipo de dato/ENUM no actualizado) regresa el 500 de texto plano de
# Starlette -- el frontend hace res.json() sobre eso y truena con un
# "Unexpected token... is not valid JSON" que no dice nada del error real.
# Con esto, cualquier crash no controlado sigue devolviendo JSON, así se
# puede leer el mensaje real en la consola del navegador en vez de adivinar.
@app.exception_handler(Exception)
async def manejador_global_de_errores(request: Request, exc: Exception):
    logger.error(f"Error no controlado en {request.method} {request.url.path}: {exc}", exc_info=True)
    # Como este handler intercepta la excepción antes de que llegue al
    # middleware ASGI, la captura automática de Sentry nunca se dispara sola;
    # hay que mandarle el error explícitamente para que aparezca en el dashboard.
    if sentry_sdk is not None:
        with sentry_sdk.push_scope() as scope:
            scope.set_context("request", {
                "method": request.method,
                "path": request.url.path,
                "query": str(request.query_params),
            })
            sentry_sdk.capture_exception(exc)
    return JSONResponse(
        status_code=500,
        content={"detail": f"Error interno del servidor: {exc}"}
    )

# ── Registro de routers ───────────────────────────────────────────────────────
app.include_router(auth_router,          prefix="/api/auth",     tags=["auth"])
app.include_router(refresh_router,       prefix="/api/auth",     tags=["auth"])

# Activación por serial: /activar y /api/licencia/*
app.include_router(licencia_router)

# web_router primero (rutas /app/* no deben ceder a los de /api)
app.include_router(web_router)

app.include_router(dashboard_router)
app.include_router(reporte_router,       prefix="/api")

app.include_router(tickets_router)
app.include_router(unidades_router)
app.include_router(usuarios_router)
app.include_router(inventario_router)
app.include_router(asignaciones_router)
app.include_router(evidencias_router)
app.include_router(evidencias_video_router)
app.include_router(toma_valores_router)
app.include_router(pdi_router)
app.include_router(comentarios_router)
app.include_router(alarmas_router)
app.include_router(juegos_router)
app.include_router(schedule_router)
app.include_router(respaldo_router)
app.include_router(ws_router)
app.include_router(push_router)
app.include_router(search_router)
app.include_router(reportes_unidad_router)
app.include_router(reporte_mensual_router)
app.include_router(series_lector_router)

app.include_router(asistencia_router,    prefix="/api")
app.include_router(horarios_router)

# ── Archivos estáticos (iconos, manifest, sw.js) ──────────────────────────────
# El manifiesto lleva el nombre del cliente: su ruta debe registrarse ANTES del montaje de /static.
import marca
app.include_router(marca.router_manifest)
app.include_router(marca.router)
import setup_inicial
app.include_router(setup_inicial.router)
import pathlib
_STATIC_DIR = pathlib.Path(__file__).parent / "static"
# Figuras del paquete de Carrier (si está instalado): deben montarse ANTES que /static.
if paquetes.ruta_figuras().is_dir():
    app.mount("/static/alarmas_figuras", StaticFiles(directory=str(paquetes.ruta_figuras())), name="alarmas_figuras")
if _STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

# sw.js debe estar en la raíz para que el Service Worker controle todo /app/*
@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    sw_path = _STATIC_DIR / "sw.js"
    return FileResponse(str(sw_path), media_type="application/javascript")

# ── Digital Asset Links (verificación TWA) ────────────────────────────────────
# Chrome SOLO revisa https://<host>/.well-known/assetlinks.json (en la raíz del
# dominio, no bajo /static). Si no lo encuentra ahí, o el package_name/huella
# no coinciden con el APK instalado, la app deja de abrirse como TWA (pantalla
# completa, sin barra de navegador) y cae a modo "Custom Tabs": Chrome muestra
# la barra de URL, el botón de compartir y la "X" para cerrar — justo lo que
# se ve cuando la verificación falla.
@app.get("/.well-known/assetlinks.json", include_in_schema=False)
async def digital_asset_links():
    path = _STATIC_DIR / ".well-known" / "assetlinks.json"
    return FileResponse(str(path), media_type="application/json")

# ── Health check ──────────────────────────────────────────────────────────────
@app.get("/api/health")
async def root():
    return {"message": "API JASS Trace funcionando 🚀", "version": "2.1"}

# ── Startup ───────────────────────────────────────────────────────────────────
@app.on_event("startup")
async def startup_event():
    init_db()
    setup_inicial.anunciar_si_hace_falta()
    import asyncio
    from routers.ws import monitor_corriendo_6h
    from reportes_semanales import programador_reporte_semanal
    asyncio.create_task(monitor_corriendo_6h())
    asyncio.create_task(programador_reporte_semanal())
    from salud_evidencias import monitor_salud_evidencias
    asyncio.create_task(monitor_salud_evidencias())
    from respaldo_onedrive import programador_respaldo_nocturno
    asyncio.create_task(programador_respaldo_nocturno())

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 9000)))
