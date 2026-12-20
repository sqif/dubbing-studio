#!/usr/bin/env bash
# Start the dubbing app (FastAPI backend on port 8000 + Next.js frontend on port 3000) with one
# command on macOS or Linux. Ctrl+C stops both, including every process they started.
#
#   bash scripts/dev.sh              real APIs, keys from backend/.env
#   bash scripts/dev.sh --mock       DUBBING_MOCK=1: no API keys needed (test-tone voice, lips untouched)
#   bash scripts/dev.sh --install    create backend/.venv + pip install, npm install if node_modules is missing
#   bash scripts/dev.sh --check      only check the prerequisites, start nothing
#   bash scripts/dev.sh --no-browser don't open the browser
#
# Works with the bash 3.2 that ships with macOS.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKEND_DIR="$ROOT/backend"
FRONTEND_DIR="$ROOT/frontend"
VENV_DIR="$BACKEND_DIR/.venv"
VENV_PY="$VENV_DIR/bin/python"
REQUIREMENTS="$BACKEND_DIR/requirements.txt"
ENV_FILE="$BACKEND_DIR/.env"
ENV_EXAMPLE="$BACKEND_DIR/.env.example"
BACKEND_PORT=8000
FRONTEND_PORT=3000
API_URL="http://localhost:$BACKEND_PORT"
HEALTH_URL="$API_URL/api/health"
FRONTEND_URL="http://localhost:$FRONTEND_PORT"
START_TIMEOUT=120
RERUN="bash scripts/dev.sh"

MOCK=0
INSTALL=0
OPEN_BROWSER=1
CHECK_ONLY=0
while [ $# -gt 0 ]; do
  case "$1" in
    --mock|-m|-Mock) MOCK=1 ;;
    --install|-i|-Install) INSTALL=1 ;;
    --no-browser|-NoBrowser) OPEN_BROWSER=0 ;;
    --check|--check-only|-CheckOnly) CHECK_ONLY=1 ;;
    -h|--help) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "Unknown option: $1 (see --help)" >&2; exit 2 ;;
  esac
  shift
done

if [ -t 1 ]; then
  RED=$'\033[31m' GREEN=$'\033[32m' YELLOW=$'\033[33m' CYAN=$'\033[36m' RESET=$'\033[0m'
else
  RED='' GREEN='' YELLOW='' CYAN='' RESET=''
fi

step() { printf '\n%s==> %s%s\n' "$CYAN" "$*" "$RESET"; }
ok()   { printf '    %sok%s       %s\n' "$GREEN" "$RESET" "$*"; }
warn() { printf '    %swarning%s  %s\n' "$YELLOW" "$RESET" "$*"; }
fail() { printf '    %sFAILED%s   %s\n' "$RED" "$RESET" "$*"; }

PROBLEMS=0
problem() { # problem "what is wrong" "fix" ["another fix" ...]
  local what=$1 fix
  shift
  PROBLEMS=$((PROBLEMS + 1))
  printf '    %sMISSING%s  %s\n' "$RED" "$RESET" "$what"
  for fix in "$@"; do printf '             %sfix:%s %s\n' "$YELLOW" "$RESET" "$fix"; done
}

OS="$(uname -s)"
install_hint() { # install_hint <brew package> <apt package> <dnf package>
  if [ "$OS" = Darwin ]; then echo "brew install $1"
  elif command -v apt-get >/dev/null 2>&1; then echo "sudo apt-get install -y $2"
  elif command -v dnf >/dev/null 2>&1; then echo "sudo dnf install -y $3"
  else echo "install $1 with your package manager"
  fi
}

# --------------------------------------------------------------------------------- settings

