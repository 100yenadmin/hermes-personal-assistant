#!/bin/sh
# Usage: make_home.sh HOME REPO DIRECTSDK_PLUGIN_DIR   Builds a throwaway home with this commit of the plugin.
set -eu
mkdir -p "$1/.hermes/plugins/personal-assistant" "$1/.hermes/plugins/claude-subscription-directsdk-experimental"
git -C "$2" archive HEAD | tar -x -C "$1/.hermes/plugins/personal-assistant"
cp -R "$3/." "$1/.hermes/plugins/claude-subscription-directsdk-experimental/"
cp -R "$2/evals/days/plugin" "$1/.hermes/plugins/days-world"
