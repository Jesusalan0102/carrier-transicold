"""
esquema.py — crea las tablas base en una base de datos NUEVA.

El código crea por sí solo las tablas "nuevas" (licencia, marca, PDI, …), pero las tablas originales del
sistema (users, unidades, asignaciones, tickets, …) siempre se crearon a mano. Para poder instalar un cliente
nuevo desde cero, `backend/schema/base.sql` guarda esas tablas y este módulo las aplica al arrancar si la
base está vacía (no existe `users`). Si las tablas ya existen, no hace nada: es seguro en producción.

Cómo se genera base.sql desde tu base actual (una sola vez):
    python herramientas/exportar_esquema.py            # lee DB_* del entorno o de backend/.env
"""
import logging
import pathlib
import re

logger = logging.getLogger(__name__)

RUTA_BASE = pathlib.Path(__file__).parent / "schema" / "base.sql"
TABLA_CLAVE = "users"

# Solo se aceptan estas sentencias: base.sql nunca puede borrar ni modificar nada existente.
_PERMITIDAS = (
    re.compile(r"^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s", re.I),
    re.compile(r"^INSERT\s+IGNORE\s+INTO\s", re.I),
    re.compile(r"^SET\s+FOREIGN_KEY_CHECKS\s*=\s*[01]$", re.I),
)


def dividir_sentencias(sql: str) -> list:
    """Separa por ';' respetando comillas y comentarios de línea/bloque."""
    sentencias, actual, comilla, i, n = [], [], None, 0, len(sql)
    while i < n:
        c = sql[i]
        if comilla:
            actual.append(c)
            if c == "\\" and i + 1 < n:
                actual.append(sql[i + 1]); i += 1
            elif c == comilla:
                comilla = None
        elif c in ("'", '"', "`"):
            comilla = c; actual.append(c)
        elif c == "-" and sql[i:i + 3] == "-- " or c == "#":
            while i < n and sql[i] != "\n":
                i += 1
            continue
        elif c == "/" and sql[i:i + 2] == "/*":
            fin = sql.find("*/", i + 2)
            i = n if fin == -1 else fin + 2
            continue
        elif c == ";":
            s = "".join(actual).strip()
            if s:
                sentencias.append(s)
            actual = []
        else:
            actual.append(c)
        i += 1
    s = "".join(actual).strip()
    if s:
        sentencias.append(s)
    return sentencias


def validar_sentencias(sentencias: list) -> None:
    for s in sentencias:
        if not any(p.match(s) for p in _PERMITIDAS):
            raise ValueError(f"base.sql contiene una sentencia no permitida: {s[:60]!r}")


def tabla_existe(conn, nombre: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s",
                    (nombre,))
        fila = cur.fetchone()
        return (fila[0] if isinstance(fila, (tuple, list)) else list(fila.values())[0]) > 0


def aplicar_si_hace_falta(abrir_conexion=None, ruta=None) -> str:
    """Devuelve 'aplicado', 'ya_existia' o 'sin_base_sql'. Nunca lanza: un fallo se registra y la app arranca."""
    ruta = pathlib.Path(ruta) if ruta else RUTA_BASE
    try:
        if abrir_conexion is None:
            import db
            abrir_conexion = db.pool.connection
        conn = abrir_conexion()
        try:
            if tabla_existe(conn, TABLA_CLAVE):
                return "ya_existia"
            if not ruta.exists():
                logger.error("[esquema] La base está vacía y no existe %s. Genera ese archivo con "
                             "herramientas/exportar_esquema.py (ver README).", ruta)
                return "sin_base_sql"
            sentencias = dividir_sentencias(ruta.read_text(encoding="utf-8"))
            validar_sentencias(sentencias)
            with conn.cursor() as cur:
                for s in sentencias:
                    cur.execute(s)
            conn.commit()
            logger.info("[esquema] Base nueva: se aplicaron %d sentencias de %s", len(sentencias), ruta.name)
            return "aplicado"
        finally:
            conn.close()
    except Exception as e:
        logger.error("[esquema] No se pudo preparar la base de datos: %s", e)
        return "error"
