#!/usr/bin/env bash
# Starts Othello. On the first run it creates a private Python environment in
# the .venv folder and installs the packages Othello needs (internet needed once).
set -euo pipefail
cd "$(dirname "$0")"

PY=""
for candidate in python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 \
     && "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
    PY="$candidate"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "Othello needs Python 3.11 or newer."
  echo "Install it from https://www.python.org/downloads/ and start Othello again."
  exit 1
fi

if [ ! -x .venv/bin/python ]; then
  echo "First start: setting up Othello. This needs the internet once and can take a few minutes."
  "$PY" -m venv .venv
fi

# Install or update packages whenever requirements.txt changes.
WANT=$(.venv/bin/python -c "import hashlib; print(hashlib.sha256(open('requirements.txt','rb').read()).hexdigest())")
HAVE=$(cat .venv/.othello-requirements 2>/dev/null || true)
if [ "$WANT" != "$HAVE" ]; then
  .venv/bin/python -m pip install --upgrade pip >/dev/null
  .venv/bin/python -m pip install -r requirements.txt
  echo "$WANT" > .venv/.othello-requirements
fi

exec .venv/bin/python -m othello serve "$@"
