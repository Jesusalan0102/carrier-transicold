"""
licencia.py — activación de la app con un SERIAL KEY firmado.

Cómo funciona
  • Un programa aparte (keygen_licencias.py, que NO vive en este repo) genera los seriales y los firma con una
    llave PRIVADA Ed25519 que solo tú tienes.
  • Esta app solo trae la llave PÚBLICA (variable de entorno LICENSE_PUBLIC_KEY): puede comprobar que un serial es
    auténtico, pero no puede fabricar uno nuevo.
  • Mientras LICENSE_REQUIRED=1, nadie puede iniciar sesión ni usar la API hasta activar un serial válido
    en /activar. Con LICENSE_REQUIRED=0 (por defecto) la app funciona como siempre, sin pedir nada.

Formato del serial:  CTL1.<payload JSON en base64url>.<firma Ed25519 en base64url>
  payload = {"v":1, "id":"a1b2c3d4", "c":"Cliente", "iat":<emitido>, "exp":<vence o 0=indefinida>, "i":"<instalación>"}
  "i" (opcional) liga el serial a UNA instalación concreta (el "ID de instalación" que se ve en /activar).
  Campos opcionales de plan (los seriales anteriores que no los traen siguen funcionando sin límites):
    "p" plan ("esencial" | "profesional" | "empresarial"), "u" máximo de usuarios (0 o ausente = sin límite),
    "m" lista explícita de módulos incluidos (tiene prioridad sobre el plan). Ver PLANES y MODULOS.

Variables de entorno
  LICENSE_REQUIRED        1 para exigir licencia (por defecto 0)
  LICENSE_PUBLIC_KEY      llave pública que imprime `keygen_licencias.py init`
  LICENSE_GRACE_DAYS      días de gracia después de vencer (por defecto 7)
  LICENSE_REVOKED_IDS     ids de licencia revocados, separados por comas (opcional)
"""
import base64
import binascii
import json
import logging
import math
import os
import re
import threading
import time
import uuid
from collections import defaultdict, deque

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

logger = logging.getLogger(__name__)

PREFIJO = "CTL1"        # formato v1 (keygen_licencias.py)
# Llaves públicas de JASS Master por id de llave (son públicas: solo verifican, no firman).
LLAVES_PUBLICAS = {"k1": "_SMCDnYu4UB3rh_QKRc-qhzlqxx0m4hw99zzMu7I71I"}
BUILD = "jl2-v4"        # se muestra en los errores de llave para saber qué código corre en el servidor
PREFIJO_V2 = "JL2"      # formato v2 (JASS Master): payload {"c","exp","iat","id","k","m","pl","pr","u","v":2}
CACHE_TTL_SEG = 30
INTENTOS_MAX = 10          # intentos de activación por IP...
INTENTOS_VENTANA_SEG = 600  # ...cada 10 minutos


# Módulos que se pueden activar o apagar por licencia: nombre -> prefijos de ruta (API y páginas) que controla.
# Todo lo que no aparece aquí (operaciones, unidades, asignaciones, evidencias, reportes, usuarios) es núcleo y siempre está.
MODULOS = {
    "asistencia": ("/api/asistencia", "/api/horarios", "/app/asistencia", "/app/checkin"),
    "inventario": ("/api/inventario", "/app/inventario"),
    "tickets":    ("/api/tickets", "/app/tickets", "/app/solicitud", "/app/mis-tickets"),
    "schedule":   ("/api/schedule",),
    "video":      ("/api/evidencias/video",),
    # Se aplican dentro del propio módulo de marca, no por ruta:
    "marca":          (),     # nombre y logo propios
    "marca_completa": (),     # además, colores propios
}

# Qué incluye cada plan. Un serial sin plan ni lista de módulos no restringe nada (compatibilidad).
PLANES = {
    "esencial":    frozenset({"video"}),
    "profesional": frozenset({"video", "asistencia", "inventario", "tickets", "schedule", "marca"}),
    "empresarial": frozenset({"video", "asistencia", "inventario", "tickets", "schedule", "marca", "marca_completa"}),
}


class LicenciaError(Exception):
    """Serial inválido, vencido, revocado o de otra instalación."""


