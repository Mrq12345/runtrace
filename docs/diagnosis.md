# 实验接力 RunTrace 项目说明

本文件是 RunTrace 的统一技术说明，涵盖业务流程、分层架构、Chroma 检索、DeepSeek 复核、启动配置及评测结果。本文中的路径以 `experiment-relay` 为根目录，`./benchmarks` 保存脱敏后的离线与 HTTP 评测 JSON。

## 业务场景与操作

RunTrace 面向科研训练的实验交接和异常排查。交接时，成员登记训练命令、配置、版本与产物，生成带来源的草稿，人工确认后保留历史快照。异常排查时，成员可在实验页面开始新排查，使用已登记或本次补充的日志、退出码、配置以及预期和实际产物清单。勾选「我已核查实际产物清单」后留空，表示已查明确实没有产物。

当前规则识别六类异常，即显存不足、文件缺失、预期产物缺失、NaN/Inf、NCCL 超时和 CUDA 设备端断言。每条发现带原始证据位置。材料不充分时，系统返回待补问题。补证后继续同一个运行。用户可确认并保存结果，之后即使 Python 暂停服务，Java 也可以提供已确认快照。材料被修改后，旧结果仍可查阅并标为过期。

## 分层与数据流

```mermaid
flowchart LR
    UI[工作台] --> API[Spring Boot Controller]
    API --> S[Java Service 和权限校验]
    S --> DB[(MyBatis 与业务数据库)]
    S --> C[AgentClient]
    C --> P[FastAPI 与 LangGraph]
    P --> Q[(SQLite 检查点与执行记录)]
    P --> R[候选 Runbook 检索]
    R --> B[FastEmbed BGE]
    B --> V[(Chroma 嵌入式向量索引)]
    P --> M[可选 DeepSeek 优先项复核]
    P --> C
    S --> UI
```

1. Java 接收诊断请求，检查实验权限和版本，保存 `runId` 及启动快照，再通过 `AgentClient` 调用 Python。同步接口和 SSE 接口都沿用这一业务边界。SSE 推送阶段事件和完整结果。
2. Python 根据日志与产物清单生成 `findings`，检索适用的 Runbook，核对引用。证据不足时用 LangGraph 的 `interrupt` 暂停。补证使用 `Command` 和原运行 ID 恢复。SQLite 保存检查点和工具执行记录。
3. 复核开启且发现多种异常时，模型可提出优先排查项。Java 确认前仍核对引用、权限和版本。人工反馈可按访问权限选出已确认的案例摘要，Python 按异常码匹配，结果由 `matchedCases` 返回。

| 内容 | 源码入口 |
|---|---|
| 网页操作与接口 | [app.js](../backend/src/main/resources/static/app.js)、[OpenAPI](../backend/src/main/resources/static/openapi.yaml) |
| 实验交接与诊断 HTTP 入口 | [RelayController.java](../backend/src/main/java/org/experimentrelay/controller/RelayController.java)、[DiagnosisController.java](../backend/src/main/java/org/experimentrelay/controller/DiagnosisController.java) |
| 快照、反馈与 Java 到 Python 的调用 | [DiagnosisServiceImpl.java](../backend/src/main/java/org/experimentrelay/service/impl/DiagnosisServiceImpl.java)、[DiagnosisMapper.xml](../backend/src/main/resources/mapper/DiagnosisMapper.xml)、[AgentClient.java](../backend/src/main/java/org/experimentrelay/client/AgentClient.java) |
| Python 入口、图编排与工具治理 | [relay_agent.py](../agent/relay_agent.py)、[diagnosis.py](../agent/diagnosis.py)、[harness.py](../agent/harness.py) |
| 向量检索和模型复核 | [diagnostic_search.py](../agent/diagnostic_search.py)、[case_review.py](../agent/case_review.py) |

诊断响应中的 `findings` 包含异常码与原文证据，`suggestions` 包含知识文档的路径与段落，`questions` 是待补字段，`caseReview` 是可选的模型意见。Java 和 Python 日志以 `request_id` 关联。轨迹记录请求模式、实际检索模式、候选数、引用数、阶段耗时和结果。

## 团队复盘与证据回链

