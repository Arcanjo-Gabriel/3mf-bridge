#!/bin/sh
# Lançador opcional do Preparar 3MF para Linux (Fedora/Nobara, Ubuntu, etc.).
# O binário Preparar3MF já é autónomo; este script só garante o diretório certo.
set -eu
DIR=$(CDPATH= cd -- "$(dirname -- "$(readlink -f -- "$0")")" && pwd)
cd "$DIR"
if [ ! -x ./Preparar3MF ]; then
  echo "O binário Preparar3MF não está nesta pasta ou não tem permissão de execução." >&2
  exit 1
fi
exec ./Preparar3MF "$@"
