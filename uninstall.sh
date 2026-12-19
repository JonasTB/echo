#!/bin/bash
# Echo CP 012: remove o serviço do usuário. Desativa o job ANTES de apagar; remove só artefatos do próprio Echo; pode rodar duas vezes.
# Variáveis só para ensaio isolado: ECHO_HOME, ECHO_LAUNCH_AGENTS, ECHO_LAUNCHCTL, ECHO_GUI_UID, ECHO_ACTIVATION_TIMEOUT_S/POLL_S.
set -euo pipefail
LABEL="local.echo.runtime"
die() { echo "uninstall: $*" >&2; exit 1; }
[ "$(id -u)" -ne 0 ] || die "não rode como root nem com sudo."
[ $# -eq 0 ] || die "sem argumentos"
HOME_DIR="${ECHO_HOME:-$HOME/Library/Application Support/Echo}"
AGENTS="${ECHO_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${ECHO_LAUNCHCTL:-/bin/launchctl}"
DOMAIN="gui/${ECHO_GUI_UID:-$(id -u)}"
[[ "$HOME_DIR" = /* && "$AGENTS" = /* ]] || die "caminhos devem ser absolutos"
PLIST="$AGENTS/$LABEL.plist"

"$LAUNCHCTL" bootout "$DOMAIN/$LABEL" >/dev/null 2>&1 || true
# bootout é assíncrono: espera (limitada, como no install.sh) o job sair antes de tocar em qualquer arquivo.
TMO="${ECHO_ACTIVATION_TIMEOUT_S:-30}"; POLL="${ECHO_ACTIVATION_POLL_S:-0.5}"
case "$TMO" in ''|*[!0-9]*) TMO=30 ;; esac
TRIES="$(awk -v t="$TMO" -v p="$POLL" 'BEGIN{n=(p>0)?int(t/p):1; print (n<1)?1:n}')"
i=0
while "$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null 2>&1; do
  i=$((i+1)); [ "$i" -le "$TRIES" ] || die "o job ainda está ativo; nada foi removido"
  sleep "$POLL"
done

if [ -e "$PLIST" ] || [ -L "$PLIST" ]; then
  if [ ! -L "$PLIST" ] && grep -q "<string>$LABEL</string>" "$PLIST"; then rm -f "$PLIST"
  else echo "uninstall: $PLIST não é do Echo; preservado" >&2; fi
fi
if [ -d "$HOME_DIR" ] && [ ! -L "$HOME_DIR" ]; then
  # só o que o instalador e o serviço criam; qualquer outro arquivo do usuário fica
  for item in app app.new app.prev venv venv.new venv.prev logs visual-feedback instance.lock "$LABEL.plist.new" "$LABEL.plist.prev"; do
    [ -L "$HOME_DIR/$item" ] && { rm -f "$HOME_DIR/$item"; continue; }
    rm -rf "${HOME_DIR:?}/$item"
  done
  rmdir "$HOME_DIR" 2>/dev/null || echo "uninstall: $HOME_DIR contém outros arquivos; preservados" >&2
fi
echo "Echo removido."
