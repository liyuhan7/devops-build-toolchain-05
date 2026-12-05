#!/bin/sh
set -eu

make clean >/dev/null
make app >/dev/null
test "$(./app)" = '1'
