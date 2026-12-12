#!/usr/bin/env sh
set -e
cd "$(dirname "$0")/.."
git config core.hooksPath .githooks
chmod +x .githooks/*
echo "git hooks installed: core.hooksPath=.githooks"
