# 端口与设备地址

以下在两端 Host 分别执行。所有示例从 skill 根目录运行，沿用入口的 `RUN` 和已核实的卡、bond 映射。先用本机 `hccn_tool -h` 和相应子命令帮助核对版本。记录两端时间，避免用不同步的墙钟直接相减。

## 1. 区分物理链路、聚合和逻辑端点

```bash
date -Is
npu-smi info
command -v docker >/dev/null && docker ps --format '{{.Names}} {{.Status}}'
cat /usr/local/Ascend/driver/version.info
hccn_tool -g -dev_info -i "$CARD"
for q in ip gateway ip_route bond_attr status lldp mac arp mtu; do
  printf '\n=== %s ===\n' "$q"
  hccn_tool -g "-$q" -i "$CARD" -d "$BOND"
done
```

下面的快速巡检只适用于已确认 0–7 卡对应 bond0–7 的双 200G 机型。缺行、查询失败或 DOWN 都需要查看原始输出。其他机型按实际映射逐卡检查。

```bash
for i in {0..7}; do
  hccn_tool -g -dev_info -i "$i" | awk -F'|' -v d="$i" '
    {gsub(/ /,"",$2); gsub(/ /,"",$3); gsub(/ /,"",$6)}
    $2=="1" && ($3=="8" || $3=="9") {
      printf "dev%d udie1 port%s %s %s\n",d,$3,$4,$6; n++
    }
    END {if(n!=2) print "CHECK missing/duplicate ETH rows for card",d}'
  hccn_tool -g -lldp -i "$i" -d "bond$i" |
    grep -E 'Ifname|IPv4|PVID|Aggregated Port ID'
  sleep 1
done
```

- `dev_info` 区分 `UB` 和 `ETH`。检查 UDie、Port Type、Link Status 和 Speed Ability。用 `status` 查各成员实际 Speed、Duplex 和 Link detected。案例为每成员 200000 Mb/s，聚合显示 400000 Mb/s。
- `bond_attr` 要有正确 Partner MAC、Active Aggregator、两个 UP 成员、相同 Aggregator ID。比对每个成员的 LLDP 对端端口、有效 PVID、聚合 ID 与布线表，忽略明确标为 unsupported 的 PVID 0。两台 leaf 组成跨设备聚合时需结合网络设计核实，不能仅凭邻居不同判错。
- 对批准的测试窗，前后分别记录计数器，不清零。若持续新增 CRC、坏包、丢弃或成员抖动，保存两端增量、端口映射和时间窗，排查模块、线缆和交换机 LAG、VLAN、MTU。没有交换机权限时交付精确端口清单，不尝试猜测登录入口。

```bash
# 例为 UDie 1，ETH 8、9。前后用不同的 PHASE。
: "${PHASE:?before or after}"
for port in 8 9; do
  hccn_tool -g -stat -i "$CARD" -u 1 -p "$port" > "$RUN/$CARD-$port-$PHASE.stat"
  grep -Ei 'crc_error_sum|core_mib_rxbadpkts|drop|discard|error|ipv4' "$RUN/$CARD-$port-$PHASE.stat"
done
```

## 2. 找回地址，先确认所有权

优先使用该机的正式地址规划。逐项核对资产身份、NPU 卡号、bond、MAC、交换机端口、VLAN、IP、掩码、网关。禁止按邻机末位递增，禁止将 `netdetect_N` 当作 `gateway_N`。无规划时，检查该机原有备份和旧系统。地址缺失、归属冲突或可能已经再分配时停止写入，记录待确认项。ICMP 无应答和代理 ARP 都无法证明地址空闲。

**可选的旧系统取证。** 已有备份可跳过挂载。仅限明确授权读取的原机旧系统卷。先核对 UUID、卷来源、当前挂载和开放计数。仅对已确认空闲且文件系统状态 clean 的旧 ext4 卷应用下例。未知、在用、非 ext4 或需恢复日志的卷交给存储管理员。不要激活陌生卷、运行 fsck 或强制挂载。

```bash
lsblk -f
blkid "${OLD_DEV:?}"
findmnt -S "$OLD_DEV"
# 如为已知 LVM 映射，核对 open 为 0
dmsetup info -c -o name,open,attr "$OLD_DEV"
LC_ALL=C dumpe2fs -h "$OLD_DEV" 2>/dev/null | grep 'Filesystem state'
```

在独立 mount namespace 内只读挂载。仅抽取设备地址和 UBoE 拓扑所需内容。旧网络脚本只作为文本读取，禁止执行。管理 IP 和 MAC 只用于确认原机身份，仍需核对资产编号及地址当前分配情况。

