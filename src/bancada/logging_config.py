"""Logs estruturados em JSON, com mascaramento de dados pessoais.

Uso:
    from bancada.logging_config import configurar_logs, obter_logger
    configurar_logs()
    log = obter_logger(__name__)
    log.info("caso_avaliado", extra={"campos": {"caso_id": "BEN-001", "passou": True}})
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from bancada.masking import mascarar_valor

_CONFIGURADO = False


class FormatadorJson(logging.Formatter):
    """Uma linha JSON por evento. Mensagem e campos extras passam pelo mascaramento."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "nivel": record.levelname,
            "logger": record.name,
            "evento": mascarar_valor(record.getMessage()),
        }
        campos = getattr(record, "campos", None)
        if isinstance(campos, dict):
            payload["campos"] = mascarar_valor(campos)
        if record.exc_info:
            payload["erro_tipo"] = record.exc_info[0].__name__ if record.exc_info[0] else None
            # A mensagem da exceção pode conter dados do usuário: mascaramos.
            payload["erro"] = mascarar_valor(str(record.exc_info[1]))
        return json.dumps(payload, ensure_ascii=False)


def configurar_logs(nivel: int = logging.INFO) -> None:
    global _CONFIGURADO
    if _CONFIGURADO:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(FormatadorJson())
    raiz = logging.getLogger("bancada")
    raiz.setLevel(nivel)
    raiz.addHandler(handler)
    raiz.propagate = False
    _CONFIGURADO = True


def obter_logger(nome: str) -> logging.Logger:
    return logging.getLogger(nome if nome.startswith("bancada") else f"bancada.{nome}")
