#!/usr/bin/env python3
"""
exportar_esquema.py — guarda la ESTRUCTURA (sin datos) de tu base actual en backend/schema/base.sql.

Con ese archivo, una instalación nueva (Docker o servidor propio) crea sola todas las tablas al arrancar.
Conéctate a la base que ya funciona (la de producción sirve; este script solo LEE) y ejecuta:

    python herramientas/exportar_esquema.py                 # usa DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME
    python herramientas/exportar_esquema.py --env backend/.env
    python herramientas/exportar_esquema.py --datos actividades_catalogo,system_settings   # además, filas de esas tablas

No se exportan: datos de usuarios ni las tablas de licencia (cada instalación crea las suyas).
Revisa el resultado antes de subirlo a git: contiene solo nombres de tablas y columnas.
"""
import argparse
import os
import pathlib
import re
import sys

EXCLUIR = {"licencia_activa", "licencia_instalacion", "marca_config", "users_backup", "juegos_puntajes"}
DESTINO = pathlib.Path(__file__).resolve().parent.parent / "backend" / "schema" / "base.sql"


def limpiar_ddl(ddl: str) -> str:
    """Hace el CREATE TABLE portable e idempotente: sin AUTO_INCREMENT=N, sin DEFINER, con IF NOT EXISTS."""
    ddl = re.sub(r"\s+AUTO_INCREMENT=\d+", "", ddl)
    ddl = re.sub(r"DEFINER=`[^`]*`@`[^`]*`\s*", "", ddl)
    ddl = re.sub(r"^CREATE TABLE (?!IF NOT EXISTS)", "CREATE TABLE IF NOT EXISTS ", ddl.strip(), count=1)
    return ddl.rstrip(";") + ";"


def ordenar_por_dependencias(ddls: dict) -> list:
    """Tablas referenciadas por FOREIGN KEY primero (orden estable para el resto)."""
    pendientes, orden, hechas = dict(ddls), [], set()
    while pendientes:
        avanzo = False
        for nombre in sorted(pendientes):
            refs = set(re.findall(r"REFERENCES\s+`([^`]+)`", pendientes[nombre])) - {nombre}
            if refs <= (hechas | (refs - set(ddls))):
                orden.append(nombre); hechas.add(nombre); del pendientes[nombre]; avanzo = True
                break
        if not avanzo:                                # ciclo: se emite como esté
            orden.extend(sorted(pendientes)); break
    return orden


def cargar_env(ruta):
    for linea in pathlib.Path(ruta).read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Exporta la estructura de la base a backend/schema/base.sql")
    ap.add_argument("--env", help="archivo .env con DB_*")
    ap.add_argument("--datos", default="", help="tablas cuyos datos también se exportan (separadas por comas)")
    ap.add_argument("--salida", default=str(DESTINO))
    a = ap.parse_args(argv)
    if a.env:
        cargar_env(a.env)
    elif pathlib.Path("backend/.env").exists():
        cargar_env("backend/.env")
    import pymysql
    conn = pymysql.connect(host=os.environ["DB_HOST"], port=int(os.getenv("DB_PORT", 3306)), user=os.environ["DB_USER"],
                           password=os.environ["DB_PASSWORD"], database=os.environ["DB_NAME"], charset="utf8mb4",
                           ssl={"ca": "/etc/ssl/certs/ca-certificates.crt"} if os.getenv("DB_SSL", "0") == "1" else None)
    ddls = {}
    with conn.cursor() as cur:
        cur.execute("SHOW FULL TABLES WHERE Table_type = 'BASE TABLE'")
        for (nombre, _tipo) in cur.fetchall():
            if nombre in EXCLUIR:
                continue
            cur.execute(f"SHOW CREATE TABLE `{nombre}`")
            ddls[nombre] = limpiar_ddl(cur.fetchone()[1])
        partes = ["-- Estructura base de JASS Trace (generada con herramientas/exportar_esquema.py).",
                  "-- Solo se aplica si la base está vacía. No incluye datos de usuarios ni licencias.",
                  "SET FOREIGN_KEY_CHECKS=0;"]
        partes += [ddls[n] for n in ordenar_por_dependencias(ddls)]
        for tabla in [t.strip() for t in a.datos.split(",") if t.strip()]:
            if tabla not in ddls:
                sys.exit(f"La tabla {tabla} no existe.")
            cur.execute(f"SELECT * FROM `{tabla}`")
            cols = [d[0] for d in cur.description]
            for fila in cur.fetchall():
                vals = ", ".join(conn.escape(v) for v in fila)
                partes.append(f"INSERT IGNORE INTO `{tabla}` (" + ", ".join(f"`{c}`" for c in cols) + f") VALUES ({vals});")
        partes.append("SET FOREIGN_KEY_CHECKS=1;")
    destino = pathlib.Path(a.salida)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text("\n\n".join(partes) + "\n", encoding="utf-8")
    print(f"Listo: {len(ddls)} tablas guardadas en {destino}")


if __name__ == "__main__":
    main()
