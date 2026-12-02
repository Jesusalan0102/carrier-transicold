from fastapi import APIRouter, Depends, HTTPException
from db import execute_read, execute_write, execute_write_with_id
from auth import verify_token
from models import AsignacionCreate, AsignacionUpdate, AsignacionTransferir
from datetime import datetime
from zoneinfo import ZoneInfo
import corriendo_tracking
import asyncio
import os
TZ = ZoneInfo("America/Tijuana")

def _notify(event: str, payload: dict = None):
    """Emite evento WebSocket+Push desde endpoint síncrono."""
    import threading
    def _run():
        import asyncio
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            from routers.ws import notify
            loop.run_until_complete(notify(event, payload))
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"_notify error: {e}")
        finally:
            loop.close()
    threading.Thread(target=_run, daemon=True).start()

router = APIRouter(prefix="/api/asignaciones", tags=["asignaciones"])

# ── LISTAR (admin/lider/visor ven todo, técnico ve solo las suyas) ─────────
@router.get("/")
def listar_asignaciones(estado: str = None, tecnico: str = None, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "visor", "lider"):
        tecnico = current_user["username"]
    query = "SELECT * FROM asignaciones WHERE 1=1"
    params = []
    if estado:
        query += " AND estado=%s"
        params.append(estado)
    if tecnico:
        query += " AND tecnico=%s"
        params.append(tecnico)
    query += " ORDER BY id DESC"
    return execute_read(query, tuple(params))

