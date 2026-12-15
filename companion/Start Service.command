#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
exec ./Start.command --no-browser
