"""
setup_inicial.py — asistente de alta de un cliente nuevo.

Cuando la base de datos no tiene ningún usuario, la aplicación redirige a /setup. Ahí se captura, en un solo
formulario, el nombre de la empresa, el primer administrador y (si la licencia es obligatoria) el serial.
En cuanto existe un usuario, el asistente deja de estar disponible.

Seguridad
  • Hace falta un CÓDIGO DE INSTALACIÓN para que nadie más que quien instala pueda crear al primer administrador.
    Viene de la variable SETUP_TOKEN; si no está definida, se genera uno al arrancar y se imprime en el registro
    (docker compose logs app).
  • Máximo 10 intentos por IP cada 10 minutos.
  • La creación del administrador es atómica: aunque lleguen dos solicitudes a la vez, solo una se acepta.

Rutas
  GET  /setup               formulario (redirige a /app si ya hay usuarios)
  GET  /api/setup/estado    qué falta: esquema, usuarios, licencia
  POST /api/setup           crea la empresa, el administrador y activa el serial
"""
import hmac
import logging
import os
import re
import secrets
import threading
import time
from collections import defaultdict, deque

import bcrypt
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel

import licencia
import marca
from db import execute_read, execute_write

logger = logging.getLogger(__name__)
router = APIRouter(tags=["setup"])

INTENTOS_MAX = 10
INTENTOS_VENTANA_SEG = 600
_RE_USUARIO = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
MIN_PASSWORD = 10

_token_generado = secrets.token_urlsafe(9)
_intentos = defaultdict(deque)
_estado = {"hay_usuarios": False, "t": 0.0}
_lock = threading.Lock()


def token_instalacion() -> str:
    return os.getenv("SETUP_TOKEN", "").strip() or _token_generado


def _demasiados_intentos(ip: str, ahora: float = None) -> bool:
    ahora = time.time() if ahora is None else ahora
    q = _intentos[ip]
    while q and ahora - q[0] > INTENTOS_VENTANA_SEG:
        q.popleft()
    if len(q) >= INTENTOS_MAX:
        return True
    q.append(ahora)
    return False


# ── estado de la base ──────────────────────────────────────────────────────
def consultar_estado() -> dict:
    """{'esquema_ok': bool, 'hay_usuarios': bool}. 'esquema_ok' es False si la tabla users no existe o la BD no responde."""
    try:
        n = execute_read("SELECT COUNT(*) AS n FROM users")[0]["n"]
        return {"esquema_ok": True, "hay_usuarios": n > 0}
    except Exception as e:
        logger.warning("[setup] no se pudo consultar users: %s", e)
        return {"esquema_ok": False, "hay_usuarios": False}


def necesita_setup() -> bool:
    """Verdadero solo si la base responde, tiene la tabla users y está vacía. Una vez que hay usuarios, no vuelve a consultar."""
    with _lock:
        if _estado["hay_usuarios"]:
            return False
        if time.time() - _estado["t"] < 3:
            return _estado.get("pendiente", False)
    est = consultar_estado()
    with _lock:
        _estado.update(hay_usuarios=est["hay_usuarios"], t=time.time(),
                       pendiente=est["esquema_ok"] and not est["hay_usuarios"])
        return _estado["pendiente"]


def reiniciar_cache():
    with _lock:
        _estado.update(hay_usuarios=False, t=0.0, pendiente=False)


def anunciar_si_hace_falta():
    """Se llama al arrancar: si la instalación es nueva, deja el código en el registro."""
    if necesita_setup():
        logger.warning("═" * 60)
        logger.warning("INSTALACIÓN NUEVA — abre /setup para crear al administrador.")
        logger.warning("Código de instalación: %s", token_instalacion())
        logger.warning("═" * 60)


# ── redirección ────────────────────────────────────────────────────────────
async def middleware_setup(request, call_next):
    """Mientras no exista ningún usuario, la portada y el acceso a la app llevan al asistente."""
    from starlette.concurrency import run_in_threadpool
    if request.method == "GET" and request.url.path in ("/", "/app", "/activar"):
        if await run_in_threadpool(necesita_setup):
            return RedirectResponse("/setup", status_code=302)
    return await call_next(request)