```bash
: "${OLD_DEV:?}" "${NIC:?}" "${RUN:?}"
unshare --mount --propagation private bash -euo pipefail -s -- "$OLD_DEV" "$NIC" "$RUN" <<'OLD'
dev=$1; nic=$2; out=$3
umask 077
mp=$(mktemp -d "$out/old.XXXXXXXX")
mount -t ext4 -o ro,noload,nosuid,nodev,noexec "$dev" "$mp"
trap 'umount "$mp" && rmdir "$mp"' EXIT
findmnt -M "$mp"
grep -hE '^(DEVICE|IPADDR[0-9]*|HWADDR)=' "$mp"/etc/sysconfig/network-scripts/ifcfg-* || true
mac=$(cat "/sys/class/net/$nic/address")
grep -ilF -- "$mac" "$mp"/var/log/anaconda/{journal.log,syslog} || true
grep -E '^(address|netmask|gateway)_[0-9]+=' "$mp/etc/hccn.conf" > "$out/old.addr"
python3 - "$mp/etc/hccl_rootinfo.json" "$out/old.topology.json" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    ranks = json.load(f)["rank_list"]
out = []
for r in ranks:
    addrs = [a for l in r["level_list"] for a in l["rank_addr_list"]
             if a.get("addr_type") == "IPV4" and a.get("plane_id") == "plane_uboe"]
    out.append({"device_id": r["device_id"], "level_list": [{"rank_addr_list": addrs}]})
with open(sys.argv[2], "x") as f:
    json.dump({"rank_list": out}, f)
PY
OLD
```

```bash
python3 scripts/uboe_check.py plan "$RUN/old.addr" "$RUN/old.topology.json" \
  --cards 0,1,2,3,4,5,6,7
```

`plan` 适用于每卡一个 IPv4 和同网段网关，按 `device_id` 与 `plane_uboe` 精确匹配，检查重复、掩码和网关。只生成候选清单。人工比对现网 VLAN 和 IPAM/资产历史，确认地址仍归该机且用户允许恢复。直连无网关、特殊路由、多个 UBoE 地址或拓扑结构不同时，按现场计划复核。不要复制旧系统整份配置或邻机的 rootinfo。

## 3. 单卡恢复、逐 VLAN 验证

变更前确认卡空闲、现有业务影响、准确回退方法和设备 IP 持久化方式。先备份当前文件和查询结果。原先无地址时须提前从当前版本帮助或现场变更单取得移除新增地址及网关的确切方法，不猜测 `-del` 或 `0.0.0.0` 的语义。未落实回退方法时只提交变更方案。

```bash
(
  set -euo pipefail
  snap="$RUN/pre-ip-$CARD"
  mkdir -m 700 -- "$snap"
  for f in /etc/hccn.conf /etc/hccl_rootinfo.json; do
    if [[ -f "$f" ]]; then
      cp -a -- "$f" "$snap/"
      sha256sum "$f" >> "$snap/files.sha256"
    else
      printf 'absent %s\n' "$f" >> "$snap/absent"
    fi
  done
  hccn_tool -h -ip
  hccn_tool -h -gateway
)
```

只在本卡确实缺少或配错且已批准的字段上执行。下例用于有网关的计划。每步核对退出码和回读，失败即停，处理部分变更。不要整机循环写入。

```bash
(
  set -euo pipefail
  : "${IP:?}" "${MASK:?}" "${GW:?}" "${CARD:?}" "${BOND:?}"
  hccn_tool -s -ip -i "$CARD" -d "$BOND" -address "$IP" -netmask "$MASK"
  got=$(hccn_tool -g -ip -i "$CARD" -d "$BOND")
  grep -Fx "ipaddr:$IP" <<< "$got"
  grep -Fx "netmask:$MASK" <<< "$got"
  hccn_tool -s -gateway -i "$CARD" -d "$BOND" -address "$GW"
  hccn_tool -g -gateway -i "$CARD" -d "$BOND" | grep -Fx "default gateway:$GW"
  hccn_tool -g -ip_route -i "$CARD" -d "$BOND"
  grep -E "^(address|netmask|gateway)_${CARD}=" /etc/hccn.conf
)
```

检查持久化字段与计划一致、无重复、默认路由指向正确 bond。重新采集并确认该 bond 对应 UDMA 设备出现非零 EID。在本次机型上对应 `udmac0d1e3`，别把原生 UB 的其他 EID 算进去。对照运行时日志中的 `uboe` 类型和 IP 验证绑定关系。查询静态 rootinfo 未更新时，先检查进程实际读到的设备拓扑和端点，不直接改文件。

```bash
bash scripts/collect.sh "$CARD" "$BOND" "$RUN/post-ip-$CARD"
python3 scripts/uboe_check.py link "$RUN/post-ip-$CARD/dev.log" "$RUN/post-ip-$CARD/bond.log" \
  --bond "$BOND" --eid-device "$EID_DEV" --expected-ip "$IP" --gateway "$GW"
```

