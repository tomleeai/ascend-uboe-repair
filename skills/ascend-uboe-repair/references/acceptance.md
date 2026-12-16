# 跨机 KV 业务验收与复盘

## 1. 用原业务脚本的测试副本复现

P 是 Prefill，D 是 Decode。案例为 650 / Ascend950PR 做 P、650E / Ascend950DT 做 D。两端镜像为同一 R270 / CANN 9.3.0 构建。其他机器以已验证的模型、镜像摘要、连接器和设备映射为准。先跑基础 P/D，成功后再引入池化 Meta、共享内存和性能负载。

- 比较镜像摘要、模型版本及权重可见性、容器内设备数、共享内存和进程占用。权重仍在读取、显存不足或算子加载失败时先处理对应故障。只启动自己获准的测试实例。
- 复制现场脚本到独立目录。按 `ip route get` 的 `src`、`dev` 核对 `P_IP`、`D_IP`、`P_NIC`、`D_NIC`，确认容器内可用。`VLLM_HOST_IP`、`HCCL_IF_IP` 应指向本端控制 IP。`GLOO_SOCKET_IFNAME`、`TP_SOCKET_IFNAME`、`HCCL_SOCKET_IFNAME` 对应实际控制网卡。校验 P、D 的连接器角色、传输层、KV 布局和端口匹配。案例使用 MooncakeConnectorV2 和 layerwise 传输。
- 地址或 TLS 变更后只重建本次测试进程，避免复用修复前的端点缓存。不要同时启动同卡、同端口的其他模型。

以下是现场目录结构对应的命令。`MODEL_DIR` 是容器内已核对完的测试副本根目录。分别在 P、D 容器内的独立终端启动并保留日志。脚本名、环境和健康接口随版本而变，先阅读脚本，再套用相应命令。启动前先检查它们是否带全局清理动作。

```bash
# P 端
cd -- "${MODEL_DIR:?}" && bash base/run_p.sh
```

```bash
# D 端
cd -- "${MODEL_DIR:?}" && bash base/run_d.sh
```

在能访问两端的受控测试机设置已确认的 `P_IP`、`P_PORT`、`D_IP`、`D_PORT`、`PROXY_PORT` 和 `MODEL_NAME`。下例为现场独立 HTTP 服务。启用认证或 HTTPS 时使用现场安全访问方式，勿泄露令牌。

```bash
P_URL="http://${P_IP:?}:${P_PORT:?}"
D_URL="http://${D_IP:?}:${D_PORT:?}"
PROXY_URL="http://$P_IP:${PROXY_PORT:?}"
for url in "$P_URL" "$D_URL"; do
  curl --noproxy '*' -fsS --max-time 10 "$url/health"
  curl --noproxy '*' -fsS --max-time 10 "$url/v1/models"
done
```

两端就绪后，在 P 端新终端拉起代理。确认代理登记的 `prefill_instances` 和 `decode_instances` 分别指向预期实例，排除意外注册的旧节点。

```bash
cd -- "${MODEL_DIR:?}" && bash base/proxy.sh
```

```bash
curl --noproxy '*' -fsS --max-time 10 "$PROXY_URL/healthcheck"
```

<a id="protocol"></a>

### 异构 P/D 建链超时的协议选择对照

一组 950PR 做 P、950DT 做 D 的现场记录中，两端服务健康，代理请求却返回 HTTP 500，HIXL 日志有 `WaitChannelConnected` 超时。两端已有 UBoE 地址和 EID。在支持此选项的 Mooncake/AscendTE 版本上，限定两端测试进程使用 `uboe:device` 后，同一代理请求返回 42，D 端外部 KV 增量为正。此案例保留原驱动、固件与 TLS。

1. 先保存失败请求和两端同轮日志。核对设备端点、路由、TLS、控制端口、运行库及实际选择的传输协议。若本端根本没有 UBoE 端点，先处理[地址与 EID](network.md)。若故障是显存不足、进程退出、证书校验失败或网络不可达，先定位相应故障。
2. 仅在已确认连接器支持该变量且有协议选择问题的证据时作对照。先查服务脚本是否已设置或覆盖该配置。已有自定义资源配置时保留原字段，根据对应版本文档修改副本，禁止直接覆盖。只停止本次测试用的 P/D，确认卡和端口已释放。在两端各自的容器内，分别用下列命令替换本次启动命令，每端只启动一个角色。设置仅对该进程及其子进程生效。

