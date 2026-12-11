#!/usr/bin/env bash
set -euo pipefail

setup_repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd -- "$setup_repo"
setup_workspace=$(dirname -- "$setup_repo")
setup_ollama_home="$setup_workspace/.clinicdesk-ollama"
setup_ollama_address=127.0.0.1:11434
setup_ollama_log="$setup_workspace/clinicdesk-ollama.log"

fail() {
    printf 'ClinicDesk setup failed. %s\n' "$*" >&2
    exit 1
}

jupyter_python() {
    local launcher shebang
    if [[ -n "${CLINICDESK_JUPYTER_PYTHON:-}" ]]; then
        printf '%s\n' "$CLINICDESK_JUPYTER_PYTHON"
        return
    fi
    launcher=$(command -v jupyter-server) ||
        fail "Set CLINICDESK_JUPYTER_PYTHON to the Python running Jupyter Server."
    IFS= read -r shebang < "$launcher"
    if [[ "$shebang" == '#!'/* && -x "${shebang:2}" ]]; then
        printf '%s\n' "${shebang:2}"
    else
        fail "Set CLINICDESK_JUPYTER_PYTHON to the Python running Jupyter Server."
    fi
}

install_ollama() (
    local arch staging
    case "$(uname -m)" in
        x86_64) arch=amd64 ;;
        aarch64|arm64) arch=arm64 ;;
        *) fail "This Ollama setup supports Linux x86-64 and ARM64." ;;
    esac
    if ! command -v zstd >/dev/null; then
        if (( EUID != 0 )) || ! command -v apt-get >/dev/null; then
            fail "Install zstd to unpack Ollama, then run setup again."
        fi
        apt-get update
        apt-get install -y --no-install-recommends zstd
    fi
    [[ ! -e "$setup_ollama_home" ]] ||
        fail "Ollama installation is incomplete at $setup_ollama_home."
    staging=$(mktemp -d "$setup_workspace/.ollama-install.XXXXXXXX")
    trap 'rm -rf -- "$staging"' EXIT
    curl --proto '=https' -fsSL "https://ollama.com/download/ollama-linux-$arch.tar.zst" |
        tar --zstd -xf - -C "$staging"
    [[ -x "$staging/bin/ollama" ]] || fail "The archive did not contain an Ollama executable."
    mv -T -- "$staging" "$setup_ollama_home"
)

ollama_ready() {
    curl --noproxy '*' -fsS --max-time 2 \
        "http://$setup_ollama_address/api/version" >/dev/null 2>&1
}

start_ollama() {
    local attempt ollama_pid listener
    if ollama_ready; then
        printf 'Reusing Ollama on %s.\n' "$setup_ollama_address"
        return
    fi
    listener=$(ss -H -ltn 'sport = :11434')
    [[ -z "$listener" ]] ||
        fail "Ollama is unavailable and another listener occupies port 11434."
    printf 'Starting Ollama on %s. Log file %s\n' "$setup_ollama_address" "$setup_ollama_log"
    nohup "$setup_ollama_cli" serve </dev/null 8>&- \
        > >(nohup "$setup_jupyter_python" scripts/rotate_log.py "$setup_ollama_log" >/dev/null) 2>&1 &
    ollama_pid=$!
    for attempt in {1..20}; do
        kill -0 "$ollama_pid" 2>/dev/null || fail "Ollama exited. See $setup_ollama_log."
        ollama_ready && return 0
        sleep 1
    done
    fail "Ollama did not become ready. See $setup_ollama_log."
}

setup_main() {
    local required_tool
    (( $# == 0 )) || fail "Run without arguments from the ClinicDesk checkout."
    [[ "$(uname -s)" == Linux ]] || fail "Run this script in the Prayogshala Linux terminal."
    for required_tool in curl flock git python3 ss; do
        command -v "$required_tool" >/dev/null || fail "Install $required_tool on the pod."
    done
    exec 8>"$setup_workspace/.clinicdesk-setup.lock"
    flock -n 8 || fail "Another ClinicDesk setup is already running."

    # Server extensions must be installed outside the app's virtual environment.
    setup_jupyter_python=$(jupyter_python)
    "$setup_jupyter_python" -c 'import jupyter_server' ||
        fail "CLINICDESK_JUPYTER_PYTHON must point to the Jupyter Server environment."
    if ! "$setup_jupyter_python" -c 'import jupyter_server_proxy' >/dev/null 2>&1; then
        "$setup_jupyter_python" -m pip install --no-input 'jupyter-server-proxy==4.6.1'
    fi
    "$setup_jupyter_python" -m jupyter_server.extension.serverextension \
        enable --sys-prefix --py jupyter_server_proxy

    if ! setup_ollama_cli=$(command -v ollama); then
        setup_ollama_cli="$setup_ollama_home/bin/ollama"
        [[ -x "$setup_ollama_cli" ]] || install_ollama
        export OLLAMA_MODELS="${OLLAMA_MODELS:-$setup_ollama_home/models}"
    fi
    export OLLAMA_HOST="$setup_ollama_address"
    export CLINICDESK_LLM_MODEL="${CLINICDESK_LLM_MODEL:-qwen2.5:3b}"
    start_ollama
    if ! "$setup_ollama_cli" show "$CLINICDESK_LLM_MODEL" >/dev/null 2>&1; then
        "$setup_ollama_cli" pull "$CLINICDESK_LLM_MODEL"
    fi

    printf 'If the proxy was just installed or enabled, restart the JupyterLab server once.\n'
    exec bash "$setup_repo/scripts/deploy-prayogshala.sh" 8>&-
}

setup_main "$@"
