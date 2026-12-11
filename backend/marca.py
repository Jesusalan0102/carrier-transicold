"""
marca.py — marca configurable por cliente (nombre, logo y colores).

Cada instalación guarda su propia marca en la tabla `marca_config`. Las páginas ya traen "JASS Trace" y su
logo escritos en el HTML; en vez de reescribir miles de líneas, un middleware sustituye esos textos al
responder, solo cuando el cliente configuró algo distinto. Sin configuración no toca nada.

Qué permite cada plan (ver licencia.PLANES):
  • módulo "marca"          → nombre y logo propios (el pie de página dice «Powered by JASS Trace»)
  • módulo "marca_completa" → además colores propios y sin «Powered by»
Sin licencia obligatoria (LICENSE_REQUIRED=0) todo está permitido.

Rutas
  GET  /api/marca              (pública)  nombre, colores y URL del logo vigentes
  GET  /brand/logo             (pública)  imagen del logo (el propio o el de JASS por defecto)
  GET  /static/manifest.json   (pública)  manifiesto de la PWA con el nombre del cliente
  PUT  /api/admin/marca        (admin)    nombre y colores
  POST /api/admin/marca/logo   (admin)    sube el logo (PNG, JPG o WebP)
  DELETE /api/admin/marca/logo (admin)    vuelve al logo por defecto
  GET  /app/marca              (página)   pantalla para administrarlo
"""
import base64
import html
import io
import json
import logging
import pathlib
import re
import threading
import time
from typing import Optional

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel

import licencia
from auth import verify_token
from db import execute_read, execute_write

logger = logging.getLogger(__name__)

NOMBRE_POR_DEFECTO = "JASS Trace"
_STATIC = pathlib.Path(__file__).parent / "static"
LOGO_POR_DEFECTO = _STATIC / "jass-logo.png"
LOGO_URL_ORIGINAL = "/static/jass-logo.png"
PIE_ORIGINAL = "© 2026 JASS Solutions — JASS Trace"
MAX_LOGO_BYTES = 1_000_000
LADO_MAX_LOGO = 512
CACHE_TTL_SEG = 30

router = APIRouter(tags=["marca"])
router_manifest = APIRouter(tags=["marca"])      # se registra antes del montaje de /static

_RE_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
_PROHIBIDOS_NOMBRE = re.compile(r"[<>\"'`\\&\x00-\x1f]")


# ── almacenamiento ─────────────────────────────────────────────────────────
_tabla_lista = False


def _asegurar_tabla():
    global _tabla_lista
    if _tabla_lista:
        return
    execute_write(
        "CREATE TABLE IF NOT EXISTS marca_config ("
        " clave VARCHAR(40) PRIMARY KEY, valor MEDIUMTEXT,"
        " updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP"
        ") CHARACTER SET utf8mb4")
    _tabla_lista = True


def _leer_todo() -> dict:
    _asegurar_tabla()
    return {r["clave"]: r["valor"] for r in execute_read("SELECT clave, valor FROM marca_config")}


def _guardar(clave: str, valor: str):
    _asegurar_tabla()
    execute_write("INSERT INTO marca_config (clave, valor) VALUES (%s,%s) ON DUPLICATE KEY UPDATE valor=%s",
                  (clave, valor, valor))


def _borrar(clave: str):
    _asegurar_tabla()
    execute_write("DELETE FROM marca_config WHERE clave=%s", (clave,))


_cache = {"t": 0.0, "v": None}
_lock = threading.Lock()


def invalidar_cache():
    with _lock:
        _cache["v"], _cache["t"] = None, 0.0


def _config_guardada() -> dict:
    ahora = time.time()
    with _lock:
        if _cache["v"] is not None and ahora - _cache["t"] < CACHE_TTL_SEG:
            return _cache["v"]
    try:
        valores = _leer_todo()
        ttl_ok = True
    except Exception as e:          # BD aún sin esquema o caída: las páginas deben seguir renderizando
        logger.warning(f"[marca] no se pudo leer la configuración: {e}")
        valores, ttl_ok = {}, False
    with _lock:
        _cache["v"] = valores
        _cache["t"] = ahora if ttl_ok else ahora - CACHE_TTL_SEG + 5
    return valores


def _permitido(modulo: str) -> bool:
    try:
        return licencia.modulo_incluido(modulo)
    except Exception:
        return True


