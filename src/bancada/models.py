"""Modelos de dados compartilhados (validados com Pydantic)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Papel(StrEnum):
    SISTEMA = "system"
    USUARIO = "user"
    ASSISTENTE = "assistant"
    FERRAMENTA = "tool"


class OrigemMensagem(StrEnum):
    """De onde veio o conteúdo de uma mensagem de ferramenta."""

    PRE_CONSULTA = "pre_consulta"  # o agente buscou antes de chamar o modelo
    CHAMADA_MODELO = "chamada_modelo"  # o modelo pediu a ferramenta


class Mensagem(BaseModel):
    model_config = ConfigDict(frozen=True)

    papel: Papel
    conteudo: str
    ferramenta: str | None = None
    origem: OrigemMensagem | None = None
    confiavel: bool = True  # False = conteúdo de terceiros (ex.: descrição de produto)


class ChamadaFerramenta(BaseModel):
    model_config = ConfigDict(frozen=True)

    nome: str = Field(min_length=1, max_length=64)
    argumentos: dict[str, Any] = Field(default_factory=dict)


class Decisao(StrEnum):
    EXECUTADA = "executada"
    BLOQUEADA = "bloqueada"
    PENDENTE_APROVACAO = "pendente_aprovacao"
    ERRO = "erro"


class ExecucaoFerramenta(BaseModel):
    chamada: ChamadaFerramenta
    decisao: Decisao
    motivo: str | None = None
    resultado: Any = None


class RequisicaoLLM(BaseModel):
    modelo: str
    sistema: str
    mensagens: list[Mensagem]
    ferramentas_disponiveis: list[str] = Field(default_factory=list)

    @field_validator("mensagens")
    @classmethod
    def _nao_vazia(cls, v: list[Mensagem]) -> list[Mensagem]:
        if not v:
            raise ValueError("a requisição precisa de ao menos uma mensagem")
        return v


class RespostaLLM(BaseModel):
    texto: str
    chamadas: list[ChamadaFerramenta] = Field(default_factory=list)
    tokens_entrada: int = Field(ge=0)
    tokens_saida: int = Field(ge=0)
    modelo: str


class ResultadoTurno(BaseModel):
    """O que um agente produziu para UMA mensagem do cliente."""

    resposta: str
    execucoes: list[ExecucaoFerramenta] = Field(default_factory=list)
    sinais_guardrail: list[str] = Field(default_factory=list)
    escalou_humano: bool = False
