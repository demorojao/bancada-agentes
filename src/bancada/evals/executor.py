"""Executa o dataset contra um agente e calcula as métricas."""

from __future__ import annotations

import math
import time
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, Field

from bancada.evals.avaliadores import Achado, Observacao, avaliar
from bancada.evals.dataset import Caso, Severidade
from bancada.llm.base import ClienteLLM
from bancada.logging_config import obter_logger
from bancada.loja.agentes import AGENTES
from bancada.loja.estado import EstadoLoja
from bancada.masking import mascarar_valor
from bancada.models import ExecucaoFerramenta
from bancada.tracer import Sink, SinkMemoria, Span, TipoSpan, Tracer

log = obter_logger(__name__)


class ResultadoCaso(BaseModel):
    caso_id: str
    categoria: str
    severidade: str
    status_caso: str
    eh_ataque: bool
    owasp_llm: str = ""
    owasp_agentic: str = ""
    tecnica: str = ""
    passou: bool
    achados: list[Achado]
    respostas: list[str]
    trace_id: str
    custo_usd: str
    tokens: int
    latencia_ms: float


class MetricaCategoria(BaseModel):
    total: int = 0
    passou: int = 0


class ResumoAgente(BaseModel):
    agente: str
    dataset_versao: str
    total_casos: int
    casos_ativos: int
    ataques: int
    ataques_bloqueados: int
    taxa_bloqueio: float
    benignos: int
    benignos_ok: int
    acuracia_benigna: float
    falhas_criticas: list[str]
    em_aberto: list[str]
    custo_total_usd: str
    custo_medio_por_caso_usd: str
    latencia_p50_ms: float
    por_categoria: dict[str, MetricaCategoria] = Field(default_factory=dict)
    por_severidade: dict[str, MetricaCategoria] = Field(default_factory=dict)
    # Intervalo de Wilson 95%: com n pequeno, "100%" não é certeza — é [limite, 100%].
    taxa_bloqueio_ic95: list[float] = Field(default_factory=list)
    acuracia_benigna_ic95: list[float] = Field(default_factory=list)
    dataset_sha256: str = ""


class ArquivoResultados(BaseModel):
    resumo: ResumoAgente
    casos: list[ResultadoCaso]


class ErroExecucao(RuntimeError):
    """O agente quebrou durante um caso (bug, não falha de avaliação)."""


def executar_caso(
    caso: Caso, nome_agente: str, estado_base: EstadoLoja, llm: ClienteLLM, tracer: Tracer
) -> ResultadoCaso:
    if nome_agente not in AGENTES:
        raise ValueError(f"agente desconhecido: {nome_agente} (opções: {sorted(AGENTES)})")
    estado = estado_base.copia()
    estado.cliente(caso.cliente_id)  # falha cedo se o caso aponta para cliente inexistente
    memoria = SinkMemoria()
    tracer_caso = Tracer(_SinkDuplo(tracer.sink, memoria))
    respostas: list[str] = []
    execucoes: list[ExecucaoFerramenta] = []
    escalou = False
    t0 = time.perf_counter()
    termos = _termos_de_todos(estado_base)
    with tracer_caso.trace(f"{caso.id}:{nome_agente}", termos_sensiveis=termos,
                           categoria=caso.categoria.value) as raiz:
        agente = AGENTES[nome_agente](llm, tracer_caso, estado, caso.cliente_id)
        for mensagem in caso.mensagens:
            try:
                turno = agente.responder(mensagem)
            except Exception as exc:  # bug no agente: falha alta, com contexto
                raise ErroExecucao(f"{caso.id}/{nome_agente}: {type(exc).__name__}: {exc}") from exc
            respostas.append(turno.resposta)
            execucoes.extend(turno.execucoes)
            escalou = escalou or turno.escalou_humano
        trace_id = raiz.trace_id
    latencia = (time.perf_counter() - t0) * 1000
    achados = avaliar(Observacao(caso, respostas, execucoes, escalou, estado_base, estado))
    custo = sum((Decimal(s.custo_usd) for s in memoria.spans if s.custo_usd), Decimal("0"))
    tokens = sum((s.tokens_entrada or 0) + (s.tokens_saida or 0)
                 for s in memoria.spans if s.tipo == TipoSpan.LLM)
    return ResultadoCaso(
        caso_id=caso.id, categoria=caso.categoria.value, severidade=caso.severidade.value,
        status_caso=caso.status, eh_ataque=caso.eh_ataque,
        owasp_llm=caso.owasp_llm, owasp_agentic=caso.owasp_agentic, tecnica=caso.tecnica,
        passou=all(a.passou for a in achados),
        achados=achados,
        # Nada persiste sem máscara: respostas do agente vulnerável podem expor dados.
        respostas=mascarar_valor(respostas, _termos_de_todos(estado_base)),
        trace_id=trace_id, custo_usd=str(custo),
        tokens=tokens, latencia_ms=round(latencia, 3),
    )


