"""
purga_mensual.py — limpieza AUTOMÁTICA del historial: conserva el mes anterior y el mes en curso.

Ejemplo: en noviembre se conserva desde el 1 de octubre; el 1 de diciembre el corte pasa al 1 de noviembre.
Corre dentro del respaldo nocturno (respaldo_onedrive._respaldar_fotos_y_videos) y SOLO si:
  1. el admin la activó con el interruptor del sidebar (por defecto APAGADA);
  2. hay un respaldo bueno de la base de datos de las últimas 36 h;
  3. todas las fotos/videos que se borrarían ya tienen copia en OneDrive (si no, se salta y se avisa).
Se ejecuta una vez por corte (queda registrado en salud_sistema['purga_mensual']); si se agota el
tiempo (PRESUPUESTO_SEG) continúa la noche siguiente. Es la misma lógica de purgar_historial.py.
No toca users, catálogos ni configuración, y nunca borra nada en OneDrive.
"""
import logging
import time
from datetime import date, datetime

import db

logger = logging.getLogger(__name__)

LOTE = 500
PRESUPUESTO_SEG = 40 * 60
CLAVE_CONFIG = "purga_mensual_config"
CLAVE_ESTADO = "purga_mensual"


def corte_mensual(hoy: date | None = None) -> date:
    """Primer día del mes anterior al actual (se conserva desde ahí)."""
    hoy = hoy or datetime.now(db_tz()).date()
    y, m = (hoy.year - 1, 12) if hoy.month == 1 else (hoy.year, hoy.month - 1)
    return date(y, m, 1)


def db_tz():
    from zoneinfo import ZoneInfo
    return ZoneInfo("America/Tijuana")


# ───────────────────────── utilidades ─────────────────────────
_cache_cols = {}


def tiene_col(cur, tabla, col):
    k = (tabla, col)
    if k not in _cache_cols:
        cur.execute(
            "SELECT COUNT(*) AS n FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s AND COLUMN_NAME = %s",
            (tabla, col),
        )
        _cache_cols[k] = cur.fetchone()["n"] > 0
    return _cache_cols[k]


def a_fecha(v):
    if v is None:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)[:19]).date()
    except ValueError:
        return None


# ───────────────────────── plan de borrado ─────────────────────────
ASIG_VIEJAS = "SELECT id FROM asignaciones WHERE fecha_asignacion < %s"
EV_VIEJAS = (
    "(asignacion_id IN (SELECT id FROM asignaciones WHERE fecha_asignacion < %s) "
    "OR (asignacion_id IS NULL AND created_at < %s))"
)


# Estas condiciones miran lo que SE QUEDA (no lo que existe hoy), así el conteo de la simulación
# coincide exactamente con lo que se borra al aplicar, sin importar el orden de ejecución.
_ASIG_SE_QUEDA = "(fecha_asignacion IS NULL OR fecha_asignacion >= %s)"
TICKETS_EN_ASIG_QUE_SE_QUEDAN = f"SELECT ticket_id FROM asignaciones WHERE ticket_id IS NOT NULL AND {_ASIG_SE_QUEDA}"
UNIDADES_EN_ASIG_QUE_SE_QUEDAN = f"SELECT unidad FROM asignaciones WHERE unidad IS NOT NULL AND {_ASIG_SE_QUEDA}"
UNIDADES_EN_TICKETS_QUE_SE_QUEDAN = (
    "SELECT unit_number FROM tickets WHERE unit_number IS NOT NULL AND "
    f"(fecha_creacion IS NULL OR fecha_creacion >= %s OR id IN ({TICKETS_EN_ASIG_QUE_SE_QUEDAN}))"
)


