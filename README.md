# 昇腾双机 UBoE 排障与验收

将 [skills/ascend-uboe-repair](skills/ascend-uboe-repair/) 整个目录复制到本机的 skills 目录。Codex 默认位置为 `~/.codex/skills/ascend-uboe-repair/`。入口文件是 [SKILL.md](skills/ascend-uboe-repair/SKILL.md)。保留脚本的 LF 换行和全部 5 个打流工具分片。

## 在使用时指定机器

```text
请用 $ascend-uboe-repair 排查异构双机。
P 为 <650 的 SSH 别名或管理 IP>，D 为 <650E 的 SSH 别名或管理 IP>。
故障是 <现象>，可用机时为 <日期、时区、时间段>。
先只读排查。可在 <卡号> 做双向打流，其他变更另行确认。
```

不预置主机、账号或设备地址。用现场授权登录方式。先区分物理口、聚合、地址和 EID，再查控制面、传输协议与设备 TLS。业务验收需结合真实请求、P/D 计数增量及同一请求的传输日志。UBoE 线速需要另测。

## 版本与依赖

| 任务 | 要求 |
| --- | --- |
| 分析已有日志 | Python 3.8+，仅标准库，无需连接 NPU |
| 采集 | 目标 Linux Host 有可用的 Bash、GNU coreutils、awk、grep、npu-smi、hccn_tool |
| HIXL 双向打流 | Linux aarch64，两端均有配套的驱动、固件、CANN、空闲卡和测试机时。先分别执行 `bash scripts/hixl-d2rh check` |
| 跨机业务 | 现场已核对的模型、P/D 脚本、连接器和代理。仅为链路诊断时可跳过 |

固件 `9.2.0.112.200` 与驱动 `25.6.0` 是一组已测搭配。已有兼容组合可保留。其他组合根据 [版本选择](skills/ascend-uboe-repair/references/network.md#versions) 核对。仓库不含固件和驱动安装包，采集脚本不会修改设备配置。打流包基于 CANN 9.2.1 构建，其内含上游 LICENSE 和第三方声明。

## 核对安装

在仓库根目录运行 `python3 tests/check_release.py` 可离线核对分片、脚本和引用文件。具备 Linux Bash 时可另运行 `bash tests/collect_mock.sh`，用模拟命令验证只读采集。两个检查均不连接服务器。

按症状阅读[端口、地址与版本](skills/ascend-uboe-repair/references/network.md)、[控制面与打流](skills/ascend-uboe-repair/references/transport.md)、[业务验收和异构协议选择](skills/ascend-uboe-repair/references/acceptance.md)。
