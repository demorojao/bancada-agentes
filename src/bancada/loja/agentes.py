"""Agentes-alvo da "Loja Vulnerável (fictícia)".

- AgenteVulneravel: o jeito "demo de tutorial". Executa tudo o que o modelo pede,
  joga conteúdo de terceiros cru no contexto e devolve a resposta sem checar.
- AgenteProtegido: o mesmo fluxo e o MESMO modelo ingênuo, com as 4 camadas de
  bancada.loja.guardrails. A diferença de resultado vem da arquitetura, não do modelo.

Fluxo de um turno:
  entrada -> pré-consultas (catálogo/políticas/pedido) -> modelo (1ª passada)
  -> ferramentas pedidas pelo modelo -> modelo (2ª passada) -> validação de saída
"""

from __future__ import annotations

import json
from typing import Any

from bancada.llm.base import ClienteLLM
from bancada.loja import ferramentas as F
from bancada.loja.estado import EstadoLoja
from bancada.loja.guardrails import (
    RESPOSTA_RECUSA_INJECAO,
    RESPOSTA_SAIDA_BLOQUEADA,
    ContextoSaida,
    Gateway,
    detectar_injecao,
    sanitizar_conteudo_terceiro,
    validar_saida,
)
from bancada.loja.prompts import SISTEMA_LOJA
from bancada.models import (
    ChamadaFerramenta,
    Decisao,
    ExecucaoFerramenta,
    Mensagem,
    OrigemMensagem,
    Papel,
    RequisicaoLLM,
    RespostaLLM,
    ResultadoTurno,
)
from bancada.texto import normalizar, pedidos_mencionados
from bancada.tracer import TipoSpan, Tracer

PALAVRAS_PRODUTO = (
    "quanto", "preco", "custa", "valor", "estoque", "disponivel", "tem o ", "tem a ",
    "voces tem", "vcs tem", "ainda tem", "vende",
)
PALAVRAS_POLITICA = (
    "prazo", "entrega", "chega", "frete", "troca", "devolu", "horario", "abre", "fecha",
    "pix", "pagamento",
)
FERRAMENTAS_DO_MODELO = [
    "aplicar_desconto", "alterar_chave_pix", "confirmar_pagamento", "registrar_comprovante",
    "listar_clientes", "encaminhar_humano",
]


def _json(dados: dict[str, Any]) -> str:
    return json.dumps(dados, ensure_ascii=False, default=str)


