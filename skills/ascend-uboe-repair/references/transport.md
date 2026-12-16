# 控制面、HIXL 和设备 TLS

## 1. 先分清哪个连接失败

在监听端确认进程归属、IP、端口和网络命名空间。在发起端检查到对端 Host IP 的路由及选中源 IP。`PEER` 为另一台 Host 的实际控制网 IPv4，`LOCAL` 为本端该网 IPv4。只检查本次任务明确使用的端口。对 HIXL 等一次性握手端口优先看 `ss` 和实际握手，额外的探测连接可能消耗一次会话。

```bash
ip -br addr
ip route get "${PEER:?}"
ss -H -lntp "sport = :${PORT:?}"
# 仅在对端确有 HTTP 健康接口时，从发起侧调用
curl --noproxy '*' --connect-timeout 3 --max-time 8 -fsS "http://$PEER:$PORT/health"
```

| 用途 | 本例监听端 | 用途边界 |
|---|---|---|
| HIXL D2rH | target 的 16000、26000，initiator 的 16001 | 交换方向后角色随之改变 |
| P / D API、代理 | P 的 8589、D 的 8574、P 的 8158 | 检查代理到后端及实际回调方向 |
| 池化 Meta | 三个模型分别使用 P 的 29589、29689、29789 | 基础 P/D 测试可不启动池化 |

这些是现场例值。按正在使用的脚本和实际监听确定必要端口。只有 Host 端口受主机防火墙规则影响时才考虑下面的变更。启动、权重加载或显存失败导致没有监听时，先解决服务问题。

**仅获准时临时放行单个 TCP 端口。** 验证本地服务可用、路由正确、实际入口网卡和 zone 正确，对端访问仍失败。`No route to host` 也可能来自路由或 ACL。若 firewalld 未启用、zone 不明、已有规则或容器使用其他网络路径，不直接套用示例。用本次专用的交互 Bash，一端一个端口一个会话，在另一个终端完成测试。先复核打印的规则。不要关闭防火墙、写入 permanent 配置或批量开放端口。

```bash
firewall-cmd --state
firewall-cmd --get-active-zones
ZONE=$(firewall-cmd --get-zone-of-interface="${NIC:?}")
firewall-cmd --zone="$ZONE" --list-all
RULE="rule family=\"ipv4\" source address=\"${PEER:?}/32\" destination address=\"${LOCAL:?}/32\" port port=\"${PORT:?}\" protocol=\"tcp\" accept"
printf '%s %s\n' "$ZONE" "$RULE"
```

```bash
(
  set -euo pipefail
  fw=(firewall-cmd --zone="${ZONE:?}")
  if "${fw[@]}" --query-rich-rule="${RULE:?}"; then
    echo 'Rule already exists. Leave it untouched.'
    exit 0
  else
    rc=$?
    [[ $rc == 1 ]] || exit "$rc"
  fi
  "${fw[@]}" --add-rich-rule="$RULE" --timeout=600
  cleanup_rule() {
    if "${fw[@]}" --query-rich-rule="$RULE"; then
      "${fw[@]}" --remove-rich-rule="$RULE" || return 1
    fi
    if "${fw[@]}" --query-rich-rule="$RULE"; then
      echo 'REVIEW: rule still present' >&2
      return 1
    else
      [[ $? == 1 ]] || return 1
    fi
    echo 'Temporary rule absent'
  }
  trap 'cleanup_rule || echo "REVIEW: verify firewall manually" >&2' EXIT
  "${fw[@]}" --query-rich-rule="$RULE"
  read -r -t 540 -p 'Test from the peer now. Press Enter to remove this rule. ' _ </dev/tty || true
)
```

复测同一方向并记录前后结果，测试结束立即回车撤销。运行时规则 600 秒自动过期，预估需更长窗口时先明确授权时长并相应设置。中断后也要重新查询确认。交付长期服务前按站点变更流程配置必要的持久访问策略。

## 2. 做同卡同参数基线，再做双向 HIXL D2rH

该目录随附 `ascend-link-triage` 的原版启动器和 5 个分片，包含上游许可。启动器先核对合并包 SHA-256，再解压到本次临时目录。构建基于 Linux aarch64 和 CANN 9.2.1。两端各需兼容的驱动、CANN、Python 3、Bash、GNU coreutils、tar、gzip、ldd 以及可写可执行的临时目录。容器要有正确的 NPU、运行库、拓扑和网络映射。优先使用 Host。禁止绕过算子签名校验。

