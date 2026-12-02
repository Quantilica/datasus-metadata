"""Paridade com o `meta.py` e o casamento de nomes do `datasus-fetcher`.

O `datasus-metadata` mantém uma cópia do `meta.py` do `datasus-fetcher` (o fetcher
é a fonte da verdade: é ele que baixa; aqui só se lista). Este teste confere, sem
rede, que as duas cópias descrevem os mesmos datasets e que o casamento de nomes dá
o mesmo resultado sobre os nomes de arquivo REAIS já gravados em `metadata/data/`.

Ele só roda quando `DATASUS_FETCHER_SRC` aponta para o diretório
`src/datasus_fetcher` de um checkout do `datasus-fetcher` (os módulos são
carregados pelo caminho, sem instalar o pacote e sem a extensão em Rust):

    DATASUS_FETCHER_SRC=../datasus-fetcher/src/datasus_fetcher uv run pytest -q
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import types
from collections import defaultdict
from pathlib import Path

import pytest

from datasus_metadata import meta as meta_gerador
from datasus_metadata import remote_files as nomes_gerador

RAIZ = Path(__file__).resolve().parent.parent
DADOS = RAIZ / "metadata" / "data"
FETCHER_SRC = os.environ.get("DATASUS_FETCHER_SRC")

pytestmark = pytest.mark.skipif(
    not FETCHER_SRC, reason="DATASUS_FETCHER_SRC não definido"
)


def _carregar_fetcher():
    """Carrega `meta` e `remote_names` do fetcher como um pacote avulso."""
    pasta = Path(FETCHER_SRC or ".").resolve()
    # `remote_names` importa `quantilica.core.exceptions` só para a classe do erro.
    if "quantilica.core.exceptions" not in sys.modules:
        try:
            import quantilica.core.exceptions  # noqa: F401
        except ImportError:
            for nome in ("quantilica", "quantilica.core"):
                sys.modules.setdefault(nome, types.ModuleType(nome))
            exc = types.ModuleType("quantilica.core.exceptions")
            exc.ParseError = type("ParseError", (ValueError,), {})
            sys.modules["quantilica.core.exceptions"] = exc
    pacote = types.ModuleType("_dsf")
    pacote.__path__ = [str(pasta)]
    sys.modules["_dsf"] = pacote
    modulos = {}
    for nome in ("meta", "remote_names"):
        spec = importlib.util.spec_from_file_location(
            f"_dsf.{nome}", pasta / f"{nome}.py"
        )
        modulo = importlib.util.module_from_spec(spec)
        sys.modules[f"_dsf.{nome}"] = modulo
        spec.loader.exec_module(modulo)
        modulos[nome] = modulo
    return modulos["meta"], modulos["remote_names"]


def _particao(d: dict) -> tuple:
    """(uf, ano, mês, sufixo) com o sufixo chamado `version` ou `subpartition`."""
    return (
        d.get("uf"),
        d.get("year"),
        d.get("month"),
        d.get("version", d.get("subpartition")),
    )


def _listar(meta, nomes, dataset: str, por_diretorio: dict) -> dict:
    """O laço de `list_dataset_files`, com o FTP trocado pelos nomes gravados."""
    saida = {}
    for periodo in meta.datasets[dataset]["periods"]:
        arquivos = por_diretorio.get(periodo["dir"], [])
        if not periodo["filename_pattern"]:
            for a in arquivos:
                saida[a["full_path"]] = ((None, None, None, None), a["filename"])
            continue
        padrao = nomes.get_pattern(period=periodo)
        for a in arquivos:
            m = padrao.match(a["filename"].lower())
            if m:
                parte = nomes.parse_filename(m, periodo["filename_pattern"])
                saida[a["full_path"]] = (_particao(parte), a["filename"])
    return saida


def _agrupar(dataset: str, periodos: list[dict]) -> dict:
    """Os arquivos gravados de `dataset`, atribuídos ao diretório do período."""
    gravados = json.loads((DADOS / f"{dataset}.json").read_text(encoding="utf-8"))
    por_dir = defaultdict(list)
    for periodo in periodos:
        base = periodo["dir"].rstrip("/") + "/"
        for a in gravados:
            if a["full_path"].startswith(base):
                por_dir[periodo["dir"]].append(a)
    return por_dir


@pytest.fixture(scope="module")
def fetcher():
    return _carregar_fetcher()


def test_mesmos_datasets_diretorios_e_padroes(fetcher):
    meta_fetcher, _ = fetcher
    assert meta_gerador.datasets.keys() == meta_fetcher.datasets.keys()
    divergentes = []
    for slug, d in meta_gerador.datasets.items():
        outro = meta_fetcher.datasets[slug]
        if d["periods"] != outro["periods"]:
            divergentes.append(f"{slug}: periods")
        if d["partition"] != outro["partition"]:
            divergentes.append(f"{slug}: partition")
        if d["name"] != outro["name"]:
            divergentes.append(f"{slug}: name")
        # o fetcher chama de `group` o que o gerador chama de `source`
        if d["source"] != outro["group"]:
            divergentes.append(f"{slug}: source/group")
    assert not divergentes
    assert meta_gerador.docs == meta_fetcher.docs
    assert meta_gerador.auxiliary_tables == meta_fetcher.auxiliary_tables


def test_mesmo_casamento_de_nomes_sobre_os_arquivos_reais(fetcher):
    meta_fetcher, nomes_fetcher = fetcher
    total = 0
    divergentes = []
    for slug in sorted(meta_gerador.datasets):
        periodos = meta_gerador.datasets[slug]["periods"]
        por_dir = _agrupar(slug, periodos)
        do_gerador = _listar(meta_gerador, nomes_gerador, slug, por_dir)
        do_fetcher = _listar(meta_fetcher, nomes_fetcher, slug, por_dir)
        total += len(do_fetcher)
        if do_gerador != do_fetcher:
            divergentes.append(slug)
    assert total > 100_000
    assert not divergentes