在两端互换源、目的设备 IP 和本地卡号。先发小包，再确认路径 MTU 支持大包。每方向、每包长均要求 3 发 3 收，核对回显实际源和目的。大包失败检查路径 MTU、VLAN 和交换侧丢包。

```bash
for size in 128 4096; do
  timeout -k 3s 15s hccn_tool -t -ping -i "${CARD:?}" \
    -src_address "${SRC_DEV_IP:?}" -dst_address "${DST_DEV_IP:?}" -pkt "$size"
done
hccn_tool -g -arp -i "$CARD" -d "$BOND"
```

每个 VLAN 先试一对，本例先卡 1 再卡 0。通过后逐卡恢复、回读、验证。8 对同号卡、双向每方向 3 个大包合计 48 包，不能外推至 64 种组合。业务使用交叉卡对时追加实际配对测试。失败时按变更前状态逆序撤销本次新增项，旧值用对应设置命令恢复，复核运行时、路由、EID 与持久化文件。不能用覆盖配置文件代替运行时回退。

<a id="versions"></a>

## 4. 版本选择与可选的固件、驱动维护

### 先核对当前环境

两端分别检查目标设备，记录 Host 架构、系统、内核、芯片型号、驱动与固件版本，再进入各自实际运行环境核对 CANN、HIXL、Mooncake 版本和镜像摘要。Host 与容器可能加载不同的 CANN 库。打流包的 CANN 9.2.1 构建标识与 NPU 固件版本含义不同。

```bash
uname -rm
grep '^PRETTY_NAME=' /etc/os-release
npu-smi info -l
npu-smi info -t board -i "${CARD:?}" |
  grep -E 'Chip Name|Chip Version|NPU Name|Software Version|Firmware Version|Compatibility'
```

根据[昇腾软件包版本查询说明](https://www.hiascend.com/doc_center/source/zh/CANNCommunityEdition/920beta2/softwareinst/instg/instg_0064.html)，`Software Version` 表示驱动，`Firmware Version` 表示固件。若提供 `Compatibility`，`OK` 仅说明本机驱动与固件兼容，`NOK` 时先排查配套问题。字段缺失、未知或命令不支持时按该版工具帮助补查，不推定兼容。逐卡检查，避免只查卡 0 漏掉混装。

1. 在[昇腾版本配套查询助手入口](https://www.hiascend.com/developer/download/cann)以及对应板型的发布说明中查 Ascend HDK、CANN 和支持的系统。内部构建需查同一发布批次的兼容矩阵。还要确认跨机版本组合的互通要求。仅凭文件名、版本号接近、驱动相同或单端显示 OK 都不足以确定兼容。
2. 已配套的环境优先保留，先验收端口、地址、EID、设备 ping 和实际通信。两端版本不同时核对支持范围，未取得混用依据前不承诺可互通。禁止为了匹配示例而盲目升级或降级。
3. 以下两个文件是 **Linux aarch64 的已测示例**，无需随 skill 分发。650 与 650E 曾使用此组合完成异构业务。另一次维护后，仍需恢复设备地址并排查 TLS。其他版本只有在目标环境受支持、安装包可核验且复测通过后才能作为该环境的新基线。

- `Ascend-hdk-950-npu-firmware_9.2.0.112.200.run`
- `Ascend-hdk-950-npu-driver_25.6.0_linux-aarch64.run`

### 仅在有依据且已授权的维护窗口执行

只有确认版本不配套，或故障与版本相关并有对应修复依据时，才考虑更换。先核对官方升级路径、允许的回退范围、包签名和可信来源的校验清单。`FW_PACKAGE` 与 `DRIVER_PACKAGE` 填已批准的文件名，必须逐项匹配清单。下方安装顺序与 `--full` 参数仅针对原案例，其他版本按相应发行说明操作。

```bash
npu-smi info
ps -eo pid,comm,args | grep -E '[A]scend-hdk-.*\.run|[d]river_install|[f]irmware_install'
cd -- "${FW_DIR:?}" || exit 1
sha256sum -c "${APPROVED_SHA256_FILE:?}"
```

仅在全机 NPU 空闲、相关服务已协调停止、无其他安装器、已有批准的恢复包和带外恢复途径时，对单台操作。以下为当时同类安装命令。先对照签名清单逐一确认命中的文件名和哈希，再执行每一行，检查返回码与安装日志成功后才执行下一行。重启需要授权，两台分开处理。

```bash
"./${FW_PACKAGE:?}" --full
```

```bash
"./${DRIVER_PACKAGE:?}" --full
```

```bash
reboot
```

重新登录后确认启动时间、驱动版本、固件版本、设备枚举、全卡端口、LLDP、IP/EID 和服务环境。版本查询以本机帮助为准。若加载失败按现场恢复包流程回退，另一台保持原状。

```bash
uptime -s
cat /usr/local/Ascend/driver/version.info
npu-smi info
npu-smi info -t version -i "$CARD" -c 0
```
