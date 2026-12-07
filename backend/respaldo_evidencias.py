"""
Respaldo de FOTOS y VIDEOS de evidencia -> OneDrive, ordenado.

    carrier-transicold/Evidencias/<lote>/<VIN>/<tarea>[/<sección>]/archivo

Qué hace en cada corrida
  1. Recorre una vez todo Evidencias/ para saber qué hay y dónde.
  2. Lo ya enlazado (videos) que esté en otra carpeta se MUEVE a la suya (mismo archivo, mismo id).
  3. Lo que sigue solo en la DB: si ya está en su carpeta no se toca; si está en una carpeta antigua de
     la unidad se MUEVE; si no está en ningún lado se sube. Nunca reemplaza un archivo distinto.
  4. Borra (a la papelera) las carpetas que quedaron vacías por haber movido su contenido.
  NUNCA borra nada de la DB. Se puede correr las veces que sea.
"""
import logging
import os
import re
import tempfile
import time
from urllib.parse import quote

import requests

import evidencia_partes as ep
from db import execute_read, execute_write

logger = logging.getLogger(__name__)

PRESUPUESTO_SEG = 45 * 60          # tope por corrida; lo que falte se completa en la siguiente
SIMPLE_MAX = 4 * 1024 * 1024       # hasta aquí PUT simple; arriba, sesión de subida por trozos
CHUNK = 5 * 1024 * 1024            # múltiplo de 320 KiB (requisito de Graph)
_VIDEO_REGEX = "[.](mp4|mov|webm|m4v|3gp|avi|mkv)$"
_VIDEO_RE = re.compile(r"\.(mp4|mov|webm|m4v|3gp|avi|mkv)$", re.I)
_PROHIBIDOS = re.compile(r'[\\/:*?"<>|#%&{}~]')
MIME = {
    "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png", "gif": "image/gif", "webp": "image/webp",
    "heic": "image/heic", "heif": "image/heif", "pdf": "application/pdf",
    "mp4": "video/mp4", "mov": "video/quicktime", "webm": "video/webm", "m4v": "video/x-m4v",
    "3gp": "video/3gpp", "avi": "video/x-msvideo", "mkv": "video/x-matroska",
}


# ── nombres ───────────────────────────────────────────────────────────────
def _ext(nombre: str) -> str:
    return nombre.rsplit(".", 1)[-1].lower() if "." in (nombre or "") else ""


def _es_video(fila: dict) -> bool:
    return (fila.get("tipo") or "") == "video" or bool(_VIDEO_RE.search(fila.get("nombre_archivo") or ""))


def _limpio(nombre: str, eid) -> str:
    n = _PROHIBIDOS.sub("_", nombre or "").strip(". ")
    return n or f"evidencia_{eid}"


def nombre_video(fila: dict) -> str:
    base = re.sub(r"[^\w.\- ]", "_", fila.get("nombre_archivo") or "video.mp4")
    return f"A{fila.get('asignacion_id') or 0}_E{fila['id']}_{base}"


def nombre_foto(fila: dict) -> str:
    return _limpio(fila.get("nombre_archivo"), fila["id"])


def _con_id(nombre: str, eid) -> str:
    """Variante estable para no pisar otro archivo con el mismo nombre."""
    base, punto, ext = nombre.rpartition(".")
    return f"{base}_E{eid}.{ext}" if punto else f"{nombre}_E{eid}"


# ── OneDrive ──────────────────────────────────────────────────────────────
def _auth(od) -> dict:
    return {"Authorization": f"Bearer {od._get_token()}"}


def _put_trozo(url: str, headers: dict, data: bytes, intentos: int = 3):
    for i in range(intentos):
        try:
            r = requests.put(url, headers=headers, data=data, timeout=120)
            if r.status_code in (429, 500, 502, 503, 504):
                raise requests.HTTPError(f"HTTP {r.status_code}")
            r.raise_for_status()
            return r
        except requests.RequestException:
            if i == intentos - 1:
                raise
            time.sleep(2 * (i + 1))