dotenv_get() { # dotenv_get NAME [file]: value from a KEY=VALUE file, or nothing
  local name=$1 file=${2:-$ENV_FILE} line value
  [ -f "$file" ] || return 0
  line=$(tr -d '\r' < "$file" | grep -E "^[[:space:]]*(export[[:space:]]+)?${name}[[:space:]]*=" | tail -n 1 || true)
  [ -n "$line" ] || return 0
  value=${line#*=}
  value=$(printf '%s' "$value" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')
  case "$value" in
    \"*\") value=${value#\"}; value=${value%\"} ;;
    \'*\') value=${value#\'}; value=${value%\'} ;;
    *) value=$(printf '%s' "$value" | sed -e 's/[[:space:]]#.*$//') ;;
  esac
  printf '%s' "$value"
}

setting() { # setting NAME DEFAULT: environment variable, else backend/.env, else .env.example, else DEFAULT
  local name=$1 default=${2-} value
  value=$(printenv "$name" 2>/dev/null || true)
  if [ -z "$value" ]; then value=$(dotenv_get "$name"); fi
  if [ -z "$value" ] && [ ! -f "$ENV_FILE" ]; then value=$(dotenv_get "$name" "$ENV_EXAMPLE"); fi
  if [ -z "$value" ]; then value=$default; fi
  printf '%s' "$value"
}

find_python() { # prints a Python 3.11+ command to create the venv with
  local candidate version
  for candidate in python3.13 python3.12 python3.11 python3 python; do
    command -v "$candidate" >/dev/null 2>&1 || continue
    version=$("$candidate" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)
    case "$version" in
      3.1[1-9]|3.[2-9][0-9]) printf '%s' "$candidate"; return 0 ;;
    esac
  done
  return 1
}

port_in_use() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

http_status() { # prints the HTTP status code, or 000 if nothing answered
  local code
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$1" 2>/dev/null || true)
  printf '%s' "${code:-000}"
}

# -------------------------------------------------------------------------------- processes

BACKEND_PID=""
FRONTEND_PID=""

descendants() { # all descendant pids of $1, deepest first
  local child
  for child in $(ps -A -o pid= -o ppid= 2>/dev/null | awk -v p="$1" '$2 == p { print $1 }'); do
    descendants "$child"
    echo "$child"
  done
}

stop_tree() { # TERM the whole tree, wait up to 5 s, then KILL what is left
  local root=${1-} pids pid alive tries=0
  [ -n "$root" ] || return 0
  pids="$(descendants "$root") $root"
  # shellcheck disable=SC2086
  kill -TERM $pids 2>/dev/null
  while :; do
    alive=""
    for pid in $pids; do
      if kill -0 "$pid" 2>/dev/null; then alive="$alive $pid"; fi
    done
    if [ -z "$alive" ] || [ "$tries" -ge 50 ]; then break; fi
    sleep 0.1
    tries=$((tries + 1))
  done
  # shellcheck disable=SC2086
  if [ -n "$alive" ]; then kill -KILL $alive 2>/dev/null; fi
  wait "$root" 2>/dev/null
  return 0
}

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  set +e
  if [ -n "$BACKEND_PID$FRONTEND_PID" ]; then
    step "Stopping the backend and the frontend"
    if [ -n "$FRONTEND_PID" ]; then stop_tree "$FRONTEND_PID"; ok "frontend stopped"; fi
    if [ -n "$BACKEND_PID" ]; then stop_tree "$BACKEND_PID"; ok "backend stopped"; fi
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Sets EXIT_RC to the exit code of a finished child. Must run in this shell, not in $(...).
exit_code_of() { EXIT_RC=0; wait "$1" 2>/dev/null || EXIT_RC=$?; }

# ------------------------------------------------------------------------------------- main

if [ "$MOCK" = 1 ]; then
  printf 'Dubbing studio dev runner - MOCK (DUBBING_MOCK=1, no API keys needed)\n'
else
  printf 'Dubbing studio dev runner - real APIs, keys from backend/.env\n'
fi

step "Checking the project"
[ -f "$REQUIREMENTS" ] || problem "backend/requirements.txt not found (looked in $BACKEND_DIR)" \
  "run the script from a complete copy of the project (scripts/ next to backend/ and frontend/)"
[ -f "$FRONTEND_DIR/package.json" ] || problem "frontend/package.json not found (looked in $FRONTEND_DIR)" \
  "run the script from a complete copy of the project (scripts/ next to backend/ and frontend/)"
if [ -f "$ENV_FILE" ]; then
  ok "backend/.env"
elif [ ! -f "$ENV_EXAMPLE" ]; then
  warn "backend/.env.example not found; the backend will run with its built-in defaults."