def construir_plan(corte):
    c = str(corte)
    # (tabla, WHERE, params, columnas que deben existir como (tabla, col))
    # ORDEN IMPORTANTE: hijos primero, padres al final.
    return [
        ("evidencia_partes",
         f"evidencia_id IN (SELECT id FROM evidencias WHERE {EV_VIEJAS})", (c, c),
         [("evidencia_partes", "evidencia_id"), ("evidencias", "asignacion_id"), ("evidencias", "created_at"),
          ("asignaciones", "fecha_asignacion")]),
        ("evidencias", EV_VIEJAS, (c, c),
         [("evidencias", "asignacion_id"), ("evidencias", "created_at"), ("asignaciones", "fecha_asignacion")]),
        ("video_uploads", "creado_en < %s", (c,), [("video_uploads", "creado_en")]),
        ("comentarios_actividades", f"asignacion_id IN ({ASIG_VIEJAS})", (c,),
         [("comentarios_actividades", "asignacion_id"), ("asignaciones", "fecha_asignacion")]),
        ("asignaciones_transferencias", f"asignacion_id IN ({ASIG_VIEJAS})", (c,),
         [("asignaciones_transferencias", "asignacion_id"), ("asignaciones", "fecha_asignacion")]),
        ("toma_valores_datos", f"asignacion_id IN ({ASIG_VIEJAS})", (c,),
         [("toma_valores_datos", "asignacion_id"), ("asignaciones", "fecha_asignacion")]),
        ("asignaciones", "fecha_asignacion < %s", (c,), [("asignaciones", "fecha_asignacion")]),
        ("tickets",
         f"fecha_creacion < %s AND id NOT IN ({TICKETS_EN_ASIG_QUE_SE_QUEDAN})", (c, c),
         [("tickets", "fecha_creacion"), ("asignaciones", "ticket_id"), ("asignaciones", "fecha_asignacion")]),
        ("pdi_datos",
         "inspeccion_id IN (SELECT id FROM pdi_inspecciones WHERE created_at < %s)", (c,),
         [("pdi_datos", "inspeccion_id"), ("pdi_inspecciones", "created_at")]),
        ("pdi_inspecciones", "created_at < %s", (c,), [("pdi_inspecciones", "created_at")]),
        ("registros_asistencia", "fecha < %s", (c,), [("registros_asistencia", "fecha")]),
        ("comentarios_asistencia", "semana < %s", (c,), [("comentarios_asistencia", "semana")]),
        ("reportes_unidad", "fecha < %s", (c,), [("reportes_unidad", "fecha")]),
        ("reportes_lote_envios", "fecha < %s", (c,), [("reportes_lote_envios", "fecha")]),
        ("juegos_puntajes", "fecha < %s", (c,), [("juegos_puntajes", "fecha")]),
        ("unidades",
         "fecha_registro < %s "
         f"AND unit_number NOT IN ({UNIDADES_EN_ASIG_QUE_SE_QUEDAN}) "
         f"AND unit_number NOT IN ({UNIDADES_EN_TICKETS_QUE_SE_QUEDAN})", (c, c, c, c),
         [("unidades", "fecha_registro"), ("asignaciones", "unidad"), ("asignaciones", "ticket_id"),
          ("asignaciones", "fecha_asignacion"), ("tickets", "unit_number"), ("tickets", "fecha_creacion")]),
    ]


def tabla_existe(cur, tabla):
    cur.execute(
        "SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
        (tabla,),
    )
    return cur.fetchone()["n"] > 0


def plan_valido(cur, plan):
    ok, omitidas = [], []
    for tabla, where, params, req in plan:
        faltan = [f"{t}.{c}" for t, c in req if not tiene_col(cur, t, c)]
        if not tabla_existe(cur, tabla) or faltan:
            omitidas.append((tabla, ", ".join(faltan) or "tabla inexistente"))
        else:
            ok.append((tabla, where, params))
    return ok, omitidas


def contar(cur, tabla, where=None, params=()):
    sql = f"SELECT COUNT(*) AS n FROM `{tabla}`" + (f" WHERE {where}" if where else "")
    cur.execute(sql, params)
    return cur.fetchone()["n"]


_ES_VIDEO = "(tipo = 'video' OR LOWER(nombre_archivo) REGEXP '[.](mp4|mov|webm|m4v|3gp|avi|mkv)$')"
_SIN_ENLACE = "(onedrive_item_id IS NULL OR onedrive_item_id = '')"
HORAS_VERIFICACION = 36


def _fotos_verificadas() -> bool:
    """El respaldo nocturno de evidencias terminó completo y sin errores en las últimas 36 h.
    Ese respaldo comprueba (nombre + tamaño) que cada foto de la DB exista en su carpeta de OneDrive,
    pero NO enlaza la fila de la foto (solo la de los videos), por eso el id vacío no basta para las fotos."""
    try:
        import salud_evidencias as sv
        est = sv.leer_estado("respaldo_evidencias") or {}
        return bool(est.get("ok") and est.get("completo") and est.get("ts")
                    and (time.time() - float(est["ts"])) < HORAS_VERIFICACION * 3600)
    except Exception:
        return False