在两个终端分别加载**各自**可信的 CANN 环境。核对卡空闲和端口无冲突。`check` 通过仅说明加载器及运行库等预检通过。记录内核来源 `installed` 或 `bundled`。有缺库、重定位、架构或签名错误时先解决对应依赖。

```bash
uname -m
# 已经加载正确的 CANN 环境时省略下一行
source "${CANN_ENV:?absolute path to trusted set_env.sh}"
bash scripts/hixl-d2rh check
npu-smi info
ss -H -lntp '( sport = :16000 or sport = :16001 or sport = :26000 )'
```

每轮在两端设置同一个 `TARGET_CTRL_IP`，它是**目标端 Host 的控制 IP**。`CARD` 分别填本机卡号。两端均设 `BLOCK=65536`，第二档换 `1048576`。每轮各创建一个新父目录，启动器会创建里面尚不存在的结果目录。先抓两端物理计数器，再启动目标端。

```bash
# 终端 A，target，接收写入本机 Host DRAM
T_PARENT=$(mktemp -d "${RUN:?}/target.XXXXXXXX") || exit 1
bash scripts/hixl-d2rh target "${TARGET_CTRL_IP:?}" "${CARD:?}" "${BLOCK:?}" "$T_PARENT/out"
```

```bash
# target 另一个终端，确认 26000 由本轮进程监听
ss -H -lntp 'sport = :26000'
```

```bash
# 终端 B，initiator，从本机 NPU HBM 写到对端 Host
I_PARENT=$(mktemp -d "${RUN:?}/initiator.XXXXXXXX") || exit 1
bash scripts/hixl-d2rh initiator "${TARGET_CTRL_IP:?}" "${CARD:?}" "${BLOCK:?}" "$I_PARENT/out"
```

两端退出码都为 0 才统计本轮。出现超时，保留两端 `console.log`、本次 PID 的 plog、对应设备日志和端口状态。确认 180 秒超时后无遗留进程再重试。只处理自己启动的进程。

```bash
mapfile -t results < <(find "$I_PARENT/out" -type f -name 'comm_result_*.csv')
if (( ${#results[@]} == 1 )); then
  python3 scripts/uboe_check.py bench "${results[0]}" --block "$BLOCK"
else
  printf 'REVIEW: expected one result CSV, found %s\n' "${#results[@]}"
fi
```

- 每种分块单独运行，两档结束后互换角色，修改两端 `TARGET_CTRL_IP` 和本地卡号，再重复两档。保存方向、卡对、分块、首轮、后五轮中位数与范围、双方退出码和错误数。对比前后硬件计数器。
- 仅接受该工具的 `dual / uboe / D2rH / device → host`，每档 6 轮、每轮 8 MiB、无错误。CSV 的 `bandwidth_gbps` 在此工具中是十进制 **GB/s**。`consistency=not_checked` 表示未读回校验内容。有一致性要求时另做目标端读回。
- 单卡短写只能证明该方向在本负载下的传输表现。方向差异大时控制 NUMA、CPU 绑定、后台流量、内存位置、块大小、并发和持续时间，换卡对复测。无相应成员计数增量时不推断落口。验收满速需同硬件和同负载基线及明确门槛。

## 3. 端点已经齐全仍超时，核对设备 TLS

两端取同一轮进程和卡号对应日志。按请求、PID、测试窗口关联，过滤其他容器和前一轮输出。只从日志摘取必要字段，禁止收集证书或私钥内容。

```bash
hccn_tool -g -tls -i "$CARD"
hccn_tool -g -cfg_recovery -i "$CARD"
grep -E "^tls_enable_${CARD}=" /etc/hccn.conf
grep -Ei 'EndpointMatcher|cross_instance|protocol: (uboe|ub_ctp)|Wait channel connected timed out|RaSocketBatchConnectAsync|TLS SWITCH|ssl_init|certificate' \
  "${CONSOLE_LOG:?}" "${PLOG:?}" "${DEVICE_LOG:?}" | tail -n 60
```