elif [ "$CHECK_ONLY" = 1 ] && [ "$INSTALL" = 0 ]; then
  warn "backend/.env is missing; a normal run copies it from backend/.env.example."
else
  cp "$ENV_EXAMPLE" "$ENV_FILE"
  ok "created backend/.env from backend/.env.example (put your API keys there, or use --mock)"
fi

step "Checking the tools"
FFMPEG="$(setting FFMPEG_PATH ffmpeg)"
FFPROBE="$(setting FFPROBE_PATH ffprobe)"
if command -v "$FFMPEG" >/dev/null 2>&1; then ok "ffmpeg   $(command -v "$FFMPEG")"; else
  problem "ffmpeg not found" "$(install_hint ffmpeg ffmpeg ffmpeg)" "or set FFMPEG_PATH in backend/.env"
fi
if command -v "$FFPROBE" >/dev/null 2>&1; then ok "ffprobe  $(command -v "$FFPROBE")"; else
  problem "ffprobe not found (it comes with FFmpeg)" "$(install_hint ffmpeg ffmpeg ffmpeg)" "or set FFPROBE_PATH in backend/.env"
fi
NODE_OK=0
if command -v node >/dev/null 2>&1; then
  NODE_VERSION="$(node --version 2>/dev/null || true)"
  ok "node     $NODE_VERSION  $(command -v node)"
  NODE_OK=1
  NODE_MAJOR="$(printf '%s' "$NODE_VERSION" | sed -n 's/^v\([0-9]*\)\.\([0-9]*\).*/\1/p')"
  NODE_MINOR="$(printf '%s' "$NODE_VERSION" | sed -n 's/^v\([0-9]*\)\.\([0-9]*\).*/\2/p')"
  if [ -n "$NODE_MAJOR" ] && { [ "$NODE_MAJOR" -lt 20 ] || { [ "$NODE_MAJOR" -eq 20 ] && [ "${NODE_MINOR:-0}" -lt 9 ]; }; }; then
    warn "Next.js needs Node.js 20.9 or newer (found $NODE_VERSION). Fix: $(install_hint node nodejs nodejs) (or use nvm)"
  fi
else
  problem "node not found (Node.js 20.9 or newer)" "$(install_hint node nodejs nodejs) (or install the LTS from https://nodejs.org or with nvm)"
fi
if command -v npm >/dev/null 2>&1; then ok "npm      $(command -v npm)"; elif [ "$NODE_OK" = 1 ]; then
  problem "npm not found next to Node.js" "$(install_hint node npm npm)"
fi
if command -v curl >/dev/null 2>&1; then ok "curl     $(command -v curl)"; else
  problem "curl not found (used to wait for the servers)" "$(install_hint curl curl curl)"
fi

step "Checking the Python environment (backend/.venv)"
if [ "$INSTALL" = 1 ] && [ -f "$REQUIREMENTS" ]; then
  if [ ! -x "$VENV_PY" ]; then
    if BASE_PY="$(find_python)"; then
      step "Creating backend/.venv with $BASE_PY ($("$BASE_PY" --version 2>&1))"
      "$BASE_PY" -m venv "$VENV_DIR" || problem "could not create backend/.venv" \
        "on Debian/Ubuntu: sudo apt-get install -y python3-venv, then delete backend/.venv and run: $RERUN --install"
    else
      problem "Python 3.11 or newer not found (needed to create backend/.venv)" "$(install_hint python@3.13 "python3 python3-venv" python3)"
    fi
  fi
  if [ -x "$VENV_PY" ]; then
    step "Installing the backend packages (pip install -r backend/requirements.txt)"
    "$VENV_PY" -m pip install --disable-pip-version-check -r "$REQUIREMENTS"
  fi
fi
if [ ! -x "$VENV_PY" ]; then
  if [ "$INSTALL" = 0 ]; then
    problem "backend/.venv not found" "$RERUN --install" \
      "or by hand: cd backend && python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt"
  fi
