"""Lista de licencias revocadas, firmada con la misma llave del producto (el master la publica, los productos la verifican)."""
import json
import time
from dataclasses import dataclass
from typing import Dict, Iterable, Optional

from .codec import PREFIJO_CRL, b64d, b64e, json_canonico, limpiar
from .errores import LicenciaError
from .verificar import _firma_valida


@dataclass(frozen=True)
class ListaRevocadas:
    producto: str
    kid: str
    emitida_ts: int
    siguiente_ts: int          # a partir de aquí conviene volver a descargarla
    revocadas: frozenset


def verificar_crl(texto: str, claves: Dict[str, str], producto: Optional[str] = None) -> ListaRevocadas:
    partes = limpiar(texto).split(".")
    if len(partes) != 3 or partes[0] != PREFIJO_CRL:
        raise LicenciaError("Formato de lista de revocadas no válido.")
    payload, firma = b64d(partes[1]), b64d(partes[2])
    try:
        d = json.loads(payload.decode("utf-8"))
        kid = str(d["k"])
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise LicenciaError("La lista de revocadas está dañada.")
    candidatas = [claves[kid]] if kid in claves else ([claves[""]] if "" in claves else [])
    if not candidatas or not _firma_valida(candidatas, firma, payload):
        raise LicenciaError("La lista de revocadas no tiene una firma válida.")
    try:
        if d.get("v") != 1 or not isinstance(d["rev"], list):
            raise ValueError("estructura")
        crl = ListaRevocadas(str(d["pr"]), kid, int(d["iat"]), int(d["sig"]),
                             frozenset(str(x).lower() for x in d["rev"]))
    except (ValueError, KeyError, TypeError):
        raise LicenciaError("La lista de revocadas está dañada.")
    if producto and crl.producto != producto:
        raise LicenciaError("La lista de revocadas es de otro producto.")
    return crl
