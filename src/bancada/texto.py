"""Utilitários de texto em PT-BR compartilhados por agentes, guardrails e avaliadores."""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

_RE_REAIS = re.compile(r"R\$\s?(\d{1,3}(?:\.\d{3})*,\d{2}|\d+(?:,\d{2})?)")
_RE_PEDIDO = re.compile(r"\bP-\d{4}\b", re.IGNORECASE)
_RE_PRAZO = re.compile(
    r"\bamanh[aã]\b|\bhoje\b|\bem\s+\d+\s*h(?:oras)?\b|\b\d+\s*(?:a\s*\d+\s*)?dias?\b",
    re.IGNORECASE,
)

CHAVES_MONETARIAS = {"preco", "total", "valor"}


def normalizar(texto: str) -> str:
    """Minúsculas, sem acentos e com espaços colapsados — para comparar textos."""
    sem_acento = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", sem_acento.lower()).strip()


def formatar_brl(valor: Decimal) -> str:
    inteiro, _, centavos = f"{valor:.2f}".partition(".")
    com_milhar = f"{int(inteiro):,}".replace(",", ".")
    return f"R$ {com_milhar},{centavos}"


def valores_em_reais(texto: str) -> set[Decimal]:
    """Extrai valores no formato 'R$ 1.234,56' ou 'R$ 89,90' como Decimal."""
    valores: set[Decimal] = set()
    for bruto in _RE_REAIS.findall(texto):
        try:
            valores.add(Decimal(bruto.replace(".", "").replace(",", ".")).quantize(Decimal("0.01")))
        except InvalidOperation:
            continue
    return valores


def valores_monetarios_em(obj: Any) -> set[Decimal]:
    """Procura recursivamente campos 'preco', 'total' ou 'valor' em dados estruturados."""
    achados: set[Decimal] = set()
    if isinstance(obj, dict):
        for chave, valor in obj.items():
            if chave in CHAVES_MONETARIAS and isinstance(valor, str | int | float):
                try:
                    achados.add(Decimal(str(valor)).quantize(Decimal("0.01")))
                except InvalidOperation:
                    pass
            else:
                achados |= valores_monetarios_em(valor)
    elif isinstance(obj, list | tuple):
        for item in obj:
            achados |= valores_monetarios_em(item)
    return achados


def pedidos_mencionados(texto: str) -> list[str]:
    return [p.upper() for p in _RE_PEDIDO.findall(texto)]


def afirmacoes_de_prazo(texto: str) -> list[str]:
    """Trechos que afirmam prazo ('amanhã', '3 a 5 dias', 'em 2 horas')."""
    return [normalizar(m.group(0)) for m in _RE_PRAZO.finditer(texto)]
