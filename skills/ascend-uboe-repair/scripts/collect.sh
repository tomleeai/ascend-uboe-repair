#!/usr/bin/env bash
# Queries only. Writes a new private evidence directory on the current Host.
set -euo pipefail
umask 077
if (( $# != 3 )) || [[ ! $1 =~ ^[0-9]+$ || ! $2 =~ ^[a-zA-Z0-9_.:-]+$ || $3 != /* ]]; then
    echo "usage: bash scripts/collect.sh CARD BOND /absolute/new-directory" >&2
    exit 2
fi
card=$1
bond=$2
out=$3
command -v hccn_tool >/dev/null
command -v timeout >/dev/null
mkdir -m 700 -- "$out"
cd -- "$out"
date -Is > identity.txt
printf 'card=%s bond=%s\n' "$card" "$bond" >> identity.txt
uname -rm >> identity.txt
failed=0
run() {
    local rc
    if timeout 30 "$@" 2>&1; then
        rc=0
    else
        rc=$?
        failed=1
    fi
    printf 'rc=%d %s\n' "$rc" "$*" >> commands.txt
    printf '\n'
}
run npu-smi info > npu.log
# Keep board serial numbers and other machine identifiers out of the version report.
if timeout 30 npu-smi info -t board -i "$card" 2>&1 |
    awk '/^[[:space:]]*(Chip Name|Chip Version|NPU Name|Software Version|Firmware Version|Compatibility)[[:space:]]*:/ {print}' > versions.log; then
    rc=0
else
    rc=$?
    failed=1
fi
printf 'rc=%d npu-smi info -t board -i %s\n' "$rc" "$card" >> commands.txt
for label in 'Software Version' 'Firmware Version'; do
    if ! grep -Eq "^[[:space:]]*$label[[:space:]]*:[[:space:]]*[^[:space:]]" versions.log; then
        printf 'REVIEW: missing %s, confirm with local npu-smi help\n' "$label" >> commands.txt
        failed=1
    fi
done
if grep -Eq '^[[:space:]]*Compatibility[[:space:]]*:[[:space:]]*NOK[[:space:]]*$' versions.log; then
    echo 'REVIEW: driver and firmware compatibility reported NOK' >> commands.txt
    failed=1
fi
run hccn_tool -g -dev_info -i "$card" > dev.log
for q in ip gateway ip_route bond_attr status lldp mac mtu; do
    printf '=== %s ===\n' "$q" >> bond.log
    run hccn_tool -g "-$q" -i "$card" -d "$bond" >> bond.log
done
run hccn_tool -g -tls -i "$card" > tls.log
date -Is >> identity.txt
cat commands.txt
if (( failed )); then
    echo "Incomplete queries. Check commands.txt and logs before interpreting." >&2
    exit 1
fi
