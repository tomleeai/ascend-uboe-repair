#!/usr/bin/env bash
# Only use test doubles. No NPU, network access or root privileges required.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cat > "$work/npu-smi" <<'MOCK'
#!/usr/bin/env bash
[[ "$*" == info ]] && exit 0
[[ "$*" == 'info -t board -i 2' ]] || exit 90
echo 'Serial Number : private-example'
echo 'Software Version : 25.6.0'
[[ $STATE != missing ]] && echo 'Firmware Version : 9.2.0.112.200'
echo "Compatibility : $STATE"
MOCK
cat > "$work/hccn_tool" <<'MOCK'
#!/usr/bin/env bash
[[ $1 == -g ]] || exit 91
echo "query $*"
MOCK
chmod +x "$work/npu-smi" "$work/hccn_tool"
export PATH="$work:$PATH"
[[ $(command -v npu-smi) == "$work/npu-smi" && $(command -v hccn_tool) == "$work/hccn_tool" ]]
for state in OK NOK missing; do
    rc=0
    STATE=$state bash skills/ascend-uboe-repair/scripts/collect.sh 2 bond2 "$work/$state" > "$work/$state.out" 2>&1 || rc=$?
    if [[ $state == OK ]]; then
        [[ $rc == 0 ]]
        grep -q 'Firmware Version' "$work/$state/versions.log"
    else
        [[ $rc == 1 ]]
        grep -q 'REVIEW:' "$work/$state/commands.txt"
    fi
    grep -q 'query -g -tls' "$work/$state/tls.log"
    if grep -q 'private-example' "$work/$state/versions.log"; then exit 1; fi
done
echo 'OK: compatible, incompatible, incomplete board reports, read-only commands'
