#!/bin/bash
set -euo pipefail

# Diretório absoluto onde este script está localizado
REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT_PATH="${REPO_DIR}/$(basename "${BASH_SOURCE[0]}")"
SERVICE_NAME="datasus-metadata"

# ==============================================================================
# CONFIGURAÇÃO (cada valor pode ser trocado por variável de ambiente)
# ==============================================================================
# Branch em que o checkout precisa estar para publicar (commit e push). Qualquer outra, ou HEAD
# destacado, encerra com o código EXIT_BRANCH, sem tocar na árvore.
BRANCH_ESPERADA="${DATASUS_METADATA_BRANCH:-main}"
# Prazos máximos, em segundos. A unidade systemd não impõe prazo (TimeoutStartSec=infinity), então
# são estes que impedem uma execução presa (FTP parado, push sem resposta) de segurar a trava.
PRAZO_GERADOR_S="${DATASUS_METADATA_PRAZO_GERADOR_S:-1200}"  # update-metadata.py (leva ~1 min)
PRAZO_GUARDA_S="${DATASUS_METADATA_PRAZO_GUARDA_S:-300}"     # datasus_metadata.guarda
PRAZO_REDE_S="${DATASUS_METADATA_PRAZO_REDE_S:-120}"         # git push (e fetch/pull, se um dia houver)
# Tempo extra, depois do SIGTERM do prazo, até o SIGKILL.
PRAZO_KILL_S="${DATASUS_METADATA_PRAZO_KILL_S:-15}"
# Executável do uv (trocável para teste).
UV_BIN="${DATASUS_METADATA_UV:-uv}"
# Pasta da trava: a mesma convenção dos demais scripts agendados do workspace.
LOCK_DIR="${CRON_LOCK_DIR:-${XDG_RUNTIME_DIR:-${XDG_STATE_HOME:-${HOME:-}/.local/state}}/quantilica}"
LOCK_FILE="${LOCK_DIR}/quantilica_datasus_metadata.lock"

# Códigos de saída do modo de execução:
#   0    atualizado e enviado, ou nada a publicar
#   1    o gerador ou a guarda falharam (metadata/ descartado) ou erro de preparo
#   30   checkout fora da branch esperada ou com HEAD destacado (nada foi tocado)
#   75   já há outra execução em curso (trava)
#   124  prazo estourado (gerador, guarda ou rede)
#   outro  código do `git` quando o commit ou o push falham
EXIT_BRANCH=30
EXIT_EM_CURSO=75
EXIT_PRAZO=124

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

# Trava: uma execução por vez (o timer e uma execução manual não podem se atropelar no commit/push).
# Não bloqueante: quem chega depois sai na hora com 75. O descritor 9 fica aberto até o fim do
# script (o flock é solto com o processo).
if ! (umask 077; mkdir -p "$LOCK_DIR") 2>/dev/null || ! exec 9>"$LOCK_FILE"; then
    log "ERRO: não consegui abrir a trava ${LOCK_FILE}; defina CRON_LOCK_DIR."
    exit 1
fi
if ! flock -n 9; then
    log "AVISO: já há outra execução do cron-update em curso (trava ${LOCK_FILE}); saindo sem fazer nada."
    exit "$EXIT_EM_CURSO"
fi

# Só publica a partir da branch esperada. Não altera nada: sem checkout, sem descartar.
conferir_branch() {
    local atual
    if ! atual="$(git symbolic-ref --quiet --short HEAD)"; then
        log "ERRO: o checkout está com HEAD destacado (esperado: ${BRANCH_ESPERADA}); nada gerado, commitado ou enviado, árvore intacta."
        return 1
    fi
    if [ "$atual" != "$BRANCH_ESPERADA" ]; then
        log "ERRO: o checkout está na branch '${atual}' (esperado: ${BRANCH_ESPERADA}); nada gerado, commitado ou enviado, árvore intacta."
        return 1
    fi
}

# Roda um comando com prazo (primeiro argumento, em segundos). Devolve o código do comando; 124 se
# o prazo estourou (também quando só o SIGKILL encerrou, 137). O timeout sinaliza o grupo de
# processos inteiro, então ssh e filhos do git também caem.
com_prazo() {
    local prazo="$1" rc=0
    shift
    timeout --kill-after="$PRAZO_KILL_S" "$prazo" "$@" || rc=$?
    if [ "$rc" -eq 137 ]; then rc=$EXIT_PRAZO; fi
    return "$rc"
}

# Volta metadata/ ao último commit: nada parcial fica para a próxima execução.
descartar() {
    git checkout -q -- metadata
    git clean -qfd -- metadata
}

# Envia commits que ficaram sem push (inclusive de uma noite anterior em que o push falhou).
enviar_pendentes() {
    if [ -n "$(git log --oneline '@{u}..HEAD' 2>/dev/null)" ]; then
        local rc=0
        com_prazo "$PRAZO_REDE_S" git push -q || rc=$?
        if [ "$rc" -eq "$EXIT_PRAZO" ]; then
            log "ERRO: o git push passou de ${PRAZO_REDE_S}s e foi interrompido; os commits seguem locais e saem na próxima execução."
            exit "$EXIT_PRAZO"
        elif [ "$rc" -ne 0 ]; then
            log "ERRO: o git push falhou (código ${rc}); os commits seguem locais e saem na próxima execução."
            exit "$rc"
        fi
        log "Commits pendentes enviados ao remote."
    fi
}

conferir_branch || exit "$EXIT_BRANCH"

log "Iniciando atualização..."

# Qualquer erro (FTP fora do ar, listagem que quebra o índice) encerra com código diferente
# de zero, sem commit: o systemd registra a falha em vez de "Finished".
rc=0
com_prazo "$PRAZO_GERADOR_S" "$UV_BIN" run python update-metadata.py || rc=$?
if [ "$rc" -ne 0 ]; then
    if [ "$rc" -eq "$EXIT_PRAZO" ]; then
        log "ERRO: a atualização passou de ${PRAZO_GERADOR_S}s e foi interrompida; metadata/ descartado, nada publicado."
        descartar
        exit "$EXIT_PRAZO"
    fi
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
rc=0
com_prazo "$PRAZO_GUARDA_S" "$UV_BIN" run python -m datasus_metadata.guarda || rc=$?
if [ "$rc" -ne 0 ]; then
    if [ "$rc" -eq "$EXIT_PRAZO" ]; then
        log "ERRO: a guarda passou de ${PRAZO_GUARDA_S}s e foi interrompida; metadata/ descartado, nada publicado."
        descartar
        exit "$EXIT_PRAZO"
    fi
    log "ERRO: guarda recusou a atualização; metadata/ descartado, nada publicado."
    descartar
    exit 1
fi

# A branch pode ter mudado durante a geração: reconferir antes de commitar. Árvore intacta de
# propósito (quem trocou de branch decide o que fazer com metadata/).
conferir_branch || exit "$EXIT_BRANCH"

git add -- metadata
git commit -q -m "chore: atualiza metadados do DATASUS - $(date +'%Y-%m-%d')"
enviar_pendentes
log "Atualização concluída e enviada ao remote."
