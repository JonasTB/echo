#!/bin/bash
# Echo CP 012: instala o serviço do usuário (LaunchAgent). Sem sudo. Idempotente, com rollback se a ativação falhar.
# Uso: install.sh --channel-id ID --ombro-src DIR [--flip] [--no-capture] [--python PY] [--grok-bin PATH] [--agy-bin PATH] [--codex-bin PATH] [--no-pip]
#   --grok-bin  : CLI do Grok, caminho absoluto, para o consumo no rodapé. Padrão: $HOME/.grok/bin/grok (ausente = cartão neutro).
#   --agy-bin   : CLI do Antigravity (agy), caminho absoluto, para o consumo no rodapé. Padrão: $HOME/.local/bin/agy (ausente = cartão neutro).
#   --codex-bin : CLI do Codex (codex), caminho absoluto, para o consumo no rodapé (`codex app-server --stdio`). Padrão: o `codex`
#                 do PATH se for caminho absoluto, senão $HOME/.local/bin/codex (ausente = cartão neutro).
#   --ombro-src : pasta da referência pinada do Ombro (só lida; os 3 arquivos do driver são copiados e conferidos por SHA-256)
#   --python    : python3 usado para criar a venv. Padrão: o primeiro python >= 3.11 achado (Pillow 13.0.0 pinado exige 3.11);
#                 o /usr/bin/python3 da Apple (3.9) NÃO serve. Instale um, p. ex. `brew install python`.
#   --no-pip    : não instala dependências (somente ensaios de instalador; o serviço então recusa iniciar; piso 3.9)
# Variáveis só para ensaio isolado (fixtures): ECHO_HOME, ECHO_LAUNCH_AGENTS, ECHO_LAUNCHCTL, ECHO_GUI_UID.
set -euo pipefail
umask 077
LABEL="local.echo.runtime"
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
die() { echo "install: $*" >&2; exit 1; }

