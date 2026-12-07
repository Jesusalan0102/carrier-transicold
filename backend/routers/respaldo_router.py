"""
Respaldo manual (solo admin).

  GET  /api/respaldo/descargar            ZIP de la base de datos (sin depender de OneDrive)
  POST /api/respaldo/evidencias-ahora     fotos/videos de la DB -> OneDrive (aplicar=false = solo cuenta lo pendiente;
                                          aplicar=true corre en segundo plano)
  GET  /api/respaldo/evidencias-estado    avance de la corrida en segundo plano
  GET  /api/respaldo/espacio              cuánto ocupa la DB y qué tablas pesan más
  GET  /api/respaldo/purga-mensual        estado de la limpieza mensual automática (interruptor del sidebar)
  POST /api/respaldo/purga-mensual/config activa=true|false y/o respaldar_antes=true|false
  POST /api/respaldo/purga-mensual/respaldar sube a OneDrive una copia de lo que se borraría (no borra)
  POST /api/respaldo/purga-mensual/fotos?aplicar=false|true  borra SOLO fotos anteriores al corte (simula por defecto)
  POST /api/respaldo/purga-mensual/simular cuenta lo que se borraría con el corte actual (no borra)
  POST /api/respaldo/liberar-espacio      quita de la DB lo ya verificado en OneDrive (aplicar=false = simulación)

Sirve cuando OneDrive falla: genera el mismo ZIP que sube el respaldo nocturno (un .jsonl por tabla +
esquema.sql, sin el contenido binario de fotos/videos) y lo entrega al navegador, sin tocar OneDrive.
"""
import os
import tempfile
from typing import Optional
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

from auth import verify_token

router = APIRouter(prefix="/api/respaldo", tags=["respaldo"])


@router.get("/descargar")
def descargar_respaldo(current_user=Depends(verify_token)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import respaldo_onedrive as rb
    tmp = tempfile.NamedTemporaryFile(prefix="respaldo_", suffix=".zip", delete=False)
    tmp.close()
    try:
        rb.generar_zip(tmp.name)
    except Exception as e:
        os.remove(tmp.name)
        raise HTTPException(status_code=500, detail=f"No se pudo generar el respaldo: {str(e)[:200]}")
    nombre = f"respaldo_{datetime.now(ZoneInfo('America/Tijuana')).strftime('%Y-%m-%d_%H%M')}.zip"
    return FileResponse(tmp.name, media_type="application/zip", filename=nombre,
                        background=BackgroundTask(os.remove, tmp.name))


@router.post("/evidencias-ahora")
def respaldar_evidencias_ahora(aplicar: bool = False, solo_videos: bool = False, unidad: str = "",
                               current_user=Depends(verify_token)):
    """Con `aplicar=true` arranca el respaldo en segundo plano (revisar OneDrive tarda minutos).
    Sin él solo informa cuánto hay pendiente (la respuesta llega al terminar de revisar)."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import respaldo_evidencias as rev
    if aplicar:
        return rev.lanzar_en_fondo(solo_videos=solo_videos, unidad=unidad or None)
    return rev.respaldar_evidencias(aplicar=False, solo_videos=solo_videos, unidad=unidad or None)


@router.get("/evidencias-estado")
def respaldo_evidencias_estado(current_user=Depends(verify_token)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import respaldo_evidencias as rev
    return rev.estado_manual()


@router.get("/espacio")
def espacio_db(current_user=Depends(verify_token)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import liberar_espacio as le
    return le.estado_espacio()


@router.get("/purga-mensual")
def purga_mensual_estado(current_user=Depends(verify_token)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.estado()


@router.post("/purga-mensual/config")
def purga_mensual_config(activa: Optional[bool] = None, respaldar_antes: Optional[bool] = None,
                         current_user=Depends(verify_token)):
    """activa: enciende/apaga la limpieza automática. respaldar_antes: si se sube a OneDrive una copia de lo que
    se va a borrar antes de borrarlo (independiente del respaldo nocturno). Se pueden cambiar por separado."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.configurar(activa, respaldar_antes, current_user.get("username", ""))


@router.post("/purga-mensual/respaldar")
def purga_mensual_respaldar(current_user=Depends(verify_token)):
    """Sube ya a OneDrive/Respaldos una copia de lo que la limpieza borraría con el corte actual (no borra nada)."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.respaldar_lo_que_se_borra()


@router.post("/purga-mensual/simular")
def purga_mensual_simular(current_user=Depends(verify_token)):
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.simular()


@router.post("/liberar-espacio")
def liberar_espacio_ahora(aplicar: bool = False, forzar: bool = False, dias_buffer: int = -1, desde_id: int = 0,
                          current_user=Depends(verify_token)):
    """Verifica en OneDrive (tamaño + SHA-1) y solo entonces quita el contenido de la DB. Con tope de 80 s por
    llamada: repite con desde_id=<siguiente_id> hasta que `completo` sea true. dias_buffer=-1 usa el valor por defecto."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import liberar_espacio as le
    return le.liberar_espacio(aplicar=aplicar, forzar=forzar, desde_id=desde_id, presupuesto_seg=80,
                              dias_buffer=None if dias_buffer < 0 else dias_buffer)


@router.post("/purga-mensual/fotos")
def purga_mensual_fotos(aplicar: bool = False, ya_tengo_respaldo: bool = False, current_user=Depends(verify_token)):
    """Borra solo las fotos anteriores al corte (mes anterior + actual intactos). aplicar=false solo cuenta.
    Con aplicar=true exige respaldo reciente de la DB y fotos verificadas, y sube antes un ZIP de lo que borra."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.purgar_fotos(aplicar=aplicar, ya_respaldado=ya_tengo_respaldo, presupuesto_seg=80 if ya_tengo_respaldo else pm.PRESUPUESTO_SEG)


@router.post("/purga-mensual/ejecutar-ahora")
def purga_mensual_ejecutar_ahora(aplicar: bool = False, ya_tengo_respaldo: bool = False, current_user=Depends(verify_token)):
    """Corre ya, a mano, la purga mensual completa. aplicar=false solo cuenta. ya_tengo_respaldo=true: el admin confirma
    tener su propia copia (se omite la verificación de OneDrive y el ZIP previo). Tope de 80 s por llamada: repetir
    hasta que `completo` sea true."""
    if current_user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Solo administradores")
    import purga_mensual as pm
    return pm.purgar_todo(aplicar=aplicar, ya_respaldado=ya_tengo_respaldo, presupuesto_seg=80)
