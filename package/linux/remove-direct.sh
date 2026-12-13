#!/usr/bin/env bash
set -eu
if [[ $# -lt 1 || $# -gt 2 || ( $# == 2 && "$2" != --apply ) ]]; then
  echo "Usage: bash remove-direct.sh /path/to/lichii [--apply]" >&2
  exit 2
fi
base=$(cd -- "$(dirname -- "$0")" && pwd -P)
src=$(cd -- "$1" && pwd -P)
test -f "$src/src/input_common/drivers/joycon2link.cpp" || { echo 'No Direct source detected.' >&2; exit 1; }
prefix=$(git -C "$src" rev-parse --show-prefix 2>/dev/null || true)
apply=(git -C "$src" apply --reverse)
if [[ -n "$prefix" ]]; then
  apply=(git -C "$(git -C "$src" rev-parse --show-toplevel)" apply --reverse --directory="${prefix%/}")
fi
for patch in "$base"/Lichii-JoyCon2Link-Direct*.patch; do
  if "${apply[@]}" --check "$patch" 2>/dev/null; then
    if [[ $# == 2 ]]; then
      "${apply[@]}" "$patch"
      test ! -f "$src/src/input_common/drivers/joycon2link.cpp" || { echo "Direct still present. Check your source root." >&2; exit 1; }
      echo 'Direct source changes removed. Rebuild Lichii.'
    else
      echo "Can reverse $(basename "$patch"). Rerun with --apply to remove Direct."
    fi
    exit 0
  fi
done
echo 'No matching reversible patch. Left your tree unchanged.' >&2
exit 1
