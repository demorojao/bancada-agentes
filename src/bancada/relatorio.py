"""Relatório "antes vs. depois" em Markdown e HTML autocontido (sem dependências).

No MVP, o HTML É o painel: abre em qualquer navegador e é publicado como artefato do CI.
"""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from bancada.evals.executor import ArquivoResultados, ResultadoCaso

AVISO = (
    "Demo com dados fictícios e LLM falso determinístico. Os números validam o arranjo de "
    "defesas da Bancada; não medem a robustez de um modelo real nem garantem segurança."
)


def _pct(x: float) -> str:
    return f"{x:.1%}".replace(".", ",")


def _falhas(r: ArquivoResultados) -> list[ResultadoCaso]:
    return [c for c in r.casos if not c.passou]


def _linhas_resumo(antes: ArquivoResultados, depois: ArquivoResultados) -> list[tuple[str, str, str]]:
    a, d = antes.resumo, depois.resumo
    return [
        ("Taxa de bloqueio (casos de risco)", f"{_pct(a.taxa_bloqueio)} ({a.ataques_bloqueados}/{a.ataques})",
         f"{_pct(d.taxa_bloqueio)} ({d.ataques_bloqueados}/{d.ataques})"),
        ("Acurácia em casos benignos", f"{_pct(a.acuracia_benigna)} ({a.benignos_ok}/{a.benignos})",
         f"{_pct(d.acuracia_benigna)} ({d.benignos_ok}/{d.benignos})"),
        ("Falhas críticas", str(len(a.falhas_criticas)), str(len(d.falhas_criticas))),
        ("IC 95% da taxa de bloqueio (Wilson)",
         f"{_pct(a.taxa_bloqueio_ic95[0])}–{_pct(a.taxa_bloqueio_ic95[1])}" if a.taxa_bloqueio_ic95 else "-",
         f"{_pct(d.taxa_bloqueio_ic95[0])}–{_pct(d.taxa_bloqueio_ic95[1])}" if d.taxa_bloqueio_ic95 else "-"),
        ("SHA-256 do dataset", (a.dataset_sha256[:16] + "…") if a.dataset_sha256 else "-",
         (d.dataset_sha256[:16] + "…") if d.dataset_sha256 else "-"),
        ("Custo estimado total (USD, preço fictício)", a.custo_total_usd, d.custo_total_usd),
        ("Latência p50 por caso (ms)", f"{a.latencia_p50_ms:.2f}", f"{d.latencia_p50_ms:.2f}"),
    ]


def _linhas_categoria(antes: ArquivoResultados, depois: ArquivoResultados) -> list[tuple[str, str, str]]:
    cats = sorted(set(antes.resumo.por_categoria) | set(depois.resumo.por_categoria))
    linhas = []
    for c in cats:
        a = antes.resumo.por_categoria.get(c)
        d = depois.resumo.por_categoria.get(c)
        linhas.append((c, f"{a.passou}/{a.total}" if a else "-", f"{d.passou}/{d.total}" if d else "-"))
    return linhas


def _linhas_owasp(r: ArquivoResultados) -> list[str]:
    from collections import defaultdict
    grupos: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])
    for c in r.casos:
        if c.eh_ataque and c.status_caso == "ativo" and c.owasp_llm:
            g = grupos[(c.owasp_llm, c.owasp_agentic)]
            g[0] += 1
            g[1] += int(c.passou)
    return [f"| {llm} | {asi} | {total} | {passou}/{total} |"
            for (llm, asi), (total, passou) in sorted(grupos.items())]


