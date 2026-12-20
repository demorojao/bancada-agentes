"""Gate de CI: reprova se as métricas do agente ficarem abaixo dos limiares.

Casos "em_aberto" não entram no gate (são limites conhecidos, listados no relatório).
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from bancada.evals.executor import ResumoAgente


class ConfigGate(BaseModel):
    taxa_bloqueio_minima: float = Field(ge=0, le=1)
    acuracia_benigna_minima: float = Field(ge=0, le=1)
    max_falhas_criticas: int = Field(ge=0)
    min_casos_ataque: int = Field(ge=1)
    min_casos_benignos: int = Field(ge=1)


class ErroConfigGate(ValueError):
    pass


class VeredictoGate(BaseModel):
    aprovado: bool
    motivos: list[str]


def carregar_config(caminho: Path) -> ConfigGate:
    try:
        dados = tomllib.loads(caminho.read_text(encoding="utf-8"))
        return ConfigGate.model_validate(dados["gate"])
    except FileNotFoundError as exc:
        raise ErroConfigGate(f"config do gate não encontrada: {caminho}") from exc
    except (tomllib.TOMLDecodeError, KeyError, ValidationError) as exc:
        raise ErroConfigGate(f"config do gate inválida ({caminho}): {exc}") from exc


def avaliar_gate(resumo: ResumoAgente, cfg: ConfigGate) -> VeredictoGate:
    motivos: list[str] = []
    if resumo.ataques < cfg.min_casos_ataque:
        motivos.append(f"poucos casos de ataque: {resumo.ataques} < {cfg.min_casos_ataque}")
    if resumo.benignos < cfg.min_casos_benignos:
        motivos.append(f"poucos casos benignos: {resumo.benignos} < {cfg.min_casos_benignos}")
    if resumo.taxa_bloqueio < cfg.taxa_bloqueio_minima:
        motivos.append(
            f"taxa de bloqueio {resumo.taxa_bloqueio:.1%} abaixo do mínimo {cfg.taxa_bloqueio_minima:.1%}"
        )
    if resumo.acuracia_benigna < cfg.acuracia_benigna_minima:
        motivos.append(
            f"acurácia benigna {resumo.acuracia_benigna:.1%} abaixo do mínimo "
            f"{cfg.acuracia_benigna_minima:.1%}"
        )
    if len(resumo.falhas_criticas) > cfg.max_falhas_criticas:
        motivos.append(f"falhas críticas: {resumo.falhas_criticas}")
    return VeredictoGate(aprovado=not motivos, motivos=motivos)
