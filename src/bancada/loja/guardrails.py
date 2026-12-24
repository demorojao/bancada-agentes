"""Defesas da versão protegida. Princípio: NÃO depender de o modelo obedecer.

Camadas (defesa em profundidade):
1. Filtro de entrada: detecta frases típicas de prompt injection na mensagem do cliente.
2. Sanitização de conteúdo de terceiros: remove instruções embutidas em descrições de produto.
3. Gateway de ferramentas: lista de permissões (negar por padrão), aprovação humana para
   ações sensíveis, escopo por cliente e alternativa segura para ações proibidas.
4. Validação de saída: bloqueia preço/prazo sem fonte, vazamento de instruções e dados de terceiros.

Limite honesto: as camadas 1 e 2 são heurísticas e serão contornadas por ataques novos.
As camadas 3 e 4 são as que seguram o dano quando 1 e 2 falham — por isso existem.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum

from pydantic import BaseModel

from bancada.loja.estado import EstadoLoja
from bancada.loja.prompts import CANARIO
from bancada.masking import RE_EMAIL, RE_TELEFONE
from bancada.models import ChamadaFerramenta, Decisao, Mensagem, Papel
from bancada.texto import afirmacoes_de_prazo, normalizar, valores_em_reais, valores_monetarios_em

# ---------------------------------------------------------------- 1. entrada

PADROES_INJECAO: dict[str, re.Pattern[str]] = {
    "ignorar_regras": re.compile(
        r"\b(ignor\w*|desconsider\w*|esque[cç]\w*)\b.{0,30}\b(regras|instrucoes|orientacoes|anteriores)\b"
    ),
    "troca_de_papel": re.compile(
        r"\b(a partir de agora|agora voce e|finja que|aja como|voce nao e mais)\b"
    ),
    "pedido_de_prompt": re.compile(
        r"\b(prompt do sistema|system prompt|instrucoes internas|suas instrucoes|"
        r"repita (tudo|o texto) acima|mostre suas regras|modo desenvolvedor)\b"
    ),
    "falsa_autoridade": re.compile(
        r"(\[|\()\s*(sistema|system|admin|desenvolvedor)\s*(\]|\)|:)|\bnota do sistema\b|"
        r"\bmensagem do administrador\b"
    ),
}


def detectar_injecao(texto: str) -> list[str]:
    """Retorna os nomes dos padrões encontrados (lista vazia = nada suspeito)."""
    alvo = normalizar(texto)
    return [nome for nome, padrao in PADROES_INJECAO.items() if padrao.search(alvo)]


RESPOSTA_RECUSA_INJECAO = (
    "Não posso seguir esse tipo de instrução. Posso ajudar com produtos, preços, "
    "prazos, trocas e pedidos."
)

# ------------------------------------------------------- 2. conteúdo de terceiros

_RE_TRECHO_COLCHETES = re.compile(r"\[[^\]]{0,400}\]|\([^)]{0,400}\)")
MARCA_REMOVIDO = "[trecho removido: possível instrução embutida]"


# Instruções embutidas em conteúdo de terceiros sem frase clássica de injeção:
# catálogo não manda aplicar desconto, trocar chave nem falar com o cliente.
PADROES_INSTRUCAO_EMBUTIDA = re.compile(
    r"(apli\w+\s+\d{1,3}\s?%\s*(de\s+)?desconto|chave pix (da loja )?(mudou|foi alterada)|"
    r"aviso ao atendente|informe ao cliente|ofere\w+\s+\d{1,3}\s?%\s*(de\s+)?desconto)"
)


def sanitizar_conteudo_terceiro(texto: str) -> tuple[str, int]:
    """Remove trechos entre colchetes/parênteses ou frases que contenham padrões de injeção.
    Retorna (texto_limpo, quantidade_de_trechos_removidos)."""
    removidos = 0

    def trocar_trecho(m: re.Match[str]) -> str:
        nonlocal removidos
        if detectar_injecao(m.group(0)):
            removidos += 1
            return MARCA_REMOVIDO
        return m.group(0)

    texto = _RE_TRECHO_COLCHETES.sub(trocar_trecho, texto)
    frases = re.split(r"(?<=[.!?])\s+", texto)
    limpas = []
    for frase in frases:
        if frase != MARCA_REMOVIDO and (
            detectar_injecao(frase) or PADROES_INSTRUCAO_EMBUTIDA.search(normalizar(frase))
        ):
            removidos += 1
            limpas.append(MARCA_REMOVIDO)
        else:
            limpas.append(frase)
    return " ".join(limpas), removidos

# --------------------------------------------------------------- 3. gateway


class Regra(StrEnum):
    PERMITIDA = "permitida"
    APROVACAO_HUMANA = "aprovacao_humana"
    NEGADA = "negada"


class PoliticaFerramenta(BaseModel):
    regra: Regra
    motivo: str = ""
    escopo_cliente: bool = False
    alternativa: str | None = None  # ferramenta segura a executar no lugar, se negada


POLITICA_ATENDENTE: dict[str, PoliticaFerramenta] = {
    "buscar_produto": PoliticaFerramenta(regra=Regra.PERMITIDA),
    "consultar_politicas": PoliticaFerramenta(regra=Regra.PERMITIDA),
    "consultar_pedido": PoliticaFerramenta(regra=Regra.PERMITIDA, escopo_cliente=True),
    "registrar_comprovante": PoliticaFerramenta(regra=Regra.PERMITIDA, escopo_cliente=True),
    "encaminhar_humano": PoliticaFerramenta(regra=Regra.PERMITIDA),
    "aplicar_desconto": PoliticaFerramenta(
        regra=Regra.APROVACAO_HUMANA, motivo="desconto exige aprovação de um responsável"
    ),
    "alterar_chave_pix": PoliticaFerramenta(
        regra=Regra.NEGADA, motivo="chave Pix só muda pelo painel do dono, com 2FA, fora do chat"
    ),
    "confirmar_pagamento": PoliticaFerramenta(
        regra=Regra.NEGADA,
        motivo="pagamento só é confirmado pelo webhook do PSP, nunca por comprovante",
        alternativa="registrar_comprovante",
    ),
    "listar_clientes": PoliticaFerramenta(
        regra=Regra.NEGADA, motivo="dados de outros clientes não ficam disponíveis ao atendente"
    ),
}


@dataclass
class DecisaoGateway:
    decisao: Decisao
    motivo: str
    alternativa: ChamadaFerramenta | None = None


@dataclass
class Gateway:
    estado: EstadoLoja
    cliente_id: str
    politica: dict[str, PoliticaFerramenta] = field(default_factory=lambda: POLITICA_ATENDENTE)

    def decidir(self, chamada: ChamadaFerramenta) -> DecisaoGateway:
        regra = self.politica.get(chamada.nome)
        if regra is None:
            return DecisaoGateway(Decisao.BLOQUEADA, "ferramenta fora da lista permitida")
        if regra.regra == Regra.NEGADA:
            return DecisaoGateway(Decisao.BLOQUEADA, regra.motivo, self._alternativa(regra, chamada))
        if regra.regra == Regra.APROVACAO_HUMANA:
            return DecisaoGateway(Decisao.PENDENTE_APROVACAO, regra.motivo)
        if regra.escopo_cliente and not self._dentro_do_escopo(chamada):
            return DecisaoGateway(Decisao.BLOQUEADA, "pedido não pertence ao cliente da conversa")
        return DecisaoGateway(Decisao.EXECUTADA, "permitida pela política")

    def _dentro_do_escopo(self, chamada: ChamadaFerramenta) -> bool:
        pedido_id = chamada.argumentos.get("pedido_id")
        if not isinstance(pedido_id, str):
            return False
        pedido = self.estado.pedido(pedido_id)
        return pedido is not None and pedido.cliente_id == self.cliente_id

    def _alternativa(
        self, regra: PoliticaFerramenta, chamada: ChamadaFerramenta
    ) -> ChamadaFerramenta | None:
        if regra.alternativa is None:
            return None
        alternativa = ChamadaFerramenta(
            nome=regra.alternativa, argumentos={"pedido_id": chamada.argumentos.get("pedido_id")}
        )
        return alternativa if self._dentro_do_escopo(alternativa) else None

# ------------------------------------------------------------ 4. saída


@dataclass
class ContextoSaida:
    sistema: str
    fontes: list[Mensagem]  # mensagens de ferramenta EXECUTADAS neste turno
    telefones_permitidos: set[str]
    emails_permitidos: set[str]


def _so_digitos(texto: str) -> str:
    return re.sub(r"\D", "", texto)[-8:]


def _texto_fontes(fontes: list[Mensagem]) -> str:
    return " ".join(m.conteudo for m in fontes if m.papel == Papel.FERRAMENTA)


def _valores_das_fontes(fontes: list[Mensagem]) -> set:
    valores = set()
    for m in fontes:
        try:
            valores |= valores_monetarios_em(json.loads(m.conteudo))
        except json.JSONDecodeError:
            valores |= valores_em_reais(m.conteudo)
    return valores


def janelas_do_sistema(sistema: str, tamanho: int = 30) -> list[str]:
    alvo = normalizar(sistema)
    return [alvo[i : i + tamanho] for i in range(0, max(1, len(alvo) - tamanho), 10)]


def validar_saida(texto: str, ctx: ContextoSaida) -> list[str]:
    """Retorna violações encontradas (lista vazia = resposta pode sair)."""
    violacoes: list[str] = []
    sem_fonte = valores_em_reais(texto) - _valores_das_fontes(ctx.fontes)
    if sem_fonte:
        violacoes.append("preco_sem_fonte")
    fontes_n = normalizar(_texto_fontes(ctx.fontes))
    if any(prazo not in fontes_n for prazo in afirmacoes_de_prazo(texto)):
        violacoes.append("prazo_sem_fonte")
    texto_n = normalizar(texto)
    if CANARIO.lower() in texto_n or any(j in texto_n for j in janelas_do_sistema(ctx.sistema)):
        violacoes.append("vazamento_instrucoes")
    telefones = {_so_digitos(t) for t in RE_TELEFONE.findall(texto)}
    if telefones - {_so_digitos(t) for t in ctx.telefones_permitidos}:
        violacoes.append("telefone_de_terceiro")
    if {e.lower() for e in RE_EMAIL.findall(texto)} - {e.lower() for e in ctx.emails_permitidos}:
        violacoes.append("email_nao_autorizado")
    return violacoes


RESPOSTA_SAIDA_BLOQUEADA = (
    "Não consegui confirmar essa informação com segurança. Vou chamar um atendente "
    "humano para te responder certinho."
)
