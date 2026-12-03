#!/data/data/com.termux/files/usr/bin/bash
# Jalankan bridge AgentRun -> 9Router di Termux.
# Isi API key kamu sendiri di sini (jangan kirim lewat chat):
#   export AGENTRUN_API_KEY='key-dari-agentrun-console'
# Atau buat file .env di folder ini (lihat README).
cd "$(dirname "$0")"
if [ -f .env ]; then
  set -a; . ./.env; set +a
fi
if [ -z "$AGENTRUN_API_KEY" ]; then
  echo "AGENTRUN_API_KEY belum diisi. Set dulu, contoh:"
  echo "  export AGENTRUN_API_KEY='...'"
  exit 1
fi
export AGENTRUN_AGENT_ID="${AGENTRUN_AGENT_ID:-w6ddef43eb4-riset-rilis-codex}"
export BRIDGE_HOST="${BRIDGE_HOST:-127.0.0.1}"
export BRIDGE_PORT="${BRIDGE_PORT:-20200}"
exec python3 bridge.py