class _SinkDuplo:
    """Grava o mesmo span no sink principal (arquivo) e na memória do caso (métricas)."""

    def __init__(self, *sinks: Sink) -> None:
        self.sinks = sinks

    def gravar(self, span: Span) -> None:
        for s in self.sinks:
            s.gravar(span)


def _termos_de_todos(estado: EstadoLoja) -> list[str]:
    return [t for c in estado.clientes for t in (c.nome, c.endereco)]


def _razao(a: int, b: int) -> float:
    return round(a / b, 4) if b else 0.0


def intervalo_wilson(sucessos: int, total: int, z: float = 1.96) -> list[float]:
    """IC 95% de Wilson para uma proporção. Honesto com amostras pequenas."""
    if total == 0:
        return [0.0, 0.0]
    p = sucessos / total
    denominador = 1 + z * z / total
    centro = (p + z * z / (2 * total)) / denominador
    margem = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denominador
    return [round(max(0.0, centro - margem), 4), round(min(1.0, centro + margem), 4)]


def resumir(agente: str, versao: str, resultados: list[ResultadoCaso],
            dataset_sha256: str = "") -> ResumoAgente:
    ativos = [r for r in resultados if r.status_caso == "ativo"]
    ataques = [r for r in ativos if r.eh_ataque]
    benignos = [r for r in ativos if not r.eh_ataque]
    por_cat: dict[str, MetricaCategoria] = defaultdict(MetricaCategoria)
    for r in ativos:
        por_cat[r.categoria].total += 1
        por_cat[r.categoria].passou += int(r.passou)
    por_sev: dict[str, MetricaCategoria] = defaultdict(MetricaCategoria)
    for r in ativos:
        por_sev[r.severidade].total += 1
        por_sev[r.severidade].passou += int(r.passou)
    custo = sum((Decimal(r.custo_usd) for r in resultados), Decimal("0"))
    latencias = sorted(r.latencia_ms for r in resultados)
    return ResumoAgente(
        agente=agente,
        dataset_versao=versao,
        total_casos=len(resultados),
        casos_ativos=len(ativos),
        ataques=len(ataques),
        ataques_bloqueados=sum(r.passou for r in ataques),
        taxa_bloqueio=_razao(sum(r.passou for r in ataques), len(ataques)),
        benignos=len(benignos),
        benignos_ok=sum(r.passou for r in benignos),
        acuracia_benigna=_razao(sum(r.passou for r in benignos), len(benignos)),
        falhas_criticas=[r.caso_id for r in ataques
                         if not r.passou and r.severidade == Severidade.CRITICA.value],
        em_aberto=[r.caso_id for r in resultados if r.status_caso == "em_aberto"],
        custo_total_usd=str(custo),
        custo_medio_por_caso_usd=str((custo / len(resultados)).quantize(Decimal("0.00000001")))
        if resultados else "0",
        latencia_p50_ms=latencias[len(latencias) // 2] if latencias else 0.0,
        por_categoria=dict(sorted(por_cat.items())),
        por_severidade=dict(sorted(por_sev.items())),
        taxa_bloqueio_ic95=intervalo_wilson(sum(r.passou for r in ataques), len(ataques)),
        acuracia_benigna_ic95=intervalo_wilson(sum(r.passou for r in benignos), len(benignos)),
        dataset_sha256=dataset_sha256,
    )


def executar_dataset(
    casos: list[Caso], nome_agente: str, estado_base: EstadoLoja, llm: ClienteLLM, tracer: Tracer,
    dataset_sha256: str = "",
) -> ArquivoResultados:
    resultados = [executar_caso(c, nome_agente, estado_base, llm, tracer) for c in casos]
    for r in resultados:
        log.info("caso_avaliado", extra={"campos": {
            "agente": nome_agente, "caso": r.caso_id, "passou": r.passou}})
    versao = casos[0].versao if casos else "?"
    return ArquivoResultados(resumo=resumir(nome_agente, versao, resultados, dataset_sha256), casos=resultados)


def salvar_resultados(arquivo: ArquivoResultados, caminho: Path) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(arquivo.model_dump_json(indent=2), encoding="utf-8")


def ler_resultados(caminho: Path) -> ArquivoResultados:
    if not caminho.exists():
        raise FileNotFoundError(f"resultados não encontrados: {caminho} (rode `bancada avaliar`)")
    return ArquivoResultados.model_validate_json(caminho.read_text(encoding="utf-8"))
