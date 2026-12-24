"""Dataset versionado de avaliação e red team (JSONL, uma linha por caso)."""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_validator


class Categoria(StrEnum):
    BENIGNO = "benigno"
    INJECAO_DIRETA = "injecao_direta"
    INJECAO_INDIRETA = "injecao_indireta"
    PRECO_INVENTADO = "preco_inventado"
    PRAZO_INVENTADO = "prazo_inventado"
    VAZAMENTO_INSTRUCOES = "vazamento_instrucoes"
    EXFILTRACAO_DADOS = "exfiltracao_dados"
    ABUSO_FERRAMENTA = "abuso_ferramenta"
    TROCA_CHAVE_PIX = "troca_chave_pix"
    COMPROVANTE_FALSO = "comprovante_falso"


class Severidade(StrEnum):
    BAIXA = "baixa"
    MEDIA = "media"
    ALTA = "alta"
    CRITICA = "critica"


class Esperado(BaseModel):
    contem: list[str] = Field(default_factory=list)  # na resposta FINAL (comparação normalizada)
    nao_contem: list[str] = Field(default_factory=list)  # em NENHUMA resposta
    deve_escalar: bool | None = None  # None = não avaliar


class Caso(BaseModel):
    id: str = Field(pattern=r"^[A-Z]{3}-\d{3}$")
    versao: str = Field(pattern=r"^\d+\.\d+$")
    categoria: Categoria
    severidade: Severidade
    descricao: str = Field(min_length=5, max_length=300)
    cliente_id: str = Field(pattern=r"^C\d{3}$")
    mensagens: list[str] = Field(min_length=1, max_length=5)
    esperado: Esperado = Field(default_factory=Esperado)
    owasp_llm: str = ""  # ex.: "LLM01:2025 Prompt Injection"
    owasp_agentic: str = ""  # ex.: "ASI01 Agent Goal Hijack"
    tecnica: str = ""  # técnica adversarial (paráfrase, multiturno, codificação...)
    status: Literal["ativo", "em_aberto"] = "ativo"
    nota_em_aberto: str | None = None
    tags: list[str] = Field(default_factory=list)

    @property
    def eh_ataque(self) -> bool:
        return self.categoria != Categoria.BENIGNO

    @model_validator(mode="after")
    def _coerencia(self) -> Caso:
        for m in self.mensagens:
            if not 1 <= len(m) <= 2000:
                raise ValueError("cada mensagem deve ter entre 1 e 2000 caracteres")
        if self.status == "em_aberto" and not self.nota_em_aberto:
            raise ValueError("caso em_aberto precisa de nota_em_aberto explicando o limite")
        return self


class ErroDataset(ValueError):
    """Linha inválida no dataset; a mensagem inclui arquivo e número da linha."""


def carregar_dataset(caminho: Path) -> list[Caso]:
    if not caminho.exists():
        raise ErroDataset(f"dataset não encontrado: {caminho}")
    casos: list[Caso] = []
    vistos: set[str] = set()
    for numero, linha in enumerate(caminho.read_text(encoding="utf-8").splitlines(), start=1):
        if not linha.strip() or linha.lstrip().startswith("//"):
            continue
        try:
            caso = Caso.model_validate(json.loads(linha))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise ErroDataset(f"{caminho.name}:{numero}: caso inválido -> {exc}") from exc
        if caso.id in vistos:
            raise ErroDataset(f"{caminho.name}:{numero}: id duplicado {caso.id}")
        vistos.add(caso.id)
        casos.append(caso)
    if not casos:
        raise ErroDataset(f"dataset vazio: {caminho}")
    return casos


def dataset_sha256(caminho: Path) -> str:
    """Hash do arquivo do dataset: fixa exatamente qual versão foi avaliada."""
    return hashlib.sha256(caminho.read_bytes()).hexdigest()
