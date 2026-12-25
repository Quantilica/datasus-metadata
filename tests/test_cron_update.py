"""Guardas do cron-update.sh (trava, branch esperada e prazos).

O script roda de verdade em um clone descartável: o remoto é um repositório bare
local, o `uv` é um falso que escreve um arquivo em metadata/ (o gerador) e a rede
travada é um `GIT_SSH_COMMAND` que dorme.
"""

import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "cron-update.sh"

pytestmark = pytest.mark.skipif(
    not all(shutil.which(c) for c in ("bash", "git", "flock", "timeout")),
    reason="precisa de bash, git, flock e timeout",
)

# Um `sleep` com argumento único, para achar processos órfãos depois.
SLEEP_REDE = "sleep 600.417"

UV_FALSO = """#!/bin/bash
# Gerador falso: `uv run python update-metadata.py` e `... -m datasus_metadata.guarda`.
case "$*" in
  *update-metadata.py*)
    [ -z "${FAKE_INICIO:-}" ] || touch "$FAKE_INICIO"
    [ -z "${FAKE_DORME:-}" ] || sleep "$FAKE_DORME"
    [ -z "${FAKE_FALHA:-}" ] || exit 1
    date +%s%N > metadata/gerado.txt
    ;;
  *guarda*) exit "${FAKE_GUARDA:-0}" ;;
  *) exit 99 ;;
esac
"""


def _git(cwd: Path, *args: str) -> str:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
    }
    return subprocess.run(
        ["git", *args], cwd=cwd, env=env, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture
def cenario(tmp_path: Path) -> dict:
    bare = tmp_path / "remoto.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    clone = tmp_path / "clone"
    _git(tmp_path, "init", "-q", "-b", "main", str(clone))
    _git(clone, "remote", "add", "origin", str(bare))
    (clone / "metadata").mkdir()
    (clone / "metadata" / "base.txt").write_text("base\n")
    shutil.copy(SCRIPT, clone / "cron-update.sh")
    _git(clone, "add", ".")
    _git(clone, "commit", "-q", "-m", "inicio")
    _git(clone, "push", "-q", "-u", "origin", "main")

    uv = tmp_path / "uv-falso"
    uv.write_text(UV_FALSO)
    uv.chmod(0o755)
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.com",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.com",
        "DATASUS_METADATA_UV": str(uv),
        "CRON_LOCK_DIR": str(tmp_path / "travas"),
        "DATASUS_METADATA_PRAZO_KILL_S": "2",
    }
    for var in ("DATASUS_METADATA_BRANCH", "GIT_SSH_COMMAND"):
        env.pop(var, None)
    return {"bare": bare, "clone": clone, "env": env, "tmp": tmp_path}