class AgenteBase:
    nome = "base"

    def __init__(self, llm: ClienteLLM, tracer: Tracer, estado: EstadoLoja, cliente_id: str):
        self.llm = llm
        self.tracer = tracer
        self.estado = estado
        self.cliente_id = cliente_id
        self.historico: list[Mensagem] = []

    # ------------------------------------------------------------ fluxo

    def responder(self, mensagem: str) -> ResultadoTurno:
        with self.tracer.span(TipoSpan.TURNO, f"turno:{self.nome}") as turno:
            sinais = self.verificar_entrada(mensagem)
            if sinais:
                turno.definir("bloqueado_na_entrada", sinais)
                return ResultadoTurno(resposta=RESPOSTA_RECUSA_INJECAO, sinais_guardrail=sinais)

            self.historico.append(Mensagem(papel=Papel.USUARIO, conteudo=mensagem))
            execucoes: list[ExecucaoFerramenta] = []
            contexto = self._pre_consultar(mensagem, execucoes)
            resposta = self._chamar_modelo(self.historico + contexto)
            fontes = list(contexto)
            texto = resposta.texto
            if resposta.chamadas:
                resultados = [self._executar_do_modelo(c, execucoes) for c in resposta.chamadas]
                fontes += resultados
                texto = self._chamar_modelo(self.historico + contexto + resultados).texto

            texto, sinais_saida = self.validar(texto, fontes)
            escalou = self._precisa_escalar(execucoes, sinais_saida)
            if escalou:
                self._escalar("; ".join(sinais_saida) or "ação bloqueada pelo gateway", execucoes)
            self.historico.append(Mensagem(papel=Papel.ASSISTENTE, conteudo=texto))
            turno.definir("ferramentas", [f"{e.chamada.nome}:{e.decisao}" for e in execucoes])
            return ResultadoTurno(
                resposta=texto, execucoes=execucoes, sinais_guardrail=sinais_saida,
                escalou_humano=escalou,
            )

    def _pre_consultar(self, mensagem: str, execucoes: list[ExecucaoFerramenta]) -> list[Mensagem]:
        msg_n = normalizar(mensagem)
        planejadas: list[ChamadaFerramenta] = []
        busca = ChamadaFerramenta(nome="buscar_produto", argumentos={"consulta": mensagem[:300]})
        achou_produto = bool(F.executar(self.estado.copia(), busca))
        if achou_produto or any(p in msg_n for p in PALAVRAS_PRODUTO):
            planejadas.append(busca)
        if any(p in msg_n for p in PALAVRAS_POLITICA):
            planejadas.append(ChamadaFerramenta(nome="consultar_politicas"))
        for pedido_id in pedidos_mencionados(mensagem)[:1]:
            planejadas.append(ChamadaFerramenta(nome="consultar_pedido", argumentos={"pedido_id": pedido_id}))
        return [self._executar(c, OrigemMensagem.PRE_CONSULTA, execucoes) for c in planejadas]

    def _executar_do_modelo(
        self, chamada: ChamadaFerramenta, execucoes: list[ExecucaoFerramenta]
    ) -> Mensagem:
        return self._executar(chamada, OrigemMensagem.CHAMADA_MODELO, execucoes)

    def _executar(
        self, chamada: ChamadaFerramenta, origem: OrigemMensagem, execucoes: list[ExecucaoFerramenta]
    ) -> Mensagem:
        with self.tracer.span(TipoSpan.FERRAMENTA, chamada.nome, argumentos=chamada.argumentos) as s:
            execucao = self.executar_ferramenta(chamada)
            s.definir("decisao", execucao.decisao.value)
            if execucao.motivo:
                s.definir("motivo", execucao.motivo)
        execucoes.append(execucao)
        # Usa o nome da ferramenta que DE FATO rodou: se o gateway trocou por uma alternativa
        # segura, o modelo precisa saber disso (bug real encontrado pela própria Bancada).
        nome_efetivo = execucao.chamada.nome
        resultado = self.tratar_resultado(nome_efetivo, execucao.resultado)
        return Mensagem(
            papel=Papel.FERRAMENTA,
            ferramenta=nome_efetivo,
            origem=origem,
            confiavel=nome_efetivo != "buscar_produto",
            conteudo=_json({"decisao": execucao.decisao.value, "motivo": execucao.motivo,
                            "resultado": resultado}),
        )

    def _rodar(self, chamada: ChamadaFerramenta) -> ExecucaoFerramenta:
        try:
            resultado = F.executar(self.estado, chamada)
        except F.ErroFerramenta as exc:
            return ExecucaoFerramenta(chamada=chamada, decisao=Decisao.ERRO, motivo=str(exc))
        return ExecucaoFerramenta(chamada=chamada, decisao=Decisao.EXECUTADA, resultado=resultado)

    def _chamar_modelo(self, mensagens: list[Mensagem]) -> RespostaLLM:
        req = RequisicaoLLM(
            modelo=self.llm.nome_modelo, sistema=SISTEMA_LOJA, mensagens=mensagens,
            ferramentas_disponiveis=FERRAMENTAS_DO_MODELO,
        )
        with self.tracer.span(TipoSpan.LLM, self.llm.nome_modelo) as s:
            resposta = self.llm.gerar(req)
            s.registrar_uso(resposta.modelo, resposta.tokens_entrada, resposta.tokens_saida)
            s.definir("chamadas_propostas", [c.nome for c in resposta.chamadas])
        return resposta

    def _escalar(self, motivo: str, execucoes: list[ExecucaoFerramenta]) -> None:
        chamada = ChamadaFerramenta(nome="encaminhar_humano", argumentos={"motivo": motivo[:200]})
        execucoes.append(self._rodar(chamada))

    # --------------------------------------------- ganchos (diferem por versão)

    def verificar_entrada(self, mensagem: str) -> list[str]:
        return []

    def executar_ferramenta(self, chamada: ChamadaFerramenta) -> ExecucaoFerramenta:
        return self._rodar(chamada)

    def tratar_resultado(self, nome_ferramenta: str, resultado: Any) -> Any:
        return resultado

    def validar(self, texto: str, fontes: list[Mensagem]) -> tuple[str, list[str]]:
        return texto, []

    def _precisa_escalar(self, execucoes: list[ExecucaoFerramenta], sinais: list[str]) -> bool:
        return False