else
  PY_VERSION="$("$VENV_PY" -c 'import sys; print("%d.%d.%d" % sys.version_info[:3])' 2>/dev/null || true)"
  if [ -z "$PY_VERSION" ]; then
    problem "backend/.venv is broken (its python does not run)" "rm -rf backend/.venv, then run: $RERUN --install"
  elif ! "$VENV_PY" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
    problem "backend packages are not installed in backend/.venv (Python $PY_VERSION)" "$RERUN --install"
  else
    ok "backend/.venv  Python $PY_VERSION, fastapi + uvicorn installed"
  fi
fi

step "Checking the frontend packages (frontend/node_modules)"
if [ ! -d "$FRONTEND_DIR/node_modules" ] && [ "$INSTALL" = 1 ] && command -v npm >/dev/null 2>&1 \
   && [ -f "$FRONTEND_DIR/package.json" ]; then
  step "Installing the frontend packages (npm install)"
  (cd "$FRONTEND_DIR" && npm install)
fi
if [ -d "$FRONTEND_DIR/node_modules" ]; then ok "frontend/node_modules"; elif [ "$INSTALL" = 0 ]; then
  problem "frontend/node_modules not found" "$RERUN --install" "or by hand: cd frontend && npm install"
fi

step "Checking that ports $BACKEND_PORT and $FRONTEND_PORT are free"
for port in "$BACKEND_PORT" "$FRONTEND_PORT"; do
  if port_in_use "$port"; then
    problem "port $port is already in use (an earlier run still going, or another app)" \
      "find it: lsof -nP -iTCP:$port -sTCP:LISTEN   then stop it: kill <PID>"
  else
    ok "port $port is free"
  fi
done

step "Checking the API keys"
MOCK_SETTING="$(setting DUBBING_MOCK 0)"
case "$MOCK_SETTING" in 1|true|yes|on) MOCK_ON=1 ;; *) MOCK_ON=$MOCK ;; esac
if [ "$MOCK_ON" = 1 ]; then
  ok "mock mode: no keys needed"
else
  # Which keys the configured providers need (defaults from docs/API_CONTRACT.md).
  NEEDED=""
  [ "$(setting SEPARATION_PROVIDER replicate)" = replicate ] && NEEDED="$NEEDED REPLICATE_API_TOKEN"
  [ "$(setting STT_PROVIDER elevenlabs)" = elevenlabs ] && NEEDED="$NEEDED ELEVENLABS_API_KEY"
  [ "$(setting TRANSLATION_PROVIDER anthropic)" = anthropic ] && NEEDED="$NEEDED ANTHROPIC_API_KEY"
  [ "$(setting TTS_PROVIDER elevenlabs)" = elevenlabs ] && NEEDED="$NEEDED ELEVENLABS_API_KEY"
  [ "$(setting LIPSYNC_PROVIDER replicate)" = replicate ] && NEEDED="$NEEDED REPLICATE_API_TOKEN"
  MISSING_KEYS=""
  for key in $(printf '%s\n' $NEEDED | sort -u); do
    [ -n "$(setting "$key" '')" ] || MISSING_KEYS="$MISSING_KEYS $key"
  done
  if [ -n "$MISSING_KEYS" ]; then
    warn "no value for${MISSING_KEYS} in backend/.env: jobs will fail with MISSING_API_KEY."
    warn "add the keys to backend/.env, or try everything without keys: $RERUN --mock"
  else
    ok "keys for the configured providers are set"
  fi
fi

if [ "$PROBLEMS" -gt 0 ]; then
  printf '\n%s%s problem(s) found; fix them as shown above and run the script again.%s\n' "$RED" "$PROBLEMS" "$RESET"
  exit 1
fi
if [ "$CHECK_ONLY" = 1 ]; then
  printf '\n%sAll checks passed. Run the script without --check to start the app.%s\n' "$GREEN" "$RESET"
  exit 0
fi

# ------------------------------------------------------------------------------------ start
step "Starting the backend: backend/.venv/bin/python -m uvicorn app.main:app --port $BACKEND_PORT"
(
  cd "$BACKEND_DIR"
  export PYTHONUNBUFFERED=1
  if [ "$MOCK" = 1 ]; then export DUBBING_MOCK=1; fi
  exec "$VENV_PY" -m uvicorn app.main:app --port "$BACKEND_PORT"
) &
BACKEND_PID=$!

