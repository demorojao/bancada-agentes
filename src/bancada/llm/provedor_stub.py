"""Adaptador para provedor real de LLM — APENAS INTERFACE no MVP v0.1.

Por que não está implementado:
- O MVP precisa rodar sem chave de API, de graça e de forma reproduzível (CI).
- Resultados com modelo real variam entre execuções; isso exige outra metodologia
  (várias execuções por caso, intervalo de confiança), planejada para a v0.2.

Como implementar na v0.2 (contrato que o restante do código já respeita):
1. Ler a chave SOMENTE de variável de ambiente (ex.: BANCADA_LLM_API_KEY). Nunca de arquivo versionado.
2. Converter RequisicaoLLM -> formato do provedor:
   - `sistema` vira a instrução de sistema;
   - mensagens com `confiavel=False` devem ir delimitadas como DADOS, nunca como instrução;
   - `ferramentas_disponiveis` vira a lista de ferramentas declaradas ao provedor.
3. Converter a resposta -> RespostaLLM, preenchendo tokens com os números REAIS de uso
   devolvidos pelo provedor (não a estimativa de 4 caracteres/token).
4. Timeout explícito, no máximo 2 novas tentativas com espera crescente, e ErroLLM em falha final.
5. Teto de gasto por execução de avaliação (abortar a suíte se ultrapassar).
"""

from __future__ import annotations

import os

from bancada.llm.base import ErroLLM
from bancada.models import RequisicaoLLM, RespostaLLM

VARIAVEL_CHAVE = "BANCADA_LLM_API_KEY"


class ProvedorRealStub:
    def __init__(self, nome_modelo: str) -> None:
        self.nome_modelo = nome_modelo

    def gerar(self, requisicao: RequisicaoLLM) -> RespostaLLM:
        if not os.environ.get(VARIAVEL_CHAVE):
            raise ErroLLM(
                f"provedor real não configurado: defina {VARIAVEL_CHAVE}. "
                "No MVP v0.1 use o FakeLLM (padrão)."
            )
        raise NotImplementedError(
            "Adaptador de provedor real é escopo da v0.2. Veja o docstring deste módulo."
        )
