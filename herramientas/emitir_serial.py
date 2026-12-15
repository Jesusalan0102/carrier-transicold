#!/usr/bin/env python3
"""
emitir_serial.py — genera las llaves de licencias y emite seriales firmados para tus clientes.

NOTA: para varios productos y clientes usa el JASS Master (jass-master), que emite el formato v2. Esta herramienta emite el
formato v1 y se conserva para no romper nada mientras migras.

⚠ La llave PRIVADA es lo que te permite vender. Guárdala fuera del repositorio y respáldala en dos lugares:
si la pierdes no podrás emitir ni renovar licencias; si se filtra, cualquiera podrá fabricarlas.

Uso
  1) Una sola vez, crear el par de llaves:
       python herramientas/emitir_serial.py init --salida ~/.jass/licencias.key
     Imprime la llave PÚBLICA: ponla en LICENSE_PUBLIC_KEY de cada instalación.
     (Si ya tienes un par en uso, NO ejecutes init: usa tu llave privada actual con --clave.)

  2) Emitir un serial:
       python herramientas/emitir_serial.py emitir --clave ~/.jass/licencias.key \
           --cliente "Taller Ejemplo" --plan profesional --usuarios 30 --dias 365
     Opciones útiles:
       --instalacion ID     liga el serial a UNA instalación (el "ID de instalación" que muestra /activar)
       --modulos a,b,c      lista explícita de módulos (anula al plan); ver licencia.MODULOS
       --dias 0             licencia indefinida
     La llave también puede venir de la variable de entorno LICENSE_PRIVATE_KEY.

  3) Ver qué trae un serial:
       python herramientas/emitir_serial.py ver SERIAL --publica LLAVE_PUBLICA
"""
import argparse
import base64
import json
import os
import secrets
import stat
import sys
import time
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

PREFIJO = "CTL1"
PLANES = {"esencial", "profesional", "empresarial"}


def b64(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).decode().rstrip("=")


def b64d(texto: str) -> bytes:
    t = texto.strip().replace("+", "-").replace("/", "_")
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))


def clave_publica_b64(priv: Ed25519PrivateKey) -> str:
    return b64(priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def cargar_privada(ruta: str = None) -> Ed25519PrivateKey:
    crudo = os.getenv("LICENSE_PRIVATE_KEY", "").strip()
    if ruta:
        crudo = Path(ruta).expanduser().read_text().strip()
    if not crudo:
        sys.exit("Falta la llave privada: usa --clave ARCHIVO o la variable LICENSE_PRIVATE_KEY.")
    return Ed25519PrivateKey.from_private_bytes(b64d(crudo))


def construir_serial(priv, cliente, dias=365, plan="", usuarios=0, modulos=None, instalacion="", ahora=None):
    ahora = int(time.time()) if ahora is None else int(ahora)
    if plan and plan not in PLANES:
        raise ValueError(f"Plan desconocido «{plan}». Usa: {', '.join(sorted(PLANES))}.")
    p = {"v": 1, "id": secrets.token_hex(4), "c": cliente, "iat": ahora,
         "exp": ahora + int(dias) * 86400 if dias else 0}
    if instalacion:
        p["i"] = instalacion
    if plan:
        p["p"] = plan
    if usuarios:
        p["u"] = int(usuarios)
    if modulos is not None:
        p["m"] = sorted({m.strip().lower() for m in modulos if m.strip()})
    crudo = json.dumps(p, separators=(",", ":"), ensure_ascii=False).encode()
    return f"{PREFIJO}.{b64(crudo)}.{b64(priv.sign(crudo))}", p


def cmd_init(a):
    destino = Path(a.salida).expanduser()
    if destino.exists():
        sys.exit(f"{destino} ya existe. No lo sobrescribo: si es tu llave en uso, úsala con --clave.")
    destino.parent.mkdir(parents=True, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    destino.write_text(b64(priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                               serialization.NoEncryption())) + "\n")
    destino.chmod(stat.S_IRUSR | stat.S_IWUSR)
    print(f"Llave privada guardada en {destino} (respáldala y NO la subas a git).")
    print(f"LICENSE_PUBLIC_KEY={clave_publica_b64(priv)}")


def cmd_emitir(a):
    priv = cargar_privada(a.clave)
    modulos = a.modulos.split(",") if a.modulos is not None else None
    serial, p = construir_serial(priv, a.cliente, a.dias, a.plan or "", a.usuarios, modulos, a.instalacion or "")
    vence = time.strftime("%Y-%m-%d", time.gmtime(p["exp"])) if p["exp"] else "indefinida"
    print(f"Licencia {p['id']} · {a.cliente} · plan {a.plan or 'sin plan'} · "
          f"usuarios {a.usuarios or 'sin límite'} · vence {vence}", file=sys.stderr)
    print(serial)


def cmd_ver(a):
    partes = "".join(a.serial.split()).split(".")
    if len(partes) != 3 or partes[0] != PREFIJO:
        sys.exit("Formato de serial no válido.")
    payload = b64d(partes[1])
    if a.publica:
        try:
            Ed25519PublicKey.from_public_bytes(b64d(a.publica)).verify(b64d(partes[2]), payload)
            print("Firma: válida")
        except InvalidSignature:
            print("Firma: NO coincide con esa llave pública")
    print(json.dumps(json.loads(payload), indent=2, ensure_ascii=False))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Llaves y seriales de licencia")
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("init", help="crea el par de llaves")
    i.add_argument("--salida", required=True)
    e = sub.add_parser("emitir", help="emite un serial")
    e.add_argument("--clave", help="archivo con la llave privada")
    e.add_argument("--cliente", required=True)
    e.add_argument("--plan", choices=sorted(PLANES))
    e.add_argument("--usuarios", type=int, default=0, help="máximo de usuarios (0 = sin límite)")
    e.add_argument("--modulos", help="lista separada por comas; anula al plan")
    e.add_argument("--dias", type=int, default=365, help="vigencia en días (0 = indefinida)")
    e.add_argument("--instalacion", help="ID de instalación a la que se liga")
    v = sub.add_parser("ver", help="muestra el contenido de un serial")
    v.add_argument("serial")
    v.add_argument("--publica", help="llave pública para comprobar la firma")
    a = ap.parse_args(argv)
    {"init": cmd_init, "emitir": cmd_emitir, "ver": cmd_ver}[a.cmd](a)


if __name__ == "__main__":
    main()
