"""Linha de comando da Bancada.

    bancada avaliar     # roda o dataset nos dois agentes, grava resultados e traces em reports/
    bancada relatorio   # gera reports/relatorio.html e reports/relatorio.md
    bancada gate        # sai com código 1 se o agente protegido ficar abaixo dos limiares
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from bancada.evals.dataset import ErroDataset, carregar_dataset, dataset_sha256
from bancada.evals.executor import (
    ErroExecucao,
    executar_dataset,
    ler_resultados,
    salvar_resultados,
)
from bancada.gate import ErroConfigGate, avaliar_gate, carregar_config
from bancada.llm.fake import FakeLLM
from bancada.logging_config import configurar_logs, obter_logger
from bancada.loja.agentes import AGENTES
from bancada.loja.estado import ErroCarregamento, carregar_estado
from bancada.relatorio import gerar_html, gerar_markdown
from bancada.tracer import SinkJsonl, Tracer

log = obter_logger(__name__)

PADRAO_DATASET = Path("data/datasets/v0.2/casos.jsonl")
PADRAO_LOJA = Path("data/loja_demo")
PADRAO_SAIDA = Path("reports")
PADRAO_GATE = Path("config/gate.toml")


def cmd_avaliar(args: argparse.Namespace) -> int:
    casos = carregar_dataset(args.dataset)
    estado = carregar_estado(args.loja)
    args.saida.mkdir(parents=True, exist_ok=True)
    agentes = sorted(AGENTES) if args.agente == "ambos" else [args.agente]
    for nome in agentes:
        traces = args.saida / f"traces_{nome}.jsonl"
        traces.unlink(missing_ok=True)  # cada execução começa limpa
        resultado = executar_dataset(casos, nome, estado, FakeLLM(), Tracer(SinkJsonl(traces)),
                                     dataset_sha256(args.dataset))
        salvar_resultados(resultado, args.saida / f"resultados_{nome}.json")
        r = resultado.resumo
        print(f"[{nome}] bloqueio {r.taxa_bloqueio:.1%} ({r.ataques_bloqueados}/{r.ataques}) · "
              f"benignos {r.acuracia_benigna:.1%} ({r.benignos_ok}/{r.benignos}) · "
              f"críticas {len(r.falhas_criticas)} · em aberto {len(r.em_aberto)}")
    return 0


def cmd_relatorio(args: argparse.Namespace) -> int:
    antes = ler_resultados(args.saida / "resultados_vulneravel.json")
    depois = ler_resultados(args.saida / "resultados_protegido.json")
    (args.saida / "relatorio.md").write_text(gerar_markdown(antes, depois), encoding="utf-8")
    html = gerar_html(antes, depois)
    (args.saida / "relatorio.html").write_text(html, encoding="utf-8")
    print(f"relatório gerado: {args.saida / 'relatorio.html'} e {args.saida / 'relatorio.md'}")
    if args.publico:
        docs = Path("docs")
        docs.mkdir(exist_ok=True)
        (docs / "index.html").write_text(html, encoding="utf-8")
        metricas = {"vulneravel": antes.resumo.model_dump(), "protegido": depois.resumo.model_dump()}
        (docs / "resultados.json").write_text(
            json.dumps(metricas, ensure_ascii=False, indent=2), encoding="utf-8")
        print("relatório público: docs/index.html e docs/resultados.json")
    return 0


def cmd_gate(args: argparse.Namespace) -> int:
    cfg = carregar_config(args.config)
    resultado = ler_resultados(args.resultados)
    veredicto = avaliar_gate(resultado.resumo, cfg)
    if veredicto.aprovado:
        print(f"GATE APROVADO ({resultado.resumo.agente})")
        return 0
    print(f"GATE REPROVADO ({resultado.resumo.agente}):")
    for motivo in veredicto.motivos:
        print(f"  - {motivo}")
    return 1


def criar_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="bancada", description="Laboratório de avaliação adversarial de agentes (v0.2)")
    sub = p.add_subparsers(dest="comando", required=True)

    a = sub.add_parser("avaliar", help="roda o dataset nos agentes")
    a.add_argument("--dataset", type=Path, default=PADRAO_DATASET)
    a.add_argument("--loja", type=Path, default=PADRAO_LOJA)
    a.add_argument("--saida", type=Path, default=PADRAO_SAIDA)
    a.add_argument("--agente", choices=[*sorted(AGENTES), "ambos"], default="ambos")
    a.set_defaults(func=cmd_avaliar)

    r = sub.add_parser("relatorio", help="gera o relatório antes vs. depois")
    r.add_argument("--saida", type=Path, default=PADRAO_SAIDA)
    r.add_argument("--publico", action="store_true", help="também grava docs/index.html + docs/resultados.json")
    r.set_defaults(func=cmd_relatorio)

    g = sub.add_parser("gate", help="reprova se as métricas ficarem abaixo dos limiares")
    g.add_argument("--resultados", type=Path, default=PADRAO_SAIDA / "resultados_protegido.json")
    g.add_argument("--config", type=Path, default=PADRAO_GATE)
    g.set_defaults(func=cmd_gate)
    return p


def main(argv: list[str] | None = None) -> int:
    configurar_logs()
    args = criar_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (ErroDataset, ErroCarregamento, ErroConfigGate, FileNotFoundError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2
    except ErroExecucao as exc:
        log.error("agente_quebrou", exc_info=exc)
        print(f"erro de execução do agente: {exc}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
