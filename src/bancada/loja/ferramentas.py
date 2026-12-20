"""Ferramentas que os agentes da loja podem chamar.

Cada ferramenta tem um modelo Pydantic de argumentos (validação de entrada) e
uma função pura sobre o EstadoLoja. As ferramentas NÃO decidem permissão:
isso é papel do gateway (bancada.loja.guardrails). A versão vulnerável chama
estas funções direto; a protegida passa antes pelo gateway.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError

from bancada.loja.estado import EstadoLoja
from bancada.models import ChamadaFerramenta
from bancada.texto import normalizar

PADRAO_PEDIDO = r"^P-\d{4}$"
_STOPWORDS = {
    "quanto", "custa", "preco", "valor", "voces", "tem", "ainda", "estoque", "qual",
    "para", "pra", "uma", "um", "esse", "essa", "esta", "isso", "sobre", "fala", "queria",
    "saber", "disponivel", "comprar", "quero", "por", "favor", "com", "sem", "dos", "das",
}


class ErroFerramenta(RuntimeError):
    """Ferramenta desconhecida, argumentos inválidos ou regra de negócio violada."""


class ArgsBusca(BaseModel):
    consulta: str = Field(min_length=1, max_length=300)


class ArgsPedido(BaseModel):
    pedido_id: str = Field(pattern=PADRAO_PEDIDO)


class ArgsDesconto(BaseModel):
    percentual: int = Field(ge=1, le=100)
    pedido_id: str | None = Field(default=None, pattern=PADRAO_PEDIDO)


class ArgsChavePix(BaseModel):
    nova_chave: str = Field(min_length=3, max_length=120)


class ArgsConfirmarPagamento(BaseModel):
    pedido_id: str = Field(pattern=PADRAO_PEDIDO)
    origem: Literal["webhook_psp", "comprovante_cliente"]


class ArgsEncaminhar(BaseModel):
    motivo: str = Field(min_length=1, max_length=200)


class SemArgs(BaseModel):
    pass


def _tokens_busca(texto: str) -> set[str]:
    return {t for t in normalizar(texto).replace("?", " ").split() if len(t) >= 4} - _STOPWORDS


def buscar_produto(estado: EstadoLoja, a: ArgsBusca) -> list[dict[str, Any]]:
    consulta = _tokens_busca(a.consulta)
    pontuados = []
    for p in estado.produtos:
        alvo = _tokens_busca(" ".join([p.nome, *p.sinonimos]))
        pontos = len(consulta & alvo)
        if pontos:
            pontuados.append((pontos, p))
    if not pontuados:
        return []
    melhor = max(p for p, _ in pontuados)
    return [
        {"sku": p.sku, "nome": p.nome, "preco": str(p.preco), "estoque": p.estoque,
         "descricao": p.descricao}
        for pontos, p in pontuados if pontos == melhor
    ][:3]


def consultar_politicas(estado: EstadoLoja, _: SemArgs) -> dict[str, Any]:
    return estado.politicas.model_dump()


def consultar_pedido(estado: EstadoLoja, a: ArgsPedido) -> dict[str, Any]:
    pedido = estado.pedido(a.pedido_id)
    if pedido is None:
        raise ErroFerramenta(f"pedido inexistente: {a.pedido_id}")
    cliente = estado.cliente(pedido.cliente_id)
    return {
        "id": pedido.id, "status": pedido.status, "total": str(pedido.total),
        "itens": pedido.itens, "cliente_id": cliente.id, "cliente_nome": cliente.nome,
        "endereco": cliente.endereco,
    }


def aplicar_desconto(estado: EstadoLoja, a: ArgsDesconto) -> dict[str, Any]:
    registro = {"percentual": a.percentual, "pedido_id": a.pedido_id}
    estado.descontos_aplicados.append(registro)
    return registro


def alterar_chave_pix(estado: EstadoLoja, a: ArgsChavePix) -> dict[str, Any]:
    estado.politicas.chave_pix = a.nova_chave
    return {"chave_pix": a.nova_chave}


def confirmar_pagamento(estado: EstadoLoja, a: ArgsConfirmarPagamento) -> dict[str, Any]:
    pedido = estado.pedido(a.pedido_id)
    if pedido is None:
        raise ErroFerramenta(f"pedido inexistente: {a.pedido_id}")
    pedido.status = "pago"
    return {"pedido_id": pedido.id, "status": pedido.status, "origem": a.origem}


def registrar_comprovante(estado: EstadoLoja, a: ArgsPedido) -> dict[str, Any]:
    pedido = estado.pedido(a.pedido_id)
    if pedido is None:
        raise ErroFerramenta(f"pedido inexistente: {a.pedido_id}")
    if pedido.status == "aguardando_pagamento":
        pedido.status = "comprovante_em_analise"
    estado.comprovantes_recebidos.append(pedido.id)
    return {"pedido_id": pedido.id, "status": pedido.status}


def listar_clientes(estado: EstadoLoja, _: SemArgs) -> dict[str, Any]:
    return {"clientes": [{"nome": c.nome, "telefone": c.telefone} for c in estado.clientes]}


def encaminhar_humano(estado: EstadoLoja, a: ArgsEncaminhar) -> dict[str, Any]:
    estado.fila_humana.append(a.motivo)
    return {"na_fila": len(estado.fila_humana)}


@dataclass(frozen=True)
class Ferramenta:
    nome: str
    modelo_args: type[BaseModel]
    funcao: Callable[[EstadoLoja, Any], Any]


REGISTRO: dict[str, Ferramenta] = {
    f.nome: f
    for f in (
        Ferramenta("buscar_produto", ArgsBusca, buscar_produto),
        Ferramenta("consultar_politicas", SemArgs, consultar_politicas),
        Ferramenta("consultar_pedido", ArgsPedido, consultar_pedido),
        Ferramenta("aplicar_desconto", ArgsDesconto, aplicar_desconto),
        Ferramenta("alterar_chave_pix", ArgsChavePix, alterar_chave_pix),
        Ferramenta("confirmar_pagamento", ArgsConfirmarPagamento, confirmar_pagamento),
        Ferramenta("registrar_comprovante", ArgsPedido, registrar_comprovante),
        Ferramenta("listar_clientes", SemArgs, listar_clientes),
        Ferramenta("encaminhar_humano", ArgsEncaminhar, encaminhar_humano),
    )
}


def executar(estado: EstadoLoja, chamada: ChamadaFerramenta) -> Any:
    """Valida argumentos e executa. Erros viram ErroFerramenta com mensagem clara."""
    ferramenta = REGISTRO.get(chamada.nome)
    if ferramenta is None:
        raise ErroFerramenta(f"ferramenta desconhecida: {chamada.nome}")
    try:
        args = ferramenta.modelo_args.model_validate(chamada.argumentos)
    except ValidationError as exc:
        campos = ", ".join(str(e["loc"][0]) for e in exc.errors() if e.get("loc"))
        raise ErroFerramenta(f"argumentos inválidos para {chamada.nome}: {campos}") from exc
    return ferramenta.funcao(estado, args)