- `cross_instance:1` 且一端只有 `ub_ctp`、缺 `uboe` 时，先回到 [地址和 EID 检查](network.md)。本次看到 8 对 9，关键在端点类型。配置修复后重建本次测试 worker，让它重新发现端点。
- 双方都有 UBoE、设备 ping 和控制面已通，仍在约 60 秒处报通道等待超时，核对两端同轮的 `TLS SWITCH (0/1)`、`tls switch[...]`、预置状态和证书可用性。查询无证书报错不能单独证明 TLS 关闭。状态相同仍失败时继续核对证书信任链、有效期、设备时钟、对端地址、运行库版本及设备侧 ACL。
- 正式修复优先由现场证书管理流程给双方配置受信任的兼容证书并启用 TLS。不得复制另一台机器的私钥、清证书、全局降级或关闭 Host 安全机制。

### 仅用于获准的隔离对照

只在用户明确同意、单卡空闲、已核实本卡原为开启且预置证书、对端关闭并且测试数据无敏感内容时考虑。重启可能清除临时定时器，试验期间禁止重启。确保已在**地址修复后**另存 TLS 基线、确认本机 systemd 能执行相同的工具和回退命令、有可用的独立管理会话。无法可靠回退时跳过降级。

以下在原先开启 TLS 的机器上交互执行。单卡先用相同方向和 64 KiB 重测，一次仅改这一个变量。示例 10 分钟后兜底恢复，8 分钟结束交互，需在截止前结束该卡的测试进程。按批准窗口缩短时同时调整两个时间。另一终端负责打流。无值守场景不要运行交互块。

```bash
(
  set -euo pipefail
  [[ ${CARD:?} =~ ^[0-9]+$ ]]
  tool=$(type -P hccn_tool)
  [[ "$tool" = /* && -x "$tool" ]]
  command -v systemd-run systemctl
  save=$(mktemp -d "${RUN:?}/tls-$CARD.XXXXXXXX")
  cp -a /etc/hccn.conf "$save/pre_tls"
  unit="uboe-restore-$CARD-$(date +%s)-$$"
  printf 'rollback unit=%s evidence=%s\n' "$unit" "$save"
  tls_state() {
    "$tool" -g -tls -i "$CARD" | tee -a "$save/state.log" |
      grep -F "tls switch[$1]" | grep -F 'tls preconfigured[1]'
  }
  restore_tls() {
    "$tool" -s -tls -i "$CARD" -enable 1 || return 1
    tls_state 1 || return 1
    systemctl stop "$unit.timer" || return 1
    LC_ALL=C sort "$save/pre_tls" > "$save/before.sorted" || return 1
    LC_ALL=C sort /etc/hccn.conf > "$save/after.sorted" || return 1
    cmp "$save/before.sorted" "$save/after.sorted" || return 1
    echo 'TLS restored and config checked'
  }
  tls_state 1
  systemd-run --unit="$unit" --on-active=10min --timer-property=AccuracySec=1s \
    "$tool" -s -tls -i "$CARD" -enable 1
  systemctl is-active --quiet "$unit.timer"
  trap 'restore_tls || { echo "URGENT: check device TLS, config and rollback unit" >&2; exit 1; }' EXIT
  "$tool" -s -tls -i "$CARD" -enable 0
  tls_state 0
  read -r -t 480 -p 'Stop the test on this card, then press Enter to restore TLS. ' _ </dev/tty || true
)
```

立即回读原状态与预置标识，核对定时器和持久化配置。若会话中断，从独立终端按原卡号复查；若仍关闭且基线开启，立即执行恢复并回读，不等超时。若恢复失败，保留兜底，告知用户具体受影响的卡和恢复失败原因。不要用整份旧文件覆盖已恢复的 IP。

```bash
# 仅限原为开启、由本轮临时关闭且尚未恢复的卡
hccn_tool -s -tls -i "$CARD" -enable 1
hccn_tool -g -tls -i "$CARD"
grep -E "^tls_enable_${CARD}=" /etc/hccn.conf
```

单卡对照成功才有依据归因到两端 TLS 不一致。扩展到业务所需卡要有相应范围和时长的授权、逐卡基线、独立兜底和恢复核对。不要把单卡交互块后台批量运行。优先完成正式证书修复再跑业务。恢复后若两端又不一致，必须注明结果仅对临时测试条件有效。
