#!/usr/bin/env bash
# ============================================================================
# Antigravity Back-Office Keep-Alive — Android Termux (Ping / Fine Giornata)
# Uso:
#   ./controlla_assistente.sh          -> esegue "ping" (default)
#   ./controlla_assistente.sh ping     -> esegue "ping"
#   ./controlla_assistente.sh eod      -> esegue "eod" (+6h fine giornata)
# ============================================================================

set -uo pipefail

MODE="${1:-ping}"
if [ "$MODE" != "ping" ] && [ "$MODE" != "eod" ]; then
    echo "Uso: $0 [ping|eod]" >&2
    exit 2
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
KEEPALIVE_PY="${AGY_KEEPALIVE_PY:-$SCRIPT_DIR/../agy_keepalive.py}"

if [ ! -f "$KEEPALIVE_PY" ]; then
    KEEPALIVE_PY="$HOME/back-office-agents-suite/tools/keepalive_client/agy_keepalive.py"
fi

WAKE_LOCKED=0
cleanup() {
    if [ "$WAKE_LOCKED" -eq 1 ] && command -v termux-wake-unlock >/dev/null 2>&1; then
        termux-wake-unlock >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT

notify() {
    local title="$1"
    local content="$2"
    local priority="${3:-default}"
    if command -v termux-notification >/dev/null 2>&1; then
        termux-notification \
            --id "agy-keepalive-check" \
            --title "$title" \
            --content "$content" \
            --priority "$priority" >/dev/null 2>&1 || true
    fi
    echo "[$title] $content"
}

if [ ! -f "$KEEPALIVE_PY" ]; then
    notify "Back-Office Keep-Alive" "Script agy_keepalive.py non trovato ($KEEPALIVE_PY)." "high"
    exit 1
fi

if command -v termux-wake-lock >/dev/null 2>&1; then
    termux-wake-lock >/dev/null 2>&1 && WAKE_LOCKED=1 || true
fi

OUTPUT="$(python3 "$KEEPALIVE_PY" "$MODE" 2>&1)"
RC=$?

COVERAGE="$(printf '%s' "$OUTPUT" | python3 -c 'import json,sys
try:
    data = json.loads(sys.stdin.read().splitlines()[-1])
    print(data.get("coverage_until") or "")
except Exception:
    print("")
' 2>/dev/null || true)"

if [ "$RC" -eq 0 ]; then
    if [ "$MODE" = "eod" ]; then
        if [ -n "$COVERAGE" ]; then
            notify "Back-Office Fine Turno" "Assistente remoto aggiornato: attivo per le prossime 6 ore (fino alle ${COVERAGE})." "default"
        else
            notify "Back-Office Fine Turno" "Assistente remoto aggiornato (+6h di autonomia)." "default"
        fi
    else
        if [ -n "$COVERAGE" ]; then
            notify "Back-Office Attivo" "Ping completato: copertura attiva fino alle ${COVERAGE} (+6h)." "low"
        else
            notify "Back-Office Attivo" "Ping completato (+6h di autonomia)." "low"
        fi
    fi
elif [ "$RC" -eq 10 ]; then
    notify "Back-Office: Login Richiesto" "Sessione agy scaduta (codice 10). Apri Termux ed esegui: agy login" "high"
else
    notify "Back-Office: Errore Check" "Controllo (${MODE}) fallito (codice ${RC}). Controlla ~/.gemini/logs/agy_keepalive.log" "high"
fi

exit "$RC"
