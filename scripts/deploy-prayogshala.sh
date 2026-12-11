#!/usr/bin/env bash
set -euo pipefail

deploy_repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)
cd -- "$deploy_repo"
deploy_port=${CLINICDESK_PORT:-8502}
deploy_log_dir=$(dirname -- "$deploy_repo")
deploy_python="$deploy_repo/.venv/bin/python"

fail() {
    printf 'ClinicDesk deploy failed. %s\n' "$*" >&2
    exit 1
}

listener_pid() {
    local listeners
    listeners=$(ss -H -ltnp "sport = :$deploy_port") ||
        fail "Could not inspect port $deploy_port."
    if [[ -n "$listeners" ]]; then
        if [[ "$listeners" == *$'\n'* || "$listeners" == *pid=*pid=* ]] ||
            ! [[ "$listeners" =~ pid=([0-9]+), ]]; then
            fail "Could not identify a single listener on port $deploy_port."
        fi
        printf '%s\n' "${BASH_REMATCH[1]}"
    fi
}

verify_clinicdesk() {
    local pid=$1 argument entry
    local -a argv=()
    if [[ ! -O "/proc/$pid" || "$(readlink -f "/proc/$pid/cwd")" != "$deploy_repo" ]]; then
        fail "Port $deploy_port belongs to a process outside this ClinicDesk checkout (PID $pid)."
    fi
    while IFS= read -r -d '' argument; do
        argv+=("$argument")
    done < "/proc/$pid/cmdline"

    if [[ ${argv[1]:-} == -m && ${argv[2]:-} == streamlit && ${argv[3]:-} == run ]]; then
        entry=${argv[4]:-}
    elif [[ ${argv[1]:-} == */streamlit && ${argv[2]:-} == run ]]; then
        entry=${argv[3]:-}
    else
        fail "PID $pid is not a recognized Streamlit launch."
    fi
    [[ -n "$entry" && "$(readlink -f -- "$entry")" == "$deploy_repo/src/app.py" ]] ||
        fail "PID $pid is running a different Streamlit app."
}

inherit_settings() {
    local setting
    while IFS= read -r -d '' setting; do
        case "$setting" in
            CLINICDESK_DB_PATH=*) export CLINICDESK_DB_PATH="${CLINICDESK_DB_PATH-${setting#*=}}" ;;
            CLINICDESK_LLM_MODEL=*) export CLINICDESK_LLM_MODEL="${CLINICDESK_LLM_MODEL-${setting#*=}}" ;;
            CLINICDESK_LLM_TIMEOUT=*) export CLINICDESK_LLM_TIMEOUT="${CLINICDESK_LLM_TIMEOUT-${setting#*=}}" ;;
        esac
    done < "/proc/$1/environ"
}

restart_app() {
    local pid=$1 listener attempt app_pid health_url
    if [[ -n "$pid" ]]; then
        verify_clinicdesk "$pid"
        inherit_settings "$pid"
        printf 'Stopping ClinicDesk (PID %s).\n' "$pid"
        kill -TERM "$pid"
        for attempt in {1..15}; do
            sleep 1
            listener=$(listener_pid)
            [[ -z "$listener" ]] && break
        done
        [[ -z "$listener" ]] || fail "Port $deploy_port is still occupied after shutdown."
    fi

    export CLINICDESK_LLM_MODEL="${CLINICDESK_LLM_MODEL-qwen2.5:3b}"
    nohup env CLINICDESK_LOG_OLLAMA=1 "$deploy_python" -m streamlit run src/app.py \
        --server.address=127.0.0.1 --server.port="$deploy_port" --server.headless=true \
        </dev/null 9>&- > >(nohup "$deploy_python" scripts/rotate_log.py "$deploy_log" >/dev/null) 2>&1 &
    app_pid=$!

    health_url="http://127.0.0.1:$deploy_port/_stcore/health"
    for attempt in {1..20}; do
        kill -0 "$app_pid" 2>/dev/null || fail "Streamlit exited. See $deploy_log."
        listener=$(listener_pid) || break
        if [[ "$listener" == "$app_pid" &&
            "$(curl --noproxy '*' -fsS --max-time 1 "$health_url" 2>/dev/null)" == ok ]]; then
            printf 'ClinicDesk %s is healthy. Open /proxy/%s/ on your JupyterLab host.\n' \
                "$(git rev-parse --short HEAD)" "$deploy_port"
            printf 'Log file %s\n' "$deploy_log"
            return
        fi
        sleep 1
    done
    kill -TERM "$app_pid" 2>/dev/null || true
    fail "Streamlit did not become healthy. See $deploy_log."
}

deploy_main() {
    local required_tool deploy_git_dir listener
    (( $# == 0 )) || fail "Run without arguments. Set CLINICDESK_PORT to change the port."
    [[ "$deploy_port" =~ ^[1-9][0-9]{0,4}$ ]] && (( deploy_port <= 65535 )) ||
        fail "CLINICDESK_PORT must be between 1 and 65535."
    deploy_log="$deploy_log_dir/clinicdesk-streamlit.log"
    if [[ "$deploy_port" != 8502 ]]; then
        deploy_log="$deploy_log_dir/clinicdesk-streamlit-$deploy_port.log"
    fi
    for required_tool in git curl ss flock; do
        command -v "$required_tool" >/dev/null ||
            fail "Install $required_tool on the Prayogshala Linux host."
    done

    deploy_git_dir=$(git rev-parse --absolute-git-dir)
    exec 9>"$deploy_git_dir/clinicdesk-deploy.lock"
    flock -n 9 || fail "Another ClinicDesk deployment is in progress."
    [[ -z "$(git status --porcelain --untracked-files=no)" ]] ||
        fail "Commit or stash local edits before deploying."

    git switch main
    GIT_TERMINAL_PROMPT=0 git pull --ff-only origin main
    [[ "$(git rev-parse HEAD)" == "$(git rev-parse FETCH_HEAD)" ]] ||
        fail "Local main does not match the fetched revision."

    if [[ ! -x "$deploy_python" ]]; then
        python3 -m venv .venv
    fi
    "$deploy_python" -m pip install --no-input -r requirements.txt
    PYTHONPATH="$deploy_repo/src" "$deploy_python" -m unittest discover -s tests
    [[ -f scripts/rotate_log.py ]] || fail "The rotating log writer is missing from main."
    [[ -w "$deploy_log_dir" ]] || fail "Cannot rotate logs in $deploy_log_dir."
    (umask 077; touch -- "$deploy_log")
    [[ -w "$deploy_log" ]] || fail "Cannot write to $deploy_log."
    listener=$(listener_pid)
    restart_app "$listener"
}

deploy_main "$@"
