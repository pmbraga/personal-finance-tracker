#!/bin/bash

set -e

OS="$(uname -s)"

cd personal-finance-tracker

if [ "$OS" = "Darwin" ]; then
    echo "Running on macOS"
    python3 -m venv .venv
    . .venv/bin/activate

elif [ "${OS#MINGW}" != "$OS" ] || [ "${OS#MSYS}" != "$OS" ] || [ "${OS#CYGWIN}" != "$OS" ]; then
    echo "Running on Windows (Git Bash / MSYS / Cygwin)"
    python -m venv .venv
    . .venv/Scripts/activate

elif grep -qi "microsoft" /proc/version 2>/dev/null; then
    echo "Running on Windows (WSL)"
    python3 -m venv .venv
    . .venv/bin/activate

else
    echo "Unsupported or other OS: $OS"
    exit 1
fi

pip install -r reqs.txt
cp -r config.example config
cp -r data.example data

echo "Setup complete!"