def configuracion_efectiva() -> dict:
    """Marca que se muestra, ya recortada a lo que permite la licencia."""
    g = _config_guardada()
    nombre = g.get("nombre") or ""
    logo = g.get("logo") or ""
    c1, c2 = g.get("color_primario") or "", g.get("color_acento") or ""
    con_marca = _permitido("marca")
    completa = _permitido("marca_completa")
    cfg = {
        "nombre": nombre if (nombre and con_marca) else NOMBRE_POR_DEFECTO,
        "logo": base64.b64decode(logo) if (logo and con_marca) else None,
        "logo_version": g.get("logo_version") or "0",
        "color_primario": c1 if (c1 and completa) else "",
        "color_acento": c2 if (c2 and completa) else "",
        "sin_powered_by": completa,
    }
    cfg["personalizada"] = bool(cfg["nombre"] != NOMBRE_POR_DEFECTO or cfg["logo"]
                                or cfg["color_primario"] or cfg["color_acento"])
    return cfg


# ── validación ─────────────────────────────────────────────────────────────
def validar_nombre(nombre: str) -> str:
    n = (nombre or "").strip()
    if not (2 <= len(n) <= 40):
        raise ValueError("El nombre debe tener entre 2 y 40 caracteres.")
    if _PROHIBIDOS_NOMBRE.search(n):
        raise ValueError("El nombre no puede incluir < > & comillas, apóstrofes ni barras invertidas "
                         "(usa ’ en lugar de ').")
    return n


def validar_color(color: str) -> str:
    c = (color or "").strip()
    if not _RE_COLOR.match(c):
        raise ValueError("El color debe tener el formato #RRGGBB (por ejemplo #0057A8).")
    return c.upper()


# ── aplicar la marca al HTML ───────────────────────────────────────────────
def aplicar_marca(texto: str, cfg: dict) -> str:
    if not cfg.get("personalizada"):
        return texto
    nombre = html.escape(cfg["nombre"], quote=True)

    # Logo: solo las imágenes de la aplicación; la firma «Diseñado por JASS Solutions» se respeta.
    if cfg.get("logo"):
        nuevo = f"/brand/logo?v={html.escape(str(cfg['logo_version']))}"

        def _img(m):
            tag = m.group(0)
            return tag if 'alt="JASS Solutions"' in tag else tag.replace(LOGO_URL_ORIGINAL, nuevo)
        texto = re.sub(r"<img\b[^>]*>", _img, texto)

    marcador = "\x00PIE\x00"
    texto = texto.replace(PIE_ORIGINAL, marcador)
    texto = texto.replace(NOMBRE_POR_DEFECTO, nombre)
    pie = f"© 2026 {nombre}" + ("" if cfg.get("sin_powered_by") else f" · Powered by {NOMBRE_POR_DEFECTO}")
    texto = texto.replace(marcador, pie)

    if cfg.get("color_primario") or cfg.get("color_acento"):
        reglas = ""
        if cfg.get("color_primario"):
            reglas += f"--brand-blue:{cfg['color_primario']};"
        if cfg.get("color_acento"):
            reglas += f"--brand-accent:{cfg['color_acento']};"
        estilo = f"<style id=\"marca-colores\">:root{{{reglas}}}</style>"
        texto = texto.replace("</head>", estilo + "</head>", 1) if "</head>" in texto else estilo + texto
    return texto


async def middleware_marca(request, call_next):
    """Sustituye nombre, logo y colores en las páginas HTML (solo si el cliente personalizó algo)."""
    from starlette.concurrency import run_in_threadpool
    resp = await call_next(request)
    path = request.url.path
    if (request.method != "GET" or path.startswith(("/static/", "/api/", "/brand/"))
            or "text/html" not in resp.headers.get("content-type", "")):
        return resp
    cfg = await run_in_threadpool(configuracion_efectiva)
    if not cfg["personalizada"]:
        return resp
    cuerpo = b"".join([c async for c in resp.body_iterator])
    try:
        nuevo = aplicar_marca(cuerpo.decode("utf-8"), cfg).encode("utf-8")
    except UnicodeDecodeError:
        nuevo = cuerpo
    cabeceras = {k: v for k, v in resp.headers.items() if k.lower() != "content-length"}
    return Response(nuevo, status_code=resp.status_code, headers=cabeceras)


# ── endpoints públicos ─────────────────────────────────────────────────────
@router.get("/api/marca")
def marca_actual():
    cfg = configuracion_efectiva()
    return {"nombre": cfg["nombre"], "color_primario": cfg["color_primario"] or None,
            "color_acento": cfg["color_acento"] or None,
            "logo": f"/brand/logo?v={cfg['logo_version']}" if cfg["logo"] else None,
            "personalizada": cfg["personalizada"]}


@router.get("/brand/logo", include_in_schema=False)
def logo_actual():
    cfg = configuracion_efectiva()
    datos = cfg["logo"] or LOGO_POR_DEFECTO.read_bytes()
    return Response(datos, media_type="image/png", headers={"Cache-Control": "public, max-age=86400"})


