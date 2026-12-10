"""
arranque.py — comprobaciones al iniciar para que una instalación nueva no salga insegura.

Se activan con JASS_ENFORCE_SECRETS=1 (la imagen de Docker ya lo trae). En una instalación antigua sin esa
variable no cambia nada. Con ella, la aplicación se niega a arrancar si SECRET_KEY es la de ejemplo o es corta,
porque con una llave conocida cualquiera podría fabricar sesiones de administrador.
"""
import os

SECRETOS_DE_EJEMPLO = {
    "carrier_secret_key_2024_change_in_production",
    "cambia-esto", "changeme", "secret", "",
}
LARGO_MINIMO = 32


def verificar_secretos(entorno=None) -> None:
    env = os.environ if entorno is None else entorno
    if str(env.get("JASS_ENFORCE_SECRETS", "0")).strip().lower() not in ("1", "true", "si", "yes"):
        return
    clave = env.get("SECRET_KEY", "")
    if clave.strip().lower() in SECRETOS_DE_EJEMPLO or len(clave) < LARGO_MINIMO:
        raise RuntimeError(
            "SECRET_KEY no es segura: define una cadena aleatoria de al menos 32 caracteres. "
            "Genérala con:  python -c \"import secrets; print(secrets.token_urlsafe(48))\"")
