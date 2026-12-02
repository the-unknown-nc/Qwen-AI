#!/usr/bin/env bash
cd "$(dirname "$0")"

RUN_PY=python3

if ! python3 -c "import flask, requests" 2>/dev/null; then
    if [ ! -d .venv ]; then
        echo "Création de l'environnement virtuel .venv…"
        python3 -m venv .venv 2>/dev/null || {
            echo "python3-venv manquant. Installe-le avec :"
            echo "  sudo apt install python3-venv python3-full"
            exit 1
        }
    fi
    ./.venv/bin/pip install -q -r requirements.txt
    RUN_PY=./.venv/bin/python
fi

echo ""
echo "  Qwen-AI → http://localhost:8765"
echo ""
exec $RUN_PY server.py
