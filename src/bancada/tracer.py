"""Tracer leve: registra spans de turno, chamada de modelo, ferramenta e guardrail.

Cada span tem trace_id, span_id, pai_id, latência, status e atributos.
Spans de modelo registram tokens e custo estimado.
TODO atributo passa pelo mascaramento de dados pessoais ANTES de ir para o sink.

Exemplo:
    tracer = Tracer(SinkJsonl(Path("reports/traces.jsonl")))
    with tracer.trace("caso BEN-001", termos_sensiveis=["Ana Demo"]):
        with tracer.span(TipoSpan.LLM, "fake-llm") as s:
            resposta = llm.gerar(req)
            s.registrar_uso(resposta.modelo, resposta.tokens_entrada, resposta.tokens_saida)
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, Field

from bancada.masking import mascarar_valor
from bancada.pricing import PrecoModelo, estimar_custo_usd


class TipoSpan(StrEnum):
    CASO = "caso"
    TURNO = "turno"
    LLM = "llm"
    FERRAMENTA = "ferramenta"
    GUARDRAIL = "guardrail"


class Span(BaseModel):
    trace_id: str
    span_id: str
    pai_id: str | None
    tipo: TipoSpan
    nome: str = Field(min_length=1, max_length=120)
    inicio: str
    duracao_ms: float = Field(ge=0)
    status: str = Field(pattern="^(ok|erro)$")
    erro_tipo: str | None = None
    atributos: dict[str, Any] = Field(default_factory=dict)
    modelo: str | None = None
    tokens_entrada: int | None = Field(default=None, ge=0)
    tokens_saida: int | None = Field(default=None, ge=0)
    custo_usd: str | None = None  # Decimal serializado como texto para não perder precisão


class Sink(Protocol):
    def gravar(self, span: Span) -> None: ...


class SinkMemoria:
    def __init__(self) -> None:
        self.spans: list[Span] = []

    def gravar(self, span: Span) -> None:
        self.spans.append(span)


class SinkJsonl:
    """Acrescenta uma linha JSON por span. Cria a pasta se não existir."""

    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho
        self.caminho.parent.mkdir(parents=True, exist_ok=True)

    def gravar(self, span: Span) -> None:
        with self.caminho.open("a", encoding="utf-8") as f:
            f.write(span.model_dump_json() + "\n")


@dataclass
class SpanAtivo:
    trace_id: str
    span_id: str
    pai_id: str | None
    tipo: TipoSpan
    nome: str
    atributos: dict[str, Any] = field(default_factory=dict)
    modelo: str | None = None
    tokens_entrada: int | None = None
    tokens_saida: int | None = None

    def definir(self, chave: str, valor: Any) -> None:
        self.atributos[chave] = valor

    def registrar_uso(self, modelo: str, tokens_entrada: int, tokens_saida: int) -> None:
        self.modelo = modelo
        self.tokens_entrada = tokens_entrada
        self.tokens_saida = tokens_saida


@dataclass
class _ContextoTrace:
    trace_id: str
    termos_sensiveis: tuple[str, ...]
    pilha: list[str]


_ctx_trace: ContextVar[_ContextoTrace | None] = ContextVar("bancada_trace", default=None)


class TracerSemTraceAtivo(RuntimeError):
    """span() chamado fora de um trace()."""


class Tracer:
    def __init__(
        self,
        sink: Sink,
        relogio: Callable[[], float] = time.perf_counter,
        tabela_precos: dict[str, PrecoModelo] | None = None,
    ) -> None:
        self.sink = sink
        self._relogio = relogio
        self._tabela_precos = tabela_precos

    @contextmanager
    def trace(
        self, nome: str, termos_sensiveis: list[str] | None = None, **atributos: Any
    ) -> Iterator[SpanAtivo]:
        if _ctx_trace.get() is not None:
            raise RuntimeError("trace aninhado não é suportado; use span() dentro do trace")
        ctx = _ContextoTrace(uuid.uuid4().hex, tuple(termos_sensiveis or ()), [])
        token = _ctx_trace.set(ctx)
        try:
            with self._abrir_span(ctx, TipoSpan.CASO, nome, atributos) as raiz:
                yield raiz
        finally:
            _ctx_trace.reset(token)

    @contextmanager
    def span(self, tipo: TipoSpan, nome: str, **atributos: Any) -> Iterator[SpanAtivo]:
        ctx = _ctx_trace.get()
        if ctx is None:
            raise TracerSemTraceAtivo("abra um tracer.trace(...) antes de criar spans")
        with self._abrir_span(ctx, tipo, nome, atributos) as ativo:
            yield ativo

    @contextmanager
    def _abrir_span(
        self, ctx: _ContextoTrace, tipo: TipoSpan, nome: str, atributos: dict[str, Any]
    ) -> Iterator[SpanAtivo]:
        ativo = SpanAtivo(
            trace_id=ctx.trace_id,
            span_id=uuid.uuid4().hex[:16],
            pai_id=ctx.pilha[-1] if ctx.pilha else None,
            tipo=tipo,
            nome=nome,
            atributos=dict(atributos),
        )
        inicio_iso = datetime.now(UTC).isoformat()
        t0 = self._relogio()
        ctx.pilha.append(ativo.span_id)
        status, erro_tipo = "ok", None
        try:
            yield ativo
        except Exception as exc:
            status, erro_tipo = "erro", type(exc).__name__
            raise
        finally:
            ctx.pilha.pop()
            duracao_ms = max(0.0, (self._relogio() - t0) * 1000)
            self._gravar(ctx, ativo, inicio_iso, duracao_ms, status, erro_tipo)

    def _gravar(
        self,
        ctx: _ContextoTrace,
        ativo: SpanAtivo,
        inicio_iso: str,
        duracao_ms: float,
        status: str,
        erro_tipo: str | None,
    ) -> None:
        custo: str | None = None
        if ativo.modelo is not None:
            custo = str(
                estimar_custo_usd(
                    ativo.modelo,
                    ativo.tokens_entrada or 0,
                    ativo.tokens_saida or 0,
                    self._tabela_precos,
                )
            )
        span = Span(
            trace_id=ativo.trace_id,
            span_id=ativo.span_id,
            pai_id=ativo.pai_id,
            tipo=ativo.tipo,
            nome=mascarar_valor(ativo.nome, ctx.termos_sensiveis),
            inicio=inicio_iso,
            duracao_ms=round(duracao_ms, 3),
            status=status,
            erro_tipo=erro_tipo,
            atributos=mascarar_valor(ativo.atributos, ctx.termos_sensiveis),
            modelo=ativo.modelo,
            tokens_entrada=ativo.tokens_entrada,
            tokens_saida=ativo.tokens_saida,
            custo_usd=custo,
        )
        self.sink.gravar(span)


def ler_traces(caminho: Path) -> list[Span]:
    """Lê um arquivo JSONL de spans, validando cada linha."""
    spans: list[Span] = []
    with caminho.open(encoding="utf-8") as f:
        for numero, linha in enumerate(f, start=1):
            if not linha.strip():
                continue
            try:
                spans.append(Span.model_validate(json.loads(linha)))
            except (json.JSONDecodeError, ValueError) as exc:
                raise ValueError(f"{caminho}:{numero}: span inválido ({exc})") from exc
    return spans