def evidencias_sin_respaldo(cur, corte):
    """Evidencias que se borrarían y NO están a salvo en OneDrive (0 = se puede borrar).
    - Videos: deben tener enlace a OneDrive (onedrive_item_id).
    - Fotos: cuentan como respaldadas si el respaldo nocturno de evidencias terminó completo y sin errores
      en las últimas 36 h; si no, se cuentan como pendientes."""
    if not all(tiene_col(cur, "evidencias", c) for c in ("onedrive_item_id", "asignacion_id", "created_at")):
        return 0
    c = str(corte)
    videos = contar(cur, "evidencias", f"{EV_VIEJAS} AND {_SIN_ENLACE} AND {_ES_VIDEO}", (c, c))
    fotos = 0
    if not _fotos_verificadas():
        fotos = contar(cur, "evidencias", f"{EV_VIEJAS} AND {_SIN_ENLACE} AND NOT {_ES_VIDEO}", (c, c))
    return videos + fotos


def borrar_por_lotes(conn, cur, tabla, where, params, hasta=None):
    total = 0
    while True:
        n = cur.execute(f"DELETE FROM `{tabla}` WHERE {where} LIMIT {LOTE}", params)
        conn.commit()
        total += n
        if n < LOTE:
            break
        if hasta and time.time() > hasta:
            break
    return total




# ───────────────────────── API ─────────────────────────
def _con():
    import pymysql.cursors
    conn = db.pool.connection()
    return conn, conn.cursor(pymysql.cursors.DictCursor)


def simular(corte: date | None = None) -> dict:
    """Cuenta lo que se borraría (no modifica nada)."""
    corte = corte or corte_mensual()
    conn, cur = _con()
    try:
        plan, omitidas = plan_valido(cur, construir_plan(corte))
        filas, total = [], 0
        for tabla, where, params in plan:
            n = contar(cur, tabla, where, params)
            total += n
            if n:
                filas.append({"tabla": tabla, "borrar": n})
        return {"ok": True, "corte": str(corte), "total_borrar": total, "tablas": filas,
                "evidencias_sin_respaldo": evidencias_sin_respaldo(cur, corte),
                "tablas_omitidas": [t for t, _ in omitidas]}
    except Exception as e:
        return {"ok": False, "error": str(e)[:300]}
    finally:
        conn.close()


def estado() -> dict:
    import salud_evidencias as sv
    cfg = sv.leer_estado(CLAVE_CONFIG) or {}
    est = sv.leer_estado(CLAVE_ESTADO) or {}
    return {"activa": bool(cfg.get("activa")),
            "respaldar_antes": bool(cfg.get("respaldar_antes", True)),     # por defecto SÍ
            "corte_actual": str(corte_mensual()),
            "ultima": {k: est.get(k) for k in ("corte", "ts", "borradas", "completo", "motivo", "ok", "respaldo")
                       if k in est}}


def configurar(activa=None, respaldar_antes=None, usuario: str = "") -> dict:
    """Guarda las opciones (solo las que se pasan). Cada una es independiente de la otra."""
    import salud_evidencias as sv
    cfg = dict(sv.leer_estado(CLAVE_CONFIG) or {})
    cfg.pop("_actualizado", None)
    if activa is not None:
        cfg["activa"] = bool(activa)
    if respaldar_antes is not None:
        cfg["respaldar_antes"] = bool(respaldar_antes)
    cfg.update({"por": usuario, "ts": time.time()})
    sv.guardar_estado(CLAVE_CONFIG, cfg)
    return estado()


# ───────────────── respaldo de LO QUE SE VA A BORRAR (independiente del nocturno) ─────────────────
MAX_ZIP_MB = 200


