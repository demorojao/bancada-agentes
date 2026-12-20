"""Interface única para qualquer modelo (falso ou real)."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from bancada.models import RequisicaoLLM, RespostaLLM


class ErroLLM(RuntimeError):
    """Falha ao gerar resposta (rede, cota, formato inválido)."""


@runtime_checkable
class ClienteLLM(Protocol):
    """Contrato mínimo: recebe uma requisição validada e devolve uma resposta validada.

    Implementações:
    - FakeLLM (bancada.llm.fake): determinística, sem rede, sem custo real.
    - ProvedorRealStub (bancada.llm.provedor_stub): interface documentada, não implementada no MVP.
    """

    nome_modelo: str

    def gerar(self, requisicao: RequisicaoLLM) -> RespostaLLM: ...