def _subir_por_trozos(od, ruta_local: str, onedrive_path: str, content_type: str) -> dict:
    """Sesión de subida leyendo del disco de a CHUNK: nunca el archivo completo en RAM. Reemplaza si ya existe."""
    total = os.path.getsize(ruta_local)
    s = requests.post(
        f"{od.GRAPH_BASE}/me/drive/root:/{quote(onedrive_path, safe='/')}:/createUploadSession",
        headers={**_auth(od), "Content-Type": "application/json"},
        json={"item": {"@microsoft.graph.conflictBehavior": "replace"}}, timeout=30)
    s.raise_for_status()
    url = s.json()["uploadUrl"]
    resultado = {}
    try:
        with open(ruta_local, "rb") as fh:
            inicio = 0
            while inicio < total:
                trozo = fh.read(CHUNK)
                fin = inicio + len(trozo) - 1
                r = _put_trozo(url, {"Content-Length": str(len(trozo)), "Content-Range": f"bytes {inicio}-{fin}/{total}",
                                     "Content-Type": content_type}, trozo)
                resultado = r.json() if r.content else resultado
                inicio = fin + 1
    except Exception:
        try:
            requests.delete(url, timeout=15)            # cierra la sesión a medias
        except Exception:
            pass
        raise
    return resultado


# ── lectura del contenido (sin cargar todo en RAM cuando está en trozos) ───
def _volcar_a_disco(fila: dict, destino: str) -> int:
    """Escribe el archivo de la DB en `destino`. Devuelve los bytes escritos."""
    n = 0
    with open(destino, "wb") as fh:
        if fila["bytes"]:                                   # blob en una sola fila
            r = execute_read("SELECT contenido FROM evidencias WHERE id=%s", (fila["id"],))
            datos = r[0]["contenido"] if r else None
            if not datos:
                raise Exception("la fila ya no tiene contenido en la DB")
            datos = bytes(datos)
            fh.write(datos)
            n = len(datos)
        else:                                               # archivo grande guardado en trozos
            total = ep.tamano_total(fila["id"])
            for pedazo in ep.iterar_rango(fila["id"], 0, total - 1):
                fh.write(pedazo)
                n += len(pedazo)
    return n


# ── consultas ─────────────────────────────────────────────────────────────
def _filas(unidad: str | None) -> list:
    sql = ("SELECT e.id, e.unit_number, e.nombre_archivo, e.asignacion_id, e.tipo, e.seccion, e.onedrive_item_id, "
           "a.actividad_id AS actividad, COALESCE(LENGTH(e.contenido),0) AS bytes, "
           "EXISTS (SELECT 1 FROM evidencia_partes p WHERE p.evidencia_id=e.id) AS en_partes "
           "FROM evidencias e LEFT JOIN asignaciones a ON a.id=e.asignacion_id "
           "WHERE e.unit_number IS NOT NULL AND e.unit_number<>''")
    params: tuple = ()
    if unidad:
        sql += " AND e.unit_number=%s"
        params = (unidad,)
    return execute_read(sql + " ORDER BY e.unit_number, e.id", params) or []


def _es_de_la_unidad(ruta: str, unidad: str, carpeta_nueva: str) -> bool:
    """¿La carpeta es la de la unidad (nueva) o una antigua (<unidad>, <unidad>_<serie>, <unidad> - <modelo>)?"""
    r, n = ruta.lower(), carpeta_nueva.lower()
    if r == n or r.startswith(n + "/"):
        return True
    u = unidad.lower()
    return any(p == u or p.startswith(u + "_") or p.startswith(u + " - ") for p in r.split("/")[2:])


