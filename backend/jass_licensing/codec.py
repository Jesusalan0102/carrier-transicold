"""Codificación común: base64 URL sin relleno, JSON canónico y prefijos de formato."""
import base64
import binascii
import json
import re

from .errores import LicenciaError

PREFIJO_V1 = "CTL1"      # formato original (sin producto ni llave en el serial)
PREFIJO_V2 = "JL2"       # formato con producto y llave
PREFIJO_CRL = "JCRL1"    # lista de licencias revocadas, firmada

RE_ID = re.compile(r"^[0-9a-f]{8,32}$")
RE_SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
RE_KID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
RE_CLAVE = re.compile(r"^[a-z][a-z0-9_]{1,30}$")        # módulos, planes y límites


def b64e(datos: bytes) -> str:
    return base64.urlsafe_b64encode(datos).decode("ascii").rstrip("=")


def b64d(texto: str) -> bytes:
    t = (texto or "").strip().replace("+", "-").replace("/", "_")
    t += "=" * (-len(t) % 4)
    try:
        return base64.urlsafe_b64decode(t.encode("ascii"))
    except (binascii.Error, UnicodeEncodeError, ValueError):
        raise LicenciaError("El serial tiene caracteres no válidos.")


def limpiar(serial: str) -> str:
    """Los correos suelen partir el serial en varias líneas: se quitan espacios y saltos."""
    return re.sub(r"\s+", "", serial or "")


def json_canonico(d: dict) -> bytes:
    return json.dumps(d, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode("utf-8")
