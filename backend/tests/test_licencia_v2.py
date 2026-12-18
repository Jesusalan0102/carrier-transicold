"""Seriales JL2 (formato v2 de JASS Master): firma por id de llave, producto, plan, módulos y usuarios."""
import base64
import json
import time

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

import licencia


def _b64(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _pub(priv):
    return _b64(priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


def emitir_v2(priv, **extra):
    p = {"c": "REFRIGERACION TIJUANA", "exp": int(time.time()) + 30 * 86400, "iat": int(time.time()), "id": "7d7220f2",
         "k": "k1", "m": ["asistencia", "inventario", "marca", "schedule", "tickets", "video"],
         "pl": "profesional", "pr": "jass-trace", "u": 30, "v": 2}
    p.update(extra)
    crudo = json.dumps(p, sort_keys=True, separators=(",", ":")).encode()
    return f"JL2.{_b64(crudo)}.{_b64(priv.sign(crudo))}"


@pytest.fixture(autouse=True)
def sin_llaves_incrustadas(monkeypatch):
    """Estas pruebas firman con llaves propias: se apaga la k1 incrustada de producción."""
    monkeypatch.setattr(licencia, "LLAVES_PUBLICAS", {})


@pytest.fixture
def llave(monkeypatch):
    priv = Ed25519PrivateKey.generate()
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", _pub(priv))
    monkeypatch.delenv("LICENSE_PUBLIC_KEYS", raising=False)
    return priv


def test_v2_valido(llave):
    d = licencia.decodificar(emitir_v2(llave))
    assert d["id"] == "7d7220f2" and d["cliente"] == "REFRIGERACION TIJUANA"
    assert d["plan"] == "profesional" and d["usuarios_max"] == 30
    assert "asistencia" in d["modulos"] and "marca_completa" not in d["modulos"]


def test_v2_serial_partido_en_lineas(llave):
    s = emitir_v2(llave)
    assert licencia.decodificar("\n".join(s[i:i + 60] for i in range(0, len(s), 60)))["id"] == "7d7220f2"


def test_v2_firma_incorrecta(llave):
    otra = Ed25519PrivateKey.generate()
    with pytest.raises(licencia.LicenciaError):
        licencia.decodificar(emitir_v2(otra))


def test_v2_llave_por_id(monkeypatch):
    k1, k2 = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    monkeypatch.setenv("LICENSE_PUBLIC_KEYS", f"k1={_pub(k1)},k2={_pub(k2)}")
    monkeypatch.delenv("LICENSE_PUBLIC_KEY", raising=False)
    assert licencia.decodificar(emitir_v2(k2, k="k2"))["id"] == "7d7220f2"
    with pytest.raises(licencia.LicenciaError):
        licencia.decodificar(emitir_v2(k2, k="k1"))


def test_v2_otro_producto(llave):
    with pytest.raises(licencia.LicenciaError, match="otro producto"):
        licencia.decodificar(emitir_v2(llave, pr="otro-sistema"))


def test_v2_version_incorrecta(llave):
    with pytest.raises(licencia.LicenciaError):
        licencia.decodificar(emitir_v2(llave, v=1))


@pytest.mark.parametrize("formato", ["b64url", "b64", "hex", "pem", "der_b64", "pem_una_linea", "comillas"])
def test_formatos_de_llave_publica(monkeypatch, formato):
    priv = Ed25519PrivateKey.generate()
    pub = priv.public_key()
    raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    der = pub.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    valor = {"b64url": _b64(raw), "b64": base64.b64encode(raw).decode(), "hex": raw.hex(), "pem": pem,
             "der_b64": base64.b64encode(der).decode(), "pem_una_linea": pem.strip().replace("\n", "\\n"),
             "comillas": '"' + _b64(raw) + '"'}[formato]
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", valor)
    monkeypatch.delenv("LICENSE_PUBLIC_KEYS", raising=False)
    assert licencia.decodificar(emitir_v2(priv))["id"] == "7d7220f2"


def test_llave_basura(monkeypatch):
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", "esto-no-es-una-llave")
    with pytest.raises(licencia.LicenciaError, match="no es válida"):
        licencia.decodificar(emitir_v2(Ed25519PrivateKey.generate()))


def test_llave_incrustada_tiene_prioridad_sobre_variable_rota(monkeypatch):
    priv = Ed25519PrivateKey.generate()
    monkeypatch.setitem(licencia.LLAVES_PUBLICAS, "k1", _pub(priv))
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", "valor-roto")
    monkeypatch.delenv("LICENSE_PUBLIC_KEYS", raising=False)
    assert licencia.decodificar(emitir_v2(priv))["id"] == "7d7220f2"


def test_llave_k1_incrustada_es_valida(monkeypatch):
    monkeypatch.undo()
    assert licencia._leer_clave(licencia.LLAVES_PUBLICAS["k1"]) is not None
