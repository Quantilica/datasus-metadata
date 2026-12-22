#!/bin/bash
set -euo pipefail

# Diretório absoluto onde este script está localizado
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="${REPO_DIR}/$(basename "${BASH_SOURCE[0]}")"
SERVICE_NAME="datasus-metadata"

# ==============================================================================
# MODO DE INSTALAÇÃO: Executado com './cron-update.sh install'
# ==============================================================================
if [ "${1:-}" == "install" ]; then
    echo "⚙️  Instalando timer systemd para rodar este script..."

    SYSTEMD_USER_DIR="${HOME}/.config/systemd/user"
    mkdir -p "$SYSTEMD_USER_DIR"

    # Cria o .service apontando para ESTE MESMO script
    cat <<EOF > "${SYSTEMD_USER_DIR}/${SERVICE_NAME}.service"
[Unit]
Description=Atualiza metadados DATASUS

[Service]
Type=oneshot
WorkingDirectory=${REPO_DIR}
ExecStart=${SCRIPT_PATH}
EOF

    # Cria o .timer para as 03:00 UTC
    cat <<EOF > "${SYSTEMD_USER_DIR}/${SERVICE_NAME}.timer"
[Unit]
Description=Roda atualizacao do DATASUS as 03:00 UTC

[Timer]
OnCalendar=*-*-* 03:00:00 UTC
Persistent=true

[Install]
WantedBy=timers.target
EOF

    # Ativa o timer
    systemctl --user daemon-reload
    systemctl --user enable --now ${SERVICE_NAME}.timer

    echo "✅ Timer instalado com sucesso!"
    echo "🕒 Agendado para: 03:00 UTC"
    echo "📌 O systemd agora vai executar este mesmo script automaticamente."
    echo ""
    echo "⚠️  IMPORTANTE:"
    echo "Para rodar em background mesmo após você deslogar, certifique-se"
    echo "de que o linger está ativo no seu usuário executando o comando:"
    echo "   sudo loginctl enable-linger \$USER"
    exit 0
fi

# ==============================================================================
# MODO DE EXECUÇÃO (Payload do cronjob): Executado automaticamente pelo timer
# ==============================================================================

# O systemd do usuário não garante ~/.local/bin (onde está o uv) no PATH.
export PATH="${HOME}/.local/bin:${PATH}"

# Entra na pasta do repositório
cd "$REPO_DIR" || exit 1

log() { echo "[$(date -u +'%Y-%m-%dT%H:%M:%SZ')] $*"; }

# Volta metadata/ ao último commit: nada parcial fica para a próxima execução.
descartar() {
    git checkout -q -- metadata
    git clean -qfd -- metadata
}

# Envia commits que ficaram sem push (inclusive de uma noite anterior em que o push falhou).
enviar_pendentes() {
    if [ -n "$(git log --oneline '@{u}..HEAD' 2>/dev/null)" ]; then
        git push -q
        log "Commits pendentes enviados ao remote."
    fi
}

log "Iniciando atualização..."

# Qualquer erro (FTP fora do ar, listagem que quebra o índice) encerra com código diferente
# de zero, sem commit: o systemd registra a falha em vez de "Finished".
if ! uv run python update-metadata.py; then
    log "ERRO: a atualização falhou; metadata/ descartado, nada publicado."
    descartar
    exit 1
fi

if [ -z "$(git status --porcelain -- metadata)" ]; then
    log "Nenhuma alteração detectada nos metadados."
    enviar_pendentes
    exit 0
fi

# Recusa publicar listas que zeraram ou encolheram demais (listagem incompleta do FTP).
if ! uv run python -m datasus_metadata.guarda; then
    log "ERRO: guarda recusou a atualização; metadata/ descartado, nada publicado."
    descartar
    exit 1
fi

git add -- metadata
git commit -q -m "chore: atualiza metadados do DATASUS - $(date +'%Y-%m-%d')"
enviar_pendentes
log "Atualização concluída e enviada ao remote."
