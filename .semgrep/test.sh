#!/usr/bin/env bash
# Runs `semgrep --test` for .semgrep/rules.yml, one test file at a time.
#
# Why not plain `semgrep --test .semgrep/`: Semgrep's test runner skips rule files whose
# folder name starts with a dot, prints "No unit tests found" and exits 0 (seen on 1.188.0).
# That would be a green job that tests nothing. See .semgrep/README.md.
set -euo pipefail
cd "$(dirname "$0")/.."
SEMGREP="${SEMGREP:-semgrep}"
RULES=.semgrep/rules.yml
fail=0

ids=$(sed -n 's/^  - id: //p' "$RULES")
[ -n "$ids" ] || { echo "no rule ids found in $RULES"; exit 1; }

for id in $ids; do
  for kind in bad good; do
    file=$(ls .semgrep/tests/"$id"."$kind".* 2>/dev/null | head -n 1 || true)
    if [ -z "$file" ]; then
      echo "FAIL $id: no .semgrep/tests/$id.$kind.* test file"
      fail=1
      continue
    fi
    # a negative file with no `# ok:` line would pass without checking anything
    if [ "$kind" = good ] && ! grep -Eq "(#|//) ok: $id\$" "$file"; then
      echo "FAIL $file: no '# ok: $id' annotation"
      fail=1
      continue
    fi
    if ! out=$("$SEMGREP" --test --metrics=off --config "$RULES" "$file" 2>&1); then
      echo "FAIL $file"
      echo "$out"
      fail=1
    # a positive file must really have been run: "No unit tests found" also exits 0
    elif [ "$kind" = bad ] && ! grep -q "All tests passed" <<<"$out"; then
      echo "FAIL $file: semgrep ran no test for it"
      echo "$out"
      fail=1
    else
      echo "ok   $file"
    fi
  done
done

# every test file must belong to a rule that still exists
for file in .semgrep/tests/*; do
  name=$(basename "$file")
  grep -qx "${name%%.*}" <<<"$ids" || { echo "FAIL $file: no rule with that id"; fail=1; }
done

[ "$fail" -eq 0 ] && echo "semgrep rule tests: all passed" || exit 1
