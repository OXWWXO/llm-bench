<h1 align="center"><a href="https://oxwwxo.github.io/llm-bench-demo/"><img src="docs/cover.svg" width="100%" alt="LLM Bench · 大模型性能评测平台"></a></h1>

[![offline-tests](https://github.com/OXWWXO/llm-bench/actions/workflows/test.yml/badge.svg)](https://github.com/OXWWXO/llm-bench/actions/workflows/test.yml)
[![Platform](https://github.com/OXWWXO/llm-bench/actions/workflows/platform.yml/badge.svg)](https://github.com/OXWWXO/llm-bench/actions/workflows/platform.yml)

同一个提示词，哪个模型先开始回答？并发提高后，谁的尾部延迟更低？用本地仪表盘对比多家供应商的流式 API，查看首字延迟、总耗时 P95、成功率与吞吐量。

**直接看效果**　[在线查看并发曲线](https://oxwwxo.github.io/llm-bench-demo/) · [15 秒演示](docs/demo.gif)。示例使用本地模拟数据，无需安装，也不会调用模型。

### 在自己的电脑上运行

先启动 Docker Desktop（或 Docker Engine），在项目根目录执行以下命令。

```sh
docker compose build web
docker compose up -d --wait
```

服务就绪后，浏览器打开 `http://127.0.0.1:8765/`，点击「开始评测」。这个地址只指向你自己的电脑。首次运行需要下载镜像，默认三个模拟模型无需密钥。

如果出现 `ERR_CONNECTION_REFUSED`，先确认 Docker 已启动，再运行 `docker compose ps`。如果服务未运行，执行 `docker compose up -d --wait`。自定义了 `BENCH_PORT` 时请使用对应端口。

接入真实模型、调度任务和读取历史报告请看 [平台指南](docs/platform.md) 与 [配置示例](env.example)。

![本地模拟数据，非真实模型跑分](docs/dashboard.png)

## 看清重试让用户多等了多久

![LLM Bench 的 15 秒操作演示](docs/demo.gif)

安装 `requirements.txt` 后运行 `python sweep.py`。默认使用本地 demo/Flash，在 1、2、4、8、16、32 并发各发送 32 个模拟请求，写出 `sweep.html` 和 `sweep.json`。一次本地演示中吞吐从 3.62 增至 54.12 请求/秒，结果受模拟时钟与限流影响。真实供应商需要配置 TARGETS、密钥，并显式传入 `--model 别名 --live`，重试可能额外计费。

仪表盘分别显示首试和最终成功率。展开延迟分布可看 P50、P90、P95、P99。成功样本采用最近秩法，首字及总耗时取最后一次成功请求，端到端从任务进入并发队列计到成功，包含退避。回归样本中末次请求用了 1 秒，端到端为 6 秒。失败样本计入成功率和整批耗时。每档仅 32 次时 P99 就是最大值。

在目标配置中可加 `"prices":[1,0.5,3]`，依次表示普通输入、缓存输入和输出每百万 token 的美元单价，数字仅为示例。按成功请求合计费用除以输入输出总量换算每千 token，缺少必要用量时留空。

### 实现与演进

![测量任务 → 并发队列 → 限流与退避 → 流式采样 → 延迟与吞吐曲线](docs/architecture.svg)

[更新日志](CHANGELOG.md) · [版本发布](https://github.com/OXWWXO/llm-bench/releases) · [全部作品](https://oxwwxo.github.io/)

**Roadmap**　增加多轮压测与冷启动分组，比较吞吐差异的稳定性。

## 单次测量命令行工具


“隔了半秒才开始”和“开始以后吐字慢”不是同一个问题。这个小工具发送 **一次真实的流式 API 请求**，在本机记录正文抵达的时刻，把等待时间、首批后的输出速度、结束时间和用量分开。没有可核验的 token 数据就写“—”，绝不拿字符冒充 token。

![离线合成报告的结果示意，不是真实模型成绩](docs/preview.svg)

**先体验，不用 Key：** 下载仓库后直接双击 [examples/demo/index.html](examples/demo/index.html)。报告完全离线，无外部字体、脚本或遥测。GitHub 上点击 HTML 源文件只会看到代码，需要下载后打开。

## 60 秒起步

Python 3.10+，只用标准库。Windows PowerShell 用以下命令；macOS/Linux 把 `py -3` 换成 `python3`。

```powershell
py -3 bench.py demo
Start-Process .\bench-demo\index.html
py -3 -m unittest -v
```

演示把同一份短文本模拟成“分四个批次抵达”和“整段同时抵达”。两组时间和用量都是**固定的合成数据，不是模型跑分**。报告也可以单独复制给别人。

## 跑一次真实 API（自选，可能收费）

1. 为自己的 API 服务准备可用的**模型 ID**，确认价格与权限。设置环境变量 `OPENAI_API_KEY`；不要把密钥写进命令参数、脚本、Git 或截图。macOS/Linux 可用不回显输入的 shell 命令；PowerShell 可用以下写法（值仅保留在当前进程）：
   ```powershell
   $secret = Read-Host "API Key" -AsSecureString
   $env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
   ```
2. 替换 `YOUR_MODEL_ID` 后从仓库根目录运行。默认走官方 Responses 端点、请求流式、禁用 Responses 存储、无工具、无自动重试。下面两条是**两个独立实验**；只运行需要的一个即可。
   ```powershell
   py -3 bench.py run --model YOUR_MODEL_ID --out runs/ttl
   py -3 bench.py run --model YOUR_MODEL_ID --sequence --limit 8000 --out runs/sequence
   ```
   `--sequence` 要求模型自己输出 0 到 2000，逐字符校验首尾、空格与完整性。本地只构造**校验答案**，不拿它当模型输出。8000 是请求的输出上限，不是已产生的 token 数，也不保证足够（推理消耗可能占上限）。
3. 打开输出目录中的 `index.html`；`results.json` 含可机读的指标、批次大小及时间。**同一输出目录会覆盖**，保留每一轮时请换目录。结束后可用 `Remove-Item Env:OPENAI_API_KEY` 清理变量。
4. 不重新调用模型，比较已有运行：
   ```powershell
   py -3 bench.py compare runs/ttl/results.json runs/sequence/results.json --out bench-compare
   ```
   报告保留所有行，不从不同提示词、不同推理档或极小样本中评“冠军”。公平比较请保持任务、输出限制与其他设置相同，分别多次测量。

### 参数与适配器

| 参数 | 含义 |
|---|---|
| `--api responses`（默认）或 `--api chat` | 分别解析 `/responses` 或 `/chat/completions` 的 SSE 事件。Chat 请求返回用量；少数兼容服务不支持此选项。 |
| `--base-url`、`--key-env` | 基址例如 `https://your-provider.example/v1`，不要包含完整端点。自定义服务必须使用独立环境变量，避免误发默认 OpenAI 密钥。不跟随 HTTP 重定向。 |
| `--local-no-key` | 仅允许回环地址，无鉴权本地服务也可测。即使环境中有密钥，此模式也不会发送它。 |
| `--effort`、`--tier` | 发送推理档与服务档，并记录服务返回的模型 ID、服务档（如有）。支持值由服务和模型决定。 |
| `--speed-label` | 仅记录用户确认的速度备注，例如 `standard`；**不改变服务端速度**。与实际发送的 `--tier` 分开。 |
| `--logprobs` | 尝试请求输出 token 记录。有些模型不支持，会返回 HTTP 错误，不会静默重试。 |
| `--prices INPUT CACHED_INPUT OUTPUT` | 可选，按**美元/百万 token**提供输入、缓存输入、输出价格。用量缺失或需要缓存拆分但服务未给出时不估算。单价需自行核实。 |
| `--prompt`、`--limit`、`--timeout` | 自定义提示词、最大输出 token、网络操作等待秒数（非整轮截止时间），默认上限 1024、超时 90 秒。自定义提示词可能出现在 shell 历史中，不要传入敏感内容。 |

本机 OpenAI 兼容服务例子：

```powershell
py -3 bench.py run --api chat --base-url http://127.0.0.1:8000/v1 --local-no-key --model LOCAL_MODEL --out runs/local
```

## 读懂结果

- **TTFT**：从发起 HTTP 请求前到第一个含非空正文的接收批次。包括连接和网络时间；不把 HTTP 头、角色、推理事件、空正文或用量当成首字。
- **首批后字符/s**：`(全部正文字符 − 首批字符) ÷ (末批正文时刻 − 首批正文时刻)`。按 Python Unicode 码点计数，不等于字素或 token。已同时收到的多个 SSE 事件归为一批，**不能测出一批里面的生成速度**。
- **首批后 token/s**：仅当所有正文增量都附有 token 字节，且每个增量能逐字节还原时，用首批之后各批的 token 记录数计算。缺失、编码跨界无法核验、只有一批、输出失败或指定的序列校验不通过时不报 TPS；不拿整体用量倒算。正文 token 速率不含隐藏推理。
- **总耗时**：请求发出至收齐终止事件；如超时或断流则计至发现错误。最后一个正文事件与结束事件可以相隔很久。
- **用量与费用**：用量取自服务端返回的 `usage`，不是本地估算出的 token 数，也不是支付凭证；其中推理计数若有，是输出计数的一部分，不重复计费。费用只按所填单价估算，不含税费、平台折扣等；以账单为准。
- **状态**：`unexpected_eof` 表示未收到正常终止，`incomplete` 包含输出受限等情况，`http_401` 等保留 HTTP 状态，`no_visible_text` 表示无可测正文。不把部分答卷当成成功样本。发生错误仍写报告，并返回非零退出码。

**能证明什么？** 指标反映这台客户端、这条网络、这次 API 请求的可见送达速度。SSE 事件不是 token；代理、网关或客户端缓冲都可能把字攒成批次。这个工具**不能验证 Dot 聊天的内部模型或 GPU 解码速度**。一次调用也不能代表同一模型的长期水平。

## 数据与测试

结果默认不保存密钥、提示词、回答原文、URL 路径或 HTTP 错误正文。记录服务主机名、设置、提示词短指纹、模型标识、用量和时序。分享前仍应检查元数据；提示词指纹只是为了比对实验，不是匿名化保障。

```text
bench.py               CLI、HTTP 适配器、增量 SSE 与指标
report.py              离线 HTML / SVG 报告
test_bench.py          单元测试、CLI 与本机模拟 HTTP 回归
examples/demo/         可直接打开的离线合成报告
.github/workflows/     Windows / Ubuntu 离线测试
```

测试不访问任何真实推理服务，不消耗 API 额度。覆盖流被拆包、UTF-8 跨包、整批返回、推理排除、token 字节校验、序列校验、断流、HTTP 错误、费用和端到端 CLI。本工具目前只支持文字 SSE，不支持音频或 WebSocket。协议参考：[Responses 流式指南](https://developers.openai.com/api/docs/guides/streaming-responses)、[Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)。
