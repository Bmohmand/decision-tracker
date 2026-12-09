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

scan_count_matches() {
  local id=$1 file=$2 want got
  want=$(grep -Ec "(#|//) ruleid: $id\$" "$file" || true)
  got=$("$SEMGREP" scan --metrics=off --quiet --json --config "$RULES" "$file" \
    | grep -Eo "\"check_id\": *\"([^\"]*\\.)?$id\"" | wc -l)
  if [ "$want" -ne "$got" ]; then
    echo "FAIL $file: a real scan finds $got of $id, the file marks $want (check paths:)"
    return 1
  fi
}

ids=$(sed -n 's/^  - id: //p' "$RULES")
[ -n "$ids" ] || { echo "no rule ids found in $RULES"; exit 1; }

for id in $ids; do
  for kind in bad good; do
    # a rule can have several files per kind (one per extension, e.g. .tsx and .ts)
    files=(.semgrep/tests/"$id"."$kind".*)
    if [ ! -e "${files[0]}" ]; then
      echo "FAIL $id: no .semgrep/tests/$id.$kind.* test file"
      fail=1
      continue
    fi
    for file in "${files[@]}"; do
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
      # `semgrep --test` ignores a rule's `paths:`, so a positive file the real scan would
      # skip (say a .ts file when the rule only includes *.tsx) still passes above. Scan it the
      # way CI does and require one finding per `ruleid:` line.
      elif [ "$kind" = bad ] && ! scan_count_matches "$id" "$file"; then
        fail=1
      else
        echo "ok   $file"
      fi
    done
  done
done

# every test file must belong to a rule that still exists
for file in .semgrep/tests/*; do
  name=$(basename "$file")
  grep -qx "${name%%.*}" <<<"$ids" || { echo "FAIL $file: no rule with that id"; fail=1; }
done

[ "$fail" -eq 0 ] && echo "semgrep rule tests: all passed" || exit 1
