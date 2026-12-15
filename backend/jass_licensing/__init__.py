"""jass_licensing — licencias firmadas para los productos de JASS Solutions."""
from .codec import PREFIJO_CRL, PREFIJO_V1, PREFIJO_V2
from .crl import ListaRevocadas, verificar_crl
from .errores import LicenciaError
from .estado import Estado, evaluar
from .verificar import Licencia, cargar_claves, verificar

__all__ = ["LicenciaError", "Licencia", "Estado", "ListaRevocadas", "cargar_claves", "verificar",
           "verificar_crl", "evaluar", "PREFIJO_V1", "PREFIJO_V2", "PREFIJO_CRL"]
__version__ = "0.1.0"
# La emisión y la firma (jass_licensing.emitir) NO se importan aquí a propósito: solo las usa el master.