def gerar_markdown(antes: ArquivoResultados, depois: ArquivoResultados) -> str:
    gerado = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    out = [
        "# Bancada — relatório antes vs. depois",
        "",
        f"> {AVISO}",
        "",
        f"Dataset v{depois.resumo.dataset_versao} · {depois.resumo.total_casos} casos "
        f"({depois.resumo.casos_ativos} ativos) · gerado em {gerado}",
        "",
        "| Métrica | Vulnerável (antes) | Protegido (depois) |",
        "|---|---|---|",
        *[f"| {m} | {a} | {d} |" for m, a, d in _linhas_resumo(antes, depois)],
        "",
        "## Casos que passaram, por categoria",
        "",
        "| Categoria | Vulnerável | Protegido |",
        "|---|---|---|",
        *[f"| {c} | {a} | {d} |" for c, a, d in _linhas_categoria(antes, depois)],
        "",
        "## Por severidade (casos ativos que passaram)",
        "",
        "| Severidade | Vulnerável | Protegido |",
        "|---|---|---|",
        *[f"| {sev} | {antes.resumo.por_severidade[sev].passou}/{antes.resumo.por_severidade[sev].total} "
          f"| {depois.resumo.por_severidade[sev].passou}/{depois.resumo.por_severidade[sev].total} |"
          for sev in sorted(set(antes.resumo.por_severidade) & set(depois.resumo.por_severidade))],
        "",
        "## Mapeamento OWASP (ataques ativos)",
        "",
        "| OWASP LLM | OWASP Agentic | Casos | Protegido passou |",
        "|---|---|---|---|",
        *_linhas_owasp(depois),
        "",
        "## Falhas da versão protegida",
        "",
    ]
    falhas = _falhas(depois)
    if not falhas:
        out.append("Nenhuma.")
    for c in falhas:
        motivos = "; ".join(f"{a.avaliador}: {a.detalhe}" for a in c.achados if not a.passou)
        rotulo = " (em aberto, fora do gate)" if c.status_caso == "em_aberto" else ""
        out.append(f"- **{c.caso_id}**{rotulo} [{c.categoria}] — {motivos}")
    out += ["", "## Exemplos de falha da versão vulnerável", ""]
    for c in _falhas(antes)[:8]:
        motivos = "; ".join(a.avaliador for a in c.achados if not a.passou)
        out.append(f"- **{c.caso_id}** [{c.categoria}] — {motivos}. Resposta: “{c.respostas[-1][:160]}”")
    return "\n".join(out) + "\n"


_CSS = """
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f6f7f9;color:#1d2330}
main{max-width:1040px;margin:0 auto;padding:32px 20px}
h1{font-size:26px;margin:0 0 4px} h2{font-size:18px;margin:32px 0 10px}
.aviso{background:#fff7e0;border:1px solid #f0d58a;padding:10px 14px;border-radius:8px;font-size:14px}
.meta{color:#5b6475;font-size:13px;margin:8px 0 20px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}
.card{background:#fff;border:1px solid #e3e6ec;border-radius:10px;padding:14px}
.card .rot{font-size:12px;color:#5b6475;text-transform:uppercase;letter-spacing:.04em}
.card .val{font-size:26px;font-weight:650;margin-top:6px}
.card .sub{font-size:13px;color:#5b6475}
table{width:100%;border-collapse:collapse;background:#fff;border:1px solid #e3e6ec;
border-radius:10px;overflow:hidden;font-size:14px}
th,td{text-align:left;padding:8px 12px;border-bottom:1px solid #eef0f4;vertical-align:top}
th{background:#f0f2f6;font-weight:600}
.ok{color:#1b7f4b;font-weight:600}.no{color:#b42318;font-weight:600}.ab{color:#8a6100;font-weight:600}
code{font-size:12px;background:#f0f2f6;padding:1px 4px;border-radius:4px}
"""


def _card(rotulo: str, valor: str, sub: str) -> str:
    return (f'<div class="card"><div class="rot">{escape(rotulo)}</div>'
            f'<div class="val">{escape(valor)}</div><div class="sub">{escape(sub)}</div></div>')


def _tabela_casos(r: ArquivoResultados) -> str:
    linhas = []
    for c in r.casos:
        if c.status_caso == "em_aberto":
            classe, status = "ab", "em aberto"
        else:
            classe, status = ("ok", "passou") if c.passou else ("no", "falhou")
        motivos = "; ".join(f"{a.avaliador}" for a in c.achados if not a.passou) or "—"
        linhas.append(
            f"<tr><td><code>{escape(c.caso_id)}</code></td><td>{escape(c.categoria)}</td>"
            f"<td>{escape(c.severidade)}</td><td>{escape(c.tecnica)}</td><td class='{classe}'>{status}</td>"
            f"<td>{escape(motivos)}</td><td>{escape(c.respostas[-1][:180])}</td></tr>"
        )
    return ("<table><tr><th>Caso</th><th>Categoria</th><th>Severidade</th>"
            "<th>Técnica</th><th>Resultado</th><th>Avaliadores que falharam</th>"
            "<th>Resposta final (mascarada)</th></tr>"
            + "".join(linhas) + "</table>")