# ── configuración ──────────────────────────────────────────────────────────
def licencia_requerida() -> bool:
    return os.getenv("LICENSE_REQUIRED", "0").strip().lower() in ("1", "true", "si", "sí", "yes")


def dias_gracia() -> int:
    try:
        return max(0, int(os.getenv("LICENSE_GRACE_DAYS", "7")))
    except ValueError:
        return 7


def _revocadas() -> set:
    return {x.strip().lower() for x in os.getenv("LICENSE_REVOKED_IDS", "").split(",") if x.strip()}


# ── codificación ───────────────────────────────────────────────────────────
def _b64d(texto: str) -> bytes:
    t = texto.strip().replace("+", "-").replace("/", "_")
    t += "=" * (-len(t) % 4)
    try:
        return base64.urlsafe_b64decode(t.encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError):
        raise LicenciaError("El serial tiene caracteres no válidos.")


_RE_PAR_LLAVE = re.compile(r"^\s*([A-Za-z0-9_-]{1,32})\s*[:=]\s*(\S.*?)\s*$")


def _leer_clave(raw: str) -> Ed25519PublicKey:
    """Acepta la llave pública en cualquiera de sus formas comunes: PEM, SPKI/DER en base64 (44 bytes),
    32 bytes crudos en base64/base64url o en hexadecimal. Entre comillas o con saltos de línea también sirve."""
    raw = raw.strip().strip("\"'").strip().replace("\\n", "\n")
    if "BEGIN" in raw:
        llave = serialization.load_pem_public_key(raw.encode("ascii"))
        if not isinstance(llave, Ed25519PublicKey):
            raise ValueError("no es Ed25519")
        return llave
    limpio = re.sub(r"\s+", "", raw)
    if re.fullmatch(r"[0-9a-fA-F]{64}", limpio):
        return Ed25519PublicKey.from_public_bytes(bytes.fromhex(limpio))
    datos = _b64d(limpio)
    if len(datos) == 32:
        return Ed25519PublicKey.from_public_bytes(datos)
    llave = serialization.load_der_public_key(datos)
    if not isinstance(llave, Ed25519PublicKey):
        raise ValueError("no es Ed25519")
    return llave


def _clave_publica(kid: str = "") -> Ed25519PublicKey:
    """Llave pública de verificación. Orden: LICENSE_PUBLIC_KEYS ("k1=<llave>,k2=<llave>") por id de llave del serial v2,
    luego LLAVES_PUBLICAS (incrustadas) y por último LICENSE_PUBLIC_KEY."""
    raw, origen = "", ""
    if kid:
        for par in os.getenv("LICENSE_PUBLIC_KEYS", "").split(","):
            m = _RE_PAR_LLAVE.match(par)           # acepta "k1=<llave>" y también "k1:<llave>" (como lo muestra el JASS Master)
            if m and m.group(1) == kid:
                raw, origen = m.group(2), "LICENSE_PUBLIC_KEYS"
                break
        if not raw and LLAVES_PUBLICAS.get(kid):
            raw, origen = LLAVES_PUBLICAS[kid], "incrustada"
    if not raw:
        raw, origen = os.getenv("LICENSE_PUBLIC_KEY", "").strip(), "LICENSE_PUBLIC_KEY"
    if not raw:
        raise LicenciaError("El servidor no tiene configurada la clave pública de licencias (LICENSE_PUBLIC_KEY).")
    try:
        return _leer_clave(raw)
    except Exception as e:
        logger.warning("Llave pública no legible (origen=%s, kid=%s, largo=%d): %s", origen, kid or "-", len(raw), e)
        raise LicenciaError("LICENSE_PUBLIC_KEY del servidor no es válida (debe ser la llave pública Ed25519 de tu generador). "
                            f"[{BUILD} · llave {kid or 'sin id'} · origen {origen} · {len(raw)} caracteres]")


def _lista_modulos(valor):
    if valor is None:
        return None
    if not isinstance(valor, list):
        raise ValueError("módulos")
    return sorted({str(x).strip().lower() for x in valor if str(x).strip()})


def modulos_efectivos(datos: dict):
    """Conjunto de módulos incluidos, o None si no hay restricción."""
    if datos.get("modulos") is not None:
        return frozenset(datos["modulos"])
    return PLANES.get(datos.get("plan") or "")