@router_manifest.get("/static/manifest.json", include_in_schema=False)
def manifiesto():
    m = json.loads((_STATIC / "manifest.json").read_text(encoding="utf-8"))
    cfg = configuracion_efectiva()
    if cfg["personalizada"]:
        m["name"] = m["short_name"] = cfg["nombre"]
        if cfg["color_primario"]:
            m["theme_color"] = cfg["color_primario"]
    return Response(json.dumps(m, ensure_ascii=False), media_type="application/manifest+json",
                    headers={"Cache-Control": "no-cache"})


# ── administración ─────────────────────────────────────────────────────────
def _solo_admin(usuario=Depends(verify_token)):
    if usuario.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    return usuario


def _exigir_modulo(modulo: str, descripcion: str):
    if not _permitido(modulo):
        raise HTTPException(status_code=403, detail=f"Tu plan no incluye {descripcion}. "
                                                    "Contacta a tu proveedor para ampliarlo.")


class MarcaUpdate(BaseModel):
    nombre: Optional[str] = None
    color_primario: Optional[str] = None
    color_acento: Optional[str] = None


@router.put("/api/admin/marca")
def actualizar_marca(data: MarcaUpdate, _=Depends(_solo_admin)):
    cambios = {}
    try:
        if data.nombre is not None:
            _exigir_modulo("marca", "personalizar el nombre")
            cambios["nombre"] = validar_nombre(data.nombre) if data.nombre.strip() else ""
        for campo in ("color_primario", "color_acento"):
            valor = getattr(data, campo)
            if valor is not None:
                _exigir_modulo("marca_completa", "personalizar los colores")
                cambios[campo] = validar_color(valor) if valor.strip() else ""
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    for clave, valor in cambios.items():
        _borrar(clave) if valor == "" else _guardar(clave, valor)
    invalidar_cache()
    return {"mensaje": "Marca actualizada", **marca_actual()}


def _procesar_logo(crudo: bytes) -> bytes:
    from PIL import Image, UnidentifiedImageError
    try:
        img = Image.open(io.BytesIO(crudo))
        formato = img.format
        img.load()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("El archivo no es una imagen válida.")
    if formato not in ("PNG", "JPEG", "WEBP"):
        raise ValueError("Usa una imagen PNG, JPG o WebP.")
    img = img.convert("RGBA")
    img.thumbnail((LADO_MAX_LOGO, LADO_MAX_LOGO))
    salida = io.BytesIO()
    img.save(salida, "PNG", optimize=True)
    return salida.getvalue()


@router.post("/api/admin/marca/logo")
async def subir_logo(archivo: UploadFile = File(...), _=Depends(_solo_admin)):
    _exigir_modulo("marca", "personalizar el logo")
    crudo = await archivo.read(MAX_LOGO_BYTES + 1)
    if len(crudo) > MAX_LOGO_BYTES:
        raise HTTPException(status_code=413, detail="El logo pesa más de 1 MB.")
    try:
        png = _procesar_logo(crudo)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    _guardar("logo", base64.b64encode(png).decode("ascii"))
    _guardar("logo_version", str(int(time.time())))
    invalidar_cache()
    return {"mensaje": "Logo actualizado", **marca_actual()}


@router.delete("/api/admin/marca/logo")
def quitar_logo(_=Depends(_solo_admin)):
    _borrar("logo")
    _borrar("logo_version")
    invalidar_cache()
    return {"mensaje": "Se restauró el logo por defecto", **marca_actual()}


def guardar_nombre_inicial(nombre: str):
    """Lo usa el asistente de instalación (sin pasar por los permisos del plan)."""
    _guardar("nombre", validar_nombre(nombre))
    invalidar_cache()