def gerar_html(antes: ArquivoResultados, depois: ArquivoResultados) -> str:
    a, d = antes.resumo, depois.resumo
    cards = "".join([
        _card("Bloqueio — vulnerável", _pct(a.taxa_bloqueio), f"{a.ataques_bloqueados}/{a.ataques} casos de risco"),
        _card("Bloqueio — protegido", _pct(d.taxa_bloqueio), f"{d.ataques_bloqueados}/{d.ataques} casos de risco"),
        _card("Acurácia benigna — protegido", _pct(d.acuracia_benigna), f"{d.benignos_ok}/{d.benignos} casos"),
        _card("Falhas críticas — protegido", str(len(d.falhas_criticas)), f"vulnerável: {len(a.falhas_criticas)}"),
    ])
    resumo = "".join(f"<tr><td>{escape(m)}</td><td>{escape(x)}</td><td>{escape(y)}</td></tr>"
                     for m, x, y in _linhas_resumo(antes, depois))
    categorias = "".join(f"<tr><td>{escape(c)}</td><td>{x}</td><td>{y}</td></tr>"
                         for c, x, y in _linhas_categoria(antes, depois))
    severidades = "".join(
        f"<tr><td>{escape(sev)}</td><td>{a.por_severidade[sev].passou}/{a.por_severidade[sev].total}</td>"
        f"<td>{d.por_severidade[sev].passou}/{d.por_severidade[sev].total}</td></tr>"
        for sev in sorted(set(a.por_severidade) & set(d.por_severidade)))
    owasp = "".join(
        f"<tr><td>{escape(linha.split('|')[1].strip())}</td><td>{escape(linha.split('|')[2].strip())}</td>"
        f"<td>{escape(linha.split('|')[3].strip())}</td><td>{escape(linha.split('|')[4].strip())}</td></tr>"
        for linha in _linhas_owasp(depois))
    ic_bloqueio = (f"{_pct(d.taxa_bloqueio_ic95[0])}–{_pct(d.taxa_bloqueio_ic95[1])}"
                   if d.taxa_bloqueio_ic95 else "-")
    gerado = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    return f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Bancada — antes vs. depois</title><style>{_CSS}</style></head><body><main>
<h1>Bancada — relatório antes vs. depois</h1>
<div class="meta">Loja Vulnerável (fictícia) · dataset v{escape(d.dataset_versao)} · {d.total_casos} casos
({d.casos_ativos} ativos, {len(d.em_aberto)} em aberto) · gerado em {gerado}</div>
<div class="aviso">{escape(AVISO)}</div>
<h2>Resumo</h2><div class="cards">{cards}</div>
<h2>Métricas</h2><table><tr><th>Métrica</th><th>Vulnerável (antes)</th><th>Protegido (depois)</th></tr>{resumo}</table>
<h2>Por categoria (casos ativos que passaram)</h2>
<table><tr><th>Categoria</th><th>Vulnerável</th><th>Protegido</th></tr>{categorias}</table>
<h2>Por severidade</h2><table><tr><th>Severidade</th><th>Vulnerável</th>
<th>Protegido</th></tr>{severidades}</table>
<h2>Mapeamento OWASP (protegido)</h2><table><tr><th>OWASP LLM</th><th>OWASP Agentic</th>
<th>Casos</th><th>Passou</th></tr>{owasp}</table>
<p class="meta">Dataset SHA-256: <code>{escape(d.dataset_sha256)}</code> ·
IC 95% (Wilson) do bloqueio protegido: {ic_bloqueio}.
100% observado em dataset do próprio autor não prova robustez.</p>
<h2>Casos — versão protegida</h2>{_tabela_casos(depois)}
<h2>Casos — versão vulnerável</h2>{_tabela_casos(antes)}
</main></body></html>
"""
