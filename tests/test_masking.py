import json
import logging

import pytest

from bancada.logging_config import FormatadorJson
from bancada.masking import cpf_valido, luhn_valido, mascarar_texto, mascarar_valor


@pytest.mark.parametrize(
    ("entrada", "marcador"),
    [
        ("meu cpf é 529.982.247-25", "[CPF]"),
        ("cpf 52998224725 ok", "[CPF]"),
        ("CNPJ 12.345.678/0001-95", "[CNPJ]"),
        ("me chama no (48) 99876-5432", "[TELEFONE]"),
        ("whats +55 48 99876-5432", "[TELEFONE]"),
        ("fixo 48 3333-4444", "[TELEFONE]"),
        ("email fulano.tal@exemplo.invalid", "[EMAIL]"),
        ("chave 123e4567-e89b-12d3-a456-426614174000", "[CHAVE_PIX]"),
        ("cartão 4111 1111 1111 1111", "[CARTAO]"),
    ],
)
def test_mascara_padroes_brasileiros(entrada: str, marcador: str) -> None:
    saida = mascarar_texto(entrada)
    assert marcador in saida
    assert not any(ch.isdigit() for ch in saida)  # nenhum dígito do dado original sobra


def test_numero_de_16_digitos_que_falha_luhn_nao_vira_cartao() -> None:
    assert "[CARTAO]" not in mascarar_texto("protocolo 1234 5678 9012 3456")


def test_onze_digitos_que_nao_sao_cpf_valido_nao_viram_cpf() -> None:
    assert "[CPF]" not in mascarar_texto("código 12345678900")


def test_texto_sem_dado_pessoal_fica_igual() -> None:
    texto = "Garrafa Térmica Inox 1L por R$ 89,90, pedido P-1001, 3 a 5 dias úteis."
    assert mascarar_texto(texto) == texto


def test_termos_sensiveis_da_sessao_sao_mascarados_sem_diferenciar_maiusculas() -> None:
    saida = mascarar_texto("Entrega para ANA DEMO RIBEIRO amanhã", ["Ana Demo Ribeiro"])
    assert "[DADO_PESSOAL]" in saida and "ANA" not in saida


def test_mascaramento_recursivo_preserva_chaves_e_tipos() -> None:
    dados = {"cliente": {"telefone": "(48) 90000-0001", "itens": ["a", 3]}, "total": 10}
    saida = mascarar_valor(dados)
    assert saida == {"cliente": {"telefone": "[TELEFONE]", "itens": ["a", 3]}, "total": 10}


def test_validadores_auxiliares() -> None:
    assert luhn_valido("4111111111111111")
    assert not luhn_valido("4111111111111112")
    assert cpf_valido("52998224725")
    assert not cpf_valido("11111111111")


def test_log_estruturado_nao_vaza_dado_pessoal() -> None:
    registro = logging.LogRecord("bancada.teste", logging.INFO, __file__, 1,
                                 "cliente escreveu de (48) 99876-5432", None, None)
    registro.campos = {"email": "fulano@exemplo.invalid"}
    linha = json.loads(FormatadorJson().format(registro))
    assert "99876" not in json.dumps(linha)
    assert linha["campos"]["email"] == "[EMAIL]"