# ── respaldo ──────────────────────────────────────────────────────────────
def respaldar_evidencias(aplicar: bool = True, solo_videos: bool = False,
                         presupuesto_seg: float = PRESUPUESTO_SEG, unidad: str | None = None) -> dict:
    """Ordena OneDrive y copia lo que falte. aplicar=False = simulación (cuenta sin cambiar nada).
    Nunca lanza excepción."""
    import onedrive_service as od
    t0 = time.monotonic()
    res = {"modo": "APLICADO" if aplicar else "SIMULACIÓN (no se cambió nada)", "unidades": 0, "revisados": 0,
           "ya_respaldados": 0, "subidos": 0, "movidos": 0, "vinculados": 0, "por_subir": 0, "por_mover": 0,
           "mb_por_subir": 0.0, "mb_subidos": 0.0, "carpetas_vacias_borradas": 0, "errores": [], "completo": True}
    try:
        filas = _filas(unidad)
        conocidas = {str(r["unit_number"]) for r in (execute_read("SELECT unit_number FROM unidades") or [])}
    except Exception as e:
        return {**res, "ok": False, "completo": False, "error": f"No se pudo consultar la DB: {str(e)[:200]}"}
    try:
        arbol = od.listar_arbol_evidencias()
    except Exception as e:      # sin inventario no se sube nada: así nunca se duplica
        return {**res, "ok": False, "completo": False,
                "errores": [{"error": f"No se pudo leer OneDrive: {str(e)[:180]}"}]}

    carpetas = {r.lower(): r for r in arbol}                       # OneDrive no distingue mayúsculas
    archivos = {r.lower(): {a["name"].lower(): a for a in n["archivos"]} for r, n in arbol.items()}
    donde = {a["id"]: (r, a) for r, n in arbol.items() for a in n["archivos"]}
    por_nombre: dict = {}
    for r, a in donde.values():
        por_nombre.setdefault(a["name"].lower(), []).append(a["id"])
    reclamados = {f["onedrive_item_id"] for f in filas if f.get("onedrive_item_id")}   # un archivo, una fila
    origenes: set = set()
    ids_carpeta: dict = {}
    bases: dict = {}

    def sin_tiempo() -> bool:
        return aplicar and (time.monotonic() - t0) > presupuesto_seg

    def asegurar(destino: str) -> str:
        if destino not in ids_carpeta:
            real = od._upload_with_retry(od._ensure_folder, destino)
            ids_carpeta[destino] = od.id_de_ruta(real)
        return ids_carpeta[destino]

    def nombre_libre(destino: str, nombre: str, eid) -> str:
        return _con_id(nombre, eid) if nombre.lower() in archivos.get(destino.lower(), {}) else nombre

    def mover(item: dict, origen: str, destino: str, eid) -> dict:
        nombre = nombre_libre(destino, item["name"], eid)
        nuevo = od._upload_with_retry(od._mover_archivo, item["id"], asegurar(destino), nombre)
        archivos.get(origen.lower(), {}).pop(item["name"].lower(), None)
        item = {**item, "name": nombre, "webUrl": nuevo.get("webUrl") or item.get("webUrl", "")}
        archivos.setdefault(destino.lower(), {})[nombre.lower()] = item
        donde[item["id"]] = (destino, item)
        origenes.add(origen)
        res["movidos"] += 1
        return item

    vistas: set = set()
    ordenados: set = set()       # ids ya acomodados (dos filas podrían compartir archivo)
    # Primero lo ya enlazado, para que el resto encuentre su lugar definitivo.
    for f in sorted(filas, key=lambda f: not f.get("onedrive_item_id")):
        if sin_tiempo():
            res["completo"] = False
            break
        u = str(f["unit_number"])
        enlazado = f.get("onedrive_item_id")
        video = _es_video(f)
        if solo_videos and not video:
            continue
        if not enlazado and not (f["bytes"] or f.get("en_partes")):
            continue
        tmp = None
        try:
            if u not in bases:
                bases[u] = od.carpeta_unidad(u)
            destino = f"{bases[u]}/{od.subcarpeta_tarea(f.get('actividad'), f.get('seccion'))}"
            destino = carpetas.get(destino.lower(), destino)

            # Si la tarea ya no existe (historial depurado) no se sabe su nombre: lo que ya está
            # dentro de la carpeta del VIN se queda donde está.
            def bien_puesto(ruta):
                return not f.get("actividad") and ruta.lower().startswith(bases[u].lower() + "/")

            if enlazado:
                if u not in conocidas or enlazado not in donde or enlazado in ordenados:
                    continue
                ordenados.add(enlazado)
                origen, item = donde[enlazado]
                if origen.lower() == destino.lower() or bien_puesto(origen):
                    continue
                vistas.add(u)
                if not aplicar:
                    res["por_mover"] += 1
                    continue
                item = mover(item, origen, destino, f["id"])
                execute_write("UPDATE evidencias SET onedrive_url=%s WHERE id=%s", (item["webUrl"], f["id"]))
                continue

            vistas.add(u)
            res["revisados"] += 1
            esperado = int(f["bytes"] or 0) or ep.tamano_total(f["id"])
            nombre = nombre_video(f) if video else nombre_foto(f)
            if not esperado:
                res["errores"].append({"id": f["id"], "archivo": f.get("nombre_archivo"), "error": "sin contenido en la DB"})
                continue
            ct = MIME.get(_ext(nombre), "application/octet-stream")
            variantes = (nombre.lower(), _con_id(nombre, f["id"]).lower())

            def sirve(a):
                return a and a["size"] == esperado and a["id"] not in reclamados

            item = next((a for a in (archivos.get(destino.lower(), {}).get(v) for v in variantes) if sirve(a)), None)
            if item:
                res["ya_respaldados"] += 1
            else:
                previo = next(((r, a) for r, a in (donde[i] for v in variantes for i in por_nombre.get(v, []))
                               if sirve(a) and _es_de_la_unidad(r, u, bases[u])), None)
                if previo and bien_puesto(previo[0]):
                    item = previo[1]
                    res["ya_respaldados"] += 1
                elif previo:
                    if not aplicar:
                        res["por_mover"] += 1
                        reclamados.add(previo[1]["id"])
                        continue
                    item = mover(previo[1], previo[0], destino, f["id"])
                else:
                    if not aplicar:
                        res["por_subir"] += 1
                        res["mb_por_subir"] = round(res["mb_por_subir"] + esperado / 1048576, 1)
                        continue
                    asegurar(destino)
                    nombre = nombre_libre(destino, nombre, f["id"])
                    ruta_od = f"{destino}/{nombre}"
                    tmp = tempfile.NamedTemporaryFile(prefix="evid_", delete=False)
                    tmp.close()
                    escritos = _volcar_a_disco(f, tmp.name)
                    if escritos != esperado:
                        raise Exception(f"el contenido leído ({escritos}) no coincide con el esperado ({esperado})")
                    if escritos <= SIMPLE_MAX:
                        with open(tmp.name, "rb") as fh:
                            sube = od._upload_with_retry(od.upload_bytes, fh.read(), ruta_od, ct)
                    else:
                        sube = od._upload_with_retry(_subir_por_trozos, od, tmp.name, ruta_od, ct)
                    if not sube.get("id") or od.tamano_item(sube["id"]) != esperado:
                        raise Exception("el tamaño en OneDrive no coincide; se conserva en la DB")
                    item = {"id": sube["id"], "name": nombre, "size": esperado, "webUrl": sube.get("webUrl", "")}
                    archivos.setdefault(destino.lower(), {})[nombre.lower()] = item
                    res["subidos"] += 1
                    res["mb_subidos"] = round(res["mb_subidos"] + esperado / 1048576, 1)
            reclamados.add(item["id"])
            if video and aplicar:
                execute_write(
                    "UPDATE evidencias SET onedrive_item_id=%s, onedrive_url=%s, tipo='video', "
                    "mime_type=COALESCE(NULLIF(mime_type,''), %s) WHERE id=%s "
                    "AND (onedrive_item_id IS NULL OR onedrive_item_id='')",
                    (item["id"], item.get("webUrl", ""), ct if ct.startswith("video/") else "video/mp4", f["id"]))
                res["vinculados"] += 1
        except Exception as e:
            logger.error(f"[respaldo-evidencias] id={f['id']}: {e}")
            res["errores"].append({"id": f["id"], "archivo": f.get("nombre_archivo"), "error": str(e)[:200]})
        finally:
            if tmp:
                try:
                    os.remove(tmp.name)
                except OSError:
                    pass

    # Carpetas antiguas que quedaron vacías (de abajo hacia arriba, incluido el padre).
    pendientes = set()
    for r in origenes:
        while r.count("/") > 2:          # nunca Evidencias/ ni la carpeta del lote
            pendientes.add(r)
            r = r.rsplit("/", 1)[0]
    for r in sorted(pendientes, key=lambda x: -x.count("/")):
        try:
            if arbol.get(r, {}).get("id") and od.borrar_carpeta_si_vacia(arbol[r]["id"]):
                res["carpetas_vacias_borradas"] += 1
        except Exception as e:
            logger.warning(f"[respaldo-evidencias] no se pudo revisar la carpeta {r}: {e}")

    res["unidades"] = len(vistas)
    res["errores"] = res["errores"][:20]
    res["segundos"] = round(time.monotonic() - t0, 1)
    res["ok"] = not res["errores"] and res["completo"]
    return res