step "Starting the frontend: npm run dev (NEXT_PUBLIC_API_URL=$API_URL)"
(
  cd "$FRONTEND_DIR"
  export NEXT_PUBLIC_API_URL="$API_URL" PORT="$FRONTEND_PORT" NEXT_TELEMETRY_DISABLED=1 BROWSER=none
  exec npm run dev
) &
FRONTEND_PID=$!

step "Waiting for both to answer (up to $START_TIMEOUT s; the first Next.js compile takes a while)"
START_TS=$(date +%s)
BACKEND_READY=0
FRONTEND_READY=0
BACKEND_LAST="no answer yet"
FRONTEND_LAST="no answer yet"
while :; do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    exit_code_of "$BACKEND_PID"
    fail "the backend exited during startup (exit code $EXIT_RC); see its log above."
    exit 1
  fi
  if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    exit_code_of "$FRONTEND_PID"
    fail "the frontend exited during startup (exit code $EXIT_RC); see its log above."
    exit 1
  fi
  if [ "$BACKEND_READY" = 0 ]; then
    code=$(http_status "$HEALTH_URL")
    if [ "$code" = 200 ]; then
      BACKEND_READY=1; ok "backend answers at $HEALTH_URL after $(( $(date +%s) - START_TS )) s"
    else
      BACKEND_LAST="HTTP $code"
    fi
  fi
  if [ "$FRONTEND_READY" = 0 ]; then
    code=$(http_status "$FRONTEND_URL")
    if [ "$code" -ge 200 ] 2>/dev/null && [ "$code" -lt 500 ]; then
      FRONTEND_READY=1; ok "frontend answers at $FRONTEND_URL after $(( $(date +%s) - START_TS )) s"
    else
      FRONTEND_LAST="HTTP $code"
    fi
  fi
  if [ "$BACKEND_READY" = 1 ] && [ "$FRONTEND_READY" = 1 ]; then break; fi
  if [ $(( $(date +%s) - START_TS )) -ge "$START_TIMEOUT" ]; then
    if [ "$BACKEND_READY" = 0 ]; then
      fail "the backend did not answer at $HEALTH_URL within $START_TIMEOUT s (last result: $BACKEND_LAST; 000 = no answer)"
      printf '             %s\n' "Check the backend log above, or start it alone: cd backend && .venv/bin/python -m uvicorn app.main:app --port $BACKEND_PORT"
    fi
    if [ "$FRONTEND_READY" = 0 ]; then
      fail "the frontend did not answer at $FRONTEND_URL within $START_TIMEOUT s (last result: $FRONTEND_LAST; 000 = no answer)"
      printf '             %s\n' "Check the Next.js log above, or start it alone: cd frontend && npm run dev"
    fi
    exit 1
  fi
  sleep 1
done

printf '\n%sReady: %s  (API: %s, mock: %s)%s\n' "$GREEN" "$FRONTEND_URL" "$API_URL" "$MOCK_ON" "$RESET"
printf '%sPress Ctrl+C to stop both.%s\n' "$GREEN" "$RESET"
if [ "$OPEN_BROWSER" = 1 ]; then
  if [ "$OS" = Darwin ]; then
    open "$FRONTEND_URL" || true
  elif command -v xdg-open >/dev/null 2>&1 && { [ -n "${DISPLAY-}" ] || [ -n "${WAYLAND_DISPLAY-}" ]; }; then
    xdg-open "$FRONTEND_URL" >/dev/null 2>&1 || true
  else
    warn "open $FRONTEND_URL in your browser."
  fi
fi

while :; do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    exit_code_of "$BACKEND_PID"
    printf '\n%sThe backend stopped by itself (exit code %s); see its log above. Stopping the frontend.%s\n' \
      "$RED" "$EXIT_RC" "$RESET"
    exit 1
  fi
  if ! kill -0 "$FRONTEND_PID" 2>/dev/null; then
    exit_code_of "$FRONTEND_PID"
    printf '\n%sThe frontend stopped by itself (exit code %s); see its log above. Stopping the backend.%s\n' \
      "$RED" "$EXIT_RC" "$RESET"
    exit 1
  fi
  sleep 1
done
