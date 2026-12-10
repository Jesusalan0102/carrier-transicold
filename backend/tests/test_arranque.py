import pytest

from arranque import verificar_secretos

BUENA = "x" * 40


def test_sin_la_variable_no_cambia_nada_para_instalaciones_antiguas():
    verificar_secretos({"SECRET_KEY": "carrier_secret_key_2024_change_in_production"})
    verificar_secretos({})


@pytest.mark.parametrize("clave", ["", "carrier_secret_key_2024_change_in_production", "CHANGEME", "corta", "x" * 31])
def test_con_la_variable_rechaza_claves_inseguras(clave):
    with pytest.raises(RuntimeError, match="SECRET_KEY"):
        verificar_secretos({"JASS_ENFORCE_SECRETS": "1", "SECRET_KEY": clave})


def test_con_la_variable_acepta_una_clave_larga():
    verificar_secretos({"JASS_ENFORCE_SECRETS": "1", "SECRET_KEY": BUENA})
    verificar_secretos({"JASS_ENFORCE_SECRETS": "true", "SECRET_KEY": "x" * 32})


def test_falta_la_clave_con_la_variable_activa():
    with pytest.raises(RuntimeError):
        verificar_secretos({"JASS_ENFORCE_SECRETS": "1"})
