from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Query
import asyncio, json, logging
from db import execute_read
from datetime import datetime
from zoneinfo import ZoneInfo
from jose import JWTError, jwt
import os

logger = logging.getLogger(__name__)
TZ = ZoneInfo("America/Tijuana")
router = APIRouter()

SECRET_KEY = os.getenv("SECRET_KEY", "carrier_secret_key_2024_change_in_production")
ALGORITHM  = os.getenv("ALGORITHM", "HS256")


# ── Connection Manager ────────────────────────────────────────────────────────
class ConnectionManager:
    def __init__(self):
        self.active: list[WebSocket] = []

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self.active.append(ws)

    def disconnect(self, ws: WebSocket):
        if ws in self.active:
            self.active.remove(ws)

    async def broadcast(self, data: dict):
        dead = []
        for ws in self.active:
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.disconnect(ws)


manager = ConnectionManager()


# ── Textos de notificación push por evento ────────────────────────────────────
_PUSH_LABELS = {
    "solicitud_nueva":      ("📋 Solicitud de actividad",  "Un técnico solicitó una actividad"),
    "asignacion_nueva":     ("✅ Actividad asignada",       "Se asignó una nueva actividad"),
    "actividad_tomada":     ("🙋 Actividad tomada",         "Un técnico tomó una actividad"),
    "solicitud_aprobada":   ("👍 Solicitud aprobada",       "Tu solicitud fue aprobada"),
    "actividad_iniciada":   ("▶️ Actividad iniciada",      "Un técnico inició una actividad"),
    "actividad_completada": ("🏁 Actividad completada",    "Una actividad fue completada"),
    "ticket_nuevo":         ("🎫 Nuevo ticket",             "Se creó un nuevo ticket de servicio"),
    "corriendo_6h":         ("⏱️ 6 horas corriendo",        "Una unidad lleva 6 horas corriendo"),
    "horario_actualizado":  ("📅 Horario actualizado",      "Tu horario semanal fue actualizado"),
    "reporte_lote_enviado": ("📦 Reporte de lote recibido",  "Un líder envió el reporte de un lote"),
}


async def notify(event: str, payload: dict = None):
    """Emite evento por WebSocket Y envía push notification.

    Si payload trae "usernames" (lista), el push solo se manda a esos
    usuarios (ej. horario_actualizado). Si no, se manda a todos.
    """
    data = {
        "type": event,
        "payload": payload or {},
        "time": datetime.now(TZ).isoformat(),
    }
    # 1. WebSocket broadcast
    await manager.broadcast(data)

    # 2. Push en executor para no bloquear
    if event in _PUSH_LABELS:
        title, base_body = _PUSH_LABELS[event]
        p = payload or {}
        parts = []
        if p.get("tecnico"):     parts.append(p["tecnico"])
        if p.get("unidad"):      parts.append(f"Unidad {p['unidad']}")
        if p.get("unit_number"): parts.append(f"Unidad {p['unit_number']}")
        if p.get("semana"):      parts.append(f"Semana del {p['semana']}")
        if p.get("id_lote"):     parts.append(f"Lote {p['id_lote']}")
        if p.get("lider") and event == "reporte_lote_enviado": parts.append(f"por {p['lider']}")
        body = " · ".join(parts) if parts else base_body

        loop = asyncio.get_event_loop()
        usernames = p.get("usernames")
        if usernames:
            from routers.push_router import send_push_to_users
            await loop.run_in_executor(None, send_push_to_users, usernames, title, body, event)
        else:
            from routers.push_router import send_push_to_all
            await loop.run_in_executor(None, send_push_to_all, title, body, event)


UMBRAL_HORAS_CORRIENDO = 6

async def monitor_corriendo_6h():
    """
    Tarea en segundo plano (independiente de conexiones WebSocket activas).
    Cada 60s revisa el contador acumulado de horas 'Corriendo' por unidad
    (corriendo_tracking) y, si alguna ya acumuló 6+ horas (sumando pausas
    previas) y no se ha notificado, dispara WebSocket + push y marca la
    bandera para no repetir el aviso.
    """
    import corriendo_tracking
    while True:
        try:
            rows = corriendo_tracking.obtener_pendientes_de_alerta()
            for r in rows:
                corriendo_tracking.marcar_alerta_enviada(r["unidad"])
                await notify("corriendo_6h", {
                    "unidad": r["unidad"],
                    "unit_number": r["unidad"],
                    "horas": UMBRAL_HORAS_CORRIENDO,
                })
                logger.info(f"[corriendo_6h] Alerta enviada — unidad {r['unidad']} (acumulado {r.get('total_segundos')}s)")
        except Exception as e:
            logger.error(f"monitor_corriendo_6h error: {e}")
        await asyncio.sleep(60)


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: str = Query(default=None)):
    if not token:
        await websocket.accept()
        await websocket.close(code=1008)
        return
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        if not payload.get("sub"):
            raise ValueError("Token sin usuario")
    except (JWTError, ValueError):
        await websocket.accept()
        await websocket.close(code=1008)
        return

    await manager.connect(websocket)
    try:
        sols    = len(execute_read("SELECT id FROM asignaciones WHERE estado='solicitado'"))
        tickets = len(execute_read("SELECT id FROM tickets WHERE atendido=FALSE"))
        await websocket.send_json({
            "type": "status",
            "sols": sols,
            "tickets": tickets,
            "time": datetime.now(TZ).isoformat(),
        })
        while True:
            await asyncio.sleep(30)
            sols    = len(execute_read("SELECT id FROM asignaciones WHERE estado='solicitado'"))
            tickets = len(execute_read("SELECT id FROM tickets WHERE atendido=FALSE"))
            await websocket.send_json({
                "type": "status",
                "sols": sols,
                "tickets": tickets,
                "time": datetime.now(TZ).isoformat(),
            })
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)