def decodificar(serial: str) -> dict:
    """Verifica la firma y devuelve los datos de la licencia. Lanza LicenciaError si no es auténtico."""
    s = re.sub(r"\s+", "", serial or "")        # los correos suelen partir el texto en varias líneas
    partes = s.split(".")
    if len(partes) != 3 or partes[0] not in (PREFIJO, PREFIJO_V2):
        raise LicenciaError("Formato de serial no válido.")
    v2 = partes[0] == PREFIJO_V2
    payload, firma = _b64d(partes[1]), _b64d(partes[2])
    kid = ""
    if v2:
        try:
            kid = str(json.loads(payload.decode("utf-8")).get("k") or "")
        except (ValueError, UnicodeDecodeError, AttributeError):
            raise LicenciaError("El contenido del serial está dañado.")
    try:
        _clave_publica(kid).verify(firma, payload)
    except InvalidSignature:
        raise LicenciaError(f"Serial no válido (la firma no coincide). [{BUILD}]")
    try:
        d = json.loads(payload.decode("utf-8"))
        if d.get("v") != (2 if v2 else 1):
            raise ValueError("versión")
        if v2:
            producto = os.getenv("LICENSE_PRODUCT", "jass-trace").strip().lower()
            if producto and str(d.get("pr") or "").strip().lower() not in ("", producto):
                raise LicenciaError("Este serial es de otro producto.")
        return {
            "id": str(d["id"]).lower(),
            "cliente": str(d["c"]),
            "emitida": int(d.get("iat") or 0),
            "vence": int(d.get("exp") or 0),          # 0 = indefinida
            "instancia": str(d.get("i") or ""),
            "plan": str(d.get("pl" if v2 else "p") or "").strip().lower(),
            "usuarios_max": max(0, int(d.get("u") or 0)),     # 0 = sin límite
            "modulos": _lista_modulos(d.get("m")),             # None = lo que diga el plan
        }
    except (ValueError, KeyError, TypeError):
        raise LicenciaError("El contenido del serial está dañado.")


# ── evaluación ─────────────────────────────────────────────────────────────
def evaluar(datos: dict, instancia_local: str, ahora: float = None) -> dict:
    """Aplica las reglas (revocación, instalación, vigencia, gracia) a una licencia ya autenticada."""
    ahora = time.time() if ahora is None else ahora
    vence = datos["vence"]
    mods = modulos_efectivos(datos)
    base = {"cliente": datos["cliente"], "licencia_id": datos["id"], "vence_ts": vence or None,
            "dias_restantes": None, "plan": datos.get("plan") or None,
            "usuarios_max": datos.get("usuarios_max") or 0,
            "modulos": sorted(mods) if mods is not None else None}

    if datos["id"] in _revocadas():
        return {**base, "estado": "revocada", "permitido": False,
                "mensaje": "Esta licencia fue revocada. Contacta a tu proveedor."}
    if datos["instancia"] and datos["instancia"] != instancia_local:
        return {**base, "estado": "invalida", "permitido": False,
                "mensaje": "Este serial pertenece a otra instalación."}
    if not vence:
        return {**base, "estado": "activa", "permitido": True, "mensaje": "Licencia indefinida."}

    dias = math.ceil((vence - ahora) / 86400)
    if ahora <= vence:
        return {**base, "estado": "activa", "permitido": True, "dias_restantes": dias,
                "mensaje": f"Licencia vigente ({dias} día(s) restantes)."}
    if ahora <= vence + dias_gracia() * 86400:
        restantes = math.ceil((vence + dias_gracia() * 86400 - ahora) / 86400)
        return {**base, "estado": "en_gracia", "permitido": True, "dias_restantes": 0,
                "mensaje": f"La licencia venció. Quedan {restantes} día(s) de gracia: activa un serial nuevo."}
    return {**base, "estado": "vencida", "permitido": False, "dias_restantes": 0,
            "mensaje": "La licencia venció. Ingresa un serial vigente para continuar."}


# ── almacenamiento (la única parte que toca la base de datos) ──────────────
_tabla_lista = False