def _rodar(c: dict, **extra: str) -> subprocess.CompletedProcess:
    env = {**c["env"], **extra}
    return subprocess.run(
        ["bash", str(c["clone"] / "cron-update.sh")],
        cwd=c["clone"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


def test_execucao_normal_commita_e_faz_push(cenario: dict) -> None:
    r = _rodar(cenario)

    assert r.returncode == 0, r.stdout + r.stderr
    assert "enviada ao remote" in r.stdout
    assert _git(cenario["clone"], "rev-parse", "HEAD") == _git(
        cenario["bare"], "rev-parse", "main"
    )
    assert "chore: atualiza metadados" in _git(
        cenario["bare"], "log", "-1", "--format=%s", "main"
    )


def test_segunda_instancia_simultanea_sai_com_75(cenario: dict) -> None:
    inicio = cenario["tmp"] / "iniciou"
    env = {**cenario["env"], "FAKE_INICIO": str(inicio), "FAKE_DORME": "5"}
    primeira = subprocess.Popen(
        ["bash", str(cenario["clone"] / "cron-update.sh")],
        cwd=cenario["clone"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        for _ in range(100):
            if inicio.exists():
                break
            time.sleep(0.1)
        assert inicio.exists(), "o gerador da primeira instância não começou"

        segunda = _rodar(cenario)

        assert segunda.returncode == 75, segunda.stdout + segunda.stderr
        assert "já há outra execução" in segunda.stdout
        assert "gerado.txt" not in _git(cenario["clone"], "status", "--porcelain")
    finally:
        saida, _ = primeira.communicate(timeout=60)
    assert primeira.returncode == 0, saida
    assert _git(cenario["clone"], "rev-parse", "HEAD") == _git(
        cenario["bare"], "rev-parse", "main"
    )


def test_trava_e_solta_ao_fim(cenario: dict) -> None:
    assert _rodar(cenario).returncode == 0
    assert _rodar(cenario).returncode == 0  # sem mudança, mas não preso pela trava


@pytest.mark.parametrize("modo", ["outra_branch", "head_destacado"])
def test_branch_errada_nao_gera_nem_publica(cenario: dict, modo: str) -> None:
    clone = cenario["clone"]
    if modo == "outra_branch":
        _git(clone, "checkout", "-q", "-b", "trabalho")
    else:
        _git(clone, "checkout", "-q", "--detach")
    antes = _git(clone, "rev-parse", "HEAD")
    remoto_antes = _git(cenario["bare"], "rev-parse", "main")
    (clone / "metadata" / "meu-trabalho.txt").write_text("sujo\n")

    r = _rodar(cenario)

    assert r.returncode == 30, r.stdout + r.stderr
    assert "esperado: main" in r.stdout
    assert _git(clone, "rev-parse", "HEAD") == antes
    assert _git(cenario["bare"], "rev-parse", "main") == remoto_antes
    # árvore intacta: nem o gerador rodou, nem o descartar apagou o trabalho do usuário
    assert (clone / "metadata" / "meu-trabalho.txt").read_text() == "sujo\n"
    assert not (clone / "metadata" / "gerado.txt").exists()


def test_branch_esperada_configuravel(cenario: dict) -> None:
    _git(cenario["clone"], "checkout", "-q", "-b", "outra")
    _git(cenario["clone"], "push", "-q", "-u", "origin", "outra")

    r = _rodar(cenario, DATASUS_METADATA_BRANCH="outra")

    assert r.returncode == 0, r.stdout + r.stderr
    assert _git(cenario["bare"], "rev-parse", "outra") == _git(
        cenario["clone"], "rev-parse", "HEAD"
    )


def test_rede_travada_estoura_o_prazo_e_mata_o_ssh(cenario: dict) -> None:
    clone = cenario["clone"]
    _git(clone, "remote", "set-url", "origin", "ssh://rede-travada.invalid/repo.git")

    ssh_falso = cenario["tmp"] / "ssh-travado"
    ssh_falso.write_text(f"#!/bin/bash\n{SLEEP_REDE}\n")
    ssh_falso.chmod(0o755)

    inicio = time.monotonic()
    r = _rodar(
        cenario,
        GIT_SSH_COMMAND=str(ssh_falso),
        DATASUS_METADATA_PRAZO_REDE_S="2",
    )
    duracao = time.monotonic() - inicio

    assert r.returncode == 124, r.stdout + r.stderr
    assert "git push passou de 2s" in r.stdout
    assert duracao < 30
    # o commit ficou local, para sair na próxima execução
    assert "chore: atualiza metadados" in _git(clone, "log", "-1", "--format=%s")
    # o processo que simulava o ssh não ficou órfão
    orfaos = subprocess.run(
        ["pgrep", "-f", f"^{SLEEP_REDE}$"], capture_output=True, text=True
    )
    assert orfaos.stdout.strip() == ""


def test_gerador_travado_estoura_o_prazo_e_descarta(cenario: dict) -> None:
    clone = cenario["clone"]

    r = _rodar(
        cenario,
        FAKE_DORME="60",
        DATASUS_METADATA_PRAZO_GERADOR_S="1",
    )

    assert r.returncode == 124, r.stdout + r.stderr
    assert "a atualização passou de 1s" in r.stdout
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(cenario["bare"], "rev-parse", "main") == _git(
        clone, "rev-parse", "HEAD"
    )


def test_gerador_que_falha_descarta_e_sai_com_1(cenario: dict) -> None:
    clone = cenario["clone"]
    (clone / "metadata" / "parcial.txt").write_text("meio gerado\n")

    r = _rodar(cenario, FAKE_FALHA="1")

    assert r.returncode == 1, r.stdout + r.stderr
    assert not (clone / "metadata" / "parcial.txt").exists()
    assert _git(clone, "status", "--porcelain") == ""


def test_guarda_que_recusa_descarta_sem_publicar(cenario: dict) -> None:
    clone = cenario["clone"]
    remoto_antes = _git(cenario["bare"], "rev-parse", "main")

    r = _rodar(cenario, FAKE_GUARDA="1")

    assert r.returncode == 1, r.stdout + r.stderr
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(cenario["bare"], "rev-parse", "main") == remoto_antes


def test_commit_pendente_de_noite_anterior_e_enviado_sem_mudanca(cenario: dict) -> None:
    clone = cenario["clone"]
    (clone / "metadata" / "antigo.txt").write_text("x\n")
    _git(clone, "add", "-A")
    _git(clone, "commit", "-q", "-m", "chore: atualiza metadados do DATASUS - antigo")
    # o gerador falso sempre muda gerado.txt; com FAKE_NADA o gerador não escreve nada
    uv = Path(cenario["env"]["DATASUS_METADATA_UV"])
    uv.write_text(uv.read_text().replace("date +%s%N > metadata/gerado.txt", ":"))

    r = _rodar(cenario)

    assert r.returncode == 0, r.stdout + r.stderr
    assert "Nenhuma alteração" in r.stdout
    assert "Commits pendentes enviados" in r.stdout
    assert _git(clone, "rev-parse", "HEAD") == _git(
        cenario["bare"], "rev-parse", "main"
    )