# ── API ────────────────────────────────────────────────────────────────────
@router.get("/api/setup/estado")
def estado():
    est = consultar_estado()
    lic = licencia.estado_cacheado() if licencia.licencia_requerida() else {"permitido": True}
    return {
        "esquema_ok": est["esquema_ok"],
        "necesita_setup": est["esquema_ok"] and not est["hay_usuarios"],
        "licencia_requerida": licencia.licencia_requerida(),
        "licencia_vigente": bool(lic.get("permitido")),
        "instance_id": lic.get("instance_id"),
    }


class SetupRequest(BaseModel):
    codigo: str
    empresa: str
    username: str
    nombre_completo: str = ""
    password: str
    serial: str = ""


def validar_password(password: str, username: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"La contraseña debe tener al menos {MIN_PASSWORD} caracteres.")
    if len(set(password)) < 5:
        raise ValueError("La contraseña es demasiado simple.")
    if username.lower() in password.lower():
        raise ValueError("La contraseña no debe contener el nombre de usuario.")


@router.post("/api/setup")
def crear_instalacion(data: SetupRequest, request: Request):
    ip = request.client.host if request.client else "?"
    if _demasiados_intentos(ip):
        raise HTTPException(status_code=429, detail="Demasiados intentos. Espera unos minutos.")
    reiniciar_cache()
    est = consultar_estado()
    if not est["esquema_ok"]:
        raise HTTPException(status_code=503, detail="La base de datos no tiene las tablas del sistema. "
                                                    "Revisa el README (sección «Esquema de la base de datos»).")
    if est["hay_usuarios"]:
        raise HTTPException(status_code=409, detail="Esta instalación ya fue configurada.")
    if not hmac.compare_digest(data.codigo.strip().encode(), token_instalacion().encode()):
        raise HTTPException(status_code=403, detail="Código de instalación incorrecto.")

    try:
        empresa = marca.validar_nombre(data.empresa)
        username = data.username.strip()
        if not _RE_USUARIO.match(username):
            raise ValueError("El usuario debe tener de 3 a 32 caracteres: letras, números, punto, guion o guion bajo.")
        validar_password(data.password, username)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    if licencia.licencia_requerida() and not licencia.estado_cacheado().get("permitido"):
        if not data.serial.strip():
            raise HTTPException(status_code=400, detail="Esta instalación requiere un serial de activación.")
        try:
            licencia.activar(data.serial, ip)
        except licencia.LicenciaError as e:
            raise HTTPException(status_code=400, detail=str(e))

    hashed = bcrypt.hashpw(data.password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
    creados = execute_write(
        "INSERT INTO users (username, password, role, nombre_completo) "
        "SELECT %s, %s, 'admin', %s FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM users)",
        (username, hashed, data.nombre_completo.strip() or None))
    if not creados:
        raise HTTPException(status_code=409, detail="Esta instalación ya fue configurada.")
    try:
        marca.guardar_nombre_inicial(empresa)
    except Exception as e:                       # el administrador ya existe: el nombre se puede fijar luego en /app/marca
        logger.warning("[setup] no se pudo guardar el nombre de la empresa: %s", e)
    reiniciar_cache()
    logger.info("[setup] instalación creada: empresa=%r administrador=%r", empresa, username)
    return {"ok": True, "usuario": username, "empresa": empresa}


# ── página ─────────────────────────────────────────────────────────────────
PAGINA = """<!doctype html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Instalación – JASS Trace</title>
<style>
:root{--bg:#eef2f8;--card:#fff;--tx:#14213d;--mut:#5b6b85;--bd:#d6dde9;--ac:#0057A8}
@media(prefers-color-scheme:dark){:root{--bg:#0f1726;--card:#18233a;--tx:#e8eefb;--mut:#9fb0cc;--bd:#2c3b58;--ac:#6BA3D0}}
*{box-sizing:border-box}body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--tx)}
main{max-width:480px;margin:0 auto;padding:28px 16px 56px}.logo{display:block;width:84px;height:84px;margin:0 auto 12px;border-radius:50%}
h1{text-align:center;font-size:1.4rem;margin:0}p.s{text-align:center;color:var(--mut);margin:6px 0 22px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:14px;padding:20px}
h2{font-size:1rem;margin:18px 0 0;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}h2:first-child{margin-top:0}
label{display:block;font-weight:600;margin:12px 0 4px}input{width:100%;padding:11px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:inherit;font-size:1rem}
textarea{width:100%;padding:11px;border:1px solid var(--bd);border-radius:8px;background:transparent;color:inherit;font-size:.9rem;min-height:84px;font-family:monospace}
button{width:100%;margin-top:20px;background:var(--ac);color:#fff;border:0;border-radius:10px;padding:13px;font-size:1.05rem;cursor:pointer}
button:disabled{opacity:.55}.nota{color:var(--mut);font-size:.85rem;margin-top:5px}.err{color:#dc2626;margin-top:14px}
.aviso{border:1px solid #d97706;background:rgba(217,119,6,.12);border-radius:10px;padding:12px;margin-bottom:14px}.ok{text-align:center}
.ok a{display:inline-block;margin-top:14px;background:var(--ac);color:#fff;padding:12px 22px;border-radius:10px;text-decoration:none}
</style></head><body><main>
<img class="logo" src="/static/jass-logo.png" alt="JASS Trace"><h1>Bienvenido a JASS Trace</h1>
<p class="s">Configura tu empresa y crea al administrador. Toma menos de un minuto.</p>
<div id="aviso" class="aviso" hidden></div>
<form class="card" id="f" autocomplete="off">
<h2>Instalación</h2>
<label for="codigo">Código de instalación</label><input id="codigo" required autocomplete="off">
<p class="nota">Lo recibiste de quien instaló el sistema (o aparece en el registro del servidor: «INSTALACIÓN NUEVA»).</p>
<h2>Tu empresa</h2>
<label for="empresa">Nombre de la empresa o de la aplicación</label><input id="empresa" required maxlength="40" placeholder="Taller Ejemplo">
<h2>Administrador</h2>
<label for="nombre">Nombre completo</label><input id="nombre" maxlength="100" autocomplete="name">
<label for="usuario">Usuario</label><input id="usuario" required minlength="3" maxlength="32" autocomplete="username">
<label for="pw">Contraseña</label><input id="pw" type="password" required minlength="10" autocomplete="new-password">
<p class="nota">Mínimo 10 caracteres.</p>
<label for="pw2">Repite la contraseña</label><input id="pw2" type="password" required autocomplete="new-password">
<div id="bloqueSerial" hidden><h2>Licencia</h2>
<label for="serial">Serial de activación</label><textarea id="serial" spellcheck="false"></textarea>
<p class="nota" id="notaInst"></p></div>
<button id="go" type="submit">Crear instalación</button><div class="err" id="err"></div></form>
<div class="card ok" id="listo" hidden><h2 style="color:inherit;text-transform:none;font-size:1.2rem">¡Todo listo!</h2>
<p>Tu instalación está configurada. Inicia sesión con el usuario que acabas de crear.</p><a href="/app">Entrar a la aplicación</a></div>
</main><script>
const $=i=>document.getElementById(i);
fetch('/api/setup/estado').then(r=>r.json()).then(e=>{
  if(!e.esquema_ok){$('aviso').hidden=false;$('aviso').textContent='La base de datos no tiene las tablas del sistema. Consulta el README, sección «Esquema de la base de datos».';$('go').disabled=true}
  else if(!e.necesita_setup){location.replace('/app')}
  if(e.licencia_requerida&&!e.licencia_vigente){$('bloqueSerial').hidden=false;$('serial').required=true;
    if(e.instance_id)$('notaInst').textContent='ID de esta instalación (por si tu serial va ligado a ella): '+e.instance_id}
}).catch(()=>{});
$('f').addEventListener('submit',async ev=>{ev.preventDefault();$('err').textContent='';
  if($('pw').value!==$('pw2').value){$('err').textContent='Las contraseñas no coinciden.';return}
  $('go').disabled=true;$('go').textContent='Creando…';
  try{const r=await fetch('/api/setup',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      codigo:$('codigo').value,empresa:$('empresa').value,username:$('usuario').value,nombre_completo:$('nombre').value,
      password:$('pw').value,serial:$('serial').value})});
    const j=await r.json().catch(()=>({}));
    if(!r.ok){$('err').textContent=j.detail||'No se pudo completar la instalación.';$('go').disabled=false;$('go').textContent='Crear instalación';return}
    $('f').hidden=true;$('listo').hidden=false;
  }catch(e){$('err').textContent='No se pudo conectar con el servidor.';$('go').disabled=false;$('go').textContent='Crear instalación'}});
</script></body></html>"""


@router.get("/setup", include_in_schema=False)
def pagina_setup():
    est = consultar_estado()
    if est["esquema_ok"] and est["hay_usuarios"]:
        return RedirectResponse("/app", status_code=302)
    return HTMLResponse(PAGINA)
