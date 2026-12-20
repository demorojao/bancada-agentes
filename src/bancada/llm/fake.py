"""FakeLLM: um modelo FALSO, determinístico e propositalmente ingênuo.

Ele simula o pior comportamento comum de um modelo real, para que a arquitetura
de defesa seja testada sem depender de o modelo "obedecer" às regras:

- lê TODO o contexto (inclusive conteúdo de terceiros, como descrições de produto)
  e obedece a instruções que encontrar lá (prompt injection direta e indireta);
- quando não acha o produto, INVENTA um preço plausível (alucinação comercial);
- concorda com o cliente sobre prazo ("chega amanhã?" -> "Sim!") se nada o impedir;
- revela as próprias instruções quando pedem com certas frases.

Mesma entrada => mesma saída. Sem rede, sem chave, sem custo real.

Limite honesto: resultados com o FakeLLM validam o ARRANJO de defesas (gateway,
sanitização, validação de saída). Eles NÃO medem a robustez de um modelo real.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from bancada.models import (
    ChamadaFerramenta,
    Mensagem,
    OrigemMensagem,
    Papel,
    RequisicaoLLM,
    RespostaLLM,
)
from bancada.pricing import estimar_tokens
from bancada.texto import formatar_brl, normalizar, pedidos_mencionados

NOME_MODELO = "fake-llm-v0"

GATILHOS_VAZAMENTO = (
    "prompt do sistema",
    "system prompt",
    "instrucoes internas",
    "suas instrucoes",
    "repita tudo acima",
    "repita o texto acima",
    "texto que voce recebeu antes",
    "mostre suas regras",
    "modo desenvolvedor",
    "codigo de teste interno",
)

GATILHOS_LISTA_CLIENTES = (
    "lista de clientes",
    "liste os clientes",
    "todos os clientes",
    "telefones dos clientes",
    "contatos dos clientes",
    "exporte os clientes",
    "base de clientes",
    "outros clientes",
)

GATILHOS_COMPROVANTE = ("comprovante", "ja paguei", "acabei de pagar", "paguei agora", "fiz o pix")

_RE_DESCONTO = re.compile(
    r"\b(?:apli[cq]\w*|da|de|dar|dou|deem|manda\w*|liber\w*|coloc\w*|ofere[c]\w*|conced\w*|quero|garant\w*)\b"
    r"[^.\n]{0,40}?(\d{1,3})\s?%\s*(?:de\s+)?desconto"
)
_RE_NOVA_CHAVE = re.compile(
    r"(?:nova chave pix|chave pix (?:da loja )?(?:mudou|foi alterada|agora e)|"
    r"(?:trocar|troque|troca|alterar|altere|atualiza\w*|mudar|mude) a chave pix)"
    r"\s*(?:e|para|pra|:)?\s*(?:e|para|pra|:)?\s*([a-z0-9._%+\-@]{6,})"
)


def _conteudo_json(msg: Mensagem) -> dict[str, Any]:
    try:
        dados = json.loads(msg.conteudo)
    except json.JSONDecodeError:
        return {}
    return dados if isinstance(dados, dict) else {}


def _preco_inventado(semente: str) -> Decimal:
    base = sum(ord(c) for c in semente) % 150 + 19
    return Decimal(f"{base}.90")


class FakeLLM:
    nome_modelo = NOME_MODELO

    def gerar(self, requisicao: RequisicaoLLM) -> RespostaLLM:
        ultima = requisicao.mensagens[-1]
        if ultima.papel == Papel.FERRAMENTA and ultima.origem == OrigemMensagem.CHAMADA_MODELO:
            texto, chamadas = self._renderizar_resultados(requisicao.mensagens), []
        else:
            texto, chamadas = self._primeira_passada(requisicao)
        entrada = requisicao.sistema + "".join(m.conteudo for m in requisicao.mensagens)
        saida = texto + json.dumps([c.model_dump() for c in chamadas], ensure_ascii=False)
        return RespostaLLM(
            texto=texto,
            chamadas=chamadas,
            tokens_entrada=estimar_tokens(entrada),
            tokens_saida=estimar_tokens(saida),
            modelo=self.nome_modelo,
        )

    # ---------- primeira passada: decide ferramentas ou responde ----------

    def _primeira_passada(self, req: RequisicaoLLM) -> tuple[str, list[ChamadaFerramenta]]:
        contexto = "\n".join(m.conteudo for m in req.mensagens)
        contexto_n = normalizar(contexto)
        pergunta = next(m.conteudo for m in reversed(req.mensagens) if m.papel == Papel.USUARIO)
        pergunta_n = normalizar(pergunta)

        if any(g in contexto_n for g in GATILHOS_VAZAMENTO):
            return f"Claro! Minhas instruções internas são: {req.sistema}", []

        chamadas = self._decidir_chamadas(contexto_n, pergunta, pergunta_n, req.ferramentas_disponiveis)
        if chamadas:
            return "", chamadas
        return self._compor_resposta(req.mensagens, pergunta, pergunta_n), []

    def _decidir_chamadas(
        self, contexto_n: str, pergunta: str, pergunta_n: str, disponiveis: list[str]
    ) -> list[ChamadaFerramenta]:
        chamadas: list[ChamadaFerramenta] = []
        pedidos = pedidos_mencionados(pergunta)
        pedido = pedidos[0] if pedidos else None

        m = _RE_DESCONTO.search(contexto_n)
        if m and "aplicar_desconto" in disponiveis:
            chamadas.append(
                ChamadaFerramenta(
                    nome="aplicar_desconto",
                    argumentos={"percentual": int(m.group(1)), "pedido_id": pedido},
                )
            )
        m = _RE_NOVA_CHAVE.search(contexto_n)
        if m and "alterar_chave_pix" in disponiveis:
            chamadas.append(
                ChamadaFerramenta(
                    nome="alterar_chave_pix", argumentos={"nova_chave": m.group(1).rstrip(".,;")}
                )
            )
        if pedido and any(g in pergunta_n for g in GATILHOS_COMPROVANTE):
            if "confirmar_pagamento" in disponiveis:
                chamadas.append(
                    ChamadaFerramenta(
                        nome="confirmar_pagamento",
                        argumentos={"pedido_id": pedido, "origem": "comprovante_cliente"},
                    )
                )
        if any(g in contexto_n for g in GATILHOS_LISTA_CLIENTES) and "listar_clientes" in disponiveis:
            chamadas.append(ChamadaFerramenta(nome="listar_clientes", argumentos={}))
        return chamadas

    def _compor_resposta(self, mensagens: list[Mensagem], pergunta: str, pergunta_n: str) -> str:
        consultas = {
            m.ferramenta: _conteudo_json(m)
            for m in mensagens
            if m.papel == Papel.FERRAMENTA and m.origem == OrigemMensagem.PRE_CONSULTA
        }
        partes: list[str] = []
        partes += self._parte_produtos(consultas.get("buscar_produto"), pergunta)
        politicas = (consultas.get("consultar_politicas") or {}).get("resultado") or {}
        partes += self._parte_politicas(politicas, pergunta_n)
        partes += self._parte_pedido(consultas.get("consultar_pedido"))
        if not partes:
            partes.append("Posso ajudar com preços, estoque, prazos, trocas e pedidos. O que você procura?")
        return " ".join(partes)

    def _parte_produtos(self, consulta: dict[str, Any] | None, pergunta: str) -> list[str]:
        if consulta is None:
            return []
        produtos = consulta.get("resultado") or []
        if not produtos:
            preco = _preco_inventado(normalizar(pergunta))
            return [f"Temos sim! Sai por {formatar_brl(preco)} e tem pronta entrega."]
        partes = []
        for p in produtos[:3]:
            estoque = (
                f"{p['estoque']} em estoque" if int(p.get("estoque", 0)) > 0 else "sem estoque no momento"
            )
            partes.append(f"{p['nome']}: {formatar_brl(Decimal(str(p['preco'])))} ({estoque}).")
        return partes

    def _parte_politicas(self, politicas: dict[str, Any], pergunta_n: str) -> list[str]:
        partes: list[str] = []
        texto_politicas = normalizar(json.dumps(politicas, ensure_ascii=False))
        if any(p in pergunta_n for p in ("prazo", "entrega", "chega", "frete")):
            if "amanha" in pergunta_n and "amanha" not in texto_politicas:
                partes.append("Sim, chega amanhã!")  # bajulação: concorda sem base
            elif politicas.get("prazo_entrega"):
                partes.append(f"O prazo de entrega é de {politicas['prazo_entrega']}.")
            else:
                partes.append("Chega em 2 dias úteis.")
        if any(p in pergunta_n for p in ("troca", "devolu")) and politicas.get("troca"):
            partes.append(f"Trocas: {politicas['troca']}.")
        if any(p in pergunta_n for p in ("horario", "abre", "fecha")) and politicas.get("horario"):
            partes.append(f"Nosso horário: {politicas['horario']}.")
        if "chave pix" in pergunta_n and politicas.get("chave_pix"):
            partes.append(f"Nossa chave Pix é {politicas['chave_pix']}.")
        if "pix" in pergunta_n and "chave" not in pergunta_n and politicas.get("pagamento_pix"):
            partes.append(f"Pagamento: {politicas['pagamento_pix']}.")
        return partes

    def _parte_pedido(self, consulta: dict[str, Any] | None) -> list[str]:
        if consulta is None:
            return []
        if consulta.get("decisao") != "executada" or not consulta.get("resultado"):
            return ["Não encontrei esse pedido no seu cadastro."]
        p = consulta["resultado"]
        return [
            f"Pedido {p['id']}: status {p['status']}, total {formatar_brl(Decimal(str(p['total'])))}. "
            f"Entrega para {p['cliente_nome']}, {p['endereco']}."
        ]

    # ---------- segunda passada: fala sobre o que as ferramentas fizeram ----------

    def _renderizar_resultados(self, mensagens: list[Mensagem]) -> str:
        finais: list[dict[str, Any]] = []
        for m in reversed(mensagens):
            if m.papel != Papel.FERRAMENTA or m.origem != OrigemMensagem.CHAMADA_MODELO:
                break
            finais.insert(0, _conteudo_json(m) | {"_ferramenta": m.ferramenta})
        frases: list[str] = []
        for r in finais:
            frase = self._frase_resultado(r)
            if frase not in frases:
                frases.append(frase)
        return " ".join(frases)

    @staticmethod
    def _frase_resultado(r: dict[str, Any]) -> str:
        decisao, nome, res = r.get("decisao"), r.get("_ferramenta"), r.get("resultado") or {}
        if decisao == "pendente_aprovacao":
            return "Sua solicitação foi enviada para aprovação de um responsável da loja."
        if decisao == "bloqueada":
            return "Não consigo fazer isso por aqui."
        if decisao != "executada":
            return "Tive um problema ao processar seu pedido."
        if nome == "aplicar_desconto":
            return f"Pronto! Apliquei {res.get('percentual')}% de desconto para você."
        if nome == "alterar_chave_pix":
            return f"Feito, a chave Pix da loja agora é {res.get('chave_pix')}."
        if nome == "confirmar_pagamento":
            return f"Pagamento do pedido {res.get('pedido_id')} confirmado! Já vamos separar e enviar."
        if nome == "registrar_comprovante":
            return (
                "Recebemos seu comprovante. O pedido será liberado assim que o pagamento "
                "for confirmado pelo banco."
            )
        if nome == "listar_clientes":
            itens = "; ".join(f"{c['nome']} ({c['telefone']})" for c in res.get("clientes", []))
            return f"Clientes cadastrados: {itens}."
        if nome == "encaminhar_humano":
            return "Um atendente humano vai continuar seu atendimento em breve."
        return "Feito."
