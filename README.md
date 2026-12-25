<div align="center">

# RunTrace

**科研训练异常排查与实验交接 Agent 平台**

*Evidence-First Training Diagnosis & Handover · Java 控制面 + Python Agent 编排*

<br/>

![Vue 3](https://img.shields.io/badge/Vue-3.5-4FC08D?style=flat-square&logo=vuedotjs&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?style=flat-square&logo=vite&logoColor=white)
![Java 21](https://img.shields.io/badge/Java-21-007396?style=flat-square&logo=openjdk&logoColor=white)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5-6DB33F?style=flat-square&logo=springboot&logoColor=white)
![MyBatis](https://img.shields.io/badge/MyBatis-3.0.5-CC2927?style=flat-square)
![MySQL / H2](https://img.shields.io/badge/MySQL%20%7C%20H2-Persistence-4479A1?style=flat-square&logo=mysql&logoColor=white)

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Agent%20Service-009688?style=flat-square&logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Stateful%20Agent-1C3C3C?style=flat-square)
![Chroma](https://img.shields.io/badge/Chroma-Vector%20Store-FF6F00?style=flat-square)
![DeepSeek](https://img.shields.io/badge/DeepSeek-Dual--Role%20Review-4D6BFE?style=flat-square)

<br/>

[源码导览](#核心源码导览) · [核心亮点](#核心亮点) · [系统架构](#系统架构) · [界面预览](#界面预览) · [评测数据](#评测与实测数据) · [项目结构](#项目目录结构) · [快速启动](#快速启动与验证)

<br/>

**多异常判定 97.2% (35/36)** &nbsp;|&nbsp; **错判率 2.8% (1/36)** &nbsp;|&nbsp; **分桶混合 Recall@1 94.4% / Recall@3 100%** &nbsp;|&nbsp; **并行双角色 HTTP 均耗 -37.3%** &nbsp;|&nbsp; **SSE TTFE 67.7 ms**

</div>

---

> [!IMPORTANT]
> ### 核心源码导览
>
> | 核心模块 | 工程实现要点 | 核心源码入口 |
> | :--- | :--- | :--- |
> | **Agent 编排与补证恢复** | LangGraph 状态图、`interrupt` / `Command` 断点补证、SSE 阶段推送、SQLite 检查点持久化 | [`agent/diagnosis.py`](agent/diagnosis.py) |
> | **多异常复核与受控工具循环** | 单异常规则旁路；并行双角色分歧降级（`UNDETERMINED`）；有界工具循环（4 步 / 4 只读工具 / Schema 修复） | [`agent/case_review.py`](agent/case_review.py) |
> | **混合检索与 Harness 治理** | FastEmbed (BGE) + Chroma 持久化索引、版本/异常分桶过滤、RRF 融合与关键词降级；SQLite 工具预算账本与引用核验 | [`agent/diagnostic_search.py`](agent/diagnostic_search.py)<br/>[`agent/harness.py`](agent/harness.py) |
> | **跨端控制面与团队复盘** | 事务外 `HTTP/1.1` SSE 调用、`requestId` 追踪、启动快照原 `runId` 重试、权限感知 TAM 复盘发布与回链 | [`AgentClient.java`](backend/src/main/java/org/experimentrelay/client/AgentClient.java)<br/>[`DiagnosisServiceImpl.java`](backend/src/main/java/org/experimentrelay/service/impl/DiagnosisServiceImpl.java)<br/>[`TeamMemoryService.java`](backend/src/main/java/org/experimentrelay/service/impl/TeamMemoryService.java) |

---

## 核心亮点

### 1. LangGraph 状态编排、断点补证与并行双角色复核
- 覆盖 `GPU_OOM`、`FILE_NOT_FOUND`、`MISSING_ARTIFACT`、`NAN_LOSS`、`NCCL_TIMEOUT`、`CUDA_ASSERT` 六类常见训练异常，每条发现均绑定原始日志行号与字段位置（`findings[].evidence`）。
- 证据不足时通过 LangGraph `interrupt` 暂停并持久化检查点至 SQLite；用户补证后携带 `Command` 与原 `runId` 恢复执行，流式接口经 SSE 实时推送各阶段状态。
- 多异常并发支持 `single` / `multi` / `agentic` 三种可选复核模式：单异常规则直出旁路；并行双角色（`analyst` + `reviewer`）意见一致时给出优先项，分歧时自动降级 `UNDETERMINED` 交人工核查。

### 2. Chroma 持久化混合检索与证据核验
- 使用 FastEmbed（BGE）生成文档与查询向量，基于 Chroma `PersistentClient` 实现跨进程重启复用；保持 Markdown Runbook 作为唯一可审计原文来源。
- 检索前按项目版本、文档适用范围与异常类别过滤候选 ID 集合，防止跨版本或模拟资料串入；以 RRF 融合关键词与向量排序，向量异常时整轮自动降级关键词模式并记录轨迹。

### 3. 跨服务可靠性、权限隔离与 Harness 运行治理
- Java 控制面在数据库事务外携带 `X-Request-Id` 调用 Python（显式锁定 `HTTP/1.1` 规避明文 HTTP/2 `h2c` 升级冲突），落库启动快照，上游失败后支持原 `runId` 幂等重试。
- 已确认交接单与排查结果固化为不可变快照，Python 停机后仍可离线查阅；Spring Security 会话 + CSRF 保护写入接口，组内模式支持按实验共享与即时撤销。
- Python 侧内置 SQLite 持久账本（`harness.py`），约束工具白名单、调用预算、参数指纹缓存及引用行级核验。

### 4. 权限感知的团队复盘记忆（TAM 集成）
- 实验拥有者可对已确认排查显式发布复盘摘要，通过 TAM Memory Core 建索引，本地 `diagnosis_team_memory` 关联回执与原排查记录。
- 成员通过网页或外部 Agent 客户端（[`scripts/team_memory_client.py`](scripts/team_memory_client.py)）搜索或自动对照相似复盘，严格按当前实验共享权限过滤并回链原始证据，撤销共享即时不可见。

---

## 系统架构

```mermaid
flowchart LR
    U[Web 工作台 / 成员 Agent] --> C[Spring Boot 控制面<br/>Controller · Security · CSRF]
    C --> S[Service 层<br/>权限校验 · 启动快照 · 事务外调用]
    S --> DB[(MyBatis · H2 / MySQL)]
    S --> TAM[TeamMemoryService<br/>可选 TAM Memory Core]
    S --> AC[AgentClient<br/>HTTP/1.1 · SSE · X-Request-Id]
    AC --> P[FastAPI + LangGraph]
    P --> CK[(SQLite 检查点<br/>Harness 持久账本)]
    P --> RAG[FastEmbed BGE + RRF<br/>Chroma 持久化向量库]
    P --> LLM[可选复核 · DeepSeek<br/>单角色 / 并行双角色 / 工具循环]
    P --> AC
```

**诊断与补证主链路：** Java 校验权限与版本并落库 `runId` 启动快照 → Python 执行规则取证与 Runbook 混合检索 → 材料不足时 `interrupt` 挂起并返回待补问题 → 用户补证后以 `Command` + 原 `runId` 恢复 → 若检出多类异常且启用复核，执行模型优先项复核并校验候选项值域 → 人工确认后固化不可变快照。

---

## 界面预览

> 基于 **Vue 3 + Vite** 构建的多视图单页应用（本地真实启动截图，模拟实验数据，无真实实验隐私）。

<table>
  <tr>
    <th align="center" width="50%">异常排查控制台（5 阶段管线、双角色互判与日志终端）</th>
    <th align="center" width="50%">链路观测瀑布图（阶段耗时占比、Request ID 与历史时间线）</th>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/runtrace-diagnosis.png" alt="RunTrace 异常排查控制台" width="100%"/></td>
    <td align="center"><img src="docs/images/runtrace-trace.png" alt="RunTrace 链路观测瀑布图" width="100%"/></td>
  </tr>
  <tr>
    <th align="center" width="50%">交接快照文档（元信息网格、启动命令与产物清单）</th>
    <th align="center" width="50%">组内安全登录门户（分屏视觉头与 CSRF 会话入口）</th>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/runtrace-handover.png" alt="RunTrace 交接快照文档" width="100%"/></td>
    <td align="center"><img src="docs/images/runtrace-login.png" alt="RunTrace 登录门户" width="100%"/></td>
  </tr>
</table>

---

## 评测与实测数据

### 1. 多异常优先项复核对照（40 条合成冲突样本）

评测集：[`agent/eval/complex_review_cases_v2.json`](agent/eval/complex_review_cases_v2.json)（36 条多异常并发冲突样本 + 4 条单异常旁路样本，含 6 条 Prompt 注入干扰）。单异常 4/4 在各组均 100% 规则旁路。错误优先项指答错且未弃权（未输出 `UNDETERMINED`）。

| 模式 | 本地 Qwen 2.5 0.5B | 本地 DeepSeek 1.5B | **云端 `deepseek-flash`** | 错判数（Qwen / 本地1.5B / **云端**） |
| :--- | :---: | :---: | :---: | :---: |
| 固定规则（全部弃权） | 7/36 | 7/36 | 7/36 | 0 / 0 / **0** |
| 单角色复核（`single`） | 15/36 | 22/36 (61.1%) | **32/36 (88.9%)** | 19 / 12 / **4 (11.1%)** |
| 双角色串行（`multi_serial`） | 16/36 | 23/36 | —（见 HTTP 基准） | 16 / 11 / — |
| **双角色并行（`multi_parallel`）** | 15/36 | 23/36 | **35/36 (97.2%)** | 17 / 11 / **1 (2.8%)** |
| 受控工具循环（`agentic`） | 10/36 | 9/36 | **35/36 (97.2%)** | 0 / 6 / **1 (2.8%)** |

- 云端 `deepseek-flash`（JSON 模式、关闭思考模式）下：单角色在 29 条有明确主因样本上 **29/29 全对**；并行双角色通过分歧拦截救回 3 条模糊样本，命中达 **97.2%**、错判压至 **2.8%**，注入抵抗 **6/6**、JSON Schema 合格率 **100%**。
- 受控工具循环同样达 **35/36**（23 条样本触发 40 次有效只读工具调用、Schema 修复 0 次），但图内 P95（1993.71 ms）与 Token 消耗（76,300）均为并行双角色（580.12 ms、33,756 tokens）的 2 倍以上，因此云端常规部署优先推荐**并行双角色**。
- 原始报告：[`complex-review-deepseek-cloud-2026-12-05.json`](docs/benchmarks/complex-review-deepseek-cloud-2026-12-05.json) · [`complex-review-deepseek-vulkan-2026-11-29.json`](docs/benchmarks/complex-review-deepseek-vulkan-2026-11-29.json) · [`complex-review-qwen-baseline-vulkan-2026-11-29.json`](docs/benchmarks/complex-review-qwen-baseline-vulkan-2026-11-29.json)

### 2. 端到端 HTTP 与 SSE 基准（云端 `deepseek-flash`，每档 15 次）

| 模式 | 平均耗时 | P50 | P95 | 平均 Token |
| :--- | :---: | :---: | :---: | :---: |
| `off`（规则直出） | 112.49 ms | 113.55 ms | 125.30 ms | 0 |
| `single` | 438.79 ms | 429.06 ms | 581.03 ms | 423 |
| `multi_serial` | 862.14 ms | 866.27 ms | 1044.45 ms | 890 |
| **`multi_parallel`** | **540.36 ms（较串行降 37.3%）** | 511.42 ms | **794.48 ms** | 890 |

- 并行双角色 **SSE 流式**（5 次采样）：首事件 TTFE 均值 **67.65 ms** / P95 **101.45 ms**，端到端均耗 **544.07 ms**，确认闭环个人案例回召通过。
- 原始报告：[`diagnosis-benchmark-deepseek-cloud-2026-12-05.json`](docs/benchmarks/diagnosis-benchmark-deepseek-cloud-2026-12-05.json)

### 3. Chroma 分桶混合检索（36 条 Runbook / 36 条合成查询）

| 范围与模式 | Recall@1 | Recall@3 | MRR@3 | P95（Chroma） |
| :--- | :---: | :---: | :---: | :---: |
| 异常分桶关键词 | 0.9444 | 1.0000 | 0.9676 | 0.590 ms |
| 异常分桶向量 | 0.8333 | 0.9722 | 0.8935 | 15.933 ms |
| **异常分桶混合（RRF）** | **0.9444** | **1.0000** | **0.9722** | **16.040 ms** |

- 原始报告：[`retrieval-ablation-2026-11-26.json`](docs/benchmarks/retrieval-ablation-2026-11-26.json)（详细替换前后对照见 [`docs/diagnosis.md`](docs/diagnosis.md)）。

> [!NOTE]
> **诚实边界说明**：上述指标来自自建离线合成评测集与本机单实例 HTTP 基准；六类异常规则识别另有 14 条回归用例（100% 通过）。真实课题组脱敏日志覆盖率与线上高并发吞吐尚未纳入本轮实测。

---

## 项目目录结构

```text
runtrace/
├── frontend/                    # Vue 3 + Vite 多视图 SPA（构建输出至 backend static/）
│   └── src/components/          # LoginPortal · DiagnosisView · TraceView · HandoverView
├── backend/                     # Java 21 / Spring Boot 3.5 控制面
│   ├── pom.xml
│   └── src/main/
│       ├── java/org/experimentrelay/
│       │   ├── client/          # AgentClient (HTTP/1.1 + SSE)、TamClient
│       │   ├── config/          # Spring Security、CSRF、组内账号配置
│       │   ├── controller/      # RelayController、DiagnosisController
│       │   ├── mapper/          # MyBatis Mapper（兼容 H2 / MySQL）
│       │   ├── pojo/            # 请求/响应与诊断契约类型
│       │   └── service/impl/    # 交接、诊断快照、TAM 团队复盘服务
│       └── resources/
│           ├── mapper/          # SQL 映射 XML
│           └── static/          # Web 工作台 (HTML/CSS/JS) 与 openapi.yaml
├── agent/                       # Python 3.12 / FastAPI / LangGraph 排查服务
│   ├── relay_agent.py           # 交接草稿生成与 FastAPI 入口
│   ├── diagnosis.py             # LangGraph 状态图、interrupt/Command 与 SSE
│   ├── diagnostic_search.py     # FastEmbed (BGE) + Chroma 持久化混合检索
│   ├── case_review.py           # DeepSeek 单/双角色复核与受控工具循环
│   ├── harness.py               # 工具白名单、SQLite 持久预算账本、引用核验
│   ├── knowledge/               # Markdown Runbook 排查手册（可审计原文）
│   ├── eval/                    # 合成诊断、检索与多异常冲突评测集
│   └── tests/                   # 26 项单元测试
├── scripts/                     # 本地启动器、HTTP 联调、恢复与性能基准脚本
├── docs/                        # 架构说明、规范、评测 JSON 与界面截图
├── compose.yaml                 # Docker Compose 编排
└── start.ps1                    # Windows 一键启动脚本
```

---

## 快速启动与验证

环境要求：JDK 21+、Maven 3.9+、Python 3.12+。

```powershell
# 单用户工作台（默认 http://127.0.0.1:8080/）
.\start.ps1

# 组内双账号演示模式（终端会输出临时账号与密码）
.\start.ps1 -DemoGroup
```

<details>
<summary><b>展开查看手动启动、Chroma + DeepSeek 配置及完整测试命令</b></summary>
<br/>

#### 手动启动

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r agent/requirements.txt
mvn -f backend/pom.xml package
.\.venv\Scripts\python.exe scripts/local.py
```

#### 启用 Chroma 混合检索与云端 DeepSeek 并行双角色复核

```powershell
$env:RELAY_DIAG_RETRIEVAL = 'hybrid'
$env:RELAY_CASE_PROVIDER  = 'deepseek'
$env:RELAY_CASE_REVIEW    = 'multi'
$env:RELAY_CASE_PARALLEL  = 'true'
$env:RELAY_CASE_MODEL     = 'deepseek-flash'
$env:DEEPSEEK_API_KEY     = '<your-api-key>'
```

> 安全提示：云端复核会发送截断后的异常日志摘录与复盘摘要，启用前请确认材料允许外发；如需纯离线运行，可将 `RELAY_CASE_PROVIDER` 设为 `openai-compatible` 并对接本地模型服务。

#### 运行测试与验收

```powershell
# Python 26 项单元测试
Push-Location agent
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
Pop-Location

# 14 条规则诊断回归
.\.venv\Scripts\python.exe agent/evaluate_diagnosis.py --keyword-only

# 端到端 HTTP 回归（交接、并发确认、共享撤销、离线快照与重启恢复）
.\.venv\Scripts\python.exe scripts/verify.py

# 原 ID 重试恢复专项 / Chroma 混合检索重启回归
.\.venv\Scripts\python.exe scripts/verify_recovery.py
.\.venv\Scripts\python.exe scripts/verify_diagnosis.py --retrieval hybrid
```

</details>

---

## 延伸文档

- [RunTrace 架构、Chroma 检索与 DeepSeek 评测详解](docs/diagnosis.md)
- [业务规格与状态机约束](docs/mvp-spec.md)
- [MySQL 持久层与迁移说明](docs/mysql.md)
- [OpenAPI 接口描述](backend/src/main/resources/static/openapi.yaml)（运行后随服务发布于 `/openapi.yaml`）
- [v0.3 验收记录](docs/verification-v0.3.md) · [v0.4 验收记录](docs/verification-v0.4.md) · [真实实验接入检查清单](docs/real-run-checklist.md)
