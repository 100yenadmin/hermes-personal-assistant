#!/bin/sh
# The judge owns this directory and removes it when the invocation finishes.
set -eu
judge_home=$1
shift
login=${CODEX_HOME:-"$HOME/.codex"}/auth.json
case "$login" in
    /*) ;;
    *) login="$PWD/$login" ;;
esac
[ -f "$login" ] || exit 1
ln -s "$login" "$judge_home/auth.json"
CODEX_HOME="$judge_home" exec codex "$@"
