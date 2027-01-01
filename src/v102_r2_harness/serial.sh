set -eu
src=$(dirname "$(realpath "$0")")
cd "$W"
test -s "$A/S1_MANIFEST_RECONCILIATION.json"
test -s "$A/recount02.json"
(cd "$src" && sha256sum -c source.sha256 >/dev/null)
for stage in qual R2E1 R2E2; do
 for seed in 607 709 811; do
  id=$stage-$seed-01
  BLOCK=$seed python3 "$src/panel.py" "$stage" "$id"
  python3 "$src/recompute_r2.py" "$A/$id" "$W/$id-replay"
  if test "$stage" = qual; then break; fi
 done
done
