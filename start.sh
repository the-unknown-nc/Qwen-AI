#!/usr/bin/env bash
cd "$(dirname "$0")"
pip3 install -q -r requirements.txt 2>/dev/null || pip install -q -r requirements.txt
echo ""
echo "  Qwen-AI → http://localhost:8765"
echo ""
python3 server.py