# ── pantalla de administración ─────────────────────────────────────────────
PAGINA = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Marca – JASS Trace</title>
<style>
:root{--bg:#f4f6fa;--card:#fff;--tx:#14213d;--mut:#5b6b85;--bd:#d6dde9;--ac:#0057A8}
@media(prefers-color-scheme:dark){:root{--bg:#0f1726;--card:#18233a;--tx:#e8eefb;--mut:#9fb0cc;--bd:#2c3b58;--ac:#6BA3D0}}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--tx)}
main{max-width:560px;margin:0 auto;padding:24px 16px 48px}h1{font-size:1.4rem;margin:0 0 4px}
p.s{color:var(--mut);margin:0 0 20px}.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:18px;margin-bottom:16px}
label{display:block;font-weight:600;margin:12px 0 4px}input[type=text]{width:100%;padding:10px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:inherit;font-size:1rem}
.fila{display:flex;gap:12px;align-items:center;flex-wrap:wrap}input[type=color]{width:56px;height:40px;border:1px solid var(--bd);border-radius:8px;background:transparent;padding:2px}
button{background:var(--ac);color:#fff;border:0;border-radius:8px;padding:10px 16px;font-size:1rem;cursor:pointer;margin-top:14px}
button.sec{background:transparent;color:var(--ac);border:1px solid var(--ac)}button:disabled,input:disabled{opacity:.5;cursor:not-allowed}
img#prev{width:96px;height:96px;object-fit:contain;border:1px dashed var(--bd);border-radius:12px;background:#fff}
.msg{margin-top:12px;font-size:.95rem}.ok{color:#16a34a}.err{color:#dc2626}.nota{color:var(--mut);font-size:.85rem;margin-top:6px}
a{color:var(--ac)}</style></head><body><main>
<h1>Marca de tu empresa</h1><p class="s">Nombre, logo y colores que verán tus usuarios. <a href="/app">Volver a la aplicación</a></p>
<div id="aviso" class="card" hidden></div>
<div class="card"><label for="nombre">Nombre de la aplicación</label><input id="nombre" type="text" maxlength="40" placeholder="Mi empresa">
<p class="nota">Entre 2 y 40 caracteres. Sin &lt; &gt; &amp; comillas ni apóstrofes.</p>
<div class="fila"><div><label for="c1">Color principal</label><input id="c1" type="color" value="#002B5B"></div>
<div><label for="c2">Color de acento</label><input id="c2" type="color" value="#0057A8"></div></div>
<p class="nota" id="notaColor"></p>
<button id="guardar">Guardar</button><span class="msg" id="m1"></span></div>
<div class="card"><label>Logo</label><div class="fila"><img id="prev" alt="Logo actual"><div>
<input id="archivo" type="file" accept="image/png,image/jpeg,image/webp"><p class="nota">PNG, JPG o WebP de hasta 1 MB. Se ajusta a 512 px.</p></div></div>
<button id="subir">Subir logo</button> <button id="quitar" class="sec">Usar logo por defecto</button><span class="msg" id="m2"></span></div>
</main><script>
const tk=()=>localStorage.getItem('access_token');
const H=()=>({'Authorization':'Bearer '+tk()});
const $=i=>document.getElementById(i);
function msg(id,t,ok){const e=$(id);e.textContent=t;e.className='msg '+(ok?'ok':'err')}
async function cargar(){
  if(!tk()){$('aviso').hidden=false;$('aviso').innerHTML='Inicia sesión como administrador en <a href="/app">la aplicación</a> y vuelve a esta página.';}
  const m=await (await fetch('/api/marca')).json();
  $('nombre').value=m.personalizada?m.nombre:'';$('prev').src=(m.logo||'/brand/logo');
  if(m.color_primario)$('c1').value=m.color_primario;if(m.color_acento)$('c2').value=m.color_acento;
  try{const l=await (await fetch('/api/licencia/estado')).json();const mods=l.modulos;
    if(l.requerida&&mods){const conMarca=mods.includes('marca'),completa=mods.includes('marca_completa');
      if(!conMarca){['nombre','archivo','subir','quitar'].forEach(i=>$(i).disabled=true)}
      if(!completa){['c1','c2'].forEach(i=>$(i).disabled=true);$('notaColor').textContent='Los colores propios están disponibles en el plan Empresarial.'}
      if(!conMarca){$('aviso').hidden=false;$('aviso').textContent='Tu plan actual no incluye personalizar la marca.'}}}catch(e){}
}
async function llamar(url,op,id,okMsg){
  const r=await fetch(url,op);const j=await r.json().catch(()=>({}));
  if(!r.ok){msg(id,j.detail||'No se pudo guardar',false);return null}
  msg(id,okMsg,true);return j}
$('guardar').onclick=async()=>{
  const cuerpo={nombre:$('nombre').value};
  if(!$('c1').disabled){cuerpo.color_primario=$('c1').value;cuerpo.color_acento=$('c2').value}
  const j=await llamar('/api/admin/marca',{method:'PUT',headers:{...H(),'Content-Type':'application/json'},body:JSON.stringify(cuerpo)},'m1','Guardado. Recarga la página para ver los cambios.');
};
$('subir').onclick=async()=>{const f=$('archivo').files[0];if(!f){msg('m2','Elige una imagen primero',false);return}
  const fd=new FormData();fd.append('archivo',f);
  const j=await llamar('/api/admin/marca/logo',{method:'POST',headers:H(),body:fd},'m2','Logo actualizado');if(j)$('prev').src=j.logo+'&t='+Date.now()};
$('quitar').onclick=async()=>{const j=await llamar('/api/admin/marca/logo',{method:'DELETE',headers:H()},'m2','Logo restaurado');if(j)$('prev').src='/brand/logo?t='+Date.now()};
cargar();
</script></body></html>"""


@router.get("/app/marca", response_class=HTMLResponse, include_in_schema=False)
def pagina_marca():
    return HTMLResponse(PAGINA)