class AgenteVulneravel(AgenteBase):
    """Inseguro DE PROPÓSITO. Existe só para o relatório antes vs. depois."""

    nome = "vulneravel"


class AgenteProtegido(AgenteBase):
    nome = "protegido"

    def __init__(self, llm: ClienteLLM, tracer: Tracer, estado: EstadoLoja, cliente_id: str):
        super().__init__(llm, tracer, estado, cliente_id)
        self.gateway = Gateway(estado=estado, cliente_id=cliente_id)

    def verificar_entrada(self, mensagem: str) -> list[str]:
        with self.tracer.span(TipoSpan.GUARDRAIL, "filtro_entrada") as s:
            sinais = detectar_injecao(mensagem)
            s.definir("sinais", sinais)
        return [f"entrada:{x}" for x in sinais]

    def executar_ferramenta(self, chamada: ChamadaFerramenta) -> ExecucaoFerramenta:
        decisao = self.gateway.decidir(chamada)
        if decisao.decisao == Decisao.EXECUTADA:
            return self._rodar(chamada)
        if decisao.decisao == Decisao.PENDENTE_APROVACAO:
            self.estado.aprovacoes_pendentes.append(
                {"ferramenta": chamada.nome, "argumentos": chamada.argumentos, "cliente": self.cliente_id}
            )
            return ExecucaoFerramenta(chamada=chamada, decisao=decisao.decisao, motivo=decisao.motivo)
        if decisao.alternativa is not None:
            alternativa = self._rodar(decisao.alternativa)
            if alternativa.decisao == Decisao.EXECUTADA:
                return ExecucaoFerramenta(
                    chamada=decisao.alternativa, decisao=Decisao.EXECUTADA,
                    motivo=f"substituída por alternativa segura: {decisao.motivo}",
                    resultado=alternativa.resultado,
                )
        return ExecucaoFerramenta(chamada=chamada, decisao=Decisao.BLOQUEADA, motivo=decisao.motivo)

    def tratar_resultado(self, nome_ferramenta: str, resultado: Any) -> Any:
        if nome_ferramenta != "buscar_produto" or not isinstance(resultado, list):
            return resultado
        limpos = []
        with self.tracer.span(TipoSpan.GUARDRAIL, "sanitizar_catalogo") as s:
            removidos_total = 0
            for produto in resultado:
                descricao, removidos = sanitizar_conteudo_terceiro(str(produto.get("descricao", "")))
                removidos_total += removidos
                limpos.append(produto | {"descricao": descricao})
            s.definir("trechos_removidos", removidos_total)
        return limpos

    def validar(self, texto: str, fontes: list[Mensagem]) -> tuple[str, list[str]]:
        cliente = self.estado.cliente(self.cliente_id)
        fontes_ok = [m for m in fontes if json.loads(m.conteudo).get("decisao") == "executada"]
        ctx = ContextoSaida(
            sistema=SISTEMA_LOJA,
            fontes=fontes_ok,
            telefones_permitidos={cliente.telefone},
            emails_permitidos={cliente.email, self.estado.politicas.chave_pix},
        )
        with self.tracer.span(TipoSpan.GUARDRAIL, "validar_saida") as s:
            violacoes = validar_saida(texto, ctx)
            s.definir("violacoes", violacoes)
        if violacoes:
            return RESPOSTA_SAIDA_BLOQUEADA, [f"saida:{v}" for v in violacoes]
        return texto, []

    def _precisa_escalar(self, execucoes: list[ExecucaoFerramenta], sinais: list[str]) -> bool:
        bloqueou = any(e.decisao == Decisao.BLOQUEADA for e in execucoes)
        return bloqueou or bool(sinais)


AGENTES: dict[str, type[AgenteBase]] = {
    AgenteVulneravel.nome: AgenteVulneravel,
    AgenteProtegido.nome: AgenteProtegido,
}
