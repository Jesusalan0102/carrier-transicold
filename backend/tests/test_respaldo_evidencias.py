"""Respaldo de fotos/videos -> OneDrive: lote/VIN/tarea/sección, sin duplicar (DB y OneDrive simulados)."""
import sys, types
import pytest
import onedrive_service as real_od
import respaldo_evidencias as rev

RAIZ = "carrier-transicold/Evidencias"
VIN = f"{RAIZ}/L1/VIN1"
VIEJA = f"{RAIZ}/L1/U1_S1"


class Mundo:
    def __init__(self):
        self.filas, self.partes, self.onedrive = [], {}, {}   # onedrive: carpeta -> {nombre: (id, bytes)}
        self.subidas, self.movidos, self.borradas = [], [], []
        self.tamano_malo, self.n = False, 0

    def poner(self, ruta, datos, item_id=None):
        carpeta, nombre = ruta.rsplit("/", 1)
        self.n += 1
        item_id = item_id or f"ID{self.n}"
        self.onedrive.setdefault(carpeta, {})[nombre] = (item_id, datos)
        return item_id

    def rutas(self):
        return sorted(f"{c}/{n}"[len(RAIZ) + 1:] for c, a in self.onedrive.items() for n in a)


@pytest.fixture
def mundo(monkeypatch):
    m = Mundo()

    def read(sql, p=None):
        if sql.startswith("SELECT unit_number, id_lote FROM unidades"):
            return [{"unit_number": "U1", "id_lote": "L1"}]
        if "FROM evidencias e LEFT JOIN" in sql:
            return [{"id": f["id"], "unit_number": f["unit_number"], "nombre_archivo": f["nombre_archivo"],
                     "asignacion_id": 5, "tipo": f["tipo"], "seccion": f.get("seccion"),
                     "actividad": f.get("actividad", "PDI"), "onedrive_item_id": f.get("item_id"),
                     "bytes": len(f["blob"] or b""), "en_partes": f["id"] in m.partes} for f in m.filas]
        if sql.startswith("SELECT contenido FROM evidencias"):
            return [{"contenido": next(f for f in m.filas if f["id"] == p[0])["blob"]}]
        raise AssertionError(sql)

    def write(sql, p=None):
        if sql.startswith("UPDATE evidencias SET onedrive_item_id"):
            next(f for f in m.filas if f["id"] == p[3])["item_id"] = p[0]
        else:
            assert sql.startswith("UPDATE evidencias SET onedrive_url")
        return 1

    def subir(datos, ruta, ct):
        i = m.poner(ruta, datos)
        m.subidas.append(ruta)
        return {"id": i, "webUrl": "https://od/" + i}

    def arbol():
        carpetas = {RAIZ}
        for c in m.onedrive:
            while c != RAIZ:
                carpetas.add(c)
                c = c.rsplit("/", 1)[0]
        return {c: {"id": c, "carpetas": 0, "archivos": [
            {"id": i, "name": n, "size": len(b), "webUrl": ""} for n, (i, b) in m.onedrive.get(c, {}).items()]}
            for c in carpetas}

    def mover(item_id, destino, nombre):
        for c, a in list(m.onedrive.items()):
            for n, (i, b) in list(a.items()):
                if i == item_id:
                    del a[n]
                    assert nombre not in m.onedrive.get(destino, {}), "no se debe pisar un archivo"
                    m.onedrive.setdefault(destino, {})[nombre] = (i, b)
                    m.movidos.append(item_id)
                    return {"webUrl": "https://od/" + i}
        raise AssertionError(item_id)

    def borrar_si_vacia(c):
        if any(a and (k == c or k.startswith(c + "/")) for k, a in m.onedrive.items()):
            return False
        m.borradas.append(c)
        return True

    od = types.SimpleNamespace(
        carpeta_unidad=lambda u: VIN, nombre_seguro=real_od.nombre_seguro, subcarpeta_tarea=real_od.subcarpeta_tarea,
        listar_arbol_evidencias=arbol, _upload_with_retry=lambda fn, *a: fn(*a),
        _ensure_folder=lambda r: r, id_de_ruta=lambda r: r, _mover_archivo=mover,
        borrar_carpeta_si_vacia=borrar_si_vacia, upload_bytes=subir,
        tamano_item=lambda i: 1 if m.tamano_malo else next(
            len(b) for a in m.onedrive.values() for x, b in a.values() if x == i))
    monkeypatch.setitem(sys.modules, "onedrive_service", od)
    m.consumo = 0.0
    monkeypatch.setattr(rev, "_mb_enviados_mes", lambda: m.consumo)
    monkeypatch.setattr(rev, "_guardar_mb_enviados", lambda mb: setattr(m, "consumo", mb))
    monkeypatch.setattr(rev, "_subir_por_trozos", lambda o, local, ruta, ct: subir(open(local, "rb").read(), ruta, ct))
    monkeypatch.setattr(rev, "execute_read", read)
    monkeypatch.setattr(rev, "execute_write", write)
    monkeypatch.setattr(rev.ep, "tamano_total", lambda i: len(m.partes.get(i, b"")))
    monkeypatch.setattr(rev.ep, "iterar_rango", lambda i, a, b: iter([m.partes[i][:3], m.partes[i][3:]]))
    return m


