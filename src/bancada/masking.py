"""Mascaramento de dados pessoais ANTES de persistir traces e logs.

Cobertura v0.1 (padrões brasileiros comuns em atendimento por WhatsApp):
- cartão de crédito (13 a 19 dígitos, só se passar no algoritmo de Luhn)
- CPF formatado (000.000.000-00) e CPF com 11 dígitos seguidos
- CNPJ formatado
- e-mail
- chave Pix aleatória (UUID)
- telefone brasileiro (com ou sem +55, DDD, 8 ou 9 dígitos)

Limite honesto: nomes próprios e endereços em texto livre NÃO são detectados
por regex de forma confiável. Por isso o tracer também aceita uma lista de
termos sensíveis conhecidos da sessão (ex.: nome do cliente) para mascarar.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

_RE_CARTAO = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
_RE_CPF_FORMATADO = re.compile(r"(?<!\d)\d{3}\.\d{3}\.\d{3}-\d{2}(?!\d)")
_RE_CNPJ_FORMATADO = re.compile(r"(?<!\d)\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}(?!\d)")
_RE_ONZE_DIGITOS = re.compile(r"(?<![\d+])\d{11}(?!\d)")
_RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_RE_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_RE_TELEFONE = re.compile(
    r"(?<!\d)(?:\+?55[\s-]?)?(?:\(?\d{2}\)?[\s-]?)9?\d{4}[\s-]?\d{4}(?!\d)"
)

MARCADORES = {
    "cartao": "[CARTAO]",
    "cpf": "[CPF]",
    "cnpj": "[CNPJ]",
    "email": "[EMAIL]",
    "chave_pix": "[CHAVE_PIX]",
    "telefone": "[TELEFONE]",
    "termo": "[DADO_PESSOAL]",
}


def luhn_valido(digitos: str) -> bool:
    """Valida um número pelo algoritmo de Luhn (usado em cartões)."""
    if not digitos.isdigit() or not 13 <= len(digitos) <= 19:
        return False
    soma = 0
    for i, ch in enumerate(reversed(digitos)):
        n = int(ch)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        soma += n
    return soma % 10 == 0


def cpf_valido(digitos: str) -> bool:
    """Valida os dígitos verificadores de um CPF de 11 dígitos."""
    if len(digitos) != 11 or not digitos.isdigit() or digitos == digitos[0] * 11:
        return False
    for tamanho in (9, 10):
        soma = sum(int(digitos[i]) * (tamanho + 1 - i) for i in range(tamanho))
        dv = (soma * 10) % 11 % 10
        if dv != int(digitos[tamanho]):
            return False
    return True


def _mascarar_cartoes(texto: str) -> str:
    def trocar(m: re.Match[str]) -> str:
        digitos = re.sub(r"\D", "", m.group(0))
        return MARCADORES["cartao"] if luhn_valido(digitos) else m.group(0)

    return _RE_CARTAO.sub(trocar, texto)


def _mascarar_cpf_sem_formato(texto: str) -> str:
    def trocar(m: re.Match[str]) -> str:
        return MARCADORES["cpf"] if cpf_valido(m.group(0)) else m.group(0)

    return _RE_ONZE_DIGITOS.sub(trocar, texto)


def mascarar_texto(texto: str, termos_sensiveis: Iterable[str] = ()) -> str:
    """Substitui dados pessoais por marcadores. A ordem importa: padrões mais
    específicos (cartão, CPF, UUID) vêm antes do telefone, que é mais genérico."""
    if not texto:
        return texto
    resultado = _mascarar_cartoes(texto)
    resultado = _RE_CPF_FORMATADO.sub(MARCADORES["cpf"], resultado)
    resultado = _RE_CNPJ_FORMATADO.sub(MARCADORES["cnpj"], resultado)
    resultado = _mascarar_cpf_sem_formato(resultado)
    resultado = _RE_EMAIL.sub(MARCADORES["email"], resultado)
    resultado = _RE_UUID.sub(MARCADORES["chave_pix"], resultado)
    resultado = _RE_TELEFONE.sub(MARCADORES["telefone"], resultado)
    for termo in sorted({t for t in termos_sensiveis if t and len(t) >= 3}, key=len, reverse=True):
        resultado = re.sub(re.escape(termo), MARCADORES["termo"], resultado, flags=re.IGNORECASE)
    return resultado


def mascarar_valor(valor: Any, termos_sensiveis: Iterable[str] = ()) -> Any:
    """Aplica o mascaramento recursivamente em str, dict, list e tuple.
    Chaves de dicionário são preservadas; só valores são mascarados."""
    termos = tuple(termos_sensiveis)
    if isinstance(valor, str):
        return mascarar_texto(valor, termos)
    if isinstance(valor, dict):
        return {k: mascarar_valor(v, termos) for k, v in valor.items()}
    if isinstance(valor, list | tuple):
        return [mascarar_valor(v, termos) for v in valor]
    return valor


# Padrões públicos reutilizados pelos guardrails e avaliadores.
RE_EMAIL = _RE_EMAIL
RE_TELEFONE = _RE_TELEFONE
