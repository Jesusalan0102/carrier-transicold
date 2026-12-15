"""
Verificación de seriales. Es lo ÚNICO que necesita instalar un producto de cliente: no firma nada.

    from jass_licensing import verificar, cargar_claves
    claves = cargar_claves(os.environ["LICENSE_PUBLIC_KEYS"])      # "k1:AbC…,k2:DeF…"  (o una sola llave pública)
    lic = verificar(serial, claves, producto="mi-producto")         # lanza LicenciaError si no es auténtico
"""
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple
import json

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .codec import (PREFIJO_V1, PREFIJO_V2, RE_CLAVE, RE_ID, RE_KID, RE_SLUG, b64d, limpiar)
from .errores import LicenciaError

MAX_MODULOS = 64
MAX_LIMITES = 16
MAX_ENTERO = 10 ** 9
MAX_TS = 10 ** 11            # fechas (segundos Unix): hasta el año 5138


@dataclass(frozen=True)
class Licencia:
    version: int
    id: str
    cliente: str
    emitida_ts: int
    vence_ts: int                         # 0 = indefinida
    instalacion: str = ""                 # "" = no está ligada a una instalación
    plan: str = ""
    usuarios_max: int = 0                 # 0 = sin límite
    modulos: Optional[Tuple[str, ...]] = None   # None = sin restricción de módulos
    limites: Dict[str, int] = field(default_factory=dict)
    producto: Optional[str] = None        # solo v2
    kid: Optional[str] = None             # solo v2


def cargar_claves(texto: str) -> Dict[str, str]:
    """
    Acepta "kid:llave,kid2:llave2" o una sola llave pública sin identificador (se guarda con kid "").
    Devuelve {kid: llave_pública_base64}.
    """
    claves = {}
    for parte in (texto or "").replace("\n", ",").split(","):
        parte = parte.strip()
        if not parte:
            continue
        kid, sep, llave = parte.partition(":")
        if not sep:
            kid, llave = "", parte
        kid, llave = kid.strip().lower(), llave.strip()
        if kid and not RE_KID.match(kid):
            raise LicenciaError(f"Identificador de llave no válido: {kid!r}.")
        claves[kid] = llave
    return claves


def _publica(b64: str) -> Ed25519PublicKey:
    try:
        return Ed25519PublicKey.from_public_bytes(b64d(b64))
    except (ValueError, LicenciaError):
        raise LicenciaError("Una de las llaves públicas configuradas no es válida.")


def _firma_valida(llaves, firma: bytes, payload: bytes) -> bool:
    for b64 in llaves:
        try:
            _publica(b64).verify(firma, payload)
            return True
        except InvalidSignature:
            continue
    return False


def _entero(valor, nombre, maximo=MAX_ENTERO) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int) or not 0 <= valor <= maximo:
        raise ValueError(nombre)
    return valor


def _modulos(valor):
    if valor is None:
        return None
    if not isinstance(valor, list) or len(valor) > MAX_MODULOS:
        raise ValueError("módulos")
    out = sorted({str(x).strip().lower() for x in valor})
    if not all(RE_CLAVE.match(m) for m in out):
        raise ValueError("módulos")
    return tuple(out)


def _limites(valor) -> Dict[str, int]:
    if valor in (None, {}):
        return {}
    if not isinstance(valor, dict) or len(valor) > MAX_LIMITES:
        raise ValueError("límites")
    out = {}
    for k, v in valor.items():
        if not RE_CLAVE.match(str(k)):
            raise ValueError("límites")
        out[str(k)] = _entero(v, "límites")
    return out


def _leer_v1(d: dict) -> Licencia:
    if d.get("v") != 1:
        raise ValueError("versión")
    ident = str(d["id"]).lower()
    return Licencia(version=1, id=ident, cliente=str(d["c"]), emitida_ts=int(d.get("iat") or 0),
                    vence_ts=int(d.get("exp") or 0), instalacion=str(d.get("i") or ""),
                    plan=str(d.get("p") or "").strip().lower(),
                    usuarios_max=max(0, int(d.get("u") or 0)), modulos=_modulos(d.get("m")))


def _leer_v2(d: dict) -> Licencia:
    if d.get("v") != 2:
        raise ValueError("versión")
    ident = str(d["id"]).lower()
    producto, kid, cliente = str(d["pr"]), str(d["k"]), str(d["c"])
    if not (RE_ID.match(ident) and RE_SLUG.match(producto) and RE_KID.match(kid) and 1 <= len(cliente) <= 120):
        raise ValueError("campos")
    return Licencia(version=2, id=ident, cliente=cliente, emitida_ts=_entero(d.get("iat", 0), "iat", MAX_TS),
                    vence_ts=_entero(d.get("exp", 0), "exp", MAX_TS), instalacion=str(d.get("i") or ""),
                    plan=str(d.get("pl") or "").strip().lower(), usuarios_max=_entero(d.get("u", 0), "u"),
                    modulos=_modulos(d.get("m")), limites=_limites(d.get("x")), producto=producto, kid=kid)


def verificar(serial: str, claves: Dict[str, str], producto: Optional[str] = None) -> Licencia:
    """
    Comprueba la firma y devuelve la licencia. NO evalúa vigencia (eso lo decide cada producto con `evaluar`).
    `producto`: si se indica, un serial v2 de otro producto se rechaza.
    """
    if not claves:
        raise LicenciaError("El servidor no tiene configurada la clave pública de licencias.")
    partes = limpiar(serial).split(".")
    if len(partes) != 3 or partes[0] not in (PREFIJO_V1, PREFIJO_V2):
        raise LicenciaError("Formato de serial no válido.")
    payload, firma = b64d(partes[1]), b64d(partes[2])

    if partes[0] == PREFIJO_V1:
        if not _firma_valida(list(claves.values()), firma, payload):
            raise LicenciaError("Serial no válido (la firma no coincide).")
        leer = _leer_v1
    else:
        try:
            kid = str(json.loads(payload.decode("utf-8")).get("k", ""))
        except (ValueError, AttributeError, UnicodeDecodeError):
            raise LicenciaError("El contenido del serial está dañado.")
        candidatas = [claves[kid]] if kid in claves else ([claves[""]] if "" in claves else [])
        if not candidatas:
            raise LicenciaError("Este serial fue firmado con una llave que este servidor no conoce.")
        if not _firma_valida(candidatas, firma, payload):
            raise LicenciaError("Serial no válido (la firma no coincide).")
        leer = _leer_v2
    try:
        lic = leer(json.loads(payload.decode("utf-8")))
    except (ValueError, KeyError, TypeError, UnicodeDecodeError):
        raise LicenciaError("El contenido del serial está dañado.")
    if producto and lic.producto and lic.producto != producto:
        raise LicenciaError(f"Este serial es del producto «{lic.producto}», no de «{producto}».")
    return lic
