#!/bin/bash
# Project-local Apple Silicon runner. No sudo, login items or global installs.
set -eu
umask 077
ROOT="$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd -P)"
runtime="$ROOT/.runtime"
if [[ -n "${AIOS_OLLAMA_RUNTIME:-}" ]]; then
    [[ "$AIOS_OLLAMA_RUNTIME" = /* && -d "$AIOS_OLLAMA_RUNTIME" && ! -L "$AIOS_OLLAMA_RUNTIME" ]] || exit 1
    runtime="$(cd "$AIOS_OLLAMA_RUNTIME" && pwd -P)"
    [[ "$runtime" != / && "$runtime/" != "$ROOT/"* && "$runtime/" != *.app/Contents/* ]] || exit 1
elif [[ "$ROOT" = *.app/Contents/Resources/AIOS ]]; then
    echo 'Open the Model library in AI OS to set up Ollama.' >&2
    exit 1
fi
bin="$runtime/ollama/ollama"
pid_file="$runtime/ollama.pid"
log="$runtime/ollama.log"
version="0.40.22"
sha="52d17a0e4611b998c30aab437361a93503e0a9d0c9dc89e8f7eec21794aaa042"
host="127.0.0.1:11434"
account_home="$HOME"
# Keep the local signing identity off a removable volume.
model_home="$runtime/home"
if [ -f "$ROOT/PORTABLE.json" ]; then
    model_home="$HOME/Library/Application Support/AI OS/Ollama"
fi
export HOME="$model_home" OLLAMA_HOST="$host" OLLAMA_MODELS="$runtime/models"
export OLLAMA_NO_CLOUD=1 OLLAMA_CONTEXT_LENGTH=4096
export OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1
unset OLLAMA_ORIGINS OLLAMA_REMOTES
mkdir -p "$HOME" "$OLLAMA_MODELS"

fail() { printf '%s\n' "$*" >&2; exit 1; }
ready() {
    curl -q -fs --noproxy '*' --max-time 2 "http://$host/api/version" | grep -q '"version"'
}
installed() {
    [ -x "$bin" ] || fail 'Run ./scripts/local-ollama.sh setup first.'
}
owns_server() {
    [ -f "$pid_file" ] || return 1
    local pid command
    pid="$(cat "$pid_file")"
    [[ "$pid" =~ ^[1-9][0-9]+$ ]] || return 1
    command="$(ps -ww -p "$pid" -o command= 2>/dev/null || true)"
    [ "$command" = "$bin serve" ]
}
install_cli() {
    [ "$(uname -sm)" = "Darwin arm64" ] || fail 'This helper supports Apple Silicon Macs. See docs/ollama.md for other hosts.'
    if [ -x "$bin" ]; then return; fi
    local archive temp
    archive="$runtime/ollama-$version.tgz"
    if ! [ -f "$archive" ] || [ "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" != "$sha" ]; then
        if [ "${AIOS_OFFLINE:-0}" = 1 ] || [ "${AIOS_METERED:-0}" = 1 ]; then
            fail 'Runtime download paused for this connection.'
        fi
        curl -q --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --retry 3 \
            --connect-timeout 20 --speed-limit 100 --speed-time 60 --continue-at - \
            "https://github.com/ollama/ollama/releases/download/v$version/ollama-darwin.tgz" -o "$archive" &
        local transfer=$!
        trap 'kill "$transfer" 2>/dev/null || true; exit 130' INT TERM
        wait "$transfer" || fail 'Download interrupted. Check the connection and try again to resume.'
        trap - INT TERM
    fi
    if [ "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" != "$sha" ]; then
        rm -f "$archive"
        fail 'Ollama archive failed verification. Nothing installed.'
    fi
    temp="$(mktemp -d "$runtime/unpack.XXXXXXXX")"
    tar -xzf "$archive" -C "$temp"
    [ -x "$temp/ollama" ] || fail 'Ollama archive layout changed.'
    codesign --verify --strict "$temp/ollama"
    if [ -d "$runtime/ollama" ]; then
        rmdir "$runtime/ollama" || fail 'An incomplete installation already exists. Inspect .runtime/ollama.'
    fi
    mv "$temp" "$runtime/ollama"
    rm -f "$archive"
}

select_device() {
    # In some restricted desktop sessions Metal reports a zero-memory device.
    # Offloading even zero layers can still try to allocate a Metal context.
    if [ "${AIOS_CPU_ONLY:-0}" = 1 ] || ! "$runtime/ollama/llama-server" --list-devices 2>/dev/null | grep -Eq '[1-9][0-9]* MiB,'; then
        export LLAMA_ARG_DEVICE=none LLAMA_ARG_FIT=off LLAMA_ARG_N_GPU_LAYERS=0
    fi
}
start_server() {
    installed
    if ready; then
        printf '%s\n' "Ollama is already listening at $host."
        return
    fi
    select_device
    nohup "$bin" serve >>"$log" 2>&1 </dev/null &
    local pid=$!
    for ((n=0; n<60; n++)); do
        if ! kill -0 "$pid" 2>/dev/null; then break; fi
        if ready && kill -0 "$pid" 2>/dev/null; then
            printf '%s\n' "$pid" > "$pid_file"
            printf 'Ollama is ready at %s.\n' "$host"
            return
        fi
        sleep 0.25
    done
    fail "Ollama did not become ready. See $log"
}

stop_server() {
    owns_server || fail 'Cannot confirm a running Ollama process for this checkout. No signal sent.'
    kill -TERM "$(cat "$pid_file")"
    rm -f "$pid_file"
}

case "${1:-status}" in
    setup|runtime)
        if ready; then
            owns_server || \
                fail 'Another Ollama is already running. Use its model library or stop it before setup.'
        fi
        install_cli
        start_server
        if [ "$1" = setup ]; then
            cd "$ROOT"
            HOME="$account_home" python3 -E -B -m system.helper_setup
        fi
        ;;
    install) install_cli ;;
    start) start_server ;;
    serve) installed; select_device; exec "$bin" serve ;;
    stop) stop_server ;;
    status)
        ready || fail "No Ollama is responding at $host."
        curl -q -fsS --noproxy '*' --max-time 5 "http://$host/api/tags"
        printf '\n'
        ;;
    *) fail 'Usage: ./scripts/local-ollama.sh {setup|runtime|install|start|serve|stop|status}' ;;
esac
