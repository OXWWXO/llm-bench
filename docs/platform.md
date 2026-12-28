# LLM Bench 平台使用说明

适用于本机单用户。需要带 Compose v2.24+ 的 Docker。Web 仅绑定回环地址，没有多用户鉴权，请勿暴露到公网。

## 本地启动

```sh
docker compose build web
docker compose up -d
docker compose ps
```

打开 http://127.0.0.1:8765 ，保留三个 demo 模型，点击「开始评测」。模拟器以不同的等待时间生成合成 SSE 事件，不使用提示词、输出上限或外部接口。图表菜单可切换首字分位数、总延迟及吞吐量。展开样本查看尝试记录，或下载 JSON。

## 配置真实模型

复制根目录的 [env.example](../env.example) 为 `.env`。仅保留你有权调用的目标，替换示例地址、模型 ID 和密钥。重新运行 `docker compose up -d`。先用单样本、并发 1 验证兼容性，再增加负载。重试可能额外计费。仅对授权目标在配额内测试。

- TARGETS 是单行 JSON，外层用单引号。键为唯一显示名，例如 vendor/model，建议更换模型版本时更换别名。demo/ 前缀保留。
- base 填 HTTPS API 根地址，含版本路径。api 为 chat 时追加 /chat/completions，为 responses 时追加 /responses。支持多个使用 Bearer 认证及上述 SSE 格式的供应商。其他原生协议需要额外适配。
- model 是供应商的模型 ID。key 填以 _API_KEY 结尾的环境变量名。密钥仅放到对应变量里，只有 worker 读取。不要分享 .env、容器环境或展开后的 Compose 配置。
- 旧版 Chat 兼容服务可设 legacy 为 true，使用 max_tokens 并省略 stream_options。缺失 usage 时 token/s 留空。
- 切换端口时在 .env 中修改 BENCH_PORT。变更配置前等待队列清空，待执行任务使用执行时的配置。

## 请求与结果

```sh
curl -H "Content-Type: application/json" -d '{"models":["demo/Core","demo/Flash"],"prompt":"解释 TTL","samples":20,"concurrency":4,"rps":10,"limit":512,"delay":0}' http://127.0.0.1:8765/api/runs
```

POST 返回 202 和任务 id。GET /api/runs 列出已配置模型及最近 100 个任务。GET /api/runs/{id} 返回进度、配置和逐样本结果。finished 表示调度完成，检查 success 和 attempts 确认请求是否成功。

每任务 1–6 个模型，按提交顺序逐个执行。每模型 1–100 个样本，最多 32 并发，每秒最多 100 次启动，含重试。输出上限 1–8192，提示词最多 8000 字符。delay 可选，0–86400 秒。任务按最早可执行时间排队，繁忙时会晚于计划时间。

| 指标 | 计算方法 |
|---|---|
| 首字 P50 / P95 | 从成功尝试发起到首个非空正文片段，忽略角色、元数据和推理事件。单位 ms |
| 总 P95 | 从成功尝试发起到收到终止事件。单位 ms |
| 请求/s | 成功样本数除以该模型整批墙钟时间，含限流、失败、重试等待 |
| token/s | 成功请求的供应商输出用量之和除以同一批时间，可能包含推理 token。成功样本用量有缺失则不显示 |

分位数仅统计成功样本，升序取第 ceil(p × n) 个。少于 20 个成功样本时 P95 即最大值。单次延迟不含前次失败或排队时间。比较时固定提示词、并发和限速，同时检查成功率。平台测的是客户端观察值，受到网络、连接复用和本机负载影响。

## 调度与运维

Web 将任务写入 PostgreSQL，任务 ID 进入 Redis 有序集合。单个 worker 持有数据库咨询锁，按到期时间消费并异步并发请求。Redis 缓存已完成报告一小时，队列丢失可从数据库补回。worker 重启时将未完成的运行标为 interrupted，不自动重放；部分样本仅保留完成数。排队和执行期间提示词明文暂存于 PostgreSQL，结束时置空，不保存生成正文。请勿提交敏感信息。

单次请求超时 90 秒。HTTP 429、500、502、503、504 或收到正文流前的传输错误最多再试两次，指数退避加抖动，支持秒数形式的 Retry-After，超过 60 秒时终止该样本。断流或截断计为失败。查看任务 ID、模型别名和错误类别可用以下命令。容器应用日志按 5 MB × 3 轮转。

```sh
docker compose logs --tail 100 -f worker
docker compose down
```

普通 down 保留 PostgreSQL 命名卷。历史无自动过期策略。保留卷时请注意磁盘空间和数据访问权限。

## 验证

```sh
python -m unittest -v
docker compose build web
docker run --rm llm-bench:local python -m unittest platform_tests -v
docker compose up -d
python smoke_platform.py
```

最后一步使用默认端口或当前 shell 中的 BENCH_PORT，创建一个延时两秒的模拟任务。协议测试使用容器内临时 HTTP 服务，无需供应商密钥。
