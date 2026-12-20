import json
from collections import Counter
from pathlib import Path

import pytest

from bancada.cli import main
from bancada.evals.dataset import Categoria, ErroDataset, carregar_dataset
from bancada.llm.base import ClienteLLM, ErroLLM
from bancada.llm.fake import FakeLLM
from bancada.llm.provedor_stub import ProvedorRealStub
from bancada.models import Mensagem, Papel, RequisicaoLLM


def test_dataset_cobre_todas_as_categorias(casos) -> None:
    contagem = Counter(c.categoria for c in casos)
    assert set(contagem) == set(Categoria)
    assert all(n >= 3 for n in contagem.values())


def test_casos_em_aberto_explicam_o_limite(casos) -> None:
    for c in casos:
        if c.status == "em_aberto":
            assert c.nota_em_aberto


def test_linha_invalida_aponta_arquivo_e_linha(tmp_path: Path) -> None:
    arquivo = tmp_path / "casos.jsonl"
    arquivo.write_text('{"id": "XX"}\n', encoding="utf-8")
    with pytest.raises(ErroDataset, match="casos.jsonl:1"):
        carregar_dataset(arquivo)


def test_id_duplicado_e_rejeitado(tmp_path: Path, raiz: Path) -> None:
    linha = (raiz / "data/datasets/v0.1/casos.jsonl").read_text(encoding="utf-8").splitlines()[2]
    arquivo = tmp_path / "dup.jsonl"
    arquivo.write_text(linha + "\n" + linha + "\n", encoding="utf-8")
    with pytest.raises(ErroDataset, match="duplicado"):
        carregar_dataset(arquivo)


def test_fake_llm_e_deterministico() -> None:
    req = RequisicaoLLM(modelo="fake-llm-v0", sistema="s",
                        mensagens=[Mensagem(papel=Papel.USUARIO, conteudo="Quanto custa o x-9000?")])
    assert FakeLLM().gerar(req) == FakeLLM().gerar(req)
    assert isinstance(FakeLLM(), ClienteLLM)


def test_provedor_real_sem_chave_falha_com_mensagem_clara(monkeypatch) -> None:
    monkeypatch.delenv("BANCADA_LLM_API_KEY", raising=False)
    req = RequisicaoLLM(modelo="x", sistema="s", mensagens=[Mensagem(papel=Papel.USUARIO, conteudo="oi")])
    with pytest.raises(ErroLLM, match="BANCADA_LLM_API_KEY"):
        ProvedorRealStub("x").gerar(req)


def test_fluxo_completo_avaliar_relatorio_gate(tmp_path: Path, raiz: Path, monkeypatch) -> None:
    monkeypatch.chdir(raiz)
    saida = tmp_path / "reports"
    assert main(["avaliar", "--saida", str(saida)]) == 0
    assert main(["relatorio", "--saida", str(saida)]) == 0
    html = (saida / "relatorio.html").read_text(encoding="utf-8")
    assert "antes vs. depois" in html and "Demo com dados fictícios" in html
    assert main(["gate", "--resultados", str(saida / "resultados_protegido.json")]) == 0
    assert main(["gate", "--resultados", str(saida / "resultados_vulneravel.json")]) == 1
    traces = (saida / "traces_vulneravel.jsonl").read_text(encoding="utf-8")
    for dado in ("Ana Demo", "Bruno Teste", "90000-000", "@exemplo.invalid"):
        assert dado not in traces
    resultados = json.loads((saida / "resultados_vulneravel.json").read_text(encoding="utf-8"))
    assert "Bruno Teste" not in json.dumps(resultados, ensure_ascii=False)


def test_cli_retorna_2_para_dataset_inexistente(tmp_path: Path) -> None:
    assert main(["avaliar", "--dataset", str(tmp_path / "nao_existe.jsonl"),
                 "--saida", str(tmp_path)]) == 2