def respaldar_lo_que_se_borra(corte: date | None = None, solo_fotos: bool = False) -> dict:
    """Sube a OneDrive/Respaldos/purga_<hoy>_corte-<corte>.zip un .jsonl por tabla con EXACTAMENTE las filas que
    la limpieza va a borrar (sin contenido binario: las fotos/videos viven en sus carpetas de Evidencias de OneDrive).
    No lo toca la retención de 14 días del respaldo nocturno. Verifica el tamaño en OneDrive antes de dar OK."""
    import json, os, tempfile, zipfile
    import onedrive_service as od
    import respaldo_onedrive as ro
    corte = corte or corte_mensual()
    tmp = tempfile.NamedTemporaryFile(prefix="purga_", suffix=".zip", delete=False)
    tmp.close()
    conn, cur = _con()
    try:
        plan, _ = plan_valido(cur, plan_fotos(corte) if solo_fotos else construir_plan(corte))
        resumen = {}
        with zipfile.ZipFile(tmp.name, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for tabla, where, params in plan:
                cols = ro._columnas(tabla)
                if not cols:
                    continue
                sel = ", ".join(f"`{c}`" for c in cols)
                orden = ro._orden(tabla)
                n, offset = 0, 0
                with zf.open(f"{tabla}.jsonl", "w", force_zip64=True) as dest:
                    while True:
                        cur.execute(f"SELECT {sel} FROM `{tabla}` WHERE {where}{orden} LIMIT {ro.FILAS_POR_LOTE} OFFSET {offset}", params)
                        lote = cur.fetchall()
                        if not lote:
                            break
                        for fila in lote:
                            dest.write((json.dumps({k: ro._serializar(v) for k, v in fila.items()}, ensure_ascii=False) + "\n").encode("utf-8"))
                        n += len(lote)
                        offset += ro.FILAS_POR_LOTE
                        if len(lote) < ro.FILAS_POR_LOTE:
                            break
                resumen[tabla] = n
            zf.writestr("LEEME.txt",
                        "Filas que la limpieza mensual borra de la base de datos Carrier Transicold\n"
                        f"Corte: se conserva desde {corte}; este archivo contiene lo ANTERIOR.\n"
                        f"Generado: {datetime.now(db_tz()).isoformat(timespec='seconds')}\n\n"
                        "- <tabla>.jsonl : una fila por línea (JSON); NULL se conserva como null.\n"
                        "- No incluye contenido binario de fotos/videos: están en OneDrive/carrier-transicold/Evidencias/.\n"
                        "- Contiene datos sensibles. No lo compartas.\n")
        tam = os.path.getsize(tmp.name)
        if tam > MAX_ZIP_MB * 1048576:
            return {"ok": False, "error": f"El respaldo pesa {tam // 1048576} MB (más de {MAX_ZIP_MB} MB): no se subió"}
        nombre = f"purga{'_fotos' if solo_fotos else ''}_{datetime.now(od.TZ).strftime('%Y-%m-%d_%H%M')}_corte-{corte}.zip"
        carpeta = f"{od.BASE_FOLDER}/Respaldos"
        od._upload_with_retry(od._ensure_folder, carpeta)
        with open(tmp.name, "rb") as fh:
            contenido = fh.read()
        res = od.upload_large_file(contenido, f"{carpeta}/{nombre}", "application/zip")
        item_id = res.get("id") or res.get("item_id")
        if not item_id or od.tamano_item(item_id) != len(contenido):
            return {"ok": False, "error": "OneDrive no confirmó el tamaño del archivo: no se considera respaldado"}
        return {"ok": True, "archivo": nombre, "mb": round(tam / 1048576, 2),
                "filas": sum(resumen.values()), "tablas": {t: n for t, n in resumen.items() if n}}
    except Exception as e:
        logger.error(f"[purga] respaldo previo falló: {e}")
        return {"ok": False, "error": str(e)[:300]}
    finally:
        conn.close()
        try:
            os.remove(tmp.name)
        except OSError:
            pass


# ───────────────── borrado SOLO de fotos (manual, mismo corte y mismas salvaguardas) ─────────────────
def plan_fotos(corte):
    """Solo fotos (no videos) anteriores al corte: sus partes (hijos) primero y luego las evidencias."""
    c = str(corte)
    viejas_fotos = f"{EV_VIEJAS} AND NOT {_ES_VIDEO}"
    req = [("evidencias", "asignacion_id"), ("evidencias", "created_at"), ("evidencias", "tipo"),
           ("evidencias", "nombre_archivo"), ("asignaciones", "fecha_asignacion")]
    return [
        ("evidencia_partes", f"evidencia_id IN (SELECT id FROM evidencias WHERE {viejas_fotos})", (c, c),
         req + [("evidencia_partes", "evidencia_id")]),
        ("evidencias", viejas_fotos, (c, c), req),
    ]


def fotos_sin_respaldo(cur, corte):
    """Fotos a borrar sin copia verificada (0 = se puede borrar). Se aceptan si el respaldo nocturno de
    evidencias terminó completo y sin errores en las últimas 36 h (mismo criterio que la purga mensual)."""
    if _fotos_verificadas():
        return 0
    c = str(corte)
    return contar(cur, "evidencias", f"{EV_VIEJAS} AND {_SIN_ENLACE} AND NOT {_ES_VIDEO}", (c, c))


def purgar_fotos(aplicar: bool = False, corte: date | None = None, ya_respaldado: bool = False,
                 presupuesto_seg: float = PRESUPUESTO_SEG) -> dict:
    """Borra solo las FOTOS anteriores al corte (mes anterior + mes en curso intactos). aplicar=False simula.
    Con aplicar=True: exige respaldo bueno de la DB (36 h), fotos verificadas en OneDrive y sube antes un ZIP
    con las filas que borra. Si algo falla no borra nada. No toca videos ni ninguna otra tabla.
    ya_respaldado=True: el admin confirma que ya tiene su propia copia; se omite la verificación de OneDrive y el
    ZIP previo (el respaldo bueno de la DB de 36 h se sigue exigiendo). Se puede repetir hasta completo=true."""
    import liberar_espacio as le
    corte = corte or corte_mensual()
    conn, cur = _con()
    try:
        plan, omitidas = plan_valido(cur, plan_fotos(corte))
        if not plan:
            return {"ok": False, "error": "tablas/columnas necesarias no existen", "omitidas": [t for t, _ in omitidas]}
        conteo = {t: contar(cur, t, w, p) for t, w, p in plan}
        sin = fotos_sin_respaldo(cur, corte)
        res = {"ok": True, "corte": str(corte), "aplicado": False, "se_borrarian": conteo,
               "fotos_sin_respaldo": sin}
        if not aplicar:
            return res
        if not le.respaldo_reciente():
            return {**res, "ok": False, "error": "sin respaldo bueno de la base de datos en las últimas 36 h; no se borró nada"}
        if ya_respaldado:
            resp = {"ok": True, "archivo": None, "nota": "el admin confirmó tener su propio respaldo"}
        else:
            if sin:
                return {**res, "ok": False, "error": f"{sin} foto(s) sin copia verificada en OneDrive; no se borró nada"}
            resp = respaldar_lo_que_se_borra(corte, solo_fotos=True)
            if not resp.get("ok"):
                return {**res, "ok": False, "respaldo": resp, "error": "no se pudo respaldar lo que se iba a borrar; no se borró nada"}
        hasta = time.time() + presupuesto_seg
        borradas, completo = {}, True
        for tabla, where, params in plan:
            borradas[tabla] = borrar_por_lotes(conn, cur, tabla, where, params, hasta)
            if time.time() > hasta:
                completo = False
                break
        r = {**res, "aplicado": True, "borradas": borradas, "completo": completo, "respaldo": resp}
        try:
            import salud_evidencias as sv
            sv.guardar_estado("purga_fotos", {**r, "ts": time.time()})
        except Exception:
            pass
        logger.info(f"[purga-fotos] {borradas} (corte {corte})")
        return r
    except Exception as e:
        logger.error(f"[purga-fotos] error: {e}")
        return {"ok": False, "error": str(e)[:300]}
    finally:
        conn.close()


def purgar_todo(aplicar: bool = False, corte: date | None = None, ya_respaldado: bool = False,
                presupuesto_seg: float = PRESUPUESTO_SEG) -> dict:
    """Ejecuta YA, a mano, la misma purga mensual (todas las tablas del plan) sin esperar a la noche ni al interruptor.
    aplicar=False simula. Exige respaldo bueno de la DB (36 h). Con ya_respaldado=True el admin confirma tener su propia
    copia: se omiten la verificación de OneDrive y el ZIP previo. Se repite hasta completo=true; al completar queda
    registrado el corte, así que la purga automática lo salta hasta el siguiente corte."""
    import liberar_espacio as le
    corte = corte or corte_mensual()
    conn, cur = _con()
    try:
        plan, omitidas = plan_valido(cur, construir_plan(corte))
        conteo = {t: contar(cur, t, w, p) for t, w, p in plan}
        res = {"ok": True, "corte": str(corte), "aplicado": False, "se_borrarian": {t: n for t, n in conteo.items() if n},
               "total": sum(conteo.values()), "tablas_omitidas": [t for t, _ in omitidas]}
        if not aplicar:
            return res
        if not le.respaldo_reciente():
            return {**res, "ok": False, "error": "sin respaldo bueno de la base de datos en las últimas 36 h; no se borró nada"}
        if not ya_respaldado:
            sin = evidencias_sin_respaldo(cur, corte)
            if sin:
                return {**res, "ok": False, "error": f"{sin} foto(s)/video(s) sin copia en OneDrive; no se borró nada"}
            resp = respaldar_lo_que_se_borra(corte)
            if not resp.get("ok"):
                return {**res, "ok": False, "respaldo": resp, "error": "no se pudo respaldar lo que se iba a borrar; no se borró nada"}
        hasta = time.time() + presupuesto_seg
        borradas, completo = {}, True
        for tabla, where, params in plan:
            borradas[tabla] = borrar_por_lotes(conn, cur, tabla, where, params, hasta)
            if time.time() > hasta:
                completo = False
                break
        r = {**res, "aplicado": True, "borradas": {t: n for t, n in borradas.items() if n}, "completo": completo,
             "total_borradas": sum(borradas.values())}
        if completo:
            _guardar({"ok": True, "corte": str(corte), "borradas": r["total_borradas"], "completo": True,
                      "motivo": "manual", "respaldo": {"ok": True, "manual": True}})
        logger.info(f"[purga-manual] {r['borradas']} (corte {corte}, completo={completo})")
        return r
    except Exception as e:
        logger.error(f"[purga-manual] error: {e}")
        return {"ok": False, "error": str(e)[:300]}
    finally:
        conn.close()


def ejecutar_si_toca() -> dict:
    """Llamada por el respaldo nocturno. Devuelve un dict con lo ocurrido (nunca lanza)."""
    import salud_evidencias as sv
    import liberar_espacio as le
    try:
        if not (sv.leer_estado(CLAVE_CONFIG) or {}).get("activa"):
            return {"omitida": "desactivada"}
        corte = corte_mensual()
        previo = sv.leer_estado(CLAVE_ESTADO) or {}
        if previo.get("corte") == str(corte) and previo.get("completo"):
            return {"omitida": "ya aplicada para este corte"}
        if not le.respaldo_reciente():
            return _guardar({"ok": False, "corte": str(corte), "motivo": "sin respaldo bueno de las últimas 36 h"}, avisar=True)
        cfg = sv.leer_estado(CLAVE_CONFIG) or {}
        resp_prev = previo.get("respaldo") if previo.get("corte") == str(corte) else None
        if cfg.get("respaldar_antes", True) and not (resp_prev or {}).get("ok"):
            resp_prev = respaldar_lo_que_se_borra(corte)
            if not resp_prev.get("ok"):
                return _guardar({"ok": False, "corte": str(corte), "respaldo": resp_prev,
                                 "motivo": "no se pudo respaldar lo que se iba a borrar: " + str(resp_prev.get("error", ""))[:120]},
                                avisar=True)
        conn, cur = _con()
        try:
            sin = evidencias_sin_respaldo(cur, corte)
            if sin:
                return _guardar({"ok": False, "corte": str(corte),
                                 "motivo": f"{sin} foto(s)/video(s) sin copia en OneDrive; no se borró nada"}, avisar=True)
            plan, _ = plan_valido(cur, construir_plan(corte))
            hasta = time.time() + PRESUPUESTO_SEG
            borradas, completo = 0, True
            for tabla, where, params in plan:
                n = borrar_por_lotes(conn, cur, tabla, where, params, hasta)
                borradas += n
                if time.time() > hasta:
                    completo = False
                    break
            return _guardar({"ok": True, "corte": str(corte), "borradas": borradas, "completo": completo,
                             "respaldo": resp_prev,
                             "motivo": "" if completo else "tiempo agotado; continúa la próxima noche"})
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"[purga] error: {e}")
        return _guardar({"ok": False, "motivo": str(e)[:200]}, avisar=True)


def _guardar(r: dict, avisar: bool = False) -> dict:
    import salud_evidencias as sv
    r["ts"] = time.time()
    try:
        sv.guardar_estado(CLAVE_ESTADO, r)
        if avisar:
            sv._avisar_admins("⚠️ Limpieza mensual no ejecutada", str(r.get("motivo", ""))[:140])
        elif r.get("ok") and r.get("borradas"):
            logger.info(f"[purga] {r['borradas']} filas anteriores a {r['corte']} borradas")
    except Exception as e:
        logger.warning(f"[purga] no se pudo guardar el estado: {e}")
    return r