# ── SOLICITUDES PENDIENTES DE APROBACIÓN (admin y líder) ───────────────────
@router.get("/solicitudes")
def listar_solicitudes(current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes")
    solicitudes = execute_read(
        "SELECT * FROM asignaciones WHERE estado='solicitado' ORDER BY id DESC"
    )
    resultado = []
    for s in solicitudes:
        dup_comp = execute_read(
            "SELECT tecnico FROM asignaciones WHERE unidad=%s AND actividad_id=%s AND estado='completada'",
            (s["unidad"], s["actividad_id"])
        )
        dup_activa = execute_read(
            "SELECT tecnico, estado FROM asignaciones "
            "WHERE unidad=%s AND actividad_id=%s AND estado IN ('pendiente','en_proceso') AND id != %s",
            (s["unidad"], s["actividad_id"], s["id"])
        )
        resultado.append({
            **s,
            "alerta_completada": [d["tecnico"] for d in dup_comp],
            "alerta_duplicada":  [{"tecnico": d["tecnico"], "estado": d["estado"]} for d in dup_activa],
        })
    return resultado

# ── HISTORIAL DE UN TÉCNICO ────────────────────────────────────────────────
@router.get("/historial")
def historial(current_user=Depends(verify_token)):
    tecnico = current_user["username"]
    return execute_read(
        "SELECT unidad, actividad_id, estado, fecha_inicio, fecha_fin "
        "FROM asignaciones WHERE tecnico=%s ORDER BY id DESC LIMIT 30",
        (tecnico,)
    )

# ── MIS TAREAS ACTIVAS (técnico) ───────────────────────────────────────────
@router.get("/mis-tareas")
def mis_tareas(current_user=Depends(verify_token)):
    return execute_read(
        "SELECT * FROM asignaciones WHERE tecnico=%s AND estado IN ('pendiente','en_proceso') ORDER BY id DESC",
        (current_user["username"],)
    )

# ── CREAR (admin o líder asigna directo) ───────────────────────────────────
@router.post("/")
def crear_asignacion(asig: AsignacionCreate, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes pueden asignar directamente")
    execute_write(
        "INSERT INTO asignaciones (unidad, actividad_id, tecnico, estado, fecha_asignacion) VALUES (%s,%s,%s,%s,%s)",
        (asig.unidad, asig.actividad_id, asig.tecnico, asig.estado, datetime.now(TZ))
    )
    _notify("asignacion_nueva", {"tecnico": asig.tecnico, "unidad": asig.unidad})
    return {"mensaje": "Asignación creada"}

# ── TOMAR TAREA (el técnico se la asigna a sí mismo, sin esperar autorización) ──
# Antes el técnico "solicitaba" y un admin/líder tenía que aprobar. Ahora la tarea queda
# directamente en 'pendiente' a nombre del técnico que la toma. La asignación manual del
# admin/líder (POST /api/asignaciones/) sigue funcionando igual, y puede reasignar después.
# Máximo de tareas activas (pendiente + en proceso) que un técnico puede tener al autoasignarse.
# Configurable con la variable de entorno MAX_TAREAS_ACTIVAS_TECNICO; 0 = sin límite.
# El admin/líder puede seguir asignando más con la asignación directa.
MAX_TAREAS_ACTIVAS = int(os.getenv("MAX_TAREAS_ACTIVAS_TECNICO", "10"))
# Marca que se guarda en el comentario de auditoría para saber qué tareas se tomó el propio técnico
_MARCA_AUTOASIGNACION = "(autoasignación)"

_ETIQUETAS_ACTIVA = {
    "solicitado": "con una solicitud pendiente de aprobación",
    "pendiente":  "pendiente de iniciar",
    "en_proceso": "en proceso",
}

def _autoasignar(asig: AsignacionCreate, current_user: dict):
    if current_user["role"] == "visor":
        raise HTTPException(status_code=403, detail="Los visores no pueden tomar tareas")
    # Siempre a nombre de quien hace la petición: el campo `tecnico` del body se ignora,
    # así nadie puede asignarle una tarea a otra persona por esta vía.
    tecnico = current_user["username"]
    unidad = (asig.unidad or "").strip()
    actividad = (asig.actividad_id or "").strip()
    if not unidad or not actividad:
        raise HTTPException(status_code=400, detail="Selecciona unidad y actividad")

    completada = execute_read(
        "SELECT tecnico FROM asignaciones WHERE unidad=%s AND actividad_id=%s AND estado='completada' LIMIT 1",
        (unidad, actividad)
    )
    if completada:
        raise HTTPException(
            status_code=409,
            detail=f"Esta actividad ya fue completada en la unidad {unidad} (por {completada[0]['tecnico']}). "
                   "Si hay que repetirla, pide a un administrador o líder que la asigne."
        )

    if MAX_TAREAS_ACTIVAS > 0:
        n = execute_read(
            "SELECT COUNT(*) AS n FROM asignaciones WHERE tecnico=%s AND estado IN ('pendiente','en_proceso')",
            (tecnico,)
        )
        activas = int(n[0]["n"]) if n else 0
        if activas >= MAX_TAREAS_ACTIVAS:
            raise HTTPException(
                status_code=409,
                detail=f"Ya tienes {activas} tareas activas (el límite es {MAX_TAREAS_ACTIVAS}). "
                       "Termina o suelta alguna antes de tomar otra."
            )

    # Inserción ATÓMICA: se crea solo si no existe ya una tarea activa (de cualquier técnico)
    # para esa unidad+actividad. Si dos técnicos la toman al mismo tiempo, solo uno gana.
    nuevo_id = execute_write_with_id(
        "INSERT INTO asignaciones (unidad, actividad_id, tecnico, estado, fecha_asignacion) "
        "SELECT %s, %s, %s, 'pendiente', %s FROM DUAL WHERE NOT EXISTS ("
        "  SELECT 1 FROM asignaciones WHERE unidad=%s AND actividad_id=%s "
        "  AND estado IN ('solicitado','pendiente','en_proceso'))",
        (unidad, actividad, tecnico, datetime.now(TZ), unidad, actividad)
    )
    if not nuevo_id:
        activa = execute_read(
            "SELECT tecnico, estado FROM asignaciones WHERE unidad=%s AND actividad_id=%s "
            "AND estado IN ('solicitado','pendiente','en_proceso') LIMIT 1",
            (unidad, actividad)
        )
        if not activa:
            raise HTTPException(status_code=409, detail="No se pudo tomar la tarea, intenta de nuevo")
        etiqueta = _ETIQUETAS_ACTIVA.get(activa[0]["estado"], activa[0]["estado"])
        if activa[0]["tecnico"] == tecnico:
            raise HTTPException(status_code=400, detail=f"Ya tienes esta actividad registrada ({etiqueta})")
        raise HTTPException(
            status_code=409,
            detail=f"Esta actividad ya está asignada a {activa[0]['tecnico']} ({etiqueta})"
        )

    # Arbitraje post-inserción, independiente del motor de BD: en TiDB (aislamiento por instantáneas) dos
    # transacciones simultáneas podrían haber pasado el NOT EXISTS a la vez. Si hay otra tarea activa con id
    # menor para esta unidad+actividad, esa gana y la nuestra se retira (todos coinciden en el mismo criterio).
    rivales = execute_read(
        "SELECT id, tecnico FROM asignaciones WHERE unidad=%s AND actividad_id=%s "
        "AND estado IN ('solicitado','pendiente','en_proceso') ORDER BY id ASC LIMIT 1",
        (unidad, actividad)
    )
    if rivales and rivales[0]["id"] != nuevo_id:
        execute_write("DELETE FROM asignaciones WHERE id=%s AND tecnico=%s AND estado='pendiente'", (nuevo_id, tecnico))
        raise HTTPException(
            status_code=409,
            detail=f"Esta actividad ya está asignada a {rivales[0]['tecnico']}"
        )

    # Rastro de auditoría (misma tabla de comentarios que usa la transferencia por QR)
    execute_write(
        "INSERT INTO comentarios_actividades (asignacion_id, tecnico, comentario) VALUES (%s,%s,%s)",
        (nuevo_id, tecnico, f"Actividad tomada por {tecnico} {_MARCA_AUTOASIGNACION}")
    )
    # Aviso push solo a admins/líderes (no a todos los técnicos)
    try:
        jefes = [u["username"] for u in execute_read(
            "SELECT username FROM users WHERE role IN ('admin','lider')")]
    except Exception:
        jefes = []
    _notify("actividad_tomada", {"tecnico": tecnico, "unidad": unidad, "asignacion_id": nuevo_id,
                                 "usernames": jefes} if jefes else
            {"tecnico": tecnico, "unidad": unidad, "asignacion_id": nuevo_id})
    return {"mensaje": "Tarea asignada, ya está en Mis tareas", "id": nuevo_id}

@router.post("/tomar")
def tomar_actividad(asig: AsignacionCreate, current_user=Depends(verify_token)):
    return _autoasignar(asig, current_user)

# Alias del endpoint anterior: apps/PWA con la versión vieja en caché siguen funcionando,
# pero ya no generan solicitudes pendientes de aprobación.
@router.post("/solicitar")
def solicitar_actividad(asig: AsignacionCreate, current_user=Depends(verify_token)):
    return _autoasignar(asig, current_user)

# ── DISPONIBILIDAD (pantalla "Tomar tarea": qué está ocupado en una unidad, mi carga y qué puedo soltar) ──
def _soltables(tecnico: str, asig_id: int = None) -> list:
    """Tareas pendientes del técnico que se tomó él mismo y que no tienen avance
    (ni evidencias ni otros comentarios), por lo que puede devolverlas al pool."""
    sql = (
        "SELECT a.id FROM asignaciones a WHERE a.tecnico=%s AND a.estado='pendiente' "
        "AND (SELECT COUNT(*) FROM comentarios_actividades c WHERE c.asignacion_id=a.id) = 1 "
        "AND EXISTS (SELECT 1 FROM comentarios_actividades c WHERE c.asignacion_id=a.id AND c.comentario LIKE %s) "
        "AND NOT EXISTS (SELECT 1 FROM evidencias e WHERE e.asignacion_id=a.id)"
    )
    params = [tecnico, f"%{_MARCA_AUTOASIGNACION}%"]
    if asig_id is not None:
        sql += " AND a.id=%s"
        params.append(asig_id)
    return [r["id"] for r in execute_read(sql, tuple(params))]

@router.get("/disponibilidad")
def disponibilidad(unidad: str = "", current_user=Depends(verify_token)):
    unidad = (unidad or "").strip()
    ocupadas = []
    if unidad:
        ocupadas = execute_read(
            "SELECT actividad_id, estado, tecnico FROM asignaciones "
            "WHERE unidad=%s AND estado IN ('solicitado','pendiente','en_proceso','completada')",
            (unidad,)
        )
    n = execute_read(
        "SELECT COUNT(*) AS n FROM asignaciones WHERE tecnico=%s AND estado IN ('pendiente','en_proceso')",
        (current_user["username"],)
    )
    return {
        "ocupadas": ocupadas,
        "mis_activas": int(n[0]["n"]) if n else 0,
        "limite": MAX_TAREAS_ACTIVAS,
        "soltables": _soltables(current_user["username"]),
    }

# ── SOLTAR TAREA (el técnico devuelve al pool una tarea que se tomó y aún no trabaja) ──
@router.post("/{asig_id}/soltar")
def soltar(asig_id: int, current_user=Depends(verify_token)):
    rows = execute_read("SELECT unidad, actividad_id, tecnico, estado FROM asignaciones WHERE id=%s", (asig_id,))
    if not rows:
        raise HTTPException(status_code=404, detail="Asignación no encontrada")
    asig = rows[0]
    if asig["tecnico"] != current_user["username"]:
        raise HTTPException(status_code=403, detail="Solo puedes soltar tus propias tareas")
    if asig["estado"] == "en_proceso":
        raise HTTPException(status_code=400, detail="Esta tarea está en proceso: páusala o finalízala")
    if asig["estado"] != "pendiente":
        raise HTTPException(status_code=400, detail="Solo se pueden soltar tareas pendientes")
    if asig_id not in _soltables(current_user["username"], asig_id):
        raise HTTPException(
            status_code=409,
            detail="Esta tarea no se puede soltar porque la asignó un administrador o líder, o ya tiene avance "
                   "(evidencias o comentarios). Pide a un administrador o líder que la reasigne."
        )
    # Borrado condicionado: si en ese instante la iniciaron o la reasignaron, no se borra nada
    borradas = execute_write(
        "DELETE FROM asignaciones WHERE id=%s AND estado='pendiente' AND tecnico=%s",
        (asig_id, current_user["username"])
    )
    if not borradas:
        raise HTTPException(status_code=409, detail="La tarea cambió de estado; actualiza la pantalla")
    execute_write("DELETE FROM comentarios_actividades WHERE asignacion_id=%s", (asig_id,))
    # Evento solo por WebSocket (sin push): las pantallas abiertas se refrescan solas
    _notify("actividad_soltada", {"asignacion_id": asig_id, "unidad": asig["unidad"]})
    return {"mensaje": "Tarea liberada, ya está disponible para otros técnicos"}

# ── APROBAR (admin o líder) ─────────────────────────────────────────────────
@router.post("/{asig_id}/aprobar")
def aprobar(asig_id: int, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes")
    execute_write("UPDATE asignaciones SET estado='pendiente' WHERE id=%s", (asig_id,))
    _notify("solicitud_aprobada", {"asignacion_id": asig_id})
    return {"mensaje": "Solicitud aprobada"}

# ── RECHAZAR/ELIMINAR (admin o líder) ──────────────────────────────────────
@router.delete("/{asig_id}/rechazar")
def rechazar(asig_id: int, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes")
    execute_write("DELETE FROM asignaciones WHERE id=%s", (asig_id,))
    _notify("asignacion_eliminada", {"asignacion_id": asig_id})
    return {"mensaje": "Solicitud rechazada y eliminada"}

# ── INICIAR (técnico) ──────────────────────────────────────────────────────
@router.patch("/{asig_id}/iniciar")
def iniciar(asig_id: int, current_user=Depends(verify_token)):
    rows = execute_read("SELECT unidad, actividad_id FROM asignaciones WHERE id=%s", (asig_id,))
    if not rows:
        raise HTTPException(status_code=404, detail="Asignación no encontrada")
    unidad, actividad_id = rows[0]["unidad"], rows[0]["actividad_id"]
    execute_write(
        "UPDATE asignaciones SET estado='en_proceso', fecha_inicio=%s, alerta_6h_enviada=0 WHERE id=%s",
        (datetime.now(TZ), asig_id)
    )
    if actividad_id == "Corriendo":
        # Arranca o reanuda el contador acumulado de horas corriendo de la unidad
        corriendo_tracking.iniciar(unidad)
    _notify("actividad_iniciada", {"asignacion_id": asig_id})
    return {"mensaje": "Actividad iniciada"}

# ── PAUSAR (técnico: detiene sin marcar como completada) ───────────────────
@router.patch("/{asig_id}/pausar")
def pausar(asig_id: int, current_user=Depends(verify_token)):
    rows = execute_read("SELECT unidad, actividad_id, estado FROM asignaciones WHERE id=%s", (asig_id,))
    if not rows:
        raise HTTPException(status_code=404, detail="Asignación no encontrada")
    row = rows[0]
    if row["estado"] != "en_proceso":
        raise HTTPException(status_code=400, detail="Solo se puede pausar una actividad en proceso")
    execute_write(
        "UPDATE asignaciones SET estado='pendiente', fecha_inicio=NULL WHERE id=%s",
        (asig_id,)
    )
    if row["actividad_id"] == "Corriendo":
        # Guarda el tiempo transcurrido en el acumulado para retomarlo después
        corriendo_tracking.pausar(row["unidad"])
    _notify("actividad_pausada", {"asignacion_id": asig_id, "unidad": row["unidad"]})
    return {"mensaje": "Actividad pausada; tiempo acumulado guardado"}

# ── PAUSAR TODAS (técnico: pausa de una vez todas sus actividades en proceso,
#    pensado para el receso/hora de comida) ─────────────────────────────────
@router.patch("/pausar-todas")
def pausar_todas(current_user=Depends(verify_token)):
    rows = execute_read(
        "SELECT id, unidad, actividad_id FROM asignaciones WHERE tecnico=%s AND estado='en_proceso'",
        (current_user["username"],)
    )
    if not rows:
        return {"mensaje": "No tienes actividades en proceso para pausar", "pausadas": 0}

    ids = [r["id"] for r in rows]
    execute_write(
        f"UPDATE asignaciones SET estado='pendiente', fecha_inicio=NULL "
        f"WHERE id IN ({','.join(['%s'] * len(ids))})",
        tuple(ids)
    )
    for r in rows:
        if r["actividad_id"] == "Corriendo":
            # Guarda el tiempo transcurrido en el acumulado de cada unidad afectada
            corriendo_tracking.pausar(r["unidad"])
        _notify("actividad_pausada", {"asignacion_id": r["id"], "unidad": r["unidad"]})

    return {"mensaje": f"{len(ids)} actividad(es) pausada(s) por receso", "pausadas": len(ids)}

# ── FINALIZAR (técnico, comentario obligatorio) ────────────────────────────
@router.patch("/{asig_id}/finalizar")
def finalizar(asig_id: int, data: dict, current_user=Depends(verify_token)):
    comentario = data.get("comentario", "").strip()
    if not comentario:
        raise HTTPException(status_code=400, detail="El comentario es obligatorio para finalizar")
    ticket_id = data.get("ticket_id")
    now = datetime.now(TZ)
    # La app ya exige evidencia, pero antes el SERVIDOR no lo comprobaba: si la subida fallaba y algo
    # se saltaba la validación del celular, la tarea se cerraba vacía. Ahora se verifica aquí.
    # El admin puede forzar el cierre sin evidencia con {"forzar": true}.
    if not (current_user["role"] == "admin" and data.get("forzar")):
        n_ev = execute_read("SELECT COUNT(*) AS n FROM evidencias WHERE asignacion_id=%s", (asig_id,))
        if not n_ev or int(n_ev[0]["n"]) == 0:
            raise HTTPException(
                status_code=409,
                detail="Esta tarea no tiene ninguna evidencia guardada en el servidor. "
                       "Sube al menos un archivo y vuelve a finalizar.",
            )
    asig_rows = execute_read("SELECT unidad, actividad_id FROM asignaciones WHERE id=%s", (asig_id,))
    execute_write(
        "UPDATE asignaciones SET estado='completada', fecha_fin=%s WHERE id=%s",
        (now, asig_id)
    )
    if asig_rows and asig_rows[0]["actividad_id"] == "Corriendo":
        # Guarda el tiempo transcurrido en el acumulado, aunque se termine antes de las 6h
        corriendo_tracking.pausar(asig_rows[0]["unidad"])
    execute_write(
        "INSERT INTO comentarios_actividades (asignacion_id, tecnico, comentario) VALUES (%s,%s,%s)",
        (asig_id, current_user["username"], comentario)
    )
    if ticket_id:
        execute_write(
            "UPDATE tickets SET atendido=TRUE, fecha_atencion=%s WHERE id=%s",
            (now, ticket_id)
        )
    _notify("actividad_completada", {"asignacion_id": asig_id, "tecnico": current_user["username"]})
    return {"mensaje": "Actividad finalizada"}

# ── TRANSFERIR (vía QR: técnico transfiere lo suyo, o admin/líder reasigna) ─
# El técnico origen o el destino se identifican escaneando el código QR
# personal de un técnico (ver /app/mis-tareas → "Mi código"), que codifica
# TECNICO:{username}. El frontend valida el formato y solo envía el username
# destino; aquí se revalida contra la tabla de usuarios por seguridad.
@router.patch("/{asig_id}/transferir")
def transferir(asig_id: int, data: AsignacionTransferir, current_user=Depends(verify_token)):
    rows = execute_read(
        "SELECT unidad, actividad_id, tecnico, estado FROM asignaciones WHERE id=%s",
        (asig_id,)
    )
    if not rows:
        raise HTTPException(status_code=404, detail="Asignación no encontrada")
    asig = rows[0]

    es_admin_o_lider = current_user["role"] in ("admin", "lider")
    if not es_admin_o_lider and asig["tecnico"] != current_user["username"]:
        raise HTTPException(status_code=403, detail="Solo puedes transferir tus propias actividades")

    if asig["estado"] not in ("pendiente", "en_proceso"):
        raise HTTPException(status_code=400, detail="Solo se pueden transferir actividades pendientes o en proceso")

    destino = data.tecnico_destino.strip()
    if not destino:
        raise HTTPException(status_code=400, detail="Código de técnico no válido")
    if destino == asig["tecnico"]:
        raise HTTPException(status_code=400, detail="La actividad ya pertenece a ese técnico")

    destino_rows = execute_read(
        "SELECT username, role FROM users WHERE username=%s", (destino,)
    )
    if not destino_rows:
        raise HTTPException(status_code=404, detail="El técnico escaneado no existe")
    if destino_rows[0]["role"] != "tecnico":
        raise HTTPException(status_code=400, detail="El código escaneado no corresponde a un técnico")

    origen = asig["tecnico"]

    # Si estaba en proceso, se pausa el acumulado antes de mover la actividad
    # (el técnico destino la retoma con "Iniciar", no queda corriendo a su nombre sin que lo sepa)
    if asig["estado"] == "en_proceso" and asig["actividad_id"] == "Corriendo":
        corriendo_tracking.pausar(asig["unidad"])

    execute_write(
        "UPDATE asignaciones SET tecnico=%s, estado='pendiente', fecha_inicio=NULL WHERE id=%s",
        (destino, asig_id)
    )
    execute_write(
        "INSERT INTO asignaciones_transferencias (asignacion_id, tecnico_origen, tecnico_destino, transferido_por) "
        "VALUES (%s,%s,%s,%s)",
        (asig_id, origen, destino, current_user["username"])
    )
    execute_write(
        "INSERT INTO comentarios_actividades (asignacion_id, tecnico, comentario) VALUES (%s,%s,%s)",
        (asig_id, current_user["username"],
         f"Actividad transferida de {origen} a {destino} (vía QR)")
    )
    _notify("actividad_transferida", {
        "asignacion_id": asig_id, "unidad": asig["unidad"],
        "tecnico_origen": origen, "tecnico_destino": destino,
    })
    return {"mensaje": f"Actividad transferida a {destino}", "tecnico_destino": destino}

# ── EDITAR (admin o líder: cambiar estado/técnico/actividad + comentario) ──
@router.put("/{asig_id}")
def editar_asignacion(asig_id: int, update: AsignacionUpdate, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes")
    fields, params = [], []
    if update.estado is not None:
        fields.append("estado=%s"); params.append(update.estado)
    if update.tecnico is not None:
        fields.append("tecnico=%s"); params.append(update.tecnico)
    if update.actividad_id is not None:
        fields.append("actividad_id=%s"); params.append(update.actividad_id)
    if fields:
        params.append(asig_id)
        execute_write(f"UPDATE asignaciones SET {', '.join(fields)} WHERE id=%s", tuple(params))
    if update.comentario and update.comentario.strip():
        execute_write(
            "INSERT INTO comentarios_actividades (asignacion_id, tecnico, comentario) VALUES (%s,%s,%s)",
            (asig_id, current_user["username"], update.comentario.strip())
        )
    return {"mensaje": "Asignación actualizada"}

# ── ELIMINAR (admin o líder) ────────────────────────────────────────────────
@router.delete("/{asig_id}")
def eliminar_asignacion(asig_id: int, current_user=Depends(verify_token)):
    if current_user["role"] not in ("admin", "lider"):
        raise HTTPException(status_code=403, detail="Solo administradores o líderes")
    execute_write("DELETE FROM comentarios_actividades WHERE asignacion_id=%s", (asig_id,))
    execute_write("DELETE FROM asignaciones WHERE id=%s", (asig_id,))
    _notify("asignacion_eliminada", {"asignacion_id": asig_id})
    return {"mensaje": "Asignación eliminada"}
