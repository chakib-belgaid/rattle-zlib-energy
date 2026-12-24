#!/usr/bin/env bash
# Packs the AnTT libraries that E39 checks, from a checkout of anthropics/rattle@3237c14, symlinks resolved.
#   tools/e39-build/pack-corpus.sh RATTLE_CHECKOUT OUT.tar.xz
set -euo pipefail
src=$(cd "${1:?checkout}" && pwd); out=${2:?out}
want=3237c1496bb7566637d2bacf51c67d8c984d4e56
[ "$(git -C "$src" rev-parse HEAD)" = "$want" ] || { echo "not at $want" >&2; exit 1; }
list=$(mktemp); trap 'rm -f "$list"' EXIT
cd "$src"
find -L rattle/logic rattle/antt antt/lib antt/port \( -name '*.antt' -o -name antt-project.json \) -type f | LC_ALL=C sort > "$list"
printf '%s\n' LICENSE NOTICE antt/NOTICE.md >> "$list"
COPYFILE_DISABLE=1 tar -chf - --no-xattrs -T "$list" | xz -9e > "$out"
wc -l < "$list"; ls -la "$out"
