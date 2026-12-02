"""Guarda contra publicar metadados encolhidos.

O FTP do DATASUS às vezes responde com listagens vazias ou incompletas (por exemplo, no
começo de uma indisponibilidade). Sem esta guarda, a atualização diária gravaria essas
listas e faria commit delas, apagando do repositório arquivos que continuam
existindo.

Compara cada ``metadata/{data,documentation,auxiliary}/*.json`` do diretório de trabalho
com a versão do último commit (``HEAD``) e recusa quando:

- um arquivo de metadados que existia some;
- uma lista que tinha itens fica vazia;
- uma lista perde mais que ``DATASUS_METADATA_QUEDA_MAX`` (padrão 0.10, ou seja,
  10%) dos itens, contando só quedas de pelo menos ``QUEDA_MINIMA_ITENS`` itens.

Uso (da raiz do repositório)::

    python -m datasus_metadata.guarda

Sai com 0 quando não há queda e com 1 quando há (lista o que encolheu). Uma queda real e
conferida passa com ``DATASUS_METADATA_ACEITAR_QUEDA=1``.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

SUBDIRS = ("data", "documentation", "auxiliary")
QUEDA_MAX_PADRAO = 0.10
QUEDA_MINIMA_ITENS = 3


@dataclass(frozen=True)
class Queda:
    caminho: str
    antes: int
    depois: int | None  # None = o arquivo sumiu

    def descrever(self) -> str:
        if self.depois is None:
            return f"{self.caminho}: sumiu (tinha {self.antes} itens)"
        return f"{self.caminho}: {self.antes} -> {self.depois} itens"


def _contar(texto: str) -> int:
    dados = json.loads(texto)
    return len(dados) if isinstance(dados, (list, dict)) else 0


def contagens_no_head(repo: Path, metadata: str = "metadata") -> dict[str, int]:
    """Quantos itens cada JSON de metadados tem no último commit."""
    nomes = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", "HEAD", "--", metadata],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    contagens: dict[str, int] = {}
    for nome in nomes:
        partes = Path(nome).parts
        if len(partes) != 3 or partes[1] not in SUBDIRS or not nome.endswith(".json"):
            continue
        texto = subprocess.run(
            ["git", "show", f"HEAD:{nome}"],
            cwd=repo,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        contagens[nome] = _contar(texto)
    return contagens


def quedas(
    antes: dict[str, int],
    repo: Path,
    queda_max: float = QUEDA_MAX_PADRAO,
    minimo: int = QUEDA_MINIMA_ITENS,
) -> list[Queda]:
    """As listas que sumiram, zeraram ou encolheram além do limite."""
    achadas: list[Queda] = []
    for nome, n_antes in sorted(antes.items()):
        arquivo = repo / nome
        if not arquivo.exists():
            achadas.append(Queda(nome, n_antes, None))
            continue
        n_depois = _contar(arquivo.read_text(encoding="utf-8"))
        perdeu = n_antes - n_depois
        if n_antes > 0 and n_depois == 0:
            achadas.append(Queda(nome, n_antes, n_depois))
        elif perdeu >= minimo and perdeu > n_antes * queda_max:
            achadas.append(Queda(nome, n_antes, n_depois))
    return achadas


def main(argv: list[str] | None = None) -> int:
    repo = Path(argv[0]) if argv else Path.cwd()
    if os.environ.get("DATASUS_METADATA_ACEITAR_QUEDA") == "1":
        print("guarda: DATASUS_METADATA_ACEITAR_QUEDA=1, quedas aceitas sem conferir")
        return 0
    queda_max = float(os.environ.get("DATASUS_METADATA_QUEDA_MAX", QUEDA_MAX_PADRAO))
    achadas = quedas(contagens_no_head(repo), repo, queda_max=queda_max)
    if not achadas:
        print("guarda: nenhuma lista encolheu")
        return 0
    print(
        f"guarda: RECUSADO, {len(achadas)} lista(s) encolheram além do limite "
        f"({queda_max:.0%}); provável listagem incompleta do FTP:",
        file=sys.stderr,
    )
    for queda in achadas:
        print(f"  - {queda.descrever()}", file=sys.stderr)
    print(
        "guarda: se a queda for real, rode de novo com "
        "DATASUS_METADATA_ACEITAR_QUEDA=1",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
