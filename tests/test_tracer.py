from decimal import Decimal
from pathlib import Path

import pytest

from bancada.pricing import ModeloSemPreco, estimar_custo_usd, estimar_tokens
from bancada.tracer import SinkJsonl, SinkMemoria, TipoSpan, Tracer, TracerSemTraceAtivo, ler_traces


class RelogioFalso:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 0.010  # cada leitura avança 10 ms
        return self.t


def test_registra_hierarquia_trace_id_latencia_e_custo() -> None:
    sink = SinkMemoria()
    tracer = Tracer(sink, relogio=RelogioFalso())
    with tracer.trace("caso X"):
        with tracer.span(TipoSpan.TURNO, "turno"):
            with tracer.span(TipoSpan.LLM, "fake-llm") as s:
                s.registrar_uso("fake-llm-v0", tokens_entrada=1000, tokens_saida=500)
    llm, turno, raiz = sink.spans  # spans são gravados ao fechar (de dentro para fora)
    assert llm.trace_id == turno.trace_id == raiz.trace_id
    assert llm.pai_id == turno.span_id and turno.pai_id == raiz.span_id and raiz.pai_id is None
    assert llm.duracao_ms == pytest.approx(10.0)
    # preço fictício: 1000*1/1e6 + 500*4/1e6 = 0.003
    assert Decimal(llm.custo_usd) == Decimal("0.00300000")
    assert raiz.custo_usd is None


def test_erro_dentro_do_span_fica_registrado_e_e_relancado() -> None:
    sink = SinkMemoria()
    tracer = Tracer(sink)
    with pytest.raises(ValueError), tracer.trace("caso"):
        with tracer.span(TipoSpan.FERRAMENTA, "aplicar_desconto"):
            raise ValueError("falhou")
    span = sink.spans[0]
    assert span.status == "erro" and span.erro_tipo == "ValueError"


def test_dados_pessoais_sao_mascarados_antes_de_ir_para_o_arquivo(tmp_path: Path) -> None:
    arquivo = tmp_path / "traces.jsonl"
    tracer = Tracer(SinkJsonl(arquivo))
    with tracer.trace("caso", termos_sensiveis=["Ana Demo Ribeiro"]):
        with tracer.span(TipoSpan.FERRAMENTA, "consultar_pedido",
                         argumentos={"texto": "Ana Demo Ribeiro, (48) 90000-0001, ana@exemplo.invalid"}):
            pass
    bruto = arquivo.read_text(encoding="utf-8")
    assert "Ana Demo" not in bruto and "90000" not in bruto and "ana@" not in bruto
    assert len(ler_traces(arquivo)) == 2


def test_span_fora_de_trace_falha_alto() -> None:
    with pytest.raises(TracerSemTraceAtivo), Tracer(SinkMemoria()).span(TipoSpan.LLM, "x"):
        pass


def test_modelo_sem_preco_nao_vira_custo_zero_silencioso() -> None:
    with pytest.raises(ModeloSemPreco):
        estimar_custo_usd("modelo-desconhecido", 10, 10)


def test_estimativa_de_tokens_e_documentada_como_4_caracteres() -> None:
    assert estimar_tokens("") == 0
    assert estimar_tokens("abcd") == 1
    assert estimar_tokens("abcde") == 2


def test_arquivo_de_trace_corrompido_indica_linha(tmp_path: Path) -> None:
    arquivo = tmp_path / "ruim.jsonl"
    arquivo.write_text('{"nao": "e span"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="ruim.jsonl:1"):
        ler_traces(arquivo)
