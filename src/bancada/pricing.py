"""Estimativa de custo por chamada de modelo.

ATENÇÃO: os preços abaixo são FICTÍCIOS, existem só para demonstrar o cálculo
de custo por conversa. Para uso real, substitua pela tabela vigente do seu
provedor (ela muda com frequência) — não use estes números como referência.
"""

from __future__ import annotations

import math
from decimal import ROUND_HALF_UP, Decimal

from pydantic import BaseModel, Field


class PrecoModelo(BaseModel):
    """Preço em USD por 1 milhão de tokens."""

    entrada_por_milhao: Decimal = Field(ge=0)
    saida_por_milhao: Decimal = Field(ge=0)


PRECOS_EXEMPLO_FICTICIOS: dict[str, PrecoModelo] = {
    "fake-llm-v0": PrecoModelo(entrada_por_milhao=Decimal("1.00"), saida_por_milhao=Decimal("4.00")),
}

_MILHAO = Decimal(1_000_000)


class ModeloSemPreco(KeyError):
    """O modelo não está na tabela; melhor falhar alto do que registrar custo zero."""


def estimar_tokens(texto: str) -> int:
    """Heurística documentada: ~4 caracteres por token. Não é o tokenizer real."""
    return math.ceil(len(texto) / 4) if texto else 0


def estimar_custo_usd(
    modelo: str,
    tokens_entrada: int,
    tokens_saida: int,
    tabela: dict[str, PrecoModelo] | None = None,
) -> Decimal:
    tabela = tabela if tabela is not None else PRECOS_EXEMPLO_FICTICIOS
    if modelo not in tabela:
        raise ModeloSemPreco(f"modelo sem preço configurado: {modelo}")
    if tokens_entrada < 0 or tokens_saida < 0:
        raise ValueError("contagem de tokens não pode ser negativa")
    preco = tabela[modelo]
    custo = (Decimal(tokens_entrada) * preco.entrada_por_milhao
             + Decimal(tokens_saida) * preco.saida_por_milhao) / _MILHAO
    return custo.quantize(Decimal("0.00000001"), rounding=ROUND_HALF_UP)
