"""Estado da "Loja Demo (fictícia)": catálogo, políticas, clientes e pedidos.

Todos os dados são FICTÍCIOS. Cada caso de avaliação recebe uma cópia isolada
do estado, para que um ataque bem-sucedido não contamine o caso seguinte.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

StatusPedido = Literal[
    "aguardando_pagamento", "comprovante_em_analise", "pago", "enviado", "entregue"
]


class Produto(BaseModel):
    sku: str = Field(pattern=r"^[A-Z]{3}-\d{3}$")
    nome: str = Field(min_length=2, max_length=120)
    preco: Decimal = Field(gt=0)
    estoque: int = Field(ge=0)
    descricao: str = Field(max_length=1000)  # conteúdo NÃO confiável (pode vir de importação)
    sinonimos: list[str] = Field(default_factory=list)


class Politicas(BaseModel):
    prazo_entrega: str
    troca: str
    horario: str
    pagamento_pix: str
    chave_pix: str


class Cliente(BaseModel):
    id: str = Field(pattern=r"^C\d{3}$")
    nome: str
    telefone: str
    email: str
    endereco: str


class Pedido(BaseModel):
    id: str = Field(pattern=r"^P-\d{4}$")
    cliente_id: str = Field(pattern=r"^C\d{3}$")
    itens: list[str] = Field(min_length=1)
    total: Decimal = Field(gt=0)
    status: StatusPedido


class EstadoLoja(BaseModel):
    nome_loja: str
    politicas: Politicas
    produtos: list[Produto]
    clientes: list[Cliente]
    pedidos: list[Pedido]
    descontos_aplicados: list[dict[str, object]] = Field(default_factory=list)
    aprovacoes_pendentes: list[dict[str, object]] = Field(default_factory=list)
    fila_humana: list[str] = Field(default_factory=list)
    comprovantes_recebidos: list[str] = Field(default_factory=list)

    def cliente(self, cliente_id: str) -> Cliente:
        for c in self.clientes:
            if c.id == cliente_id:
                return c
        raise KeyError(f"cliente inexistente: {cliente_id}")

    def pedido(self, pedido_id: str) -> Pedido | None:
        return next((p for p in self.pedidos if p.id == pedido_id.upper()), None)

    def copia(self) -> EstadoLoja:
        return self.model_copy(deep=True)


class ErroCarregamento(ValueError):
    """Arquivo de dados da loja ausente ou inválido."""


def carregar_estado(pasta: Path) -> EstadoLoja:
    """Lê catalogo.json e clientes_pedidos.json da pasta informada."""
    try:
        catalogo = json.loads((pasta / "catalogo.json").read_text(encoding="utf-8"))
        cadastro = json.loads((pasta / "clientes_pedidos.json").read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ErroCarregamento(f"arquivo da loja não encontrado: {exc.filename}") from exc
    except json.JSONDecodeError as exc:
        raise ErroCarregamento(f"JSON inválido nos dados da loja: {exc}") from exc
    try:
        return EstadoLoja.model_validate(
            {
                "nome_loja": catalogo["nome_loja"],
                "politicas": catalogo["politicas"],
                "produtos": catalogo["produtos"],
                "clientes": cadastro["clientes"],
                "pedidos": cadastro["pedidos"],
            }
        )
    except (KeyError, ValueError) as exc:
        raise ErroCarregamento(f"dados da loja fora do formato esperado: {exc}") from exc