```bash
# 仅 P 端。按现场脚本实际路径替换。
cd -- "${MODEL_DIR:?}" &&
  env MC_ASCEND_GLOBAL_RESOURCE_CONFIG='{"comm_resource_config.protocol_desc":["uboe:device"]}' bash base/run_p.sh
```

```bash
# 仅 D 端。
cd -- "${MODEL_DIR:?}" &&
  env MC_ASCEND_GLOBAL_RESOURCE_CONFIG='{"comm_resource_config.protocol_desc":["uboe:device"]}' bash base/run_d.sh
```

3. 在两端新进程日志中确认 `resolved ... protocol_desc` 的值，以及实际匹配的端点与传输协议。沿用同一模型、卡对、代理和负载重新发请求，按下节检查响应、两端指标及传输日志。环境变量出现在日志中本身不足以证明走了 UBoE。
4. 未识别变量、协议不受支持或无改善时，停止本轮测试进程，用原启动命令恢复，继续查[控制面、HIXL 和 TLS](transport.md)。验证通过也只记录该组合的适用条件，未经授权不写入全局环境或生产脚本。

## 2. 从代理发真实请求并比较计数器

选无并发干扰窗口。确保 P、D 的 `/metrics` 可读且标签已稳定。必要时先作一次不计入统计的暖机请求。避免相同请求命中本地前缀缓存，给正式测试使用新前缀。以下在测试机的 skill 根目录执行。只在批准的测试窗口内发请求。

```bash
(
  set -euo pipefail
  : "${P_URL:?}" "${D_URL:?}" "${PROXY_URL:?}" "${MODEL_NAME:?}"
  umask 077
  trial=$(mktemp -d "${RUN:?}/kv.XXXXXXXX")
  printf 'trial=%s\n' "$trial"
  snapshot() {
    curl --noproxy '*' -fsS --max-time 10 "$P_URL/metrics" -o "$trial/p.$1"
    curl --noproxy '*' -fsS --max-time 10 "$D_URL/metrics" -o "$trial/d.$1"
  }
  python3 - "$MODEL_NAME" > "$trial/request.json" <<'PY'
import json, sys, uuid
prompt = f"测试编号 {uuid.uuid4().hex}。只写答案，不要解释。17+25 等于几？"
print(json.dumps({"model": sys.argv[1], "messages": [{"role":"user","content":prompt}],
                  "temperature": 0, "max_tokens": 32, "stream": False,
                  "chat_template_kwargs": {"enable_thinking": False}}))
PY
  snapshot before
  curl --noproxy '*' -fsS --connect-timeout 5 --max-time 180 \
    -H 'Content-Type: application/json' --data-binary "@$trial/request.json" \
    -o "$trial/reply.json" -w 'status=%{http_code} seconds=%{time_total}\n' \
    "$PROXY_URL/v1/chat/completions"
  sleep 3
  snapshot after
  python3 - "$trial/reply.json" "$MODEL_NAME" <<'PY'
import json, sys
with open(sys.argv[1]) as f:
    r = json.load(f)
answer = r["choices"][0]["message"]["content"].strip()
print(r["id"], r["model"], answer)
if r["model"] != sys.argv[2] or answer != "42":
    raise SystemExit("Review model and answer")
PY
  python3 scripts/uboe_check.py kv --model "$MODEL_NAME" \
    --p "$trial/p.before" "$trial/p.after" --d "$trial/d.before" "$trial/d.after"
)
```

若模型不支持 `chat_template_kwargs`，按该版本接口移除此可选字段。指标刷新较慢时保留同一份 before，在无其他请求时等一次采集周期后重取 after。某个计数器首次出现、worker 发生重启或标签变化时，以稳定后新一轮前后快照重新计算，缺失值不可当作零。每个文件只放一次采样。控制器追加了多轮采样时，先按启动记录和时间边界另存对应请求的独立快照，保留原始文件。无法区分时重新采样，禁止直接按标签去重。