[ "$(id -u)" -ne 0 ] || die "não rode como root nem com sudo: o Echo é um serviço do usuário."
CHANNEL="" OMBRO="" FLIP=0 CAPTURE=1 PYBIN="" PIP=1 GROK="${HOME:-}/.grok/bin/grok" AGY="${HOME:-}/.local/bin/agy"
CODEX="$(command -v codex 2>/dev/null || true)"; [[ "$CODEX" = /* ]] || CODEX="${HOME:-}/.local/bin/codex"
MIN_MINOR=11   # piso de Python 3.x das dependências pinadas (requirements-demo.txt)
while [ $# -gt 0 ]; do
  case "$1" in
    --channel-id) [ $# -ge 2 ] || die "falta valor de --channel-id"; CHANNEL="$2"; shift 2 ;;
    --ombro-src) [ $# -ge 2 ] || die "falta valor de --ombro-src"; OMBRO="$2"; shift 2 ;;
    --python) [ $# -ge 2 ] || die "falta valor de --python"; PYBIN="$2"; shift 2 ;;
    --grok-bin) [ $# -ge 2 ] || die "falta valor de --grok-bin"; GROK="$2"; shift 2 ;;
    --agy-bin) [ $# -ge 2 ] || die "falta valor de --agy-bin"; AGY="$2"; shift 2 ;;
    --codex-bin) [ $# -ge 2 ] || die "falta valor de --codex-bin"; CODEX="$2"; shift 2 ;;
    --flip) FLIP=1; shift ;;
    --no-capture) CAPTURE=0; shift ;;
    --no-pip) PIP=0; shift ;;
    *) die "argumento desconhecido: $1" ;;
  esac
done
[[ "$CHANNEL" =~ ^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$ ]] || die "--channel-id ausente ou inválido"
[[ "$GROK" = /* ]] || die "--grok-bin deve ser um caminho absoluto"
[[ "$AGY" = /* ]] || die "--agy-bin deve ser um caminho absoluto"
[[ "$CODEX" = /* ]] || die "--codex-bin deve ser um caminho absoluto"
[ -n "$OMBRO" ] && [ -d "$OMBRO" ] || die "--ombro-src ausente ou não é uma pasta"
OMBRO="$(cd "$OMBRO" && pwd -P)"
[ "$PIP" = 1 ] || MIN_MINOR=9
py_ok() { [ -x "$1" ] && "$1" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, $MIN_MINOR) else 1)" >/dev/null 2>&1; }
if [ -n "$PYBIN" ]; then
  [ -x "$PYBIN" ] || die "python não executável: $PYBIN"
  py_ok "$PYBIN" || die "$PYBIN é $("$PYBIN" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || echo desconhecido); as dependências pinadas exigem Python >= 3.$MIN_MINOR. Use --python com um mais novo."
else
  # Um caminho por item (lista, nunca divisão por espaços). ECHO_PYTHON_CANDIDATES (só ensaio): um por linha.
  CANDIDATES=()
  if [ -n "${ECHO_PYTHON_CANDIDATES:-}" ]; then
    while IFS= read -r c; do CANDIDATES+=("$c"); done <<< "$ECHO_PYTHON_CANDIDATES"
  else
    CANDIDATES=(/opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$(command -v python3 || true)" /usr/bin/python3)
  fi
  for c in "${CANDIDATES[@]}"; do
    if py_ok "$c"; then PYBIN="$c"; break; fi
  done
  [ -n "$PYBIN" ] || die "nenhum Python >= 3.$MIN_MINOR encontrado (o /usr/bin/python3 da Apple é 3.9 e não serve: Pillow 13.0.0 pinado exige 3.11). Instale um (ex.: brew install python) ou passe --python /caminho/python3. Nada foi alterado."
fi
echo "install: usando Python $PYBIN"

HOME_DIR="${ECHO_HOME:-$HOME/Library/Application Support/Echo}"
AGENTS="${ECHO_LAUNCH_AGENTS:-$HOME/Library/LaunchAgents}"
LAUNCHCTL="${ECHO_LAUNCHCTL:-/bin/launchctl}"
DOMAIN="gui/${ECHO_GUI_UID:-$(id -u)}"
case "$HOME_DIR$AGENTS" in /*/*) ;; *) die "caminhos devem ser absolutos" ;; esac
[[ "$HOME_DIR" = /* && "$AGENTS" = /* ]] || die "ECHO_HOME e ECHO_LAUNCH_AGENTS devem ser absolutos"
PLIST="$AGENTS/$LABEL.plist"
APP="$HOME_DIR/app" VENV="$HOME_DIR/venv"

# Não toca em plist alheio: só o que for do próprio Echo (mesmo label e marca) pode ser substituído.
if [ -e "$PLIST" ] && ! grep -q "<string>$LABEL</string>" "$PLIST"; then die "já existe $PLIST que não é do Echo; nada foi alterado"; fi
[ ! -L "$PLIST" ] || die "$PLIST é um link; nada foi alterado"

mkdir -p "$HOME_DIR" "$HOME_DIR/logs" "$AGENTS"
chmod 700 "$HOME_DIR" "$HOME_DIR/logs"
[ "$(stat -f %u "$HOME_DIR")" = "$(id -u)" ] || die "$HOME_DIR não pertence a você"

# 1) PREPARAR e VALIDAR tudo fora do lugar definitivo.
NEW="$HOME_DIR/app.new" PREV="$HOME_DIR/app.prev"
rm -rf "$NEW"; mkdir -p "$NEW/driver" "$NEW/anim-echo"
trap 'rm -rf "$NEW"' EXIT
for f in echo_agy_usage.py echo_capture.py echo_codex_usage.py echo_demo.py echo_draw.py echo_grok_usage.py echo_mascots.py echo_observer.py echo_openbot.py echo_opencode_usage.py echo_orbit.py echo_provider_usage.py echo_runtime.py echo_screen.py echo_stream.py echo_system_usage.py echo_usage_base.py echo_view.py echoctl requirements-demo.txt THIRD_PARTY_NOTICES.md README.md anim-echo/trabalhando.json anim-echo/ocioso.json; do
  [ -f "$SRC/$f" ] || die "falta $SRC/$f"
  cp "$SRC/$f" "$NEW/$f"
done
chmod 755 "$NEW/echoctl"
for f in tur_usb.py usb_direto.py logging_config.py; do
  [ -f "$OMBRO/$f" ] && [ ! -L "$OMBRO/$f" ] || die "driver ausente em $OMBRO: $f"
  cp "$OMBRO/$f" "$NEW/driver/$f"       # cópia byte a byte; o SHA-256 é conferido abaixo e a cada carga
done
LICENSE_SRC="$OMBRO/LICENSE"; [ -f "$LICENSE_SRC" ] && cp "$LICENSE_SRC" "$NEW/driver/LICENSE"
"$PYBIN" -B "$NEW/echo_runtime.py" verify-driver "$NEW/driver" || die "driver diferente da referência pinada; nada foi alterado"

NEWVENV="$HOME_DIR/venv.new"
trap 'rm -rf "$NEW" "$NEWVENV"' EXIT
rm -rf "$NEWVENV"
"$PYBIN" -m venv "$NEWVENV" || die "falha ao criar a venv"
if [ "$PIP" = 1 ]; then
  "$NEWVENV/bin/python" -m pip install --quiet --disable-pip-version-check --require-hashes -r "$NEW/requirements-demo.txt" \
    || die "falha ao instalar as dependências pinadas; nada foi alterado"
fi

PLIST_NEW="$HOME_DIR/$LABEL.plist.new"
trap 'rm -rf "$NEW" "$NEWVENV" "$PLIST_NEW"' EXIT
ARGS=("$VENV/bin/python" "$APP/echo_runtime.py" --channel-id "$CHANNEL" --ombro-dir "$APP/driver" --grok-bin "$GROK" --agy-bin "$AGY" --codex-bin "$CODEX" --opencode-go)
[ "$CAPTURE" = 1 ] && ARGS+=(--capture)
[ "$FLIP" = 1 ] && ARGS+=(--flip)
/usr/bin/python3 -B - "$PLIST_NEW" "$LABEL" "$HOME_DIR" "${ECHO_HOME:-}" "${ARGS[@]}" <<'PY'
import plistlib, sys
out, label, home, env_home, *args = sys.argv[1:]
d = {"Label": label, "ProgramArguments": args, "RunAtLoad": True, "KeepAlive": {"SuccessfulExit": False},
     "ThrottleInterval": 10, "ProcessType": "Interactive", "WorkingDirectory": home,
     "StandardOutPath": home + "/logs/launchd.out", "StandardErrorPath": home + "/logs/launchd.err",
     "EnvironmentVariables": {"PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1", **({"ECHO_HOME": env_home} if env_home else {})}}
with open(out, "wb") as f:
    plistlib.dump(d, f)
PY
/usr/bin/plutil -lint "$PLIST_NEW" >/dev/null || die "plist gerado é inválido; nada foi alterado"

# 2) ATIVAR com transição limitada (tempo máximo) e rollback.
# Tempos ajustáveis só para ensaio: ECHO_ACTIVATION_TIMEOUT_S (padrão 30), ECHO_ACTIVATION_POLL_S (padrão 0.5),
# ECHO_ACTIVATION_SETTLE_S (padrão 5: tempo que o processo novo precisa continuar de pé, abaixo do ThrottleInterval 10).
TMO="${ECHO_ACTIVATION_TIMEOUT_S:-30}"; POLL="${ECHO_ACTIVATION_POLL_S:-0.5}"; SETTLE="${ECHO_ACTIVATION_SETTLE_S:-5}"
case "$TMO" in ''|*[!0-9]*) TMO=30 ;; esac
TRIES="$(awk -v t="$TMO" -v p="$POLL" 'BEGIN{n=(p>0)?int(t/p):1; print (n<1)?1:n}')"
loaded() { "$LAUNCHCTL" print "$DOMAIN/$LABEL" >/dev/null 2>&1; }
nap() { sleep "$POLL"; }
# Saída do launchctl, sem caminhos e limitada a uma linha curta.
clean() { printf '%s' "$1" | tr '\n\r' '  ' | sed -e "s#$HOME_DIR#<echo>#g; s#$HOME#~#g" | cut -c1-160; }
# Espera o job descarregar (bootout é assíncrono). 0 = descarregado; 1 = ainda carregado ao fim do prazo.
wait_unloaded() { local i=0; while loaded; do i=$((i+1)); [ "$i" -gt "$TRIES" ] && return 1; nap; done; return 0; }
# bootstrap com novas tentativas limitadas; deixa o último erro em BS_ERR. Aceito uma vez, não é repetido.
BS_ERR=""
bootstrap_retry() {
  local i=0 out accepted=0
  while :; do
    if [ "$accepted" = 0 ]; then
      if out="$("$LAUNCHCTL" bootstrap "$DOMAIN" "$PLIST" 2>&1)"; then accepted=1; BS_ERR=""; else BS_ERR="$(clean "$out")"; fi
    fi
    if [ "$accepted" = 1 ] && loaded; then return 0; fi
    i=$((i+1)); [ "$i" -gt "$TRIES" ] && return 1
    nap
  done
}
# "Carregado" não é "funcionando": exige processo em execução e o MESMO pid depois de SETTLE segundos.
running_pid() {
  "$LAUNCHCTL" print "$DOMAIN/$LABEL" 2>/dev/null \
    | awk '/^[[:space:]]*state = running$/ {r=1} /^[[:space:]]*pid = [0-9]+$/ {if (p=="") p=$3} END {if (r && p!="") print p}' || true
}
confirm_running() {
  local i=0 pid
  while :; do
    pid="$(running_pid)"; [ -n "$pid" ] && break
    i=$((i+1)); [ "$i" -gt "$TRIES" ] && { BS_ERR="o processo do serviço não ficou em execução"; return 1; }
    nap
  done
  sleep "$SETTLE"
  [ "$(running_pid)" = "$pid" ] || { BS_ERR="o processo do serviço não permaneceu em execução"; return 1; }
}

# Sobra de uma execução morta no meio da troca: a cópia anterior volta ao lugar antes de qualquer limpeza.
if [ ! -e "$APP" ] && [ -d "$PREV" ]; then mv "$PREV" "$APP"; fi
if [ ! -e "$VENV" ] && [ -d "$HOME_DIR/venv.prev" ]; then mv "$HOME_DIR/venv.prev" "$VENV"; fi

WAS_LOADED=0; loaded && WAS_LOADED=1
HAD_OLD=0; [ -e "$PLIST" ] && HAD_OLD=1
HAD_APP=0; [ -e "$APP" ] && HAD_APP=1
HAD_VENV=0; [ -e "$VENV" ] && HAD_VENV=1

# Desfaz a troca a partir de QUALQUER ponto dela (falha de ativação, erro de comando ou sinal).
restore() {
  set +e
  trap '' INT TERM HUP
  echo "install: ativação falhou (${BS_ERR:-instalação interrompida}); restaurando o estado anterior" >&2
  "$LAUNCHCTL" bootout "$DOMAIN/$LABEL" >/dev/null 2>&1
  wait_unloaded || echo "install: aviso: o serviço novo não descarregou a tempo" >&2
  if [ -d "$PREV" ]; then rm -rf "$APP"; mv "$PREV" "$APP"; elif [ "$HAD_APP" = 0 ]; then rm -rf "$APP"; fi
  if [ -d "$HOME_DIR/venv.prev" ]; then rm -rf "$VENV"; mv "$HOME_DIR/venv.prev" "$VENV"; elif [ "$HAD_VENV" = 0 ]; then rm -rf "$VENV"; fi
  if [ -f "$HOME_DIR/$LABEL.plist.prev" ]; then cp -p "$HOME_DIR/$LABEL.plist.prev" "$PLIST"; elif [ "$HAD_OLD" = 0 ]; then rm -f "$PLIST"; fi
  rm -f "$HOME_DIR/$LABEL.plist.prev"
  if [ "$WAS_LOADED" = 1 ] && ! { bootstrap_retry && confirm_running; }; then
    echo "install: aviso: arquivos anteriores restaurados, mas o serviço anterior não reativou (${BS_ERR:-sem detalhe}). Rode '$APP/echoctl start'." >&2
  fi
}
IN_TRANSITION=0
on_exit() {
  local rc=$?
  [ "$IN_TRANSITION" = 1 ] && restore
  rm -rf "$NEW" "$NEWVENV" "$PLIST_NEW" "$PLIST.tmp.$$"
  exit "$rc"
}
trap on_exit EXIT
trap 'exit 129' HUP; trap 'exit 130' INT; trap 'exit 143' TERM

# Descarrega o job anterior ANTES de mexer em qualquer arquivo. Se não descarregar, aborta sem alterar nada.
if [ "$WAS_LOADED" = 1 ]; then
  rm -f "$HOME_DIR/$LABEL.plist.prev"; rm -rf "$PREV" "$HOME_DIR/venv.prev"
  IN_TRANSITION=1
  rc=0; out="$("$LAUNCHCTL" bootout "$DOMAIN/$LABEL" 2>&1)" || rc=$?
  if ! wait_unloaded; then
    IN_TRANSITION=0
    echo "install: o serviço anterior não descarregou (bootout código $rc: $(clean "$out")). Nada foi alterado; a versão anterior segue instalada. Rode '$APP/echoctl restart' e tente de novo." >&2
    exit 1
  fi
fi

rm -rf "$PREV" "$HOME_DIR/venv.prev" "$HOME_DIR/$LABEL.plist.prev"
IN_TRANSITION=1
if [ -d "$APP" ]; then mv "$APP" "$PREV"; fi
if [ -d "$VENV" ]; then mv "$VENV" "$HOME_DIR/venv.prev"; fi
if [ "$HAD_OLD" = 1 ]; then cp -p "$PLIST" "$HOME_DIR/$LABEL.plist.prev"; fi
mv "$NEW" "$APP"; mv "$NEWVENV" "$VENV"
# Em linhas separadas: numa lista `a && b` o set -e ignoraria a falha do primeiro comando.
cp "$PLIST_NEW" "$PLIST.tmp.$$"
mv "$PLIST.tmp.$$" "$PLIST"

{ bootstrap_retry && confirm_running; } || exit 1
IN_TRANSITION=0

rm -rf "$PREV" "$HOME_DIR/venv.prev" "$HOME_DIR/$LABEL.plist.prev"
echo "Echo instalado e ativo ($LABEL). Controle: $APP/echoctl status|stop|start|restart|logs"