def _asegurar_tabla():
    global _tabla_lista
    if _tabla_lista:
        return
    from db import execute_write
    execute_write("""
        CREATE TABLE IF NOT EXISTS licencia_activa (
            id            TINYINT PRIMARY KEY,
            serial_key    TEXT NOT NULL,
            licencia_id   VARCHAR(16)  DEFAULT NULL,
            cliente       VARCHAR(150) DEFAULT NULL,
            activada_ip   VARCHAR(64)  DEFAULT NULL,
            activada_en   TIMESTAMP DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
    """)
    _tabla_lista = True


def _leer_serial():
    from db import execute_read
    _asegurar_tabla()
    filas = execute_read("SELECT serial_key FROM licencia_activa WHERE id=1") or []
    return filas[0]["serial_key"] if filas else None


def _guardar_serial(serial: str, datos: dict, ip: str):
    from db import execute_write
    _asegurar_tabla()
    execute_write(
        "INSERT INTO licencia_activa (id, serial_key, licencia_id, cliente, activada_ip) VALUES (1,%s,%s,%s,%s) "
        "ON DUPLICATE KEY UPDATE serial_key=VALUES(serial_key), licencia_id=VALUES(licencia_id), "
        "cliente=VALUES(cliente), activada_ip=VALUES(activada_ip)",
        (serial, datos["id"], datos["cliente"], ip),
    )


_instancia = None


def instance_id() -> str:
    """ID estable de esta instalación (se genera una vez y se guarda en la base de datos)."""
    global _instancia
    if _instancia:
        return _instancia
    from db import execute_read, execute_write
    execute_write("""
        CREATE TABLE IF NOT EXISTS licencia_instalacion (
            id          TINYINT PRIMARY KEY,
            instance_id VARCHAR(16) NOT NULL
        ) CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci
    """)
    execute_write("INSERT IGNORE INTO licencia_instalacion (id, instance_id) VALUES (1, %s)",
                  (uuid.uuid4().hex[:12],))
    filas = execute_read("SELECT instance_id FROM licencia_instalacion WHERE id=1") or []
    _instancia = filas[0]["instance_id"]
    return _instancia


# ── estado ─────────────────────────────────────────────────────────────────
def calcular_estado(ahora: float = None) -> dict:
    requerida = licencia_requerida()
    base = {"requerida": requerida, "instance_id": None, "cliente": None, "licencia_id": None,
            "vence_ts": None, "dias_restantes": None, "plan": None, "usuarios_max": 0, "modulos": None}
    if not requerida:                     # instalación sin licencia: no se toca la BD para nada
        return {**base, "estado": "no_requerida", "permitido": True, "mensaje": "Licencia no requerida."}
    inst = instance_id()
    base["instance_id"] = inst

    serial = _leer_serial()
    if not serial:
        return {**base, "estado": "sin_activar", "permitido": False,
                "mensaje": "Ingresa el serial de activación para usar la aplicación."}
    try:
        datos = decodificar(serial)          # se vuelve a verificar la firma: la BD sola no basta
    except LicenciaError as e:
        return {**base, "estado": "invalida", "permitido": False, "mensaje": str(e)}
    return {**base, **evaluar(datos, inst, ahora)}


_cache = {"t": 0.0, "v": None}
_lock = threading.Lock()


def estado_cacheado() -> dict:
    """Estado con caché de unos segundos. Si la BD falla, conserva el último estado conocido (si lo hay)."""
    ahora = time.time()
    with _lock:
        if _cache["v"] is not None and ahora - _cache["t"] < CACHE_TTL_SEG:
            return _cache["v"]
    try:
        est = calcular_estado()
    except Exception as e:
        logger.error(f"[licencia] no se pudo calcular el estado: {e}")
        with _lock:
            if _cache["v"] is not None:
                return _cache["v"]
        # Sin ningún estado previo no se deja pasar a nadie (si la BD no responde, la app tampoco funcionaría).
        return {"requerida": True, "estado": "desconocido", "permitido": False,
                "mensaje": "No se pudo verificar la licencia. Inténtalo de nuevo en un momento.",
                "instance_id": None, "cliente": None, "licencia_id": None, "vence_ts": None, "dias_restantes": None}
    with _lock:
        _cache["v"], _cache["t"] = est, ahora
    return est