### 同时满足以下证据才宣告业务通过

1. 代理 HTTP 200、模型匹配、返回 42。通过响应 ID 或代理的请求映射找到 P、D 同一请求的日志，确认真实 P 预填充和 D 生成，排除回退到单机。
2. P 的 `vllm:request_prefill_kv_computed_tokens_sum` 增长。D 的 `vllm:prompt_tokens_by_source_total{source="external_kv_transfer"}` 与 `vllm:generation_tokens_total` 都增长。按模型、所有 engine 汇总前后差值，不能把历史累计值当作当次成功。工具要求同一批标签、非负增量、三项总增量均为正。
3. 结合两端连接器、HIXL 和设备日志，确认使用了预期的 `uboe` 端点，无重试耗尽、传输错误或其他传输回退。只有 KV 指标增长时只能确认外部 KV 已被使用，不能独立确定底层传输协议。接口或指标名不同则保留对应版本的等价证据和限制。

```bash
grep -F -- "${REQUEST_ID:?}" "${PROXY_LOG:?}" "${P_LOG:?}" "${D_LOG:?}"
grep -Ei 'EndpointMatcher|protocol: uboe|external_kv_transfer|HIXL|timeout|fallback|transfer failed' \
  "$P_LOG" "$D_LOG" | tail -n 60
```

代理改写 ID 时先在代理日志找到上下游映射再分别检索。有其他流量、找不到同一请求或无传输证据时，结论标为待证实。若用户还要求性能验收，用其原有基准单独测试，明确输入/输出长度、并发、轮数、预热、成功率、QPS 和 TTFT。业务 QPS 不换算为链路带宽。

## 3. 现场复盘，可用来识别相同症状

| 阶段 | 当时的证据和处理 | 可以得出的结论 |
|---|---|---|
| 控制面 | P 本地 Meta 正常，D 访问三个模型的 Meta 端口失败。限定对端地址的临时放行后可达 | 证明控制面可达，仍需测设备通道 |
| 逻辑端点 | P、D 和代理健康，首请求 150 秒超时。P 只有 8 个原生 UB 端点，D 另有 1 个 UBoE 端点 | P 端设备地址丢失，单看物理 UP 会漏判 |
| 地址 | 经原机管理 IP、MAC、旧盘两份配置和 VLAN 核对，按两个 VLAN 先试点再逐卡恢复。8 卡均出现 EID，同号卡双向 4096 字节共 48/48 | 地址和设备 IP 路径恢复，尚未证明 HIXL 能建链 |
| 建链 | 双向 HIXL 仍约 60 秒超时。D 无设备证书、TLS 关，P 预置证书、TLS 开。经授权只改 P 卡 1 的 TLS 后同条件双向通过 | 这次障碍包括设备 TLS 不一致。临时对照不等于生产证书修复 |
| 服务 | 在获准的测试条件下，代理返回 42，D 的外部 KV 增加 16 token，生成增加 2 token | 这是当时短提示词的示例。新请求分词结果不要求恰好相同 |

当次卡 1 HIXL 后五轮中位数如下。24 轮错误数为零，内容未读回。两个方向差异明显，这些数据仅用于解释该案例，不作其他机型或站点的达标线。

| 发起设备 → 目标 Host | 64 KiB | 1 MiB |
|---|---:|---:|
| P → D | 17.9244 GB/s | 23.9675 GB/s |
| D → P | 9.35185 GB/s | 9.81124 GB/s |

## 4. 结束前复核

- 只停止本轮测试实例、代理、Meta 和打流进程，核对监听端口、NPU 占用、测试资源及配置差异。用户要求保留实例时明确保留范围与依赖。
- 逐卡回读 TLS 与预置证书标志，核对回退定时器、临时防火墙规则和测试前后配置。地址恢复需单独记录持久化结果。
- 在最终保留状态下复测同一请求和相同卡对。若恢复安全策略后未复测、再次失败或需要正式证书/访问策略，明确写出限制和责任方。交付脱敏的命令、原始日志位置和结果汇总。
