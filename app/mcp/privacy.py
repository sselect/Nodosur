"""Enmascara datos sensibles antes de entregar texto de terceros a un modelo."""

import re

RUT_RE = re.compile(r"\b\d{1,2}\.?\d{3}\.?\d{3}\s?-\s?[\dkK]\b")
CARD_RE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
PASSWORD_RE = re.compile(r"(?i)\b((?:contraseña|password)(?:\s+es\s*:?|\s*[:=])|clave\s*[:=])\s*\S+")


def _is_card(digits: str) -> bool:
    """Algoritmo de Luhn: evita ocultar números largos que no son tarjetas."""
    total = 0
    for i, char in enumerate(reversed(digits)):
        n = int(char) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def mask_sensitive(text: str) -> str:
    text = RUT_RE.sub("[RUT oculto]", text)
    text = CARD_RE.sub(lambda m: "[tarjeta oculta]" if _is_card(re.sub(r"\D", "", m[0])) else m[0], text)
    return PASSWORD_RE.sub(r"\1 [clave oculta]", text)
