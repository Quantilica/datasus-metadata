import json
from pathlib import Path

from datasus_metadata import updater
from datasus_metadata.meta import datasets

SLUG = next(iter(datasets))


def _arquivo(datetime: str, ano: int | None = 2024) -> dict:
    return {
        "filename": "F.dbc",
        "datetime": datetime,
        "size": 10,
        "partition": {"uf": "SP", "year": ano, "month": 1, "subpartition": None},
    }


def _gravar(base: Path, grupo: str, slug: str, dados: list) -> None:
    pasta = base / grupo
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / f"{slug}.json").write_text(json.dumps(dados))


def _indice(base: Path) -> dict:
    updater.update_index(base)
    return json.loads((base / "index.json").read_text())


def test_update_index_aceita_listas_vazias(tmp_path: Path) -> None:
    _gravar(tmp_path, "data", SLUG, [])
    _gravar(tmp_path, "documentation", "doc", [])
    _gravar(tmp_path, "auxiliary", "aux", [])

    indice = _indice(tmp_path)

    assert indice["data"][SLUG]["n_files"] == 0
    assert indice["data"][SLUG]["latest_update"] is None
    assert indice["data"][SLUG]["partition_period_start"] is None
    assert indice["documentation"]["doc"]["n_files"] == 0
    assert indice["documentation"]["doc"]["latest_update"] is None
    assert indice["auxiliary"]["aux"]["n_files"] == 0
    assert indice["auxiliary"]["aux"]["latest_update"] is None


def test_update_index_usa_o_maior_datetime(tmp_path: Path) -> None:
    _gravar(
        tmp_path,
        "data",
        SLUG,
        [_arquivo("2024-01-02T00:00:00"), _arquivo("2024-03-04T00:00:00")],
    )
    doc = {"filename": "a.pdf", "size": 5}
    _gravar(
        tmp_path,
        "documentation",
        "doc",
        [
            {**doc, "datetime": "2023-05-01T00:00:00"},
            {**doc, "datetime": "2024-06-01T00:00:00"},
        ],
    )
    _gravar(tmp_path, "auxiliary", "aux", [{**doc, "datetime": "2022-01-01T00:00:00"}])

    indice = _indice(tmp_path)

    assert indice["data"][SLUG]["latest_update"] == "2024-03-04T00:00:00"
    assert indice["data"][SLUG]["n_files"] == 2
    assert indice["documentation"]["doc"]["latest_update"] == "2024-06-01T00:00:00"
    assert indice["auxiliary"]["aux"]["latest_update"] == "2022-01-01T00:00:00"