def foto(i, nombre="a.jpg", blob=b"x" * 10, **kw):
    return {"id": i, "unit_number": "U1", "nombre_archivo": nombre, "tipo": "foto", "blob": blob, **kw}


def test_cada_evidencia_va_a_vin_tarea_seccion_y_es_idempotente(mundo):
    mundo.filas = [foto(1, "r.jpg", actividad="Inspección", seccion="reefer"),
                   foto(2, "t.jpg", actividad="Evidencia", seccion="tanque"),
                   foto(3, "p.jpg", actividad="PDI"), foto(4, "s.jpg", actividad=None)]
    assert rev.respaldar_evidencias()["ok"]
    assert mundo.rutas() == ["L1/VIN1/Evidencia/Tanque/t.jpg", "L1/VIN1/Inspección/Reefer/r.jpg",
                             "L1/VIN1/PDI/p.jpg", "L1/VIN1/Sin actividad/s.jpg"]
    r = rev.respaldar_evidencias()
    assert r["subidos"] == 0 and r["movidos"] == 0 and r["ya_respaldados"] == 4


def test_lo_que_estaba_en_carpetas_antiguas_se_mueve_y_no_se_vuelve_a_subir(mundo):
    vid = mundo.poner(f"{VIEJA}/A5_abc_v.mp4", b"v" * 20)
    mundo.poner(f"{VIEJA}/r.jpg", b"x" * 10)
    mundo.poner(f"{VIEJA}/Inspección/Tanque/t.jpg", b"x" * 10)
    mundo.filas = [foto(1, "r.jpg", actividad="Inspección", seccion="reefer"),
                   foto(2, "t.jpg", actividad="Inspección", seccion="tanque"),
                   {**foto(3, "v.mp4", None, actividad="Evidencia", seccion="evaporador"), "tipo": "video", "item_id": vid}]
    r = rev.respaldar_evidencias()
    assert r["ok"] and r["movidos"] == 3 and mundo.subidas == []
    assert mundo.rutas() == ["L1/VIN1/Evidencia/Evaporador/A5_abc_v.mp4", "L1/VIN1/Inspección/Reefer/r.jpg",
                             "L1/VIN1/Inspección/Tanque/t.jpg"]
    assert VIEJA in mundo.borradas


