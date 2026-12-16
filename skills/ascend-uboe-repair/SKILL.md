---
name: ascend-uboe-repair
description: 排查、修复并验收昇腾 A5 / Ascend 950 双机 UBoE，适用于 650 和 650E 等同构或异构机器。用户提到 UBoE 不通或掉速、重装后 bond 无 IP、EID 缺失、HIXL EndpointMatcher 失败、能 ping 但设备通道超时、TLS 不一致、P/D 健康却首请求卡住或跨机 KV 失败时使用。包含只读采集、地址核对、双向打流和 vLLM 验收。
---

# 昇腾双机 UBoE 修复与验收

先问清或从现场记录确认目标机器、角色、测试范围与已有授权。按当前证据跳到故障层，逐项改变、重复同一测试，保留修改前后的原始回显。用户只要诊断时，只执行只读步骤。用户已授权的范围沿用，不重复确认。旧案例的机时、账号、IP、卡号和变更授权均不沿用。

**无需预先刷机。** 在 650（950PR）和 650E（950DT）上曾用固件 `9.2.0.112.200`、驱动 `25.6.0` 完成跨机业务验证。其他版本须核实各自主机、NPU、驱动与固件的配套关系，以及两端 CANN、HIXL 和连接器的互通支持。现有组合兼容时先保留。安装包由现场按需提供，详见[版本选择](references/network.md#versions)。

## 开始

- 在本次调用里取得 P（Prefill）、D（Decode）的主机别名或管理地址、机型、可用机时和授权范围。只做链路检测时可用 A/B 代称。用户已给出的信息直接采用，缺目标时先询问，不从上次记录自动选机。示例见[调用模板](#usage)。
- 只在指定机器上操作。确定每端 Host 管理 IP、实际控制网卡、NPU 型号与卡号、设备 bond、UDie 和端口、VLAN、IP 规划、UBoE 对应的 UDMA 设备。区分 Host IP、NPU IP 和交换机 LLDP 管理 IP。
- 在 Host 用 `npu-smi info`、`docker ps` 和现有调度记录核对占用。只读查询可在有业务时低频执行。测流选空闲卡。禁止批量杀进程、停止无关容器或重启有任务的机器。涉及业务中断、重启、IP 写入、临时放行及 TLS 降级时先比对授权范围。
- 下文命令在目标 Linux 的 Bash 中使用。经允许将本目录整体放到两端独立工作区，进入 skill 根目录。只读分析也可将日志带回本地，用 Python 3.8+ 运行 `scripts/uboe_check.py`。无需安装 Python 包。测流工具面向 Linux aarch64 及兼容的 CANN，须在两端先执行 `check`。
- 所有大写变量均须按本机实测和已批准计划赋值。示例 `CARD=1 BOND=bond1 EID_DEV=udmac0d1e3` 仅适用于已确认映射的卡。证据目录按机器、时间隔离且权限设为 700，禁止回传密码、私钥或完整环境变量。

```bash
: "${CARD:?}" "${BOND:?}"
umask 077
RUN=$(mktemp -d /var/tmp/uboe.XXXXXXXX) || exit 1
printf 'evidence=%s\n' "$RUN"
bash scripts/collect.sh "$CARD" "$BOND" "$RUN/before"
```

采集器只调用查询命令并将输出存入新目录。先看 `versions.log` 和 `commands.txt`，字段缺失或命令失败时人工复核，区分不支持的参数、无证书和真实故障。每次采集换目录。确认 `EID_DEV` 后运行下例，默认按 UDie 1、ETH 8/9、每口 200000 Mb/s 检查。其他规格显式传 `--udie`、`--ports`、`--member-mbps`，非 802.3ad 或输出格式不同则人工核验。

```bash
python3 scripts/uboe_check.py link "$RUN/before/dev.log" "$RUN/before/bond.log" \
  --bond "$BOND" --eid-device "${EID_DEV:?}"
```

<a id="usage"></a>

### 调用模板

把尖括号内容替换为本次现场信息。使用已有授权的 SSH 别名或凭据管理方式，不在提示词里写口令。

```text
请用 $ascend-uboe-repair 排查这组异构双机的 UBoE。
P 端为 <650 的 SSH 别名或管理 IP>，D 端为 <650E 的 SSH 别名或管理 IP>。
现象为 <端口降速、建链超时或代理返回错误等>。
先只读核对版本、占用、链路、地址、端点和 TLS。
可用机时为 <日期、时区和时间段>，可用卡为 <两端各自卡号或待确认>。
本次授权范围为 <只读、空闲卡双向打流、隔离服务复测或具体变更>。
```

## 按症状选择步骤

| 现场证据 | 动作与停止条件 |
|---|---|
| ETH DOWN、少成员、LACP Partner 为零、速率降档或持续新增 CRC 错误 | 看 [端口与地址](references/network.md) 第 1、4 节。先定位端口、对端和版本问题，暂缓 IP/TLS 变更。 |
| bond 有链路却无 IPv4 或 UBoE EID，跨实例只看到 `ub_ctp` | 看 [端口与地址](references/network.md) 第 2、3 节。验证地址归属，单卡恢复，双向设备 ping 后逐 VLAN 扩大。 |
| 两端均有 UBoE 端点，异构 P/D 健康但首请求超时或 500，Mooncake 日志显示选错传输协议 | 先核对[异构协议选择](references/acceptance.md#protocol)，仅在支持该参数的测试进程中对照。 |
| P 本地监听正常，D 访问失败，或 HIXL 控制握手失败 | 看 [控制面与打流](references/transport.md) 第 1 节。核对路由、绑定地址、容器网络、方向和运行时规则。 |
| 设备 ping 通但 `Wait channel connected timed out`，或需验收实际速率 | 先按 [控制面与打流](references/transport.md) 第 2 节留基线。根据两端同轮日志判断端点、设备 TLS 和运行库，符合条件再做第 3 节对照。 |
| 需要验证异构双机业务，或服务健康但请求超时 | 按 [业务验收与案例](references/acceptance.md) 完成代理请求、P/D 日志关联和 KV 指标增量核验。仅需链路验收时无需启动模型。 |

## 交付结论

每次报告列出卡对和方向、修改前症状、证据、实际执行命令及结果、保留和撤销项。把端口协商、设备 ping、双向 HIXL、真实业务分开标为通过、失败或未测。数字附单位、样本数、负载与误差条件。若只在临时条件下通过，标题写明“临时条件下验证通过”，说明撤销后哪些条件仍缺失。只有最终保留配置下复测通过，才报告相应层面修复完成。

退出、超时或失败都要核对测试进程、端口、临时规则、设备 TLS、预置证书状态和变更后的配置。恢复误改或失败的试点，保留经批准且验收通过的持久修复。仅清理自己创建的临时资源。