def invalidar_cache():
    with _lock:
        _cache["v"], _cache["t"] = None, 0.0


# ── activación ─────────────────────────────────────────────────────────────
def activar(serial: str, ip: str = "") -> dict:
    """Valida el serial y, si es utilizable, lo deja guardado. Lanza LicenciaError con un mensaje claro."""
    datos = decodificar(serial)
    ev = evaluar(datos, instance_id())
    if not ev["permitido"]:
        raise LicenciaError(ev["mensaje"])
    _guardar_serial(re.sub(r"\s+", "", serial), datos, ip)
    invalidar_cache()
    logger.info(f"[licencia] activada licencia {datos['id']} para '{datos['cliente']}' desde {ip}")
    return calcular_estado()


# ── límites del plan ───────────────────────────────────────────────────────
def modulo_incluido(nombre: str, est: dict = None) -> bool:
    """True si el módulo está disponible (sin licencia obligatoria, todo está disponible)."""
    est = est if est is not None else estado_cacheado()
    if not est.get("requerida"):
        return True
    mods = est.get("modulos")
    return mods is None or nombre in mods


def limite_usuarios(est: dict = None) -> int:
    """Máximo de usuarios que permite la licencia; 0 = sin límite."""
    est = est if est is not None else estado_cacheado()
    if not est.get("requerida"):
        return 0
    return int(est.get("usuarios_max") or 0)


def modulo_de_ruta(path: str):
    for nombre, prefijos in MODULOS.items():
        for pref in prefijos:
            if path == pref or path.startswith(pref + "/"):
                return nombre
    return None


# ── freno a intentos repetidos ─────────────────────────────────────────────
_intentos = defaultdict(deque)


def demasiados_intentos(ip: str, ahora: float = None) -> bool:
    ahora = time.time() if ahora is None else ahora
    q = _intentos[ip]
    while q and ahora - q[0] > INTENTOS_VENTANA_SEG:
        q.popleft()
    if len(q) >= INTENTOS_MAX:
        return True
    q.append(ahora)
    return False


# ── middleware ─────────────────────────────────────────────────────────────
_EXENTAS = {"/activar", "/sw.js", "/favicon.ico", "/api/health", "/setup", "/api/setup", "/api/marca"}
_EXENTAS_PREFIJO = ("/static/", "/.well-known/", "/api/licencia/", "/api/setup/", "/brand/")


async def middleware_licencia(request, call_next):
    """Si la licencia es obligatoria y no está vigente: la API responde 403 y las páginas redirigen a /activar."""
    from fastapi.responses import JSONResponse, RedirectResponse
    from starlette.concurrency import run_in_threadpool

    path = request.url.path
    if (request.method == "OPTIONS" or path in _EXENTAS or path.startswith(_EXENTAS_PREFIJO)
            or not licencia_requerida()):
        return await call_next(request)

    est = await run_in_threadpool(estado_cacheado)
    if est["permitido"]:
        modulo = modulo_de_ruta(path)
        if modulo and not modulo_incluido(modulo, est):
            msg = f"El módulo «{modulo}» no está incluido en tu plan. Contacta a tu proveedor para ampliarlo."
            if path.startswith("/api/"):
                return JSONResponse(status_code=403, content={
                    "detail": msg, "codigo": "MODULO_NO_INCLUIDO", "modulo": modulo})
            from fastapi.responses import HTMLResponse
            return HTMLResponse(
                "<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
                "<title>Módulo no incluido</title><body style='font-family:system-ui;max-width:480px;margin:15vh auto;"
                f"padding:0 20px;text-align:center'><h2>Módulo no incluido</h2><p>{msg}</p>"
                "<p><a href='/app'>Volver al inicio</a></p></body>", status_code=403)
        resp = await call_next(request)
        if est["estado"] == "en_gracia":
            resp.headers["X-Licencia-Estado"] = "en_gracia"
        return resp

    if path.startswith("/api/"):
        return JSONResponse(status_code=403, content={
            "detail": est["mensaje"], "codigo": "LICENCIA_REQUERIDA", "estado": est["estado"]})
    return RedirectResponse("/activar", status_code=302)
