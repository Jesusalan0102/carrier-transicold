"""Reglas de vigencia reutilizables por cualquier producto (revocación, instalación, vencimiento y gracia)."""
import math
import time
from dataclasses import dataclass
from typing import Iterable, Optional

from .verificar import Licencia


@dataclass(frozen=True)
class Estado:
    codigo: str            # activa | en_gracia | vencida | revocada | otra_instalacion
    permitido: bool
    mensaje: str
    dias_restantes: Optional[int] = None


def evaluar(lic: Licencia, instancia_local: str = "", gracia_dias: int = 7,
            revocadas: Iterable[str] = (), ahora: Optional[float] = None) -> Estado:
    ahora = time.time() if ahora is None else ahora
    if lic.id in {r.lower() for r in revocadas}:
        return Estado("revocada", False, "Esta licencia fue revocada. Contacta a tu proveedor.")
    if lic.instalacion and lic.instalacion != instancia_local:
        return Estado("otra_instalacion", False, "Este serial pertenece a otra instalación.")
    if not lic.vence_ts:
        return Estado("activa", True, "Licencia indefinida.")
    if ahora <= lic.vence_ts:
        dias = math.ceil((lic.vence_ts - ahora) / 86400)
        return Estado("activa", True, f"Licencia vigente ({dias} día(s) restantes).", dias)
    fin_gracia = lic.vence_ts + gracia_dias * 86400
    if ahora <= fin_gracia:
        restantes = math.ceil((fin_gracia - ahora) / 86400)
        return Estado("en_gracia", True, f"La licencia venció. Quedan {restantes} día(s) de gracia.", 0)
    return Estado("vencida", False, "La licencia venció. Ingresa un serial vigente para continuar.", 0)