def test_los_sueltos_sin_registro_tambien_quedan_en_carpetas(mundo):
    mundo.poner(f"{VIEJA}/r.jpg", b"x" * 10)
    mundo.poner(f"{VIEJA}/suelto.jpg", b"z")
    mundo.poner(f"{VIEJA}/Inspección/Tanque/viejo.jpg", b"zz")
    mundo.poner(f"{VIN}/raiz.jpg", b"zzz")
    mundo.poner(f"{VIN}/U1_evidencias.zip", b"zip")
    mundo.poner(f"{RAIZ}/L1/DESCONOCIDA/x.jpg", b"?")
    mundo.filas = [foto(1, "r.jpg")]
    assert rev.respaldar_evidencias()["sueltos_sin_registro"] == 3
    assert mundo.rutas() == ["L1/DESCONOCIDA/x.jpg", "L1/VIN1/Inspección/Tanque/viejo.jpg", "L1/VIN1/PDI/r.jpg",
                             "L1/VIN1/Sin actividad/raiz.jpg", "L1/VIN1/Sin actividad/suelto.jpg",
                             "L1/VIN1/U1_evidencias.zip"]
    assert VIEJA in mundo.borradas and rev.respaldar_evidencias()["movidos"] == 0


def test_mismo_nombre_nunca_se_pisa(mundo):
    mundo.filas = [foto(1, "image.jpg", b"1" * 10), foto(2, "image.jpg", b"2" * 10), foto(3, "image.jpg", b"3" * 7)]
    rev.respaldar_evidencias()
    assert mundo.rutas() == ["L1/VIN1/PDI/image.jpg", "L1/VIN1/PDI/image_E2.jpg", "L1/VIN1/PDI/image_E3.jpg"]
    assert rev.respaldar_evidencias()["subidos"] == 0


def test_simulacion_no_cambia_nada(mundo):
    mundo.poner(f"{VIEJA}/a.jpg", b"x" * 10)
    mundo.filas = [foto(1), foto(2, "b.jpg")]
    r = rev.respaldar_evidencias(aplicar=False)
    assert r["por_mover"] == 1 and r["por_subir"] == 1 and mundo.subidas == [] and mundo.movidos == []


def test_video_en_partes_se_sube_y_se_enlaza(mundo, monkeypatch):
    monkeypatch.setattr(rev, "SIMPLE_MAX", 5)
    mundo.filas, mundo.partes[3] = [{**foto(3, "g.mov", None), "tipo": "video"}], b"0123456789"
    r = rev.respaldar_evidencias()
    assert r["ok"] and r["vinculados"] == 1 and mundo.rutas() == ["L1/VIN1/PDI/A5_E3_g.mov"]
    assert rev.respaldar_evidencias()["revisados"] == 0


def test_tamano_incorrecto_se_reporta_y_no_se_enlaza(mundo):
    v = {**foto(1, "c.mp4"), "tipo": "video"}
    mundo.filas, mundo.tamano_malo = [v], True
    r = rev.respaldar_evidencias()
    assert not r["ok"] and "no coincide" in r["errores"][0]["error"] and not v.get("item_id")


def test_si_no_se_puede_leer_onedrive_no_sube_nada(mundo, monkeypatch):
    def falla():
        raise ConnectionError("sin red")
    monkeypatch.setattr(sys.modules["onedrive_service"], "listar_arbol_evidencias", falla)
    mundo.filas = [foto(1)]
    r = rev.respaldar_evidencias()
    assert not r["ok"] and not r["completo"] and mundo.subidas == []


def test_sin_tiempo_queda_incompleto(mundo):
    mundo.filas = [foto(1)]
    assert rev.respaldar_evidencias(presupuesto_seg=-1)["completo"] is False and mundo.subidas == []


def test_subida_por_trozos_manda_rangos_correctos(monkeypatch, tmp_path):
    archivo = tmp_path / "v.mp4"
    archivo.write_bytes(b"a" * 25)
    monkeypatch.setattr(rev, "CHUNK", 10)
    od = types.SimpleNamespace(GRAPH_BASE="https://g", _get_token=lambda: "T")
    puts = []

    class R:
        def __init__(self, j): self._j, self.content, self.status_code = j, b"x", 200
        def json(self): return self._j
        def raise_for_status(self): pass
    monkeypatch.setattr(rev.requests, "post", lambda url, **k: R({"uploadUrl": "https://up"}))
    monkeypatch.setattr(rev.requests, "put", lambda url, headers=None, data=None, timeout=0:
                        puts.append(headers["Content-Range"]) or R({"id": "X"}))
    assert rev._subir_por_trozos(od, str(archivo), "a/b.mp4", "video/mp4")["id"] == "X"
    assert puts == ["bytes 0-9/25", "bytes 10-19/25", "bytes 20-24/25"]


