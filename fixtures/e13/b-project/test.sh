#!/bin/sh
set -eu

make clean >/dev/null
make app >/dev/null
test "$(./app)" = '1'
test "$(./app --version)" = 'B-CHECK-1'
