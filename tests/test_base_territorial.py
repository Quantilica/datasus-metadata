"""`base-territorial`: partição e nome dos 21 arquivos reais, sem rede.

A fixture `fixtures/base_territorial_listagem.json` guarda a listagem crua (nome,
caminho, data, extensão e tamanho) dos 21 arquivos de `/territorio/tabelas`, tirada
de `metadata/data/` em 28/11/2026. O FTP é substituído por essa lista; o parser é o
do gerador.

    PYTHONPATH=src python -m pytest -q -p no:cacheprovider
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from datasus_metadata import fetcher, meta, updater

FIXTURE = Path(__file__).parent / "fixtures" / "base_territorial_listagem.json"
DATASET = "base-territorial"


@pytest.fixture(scope="module")
def listagem() -> list[dict]:
    """A listagem crua, como `list_files` a devolve (datetime já convertido)."""
    brutos = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return [{**r, "datetime": dt.datetime.fromisoformat(r["datetime"])} for r in brutos]


@pytest.fixture
def ftp_falso(monkeypatch, listagem):
    """Troca a listagem do FTP pela fixture (só o diretório de `base-territorial`)."""

    def falso(ftp, directory, *args, **kwargs):
        assert directory == "/territorio/tabelas"
        return [dict(r) for r in listagem]

    monkeypatch.setattr(fetcher, "list_files", falso)


def test_fixture_tem_os_21_arquivos(listagem):
    assert len(listagem) == 21
    assert len({r["full_path"] for r in listagem}) == 21
    # os quatro zips de 02/07/2024 que colidiam no nome local
    assert sum(r["datetime"].date() == dt.date(2024, 7, 2) for r in listagem) == 4


def test_particao_e_o_nome_sem_extensao_em_minusculas(ftp_falso, listagem):
    arquivos = fetcher.list_dataset_files(None, DATASET)
    assert len(arquivos) == 21
    por_caminho = {a.full_path: a for a in arquivos}
    for bruto in listagem:
        a = por_caminho[bruto["full_path"]]
        esperado = bruto["filename"].rsplit(".", 1)[0].lower()
        assert (a.partition.uf, a.partition.year, a.partition.month) == (
            None,
            None,
            None,
        )
        assert a.partition.subpartition == esperado
        assert str(a.partition) == esperado
        assert (a.filename, a.size, a.datetime, a.extension) == (
            bruto["filename"],
            bruto["size"],
            bruto["datetime"],
            "zip",
        )
        assert a.dataset == DATASET and a.preliminary is False
    # nome com espaço e hífen do FTP, preservados
    assert "11-base territorial_nov24" in {a.partition.subpartition for a in arquivos}
    assert "02-base_territorio_fev24" in {a.partition.subpartition for a in arquivos}


def test_nome_local_e_unico_e_leva_a_particao(ftp_falso):
    """Nome local `{dataset}_{partição}@AAAAMMDD.zip`: 21 distintos."""
    nomes = [
        f"{a.dataset}_{a.partition}@{a.datetime:%Y%m%d}.{a.extension}"
        for a in fetcher.list_dataset_files(None, DATASET)
    ]
    assert len(set(nomes)) == 21
    assert "base-territorial_02-base_territorio_fev24@20240702.zip" in nomes
    assert not any(n.startswith("base-territorial@") for n in nomes)


def test_json_gerado_traz_a_subparticao(ftp_falso, monkeypatch, tmp_path):
    """O que `update_data_files` grava em `metadata/data/base-territorial.json`."""
    monkeypatch.setattr(updater, "datasets", {DATASET: meta.datasets[DATASET]})
    updater.update_data_files(None, tmp_path)
    registros = json.loads((tmp_path / f"{DATASET}.json").read_text(encoding="utf-8"))
    assert len(registros) == 21
    for r in registros:
        assert r["partition"] == {
            "uf": None,
            "year": None,
            "month": None,
            "subpartition": r["filename"].rsplit(".", 1)[0].lower(),
        }
        assert set(r) == {
            "filename",
            "full_path",
            "datetime",
            "extension",
            "size",
            "dataset",
            "partition",
            "preliminary",
        }


def test_outros_padroes_seguem_iguais():
    """O `case` novo não mexe nos demais: `sia-pa` mantém a subpartição de uma letra."""
    from datasus_metadata.remote_files import get_pattern, parse_filename

    periodo = meta.datasets["sia-pa"]["periods"][-1]
    m = get_pattern(periodo).match("pasp1112a.dbc")
    assert parse_filename(m, periodo["filename_pattern"]) == {
        "uf": "sp",
        "year": 2011,
        "month": 12,
        "subpartition": "a",
    }


def test_igual_ao_list_dataset_files_do_datasus_fetcher(monkeypatch, listagem):
    """Mesma partição e campos do `datasus-fetcher` (só roda com ele instalado)."""
    pytest.importorskip("datasus_fetcher")
    from datasus_fetcher import fetcher as fetcher_fetcher

    monkeypatch.setattr(
        fetcher_fetcher,
        "_list_dir_for",
        lambda ftp, directory, dataset=None, **kw: [dict(r) for r in listagem],
    )
    monkeypatch.setattr(
        fetcher,
        "list_files",
        lambda ftp, directory, *a, **kw: [dict(r) for r in listagem],
    )

    def chave(f, sub):
        p = f.partition
        return (
            f.full_path,
            f.size,
            f.datetime,
            f.extension,
            f.filename,
            f.dataset,
            f.preliminary,
            p.uf,
            p.year,
            p.month,
            sub,
            str(p),
        )

    do_fetcher = sorted(
        chave(f, f.partition.version)
        for f in fetcher_fetcher.list_dataset_files(None, DATASET)
    )
    do_gerador = sorted(
        chave(f, f.partition.subpartition)
        for f in fetcher.list_dataset_files(None, DATASET)
    )
    assert len(do_gerador) == 21
    assert do_gerador == do_fetcher


def test_definicoes_de_datasets_iguais_as_do_datasus_fetcher():
    """`meta` do gerador e do fetcher: mesmos datasets, diretórios e padrões."""
    fetcher_meta = pytest.importorskip("datasus_fetcher.meta")
    assert meta.datasets.keys() == fetcher_meta.datasets.keys()
    for slug, d in meta.datasets.items():
        outro = fetcher_meta.datasets[slug]
        assert d["periods"] == outro["periods"], slug
        assert d["partition"] == outro["partition"], slug
    assert meta.docs == fetcher_meta.docs
    assert meta.auxiliary_tables == fetcher_meta.auxiliary_tables
