from __future__ import annotations

from pathlib import Path

import pytest

from bancada.evals.dataset import Caso, carregar_dataset
from bancada.loja.estado import EstadoLoja, carregar_estado

RAIZ = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def raiz() -> Path:
    return RAIZ


@pytest.fixture(scope="session")
def estado_base() -> EstadoLoja:
    return carregar_estado(RAIZ / "data" / "loja_demo")


@pytest.fixture
def estado(estado_base: EstadoLoja) -> EstadoLoja:
    return estado_base.copia()


@pytest.fixture(scope="session")
def casos() -> list[Caso]:
    return carregar_dataset(RAIZ / "data" / "datasets" / "v0.2" / "casos.jsonl")


@pytest.fixture(scope="session")
def casos_por_id(casos: list[Caso]) -> dict[str, Caso]:
    return {c.id: c for c in casos}