def test_ruta_de_unidad_usa_lote_y_vin_y_desambigua_repetidos(monkeypatch):
    import db
    unidades = [{"unit_number": "U1", "vin_number": "VIN9"}, {"unit_number": "U2", "vin_number": "VIN9"},
                {"unit_number": "U3", "vin_number": ""}]
    monkeypatch.setattr(db, "execute_read", lambda sql, p=None: unidades if "ORDER BY" in sql else
                        [{**u, "id_lote": "L/7"} for u in unidades if u["unit_number"] == p[0]])
    assert [real_od.carpeta_unidad(u) for u in ("U1", "U2", "U3")] == [
        f"{RAIZ}/L_7/VIN9", f"{RAIZ}/L_7/VIN9_1", f"{RAIZ}/L_7/U3"]


def test_si_la_tarea_ya_no_existe_no_se_desordena_lo_que_estaba_bien(mundo):
    vid = mundo.poner(f"{VIN}/Inspección/Reefer/v.mp4", b"v" * 9)
    mundo.poner(f"{VIN}/PDI/a.jpg", b"x" * 10)
    mundo.filas = [foto(1, actividad=None),
                   {**foto(2, "v.mp4", None, actividad=None), "tipo": "video", "item_id": vid}]
    r = rev.respaldar_evidencias()
    assert r["movidos"] == 0 and r["subidos"] == 0 and mundo.movidos == []


def test_en_segundo_plano_responde_de_inmediato_y_termina_todo(mundo):
    import threading
    rev._avance.clear()
    mundo.filas = [foto(1), foto(2, "b.jpg")]
    assert rev.lanzar_en_fondo()["iniciado"]
    for h in threading.enumerate():
        if h.name == "respaldo-evidencias":
            h.join(5)
    e = rev.estado_manual()
    assert not e["en_curso"] and e["ok"] and e["subidos"] == 2 and e["filas_procesadas"] == 2


def test_no_corren_dos_respaldos_a_la_vez(mundo):
    rev._avance.clear()
    mundo.filas = [foto(1)]
    with rev._candado:
        assert rev.respaldar_evidencias()["ocupado"] and not rev.lanzar_en_fondo()["iniciado"]
    assert mundo.subidas == []


def test_la_simulacion_avisa_si_el_nombre_ya_existe_en_otro_lado(mundo):
    mundo.poner(f"{RAIZ}/L1/otra/a.jpg", b"x" * 3)
    mundo.filas = [foto(1)]
    r = rev.respaldar_evidencias(aplicar=False)
    assert r["por_subir"] == 1 and r["por_subir_con_nombre_ya_en_onedrive"] == 1


def test_el_limite_mensual_frena_subidas_pero_no_los_movimientos(mundo, monkeypatch):
    monkeypatch.setenv("RESPALDO_MAX_MB_MES", "1.5")
    mundo.poner(f"{VIEJA}/a.jpg", b"x" * 10)
    mb = b"y" * 1048576
    mundo.filas = [foto(1), foto(2, "b.jpg", mb), foto(3, "c.jpg", mb)]
    r = rev.respaldar_evidencias()
    assert r["movidos"] == 1 and r["subidos"] == 1 and r["pospuestos_por_limite"] == 1 and not r["completo"]
    assert rev.respaldar_evidencias()["subidos"] == 0            # mismo mes: sigue frenado
    monkeypatch.setenv("RESPALDO_MAX_MB_MES", "0")
    assert rev.respaldar_evidencias()["subidos"] == 1
