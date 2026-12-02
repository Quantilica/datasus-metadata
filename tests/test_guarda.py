import json
import subprocess
from pathlib import Path

import pytest

from datasus_metadata import guarda


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _escrever(repo: Path, nome: str, n: int) -> None:
    caminho = repo / nome
    caminho.parent.mkdir(parents=True, exist_ok=True)
    caminho.write_text(json.dumps([{"filename": f"F{i}.dbc"} for i in range(n)]))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "teste@example.com")
    _git(tmp_path, "config", "user.name", "teste")
    _escrever(tmp_path, "metadata/data/sim-do.json", 100)
    _escrever(tmp_path, "metadata/documentation/sim.json", 10)
    _escrever(tmp_path, "metadata/auxiliary/sim.json", 2)
    (tmp_path / "metadata/index.json").write_text("{}")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "base")
    return tmp_path


def test_contagens_no_head_le_as_tres_pastas_e_ignora_o_indice(repo: Path) -> None:
    assert guarda.contagens_no_head(repo) == {
        "metadata/auxiliary/sim.json": 2,
        "metadata/data/sim-do.json": 100,
        "metadata/documentation/sim.json": 10,
    }


def test_sem_mudanca_ou_com_crescimento_passa(repo: Path) -> None:
    _escrever(repo, "metadata/data/sim-do.json", 120)
    assert guarda.quedas(guarda.contagens_no_head(repo), repo) == []
    assert guarda.main([str(repo)]) == 0


def test_lista_que_zera_e_recusada(repo: Path) -> None:
    _escrever(repo, "metadata/auxiliary/sim.json", 0)
    achadas = guarda.quedas(guarda.contagens_no_head(repo), repo)
    assert [(q.caminho, q.antes, q.depois) for q in achadas] == [
        ("metadata/auxiliary/sim.json", 2, 0)
    ]
    assert guarda.main([str(repo)]) == 1


def test_arquivo_que_some_e_recusado(repo: Path) -> None:
    (repo / "metadata/documentation/sim.json").unlink()
    achadas = guarda.quedas(guarda.contagens_no_head(repo), repo)
    assert [(q.caminho, q.depois) for q in achadas] == [
        ("metadata/documentation/sim.json", None)
    ]


def test_queda_acima_do_limite_e_recusada_e_abaixo_passa(repo: Path) -> None:
    _escrever(repo, "metadata/data/sim-do.json", 89)  # perdeu 11%
    assert len(guarda.quedas(guarda.contagens_no_head(repo), repo)) == 1
    _escrever(repo, "metadata/data/sim-do.json", 91)  # perdeu 9%
    assert guarda.quedas(guarda.contagens_no_head(repo), repo) == []


def test_queda_pequena_em_lista_pequena_passa(repo: Path) -> None:
    _escrever(repo, "metadata/documentation/sim.json", 8)  # 20%, mas só 2 itens
    assert guarda.quedas(guarda.contagens_no_head(repo), repo) == []


def test_aceitar_queda_libera(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _escrever(repo, "metadata/data/sim-do.json", 0)
    monkeypatch.setenv("DATASUS_METADATA_ACEITAR_QUEDA", "1")
    assert guarda.main([str(repo)]) == 0


def test_limite_configuravel(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _escrever(repo, "metadata/data/sim-do.json", 70)
    monkeypatch.setenv("DATASUS_METADATA_QUEDA_MAX", "0.5")
    assert guarda.main([str(repo)]) == 0
