"""
Respaldo de fotos y videos corrido desde TU computadora: no gasta envíos de Render.

  1) pip install requests PyMySQL DBUtils python-dotenv tzdata
  2) Crea backend/.env con DB_HOST, DB_PORT, DB_USER, DB_PASSWORD, DB_NAME,
     MS_CLIENT_ID_PERSONAL, MS_CLIENT_SECRET_PERSONAL y MS_REFRESH_TOKEN (los mismos de Render).
     No lo subas a GitHub.
  3) python respaldo_desde_pc.py              (simulación, no cambia nada)
     python respaldo_desde_pc.py --aplicar    (ordena y sube)

No lo dejes corriendo a las 2:00 a.m., cuando corre el respaldo del servidor.
"""
import os
import sys
import threading
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).with_name(".env"))
os.environ["RESPALDO_MAX_MB_MES"] = "0"          # desde tu PC no hay límite

import db                                        # noqa: E402
import respaldo_evidencias as rev                # noqa: E402


def main() -> None:
    aplicar = "--aplicar" in sys.argv
    db.init_db()
    avance: dict = {}
    fin = threading.Event()

    def mostrar():
        while not fin.wait(30):
            print(f"  {avance.get('filas_procesadas', 0)} de {avance.get('total_filas', '?')} · "
                  f"movidos {avance.get('movidos', 0)} · subidos {avance.get('subidos', 0)}", flush=True)

    print("Revisando OneDrive, tarda varios minutos...", flush=True)
    threading.Thread(target=mostrar, daemon=True).start()
    r = rev.respaldar_evidencias(aplicar=aplicar, presupuesto_seg=24 * 3600, avance=avance)
    fin.set()
    for clave, valor in r.items():
        print(f"{clave}: {valor}")


if __name__ == "__main__":
    main()