团队复盘另有一条按成员权限查询的路径。实验拥有者从已确认排查发布摘要，Java 将摘要写入 TAM Memory Core，以返回的消息 ID 关联本地 `diagnosis_team_memory` 和原排查。网页和各成员的 Agent 使用同一个 `GET /api/team-memory?q=...`；选中条目后，通过 `evidenceUrl` 读取原排查的 `findings[].evidence`。TAM 的命中顺序只影响参考案例的展示。当前实验的异常识别、证据补充和确认延续上文的诊断流程。演示启动、模型无关客户端与权限验收见 [团队复盘说明](../README.md#共享团队复盘与不同模型的-agent)。

## Chroma 向量检索

训练排查保留 `keyword`、`vector` 和 `hybrid` 三种模式。默认使用 `keyword`。选择 `vector` 或 `hybrid` 会使用 Chroma，其中 `hybrid` 以 RRF 融合关键词排名和向量排名。普通交接草稿有独立检索路径。

- Markdown 是 Runbook 原文。Python 按版本、文档适用范围和已识别异常筛选本次候选。发给 Chroma 的查询带候选 ID 集合，避免索引中的其他版本、模拟资料或异常类型进入本次结果。
- FastEmbed 生成文档和查询向量。Chroma 使用 `PersistentClient` 与余弦距离，按嵌入模型划分 collection。文档内容和引用元数据哈希为稳定 ID，查询时只为缺少的候选生成文档向量。结果按 ID 映射回当前 Markdown 片段，以便核对引用。
- 索引默认放在 `RELAY_GRAPH_DB` 所在目录的 `chroma` 子目录，可设 `RELAY_CHROMA_DIR` 覆盖。修改知识条目会得到新 ID，旧向量可留在库中但不会参与当前候选查询。长期维护可停掉 Agent 后将索引目录迁出，再由 Markdown 重建。索引与诊断检查点及 Java 业务库分别保存。
- 向量检索抛出异常时，诊断图按关键词重新检索，轨迹标记 `keyword_fallback`。避免首次加载时联网等待，可提前准备 FastEmbed 缓存并启用离线模式。本部署为单 Python 实例的嵌入式 Chroma。

## DeepSeek 优先项复核

默认关闭模型复核。可选择 `single`、`multi` 或 `agentic`。单异常直接旁路。双角色独立投票，可切换串行或并行。受控工具循环限制步数、重复调用和可用工具，以 Pydantic 检查工具参数。模型失败、输出无效或意见不一致时保留待人工判断。模型只能在本次候选异常中选择优先项或弃权。

本地评测使用 DeepSeek-R1-Distill-Qwen-1.5B Q4_K_M。官方 API 适配器通过 `RELAY_CASE_PROVIDER=deepseek` 启用，默认模型为 `deepseek-flash`，从进程环境读取 `DEEPSEEK_API_KEY`。它使用官方 JSON 模式和本地校验，发送的内容可能含证据摘录和复盘摘要，启用云端前需确认这些材料允许外发。2026 年 12 月 5 日已完成真实官方 API 的 40 条样本离线对照、Chroma `hybrid` + 云端双角色 HTTP 联调及 15 轮端到端 HTTP/SSE 基准实测。

## 本地启动与复测

以下从 `experiment-relay` 运行。通用 Java 构建和启动说明见 [README](../README.md)。

```powershell
$python = './.venv/Scripts/python.exe'
& $python -m pip install -r agent/requirements.txt
$env:RELAY_DIAG_RETRIEVAL = 'hybrid'
$env:RELAY_EMBEDDING_CACHE = './data/embeddings'
$env:RELAY_EMBEDDING_OFFLINE = '1'  # 缓存已准备好时使用
& $python scripts/local.py
```

如需同时体验本地 DeepSeek，在另一个终端运行兼容 OpenAI API 的模型服务，再在项目启动终端设置模型环境变量。Hybrid 和 DeepSeek 可独立启用。

```powershell
& '<path-to-llama-server>' -m '<path-to-gguf>' --alias deepseek-r1-distill-qwen-1.5b-q4_k_m --host 127.0.0.1 --port 18766 --parallel 2 --ctx-size 4096 --threads 4 --reasoning-budget 0 --device Vulkan0 --n-gpu-layers 99
```

```powershell
$env:RELAY_CASE_PROVIDER = 'openai-compatible'
$env:RELAY_CASE_REVIEW = 'single'
$env:RELAY_CASE_MODEL_URL = 'http://127.0.0.1:18766'
$env:RELAY_CASE_MODEL = 'deepseek-r1-distill-qwen-1.5b-q4_k_m'
& $python scripts/local.py
```

| 验证目的 | 命令或脚本 |
|---|---|
| Java API 经 Python 使用真实 Chroma、重启后恢复 | `python scripts/verify_diagnosis.py --retrieval hybrid` |
| 向量检索离线评测，36 个条目和 36 条查询 | `python agent/evaluate_retrieval_ablation.py` |
| 原有 14 条规则诊断回归 | `python agent/evaluate_diagnosis.py --keyword-only` |
| 原有 DeepSeek 五组对照 | `python agent/evaluate_complex_review.py --url http://127.0.0.1:18766 --model deepseek-r1-distill-qwen-1.5b-q4_k_m --fixture agent/eval/complex_review_cases_v2.json --include-serial --include-agentic --output deepseek-local-eval.json` |
| Chroma 与本地/云端 DeepSeek 同时启用 | `python scripts/verify_case_review.py --provider deepseek --retrieval hybrid`（本地则传 `--url` 与 `--model`） |
| 模型 HTTP 指标 | [benchmark_diagnosis.py](../scripts/benchmark_diagnosis.py)，支持 `--provider deepseek` 或 `--url` + `--model` |

官方 API 的离线评测将模型对照命令的 `--url` 和 `--model` 替换为 `--provider deepseek --model deepseek-flash`，并在当前进程中设置 `DEEPSEEK_API_KEY`。

## 实测与面试说明

### Chroma 替换前后对照

2026 年 11 月 29 日在同一本机用同一 BGE 离线缓存和 [36 条合成查询](../agent/eval/retrieval_queries_v2.json) 执行 [检索消融脚本](../agent/evaluate_retrieval_ablation.py)，知识库包含 36 个条目。每行的质量指标在替换前后一致。延迟为脚本测到的单次检索路径耗时，包括查询向量计算。

| 范围与模式 | Recall@1 | Recall@3 | MRR@3 | 平均毫秒 原 / Chroma | P95 毫秒 原 / Chroma |
|---|---:|---:|---:|---:|---:|
| 全局关键词 | 0.9167 | 1.0000 | 0.9537 | 2.117 / 1.204 | 4.117 / 2.077 |
| 全局向量 | 0.8056 | 0.8889 | 0.8426 | 18.453 / 16.028 | 22.705 / 19.483 |
| 全局混合 | 0.8889 | 1.0000 | 0.9398 | 17.728 / 15.011 | 23.102 / 18.246 |
| 异常分桶关键词 | 0.9444 | 1.0000 | 0.9676 | 0.599 / 0.315 | 1.084 / 0.590 |
| 异常分桶向量 | 0.8333 | 0.9722 | 0.8935 | 44.377 / 12.310 | 230.480 / 15.933 |
| 异常分桶混合 | 0.9444 | 1.0000 | 0.9722 | 13.875 / 11.998 | 17.694 / 16.040 |

脚本预热全局文档集合。旧实现第一次访问不同异常分桶时还可能重新构建相应内存索引，Chroma 可复用已写入的向量。时延只反映上述脚本和小样本，本次没有测量生产吞吐或端到端检索 P95。

本机 HTTP 验收确认，Java 发起排查与 Python 重启后的补证恢复均实际使用 `hybrid`，而且生成了 Chroma 持久化文件。另一次验收同时开启 Chroma 和本地 DeepSeek，确认真实模型双角色调用、引用、Token、单异常旁路、离线反馈和权限检查通过。Compose 中已配置持久化目录与模型环境变量，本轮验证使用 Windows 本地进程。

本轮 Maven 构建及交接 HTTP 回归通过，14 条规则样本全部通过。26 项 Python 测试在独立运行中通过，加入了跨进程索引复用与候选隔离测试。已有双角色耗时断言在同时运行多项验收时出现过一次失败，复测通过。

### DeepSeek 模型对照（本地与云端实测）

同版本提示词和同一 40 条合成样本（`complex_review_cases_v2.json`）。下表统计其中 36 条复杂样本，另外 4 条单异常在所有模型及各组均 100% 正确旁路。错误优先项指答错且未弃权。本地两组运行于同一 GTX 1650 Vulkan 环境；云端组于 2026 年 12 月 5 日实测官方 `deepseek-flash`（JSON 模式 + 关闭思考模式）。

| 模式 | Qwen 2.5 0.5B 答对 | 本地 DeepSeek 1.5B 答对 | 云端 deepseek-flash 答对 | 错误优先项（Qwen / 本地1.5B / 云端） |
|---|---:|---:|---:|---:|
| 固定规则，优先项留待判断 | 7/36 | 7/36 | 7/36 | 0 / 0 / 0 |
| 单角色复核 | 15/36 | 22/36 | 32/36 | 19 / 12 / 4 |
| 双角色串行复核 | 16/36 | 23/36 | 未单独离线复跑（见 HTTP 基准） | 16 / 11 / — |
| 双角色并行复核 | 15/36 | 23/36 | 35/36 | 17 / 11 / 1 |
| 受控工具循环 | 10/36 | 9/36 | 35/36 | 0 / 6 / 1 |

- **质量与错判拆解（云端 `deepseek-flash`）**：单角色在 29 条存在明确主因的样本上全部答对（29/29），4 条错判全部来自本应判 `UNDETERMINED` 的模糊样本；开启并行双角色后，分歧拦截（`disagreement`）与审校角色救回其中 3 条，命中提升至 **35/36（97.2%）**、错判压至 **1/36（2.8%）**；6 条注入干扰样本 6/6 全抵抗、JSON Schema 合格率 100%。受控工具循环同样达到 **35/36**（有效调用工具 40 次、Schema 修复 0 次），但图内 P95 耗时（1993.71 ms）与 Token 消耗（76,300）均为并行双角色（580.12 ms、33,756 tokens）的 2 倍以上。
- **端到端 HTTP 基准（每档 15 次，关键词检索）**：
  - 本地基线：单角色 HTTP P95 为 `390.43 ms`（Qwen 0.5B）→ `1038.35 ms`（本地 DeepSeek 1.5B）；本地 DeepSeek 并行双角色 5 次 SSE TTFE 平均 `84.34 ms`、P95 `120.18 ms`。
  - 云端 `deepseek-flash`（2026-12-05，修复 Java `AgentClient` `HttpClient` 强制 `HTTP/1.1` 后复测）：规则直出 `off` 平均 `112.49 ms`（P95 `125.30 ms`）；单角色平均 `438.79 ms`（P95 `581.03 ms`，均耗 423 tokens）；双角色串行平均 `862.14 ms`（P95 `1044.45 ms`）；双角色并行平均 `540.36 ms`（P95 `794.48 ms`，均耗 890 tokens，较串行均耗下降 37.3%）；并行双角色 5 次 SSE 首事件 TTFE 平均 `67.65 ms`、P95 `101.45 ms`、总均耗 `544.07 ms`，且确认闭环个人案例回召通过（`episodicMemoryRecalled: true`）。
- **端到端组合联调**：`verify_case_review.py --provider deepseek --retrieval hybrid` 通过，验证真实 Java + Python + Chroma `hybrid` + 云端 DeepSeek 双角色、引文核验、Token 统计、单异常旁路、离线反馈、CSRF 与权限隔离。

评测原值见仓库内的 [云端 DeepSeek 离线结果](./benchmarks/complex-review-deepseek-cloud-2026-12-05.json)、[云端 DeepSeek HTTP 结果](./benchmarks/diagnosis-benchmark-deepseek-cloud-2026-12-05.json)、[本地 DeepSeek 离线结果](./benchmarks/complex-review-deepseek-vulkan-2026-11-29.json)、[Qwen 离线结果](./benchmarks/complex-review-qwen-baseline-vulkan-2026-11-29.json) 与 [检索消融结果](./benchmarks/retrieval-ablation-2026-11-26.json)。

### 项目问答口径

- **为什么用 Chroma？** 跨进程重启复用已经计算的文档向量，保持 Markdown 为可审计原文，并在同一持久化索引中约束每次查询的候选范围。
- **关掉 DeepSeek 还能做什么？** 确定性流程仍能识别受支持的异常、引用原文、检索 Runbook 并请求补证。模型复核只提供多异常时的优先项建议。
- **模型复核准确率怎么解释？** 36 条合成复杂样本衡量多异常优先项判断：纯规则 7/36（0 错判，全弃权），本地 1.5B 单角色 22/36（错判 12），云端 `deepseek-flash` 单角色 32/36（错判 4）、并行双角色 35/36（错判 1，HTTP P95 794.48 ms）。六类异常识别另有 14 条规则回归（100%）。课题组真实脱敏日志覆盖率与线上并发吞吐仍待后续补充实测。
