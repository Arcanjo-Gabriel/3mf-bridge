#!/bin/sh
# Lançador opcional do PrintPilot para Linux (Fedora/Nobara, Ubuntu, etc.).
# O binário PrintPilot já é autónomo; este script só garante o diretório certo.
set -eu
DIR=$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")" && pwd)
cd "$DIR"
if [ ! -x ./PrintPilot ]; then
  echo "O binário PrintPilot não está nesta pasta ou não tem permissão de execução." >&2
  exit 1
fi
exec ./PrintPilot "$@"
