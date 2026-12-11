#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec python -B dev/check.py "$@"
