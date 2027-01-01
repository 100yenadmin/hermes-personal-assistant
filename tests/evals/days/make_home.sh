#!/bin/sh
# Usage: make_home.sh HOME REPO DIRECTSDK_PLUGIN_DIR [PLUGIN_REPO]
# Builds a throwaway home. The plugin is the last commit of PLUGIN_REPO, or of REPO.
set -eu
[ ! -e "$1/.hermes" ] || { echo "$1/.hermes exists already; give an empty folder" >&2; exit 1; }
mkdir -p "$1/.hermes/plugins/personal-assistant" "$1/.hermes/plugins/claude-subscription-directsdk-experimental"
git -C "${4:-$2}" archive HEAD | tar -x -C "$1/.hermes/plugins/personal-assistant"
cp -R "$3/." "$1/.hermes/plugins/claude-subscription-directsdk-experimental/"
cp -R "$2/tests/evals/days/plugin" "$1/.hermes/plugins/days-world"
touch "$1/.hermes/throwaway"
