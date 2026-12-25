"""Evidence-first training diagnosis with durable, human-resumable graph runs and SSE streaming."""
from pathlib import Path
import json
import logging
import os
import re
from threading import Lock
from time import perf_counter
from typing import Annotated, Literal, TypedDict
from uuid import UUID, uuid4

from fastapi import Header, HTTPException
from fastapi.responses import StreamingResponse
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, StringConstraints

from diagnostic_search import diagnosis_documents, rank
from model_notes import NoteSettings
from harness import Runtime, HarnessError, bounded_context, verify_evidence
from case_review import ReviewSettings, review_case

logger = logging.getLogger("uvicorn.error.diagnosis")
PATH = Annotated[str, StringConstraints(min_length=1, max_length=400)]
LOG = re.compile(r"\b(?:CUDA|HIP)\s+(?:error:\s*)?out of memory\b|\btorch\.cuda\.OutOfMemoryError\b", re.I)
FILE = re.compile(r"\bFileNotFoundError\s*:|\[Errno 2\].*No such file or directory", re.I)
NAN = re.compile(
    r"\b(?:loss\s*(?:is|=|:)\s*(?:nan|inf)\b|nan\s+loss\b|gradient(?:s)?\s+(?:overflow|became\s+nan|is\s+nan)\b|"
    r"function\s+.*returned\s+nan\s+values\b|detected\s+nan\s+in\b)",
    re.I,
)
NCCL = re.compile(
    r"\b(?:ProcessGroupNCCL|NCCL\s+(?:error|watchdog|timeout)|Watchdog\s+caught\s+collective\s+operation\s+timeout)\b",
    re.I,
)
ASSERT = re.compile(
    r"\b(?:CUDA\s+error:\s*device-side\s+assert\s+triggered|CUDA\s+error:\s*an\s+illegal\s+memory\s+access|"
    r"device-side\s+assert\s+triggered|indexSelectLargeIndex\s*.*assert)\b",
    re.I,
)
OOM_NEGATED = re.compile(
    r"\b(?:no|without|zero|not\s+an?)\s+(?:known\s+)?(?:CUDA|HIP)\s+out of memory\b", re.I
)
NAN_NEGATED = re.compile(r"\b(?:no|without|zero)\s+(?:nan|inf)\s+(?:loss|gradient)", re.I)
NCCL_NEGATED = re.compile(r"\b(?:no|without)\s+NCCL\s+(?:error|timeout)", re.I)
ASSERT_NEGATED = re.compile(r"\b(?:no|without)\s+(?:CUDA\s+)?device-side\s+assert", re.I)

ISSUES = {
    "GPU_OOM": ("日志记录了 GPU 显存不足错误", "CUDA OOM GPU 显存不足 batch size 显存 训练异常"),
    "FILE_NOT_FOUND": ("日志记录了文件找不到错误", "FileNotFoundError 输入数据 配置 路径 文件不存在"),
    "MISSING_ARTIFACT": ("提交的产物清单缺少预期文件", "预期产物缺失 输出文件 checkpoint 保存 目录"),
    "NAN_LOSS": ("日志记录了训练损失或梯度 NaN/Inf 数值溢出", "NaN loss Inf 梯度溢出 混合精度 FP16 学习率 数值稳定"),
    "NCCL_TIMEOUT": ("日志记录了多卡分布式 NCCL 通信超时或死锁", "NCCL timeout ProcessGroupNCCL watchdog 多卡 分布式 集合通信 死锁"),
    "CUDA_ASSERT": ("日志记录了 CUDA 设备端断言或非法显存访问错误", "CUDA device-side assert 索引越界 标签越界 CUDA_LAUNCH_BLOCKING 非法访存"),
}


class Details(BaseModel):
    logTail: str | None = Field(default=None, max_length=12000)
    configSummary: str | None = Field(default=None, max_length=5000)
    exitCode: int | None = None
    expectedArtifacts: list[PATH] | None = Field(default=None, max_length=80)
    observedArtifacts: list[PATH] | None = Field(default=None, max_length=80)


class MaterialSnapshot(BaseModel):
    projectVersion: str | None = None
    simulated: bool = False
    logTail: str | None = None
    configSummary: str | None = None
    logAttachmentId: str | None = None


class PastCaseSummary(BaseModel):
    runId: str = Field(min_length=1, max_length=64)
    experimentId: str | None = Field(default=None, max_length=64)
    codes: list[str] = Field(default_factory=list, max_length=8)
    primary: str | None = Field(default=None, max_length=32)
    verdict: str = Field(min_length=1, max_length=32)
    remarks: str | None = Field(default="", max_length=400)


class StartDiagnosis(BaseModel):
    materialVersion: int = Field(ge=1)
    experimentId: UUID
    materials: MaterialSnapshot
    details: Details
    pastCases: list[PastCaseSummary] = Field(default_factory=list, max_length=20)


class ResumeDiagnosis(BaseModel):
    expectedRevision: int = Field(ge=1)
    details: Details


class DiagnosisState(TypedDict, total=False):
    start: dict
    details: dict
    revision: int
    findings: list
    questions: list
    status: str
    message: str
    suggestions: list
    retrievalMode: str
    modelNote: dict | None
    trace: dict | None
    caseReview: dict | None
    matchedCases: list


def evidence(kind, source, locator, excerpt):
    return dict(kind=kind, source=source, locator=locator, excerpt=excerpt)


def finding(code, source, locator, excerpt):
    return dict(code=code, text=ISSUES[code][0], evidence=evidence("experiment", source, locator, excerpt))


def questions_for(missing):
    return [dict(field=field, question=text) for field, text in missing]


def match_past_cases(findings, past_cases, limit=3):
    """Deterministically rank authorized human-reviewed historical cases overlapping current issue codes."""
    if not findings or not past_cases:
        return []
    current_codes = {item["code"] for item in findings}
    scored = []
    seen = set()
    for index, case in enumerate(past_cases):
        run_id = case.get("runId")
        if not run_id or run_id in seen:
            continue
        case_codes = [c for c in (case.get("codes") or []) if isinstance(c, str)]
        overlap = len(current_codes & set(case_codes))
        if not overlap:
            continue
        seen.add(run_id)
        exact_bonus = 1 if set(case_codes) == current_codes else 0
        verdict_bonus = 1 if case.get("verdict") in ("USEFUL", "WRONG_PRIORITY") else 0
        scored.append((overlap, exact_bonus, verdict_bonus, -index, {
            "runId": run_id,
            "experimentId": case.get("experimentId"),
            "codes": case_codes,
            "primary": case.get("primary"),
            "verdict": case.get("verdict"),
            "remarks": (case.get("remarks") or "")[:200],
        }))
    scored.sort(key=lambda row: (row[0], row[1], row[2], row[3]), reverse=True)
    return [row[4] for row in scored[:limit]]


@tool
def inspect_training(start: dict, details: dict) -> dict:
    """Inspect authorized training evidence without executing commands or opening paths."""
    source = f"experiment:{start['experimentId']}@{start['materialVersion']}"
    materials = start["materials"]
    log = details.get("logTail", materials.get("logTail")) or ""
    config = details.get("configSummary", materials.get("configSummary")) or ""
    attachment = materials.get("logAttachmentId")
    submitted_log = "logTail" in details
    log_source = f"attachment:{attachment}" if attachment and not submitted_log else source
    field = "diagnosis.logTail" if submitted_log else "materials.logTail"
    hits = {}
    for number, line in enumerate(log.splitlines(), 1):
        if LOG.search(line) and not OOM_NEGATED.search(line) and "GPU_OOM" not in hits:
            hits["GPU_OOM"] = finding("GPU_OOM", log_source, f"{field}:{number}", line)
        if FILE.search(line) and "FILE_NOT_FOUND" not in hits:
            hits["FILE_NOT_FOUND"] = finding("FILE_NOT_FOUND", log_source, f"{field}:{number}", line)
        if NAN.search(line) and not NAN_NEGATED.search(line) and "NAN_LOSS" not in hits:
            hits["NAN_LOSS"] = finding("NAN_LOSS", log_source, f"{field}:{number}", line)
        if NCCL.search(line) and not NCCL_NEGATED.search(line) and "NCCL_TIMEOUT" not in hits:
            hits["NCCL_TIMEOUT"] = finding("NCCL_TIMEOUT", log_source, f"{field}:{number}", line)
        if ASSERT.search(line) and not ASSERT_NEGATED.search(line) and "CUDA_ASSERT" not in hits:
            hits["CUDA_ASSERT"] = finding("CUDA_ASSERT", log_source, f"{field}:{number}", line)
    expected, observed = details.get("expectedArtifacts"), details.get("observedArtifacts")
    if expected and observed is not None:
        absent = [path for path in dict.fromkeys(expected) if path not in observed]
        if absent:
            hits["MISSING_ARTIFACT"] = finding(
                "MISSING_ARTIFACT", source,
                "diagnosis.expectedArtifacts / diagnosis.observedArtifacts", "\n".join(absent),
            )
    if hits:
        if "GPU_OOM" in hits and not config.strip():
            return dict(
                findings=list(hits.values()), status="NEEDS_INFO",
                message="已有显存不足的日志证据。补充配置后可继续排查。",
                questions=questions_for([("configSummary", "请补充实际批大小、输入尺寸或配置文件摘要。")]),
            )
        return dict(
            findings=list(hits.values()), status="ISSUE_FOUND", questions=[],
            message="以下现象有提交材料支持。请按建议人工核查根因。",
        )
    if details.get("exitCode") == 0 and log.strip() and expected and observed is not None:
        return dict(
            findings=[], status="NO_KNOWN_ISSUE", questions=[],
            message="提交的退出码为 0，预期产物齐全，日志未匹配当前支持的错误。",
        )
    questions = []
    if details.get("exitCode") is None:
        questions.append(("exitCode", "请补充实际退出码。"))
    if not log.strip() or details.get("exitCode") not in (None, 0):
        questions.append(("logTail", "请补充终止前日志及完整报错行。"))
    if not expected:
        questions.append(("expectedArtifacts", "请提供预期产物路径，每行一个。"))
    if observed is None:
        questions.append(("observedArtifacts", "请提交实际产物清单；已检查为空也可明确提交。"))
    return dict(
        findings=[], status="NEEDS_INFO", questions=questions_for(questions),
        message="现有证据不足以识别受支持的异常。",
    )


def elapsed_ms(start):
    return round((perf_counter() - start) * 1000, 3)


def evidence_source(item):
    reference = item["evidence"]
    if reference["source"].startswith("attachment:"):
        return "attachment"
    if reference["locator"].startswith("diagnosis.logTail:"):
        return "submitted_log"
    if reference["locator"].startswith("materials.logTail:"):
        return "saved_log"
    return "artifact_manifest"


def make_graph(checkpointer, sections, mode, model_settings=None, runtime=None, review_settings=None):
    def governed(name, payload, function, cache=True):
        return runtime.call(name, payload, function, cache=cache) if runtime else function()

    def analyze(state, config: RunnableConfig):
        start = perf_counter()
        payload = {"start": state["start"], "details": state["details"]}
        result = governed("inspect_training", payload, lambda: inspect_training.invoke(payload))
        request = config["configurable"]
        result["trace"] = {
            "requestId": request.get("request_id") or str(uuid4()),
            "operation": request.get("operation", "start"),
            "evidenceSources": sorted({evidence_source(item) for item in result["findings"]}),
            "stages": [{"name": "inspect_evidence", "outcome": "completed", "durationMs": elapsed_ms(start)}],
        }
        return result

    def retrieve(state):
        started = perf_counter()
        materials = state["start"]["materials"]
        findings = state["findings"]
        available = diagnosis_documents(sections(), materials.get("projectVersion"), materials.get("simulated", False)) if findings else []
        candidates = []
        for result in findings:
            code = result["code"]
            candidates.append((
                code,
                ISSUES[code][1] + " " + result["evidence"]["excerpt"][:300],
                [doc for doc in available if doc.metadata["issue"] == code],
            ))
        candidate_count = sum(len(group) for _, _, group in candidates)
        suggestions = []
        effective_mode = "none"
        retrieval_outcome = "no_candidates" if findings else "skipped"

        def collect(retrieval_mode):
            return [
                dict(
                    code=code, text=doc.page_content,
                    evidence=evidence("knowledge", doc.metadata["path"], doc.metadata["title"], doc.page_content),
                )
                for code, query, group in candidates
                for doc in rank(query, group, retrieval_mode, limit=2)
            ]

        trace = {**(state.get("trace") or {}), "requestedRetrieval": mode}
        if candidate_count:
            effective_mode = mode
            retrieval_outcome = "completed"
            try:
                suggestions = governed(
                    "retrieve_runbooks",
                    {"candidates": [(c, q, [(d.metadata, d.page_content) for d in ds]) for c, q, ds in candidates], "mode": mode},
                    lambda: collect(mode),
                )
            except HarnessError:
                raise
            except Exception as error:
                if mode == "keyword":
                    raise
                logger.warning(
                    "diagnosis_retrieval_fallback request_id=%s reason=%s",
                    trace.get("requestId"), type(error).__name__,
                )
                effective_mode = "keyword"
                retrieval_outcome = "keyword_fallback"
                suggestions = governed(
                    "retrieve_runbooks",
                    {"fallback": [(c, q, [(d.metadata, d.page_content) for d in ds]) for c, q, ds in candidates]},
                    lambda: collect("keyword"),
                )
        matched_cases = []
        past_cases = state["start"].get("pastCases") or []
        if findings and past_cases:
            codes = sorted({f["code"] for f in findings})
            matched_cases = governed(
                "search_past_cases",
                {"issue_codes": codes, "count": len(past_cases)},
                lambda: match_past_cases(findings, past_cases),
            )
        stages = [
            *trace.get("stages", []),
            {"name": "retrieve_runbooks", "outcome": retrieval_outcome, "durationMs": elapsed_ms(started)},
        ]
        note = None
        started = perf_counter()
        model_outcome = "skipped"
        if model_settings and state["status"] == "ISSUE_FOUND" and suggestions:
            from diagnostic_model import summarize_diagnosis

            facts, context = bounded_context(findings, suggestions)
            note = governed(
                "summarize_evidence",
                {"findings": facts, "suggestions": context},
                lambda: summarize_diagnosis(model_settings, facts, context),
                cache=False,
            ) if context else None
            model_outcome = "accepted" if note else "no_valid_note"
        stages.append({"name": "summarize_evidence", "outcome": model_outcome, "durationMs": elapsed_ms(started)})
        trace.update(
            effectiveRetrieval=effective_mode, candidateCount=candidate_count,
            citationCount=len(suggestions), stages=stages,
        )
        return dict(
            suggestions=suggestions, modelNote=note, retrievalMode=effective_mode,
            matchedCases=matched_cases,
            trace=trace if trace.get("requestId") else None,
        )

    def wait_for_evidence(state):
        details = interrupt({"questions": state["questions"], "revision": state["revision"]})
        return dict(details={**state["details"], **details}, revision=state["revision"] + 1)

    def verify(state):
        started = perf_counter()
        materials = state["start"]["materials"]
        documents = diagnosis_documents(sections(), materials.get("projectVersion"), materials.get("simulated", False))
        verify_evidence(state, documents)
        trace = {**state.get("trace", {})}
        trace["stages"] = [
            *trace.get("stages", []),
            {"name": "verify_references", "outcome": "human_semantic_review_required", "durationMs": elapsed_ms(started)},
        ]
        return {"trace": trace}

    def prioritize(state):
        started = perf_counter()
        if review_settings is None:
            return {"caseReview": None}
        review = review_case(review_settings, state, governed, sections=sections, retrieval_mode=mode)
        if review is None:
            return {"caseReview": None}
        trace = {**state["trace"]}
        trace["stages"] = [
            *trace["stages"],
            {"name": "review_complex_evidence", "outcome": review["reason"], "durationMs": elapsed_ms(started)},
        ]
        return {"caseReview": review, "trace": trace}

    graph = StateGraph(DiagnosisState)
    graph.add_node("inspect_training", analyze)
    graph.add_node("retrieve_runbook", retrieve)
    graph.add_node("wait_for_evidence", wait_for_evidence)
    graph.add_node("verify_evidence", verify)
    graph.add_edge(START, "inspect_training")
    graph.add_edge("inspect_training", "retrieve_runbook")
    graph.add_edge("retrieve_runbook", "verify_evidence")
    graph.add_node("review_complex_evidence", prioritize)
    graph.add_conditional_edges(
        "verify_evidence",
        lambda state: state["status"] == "NEEDS_INFO",
        {True: "wait_for_evidence", False: "review_complex_evidence" if review_settings else END},
    )
    graph.add_edge("review_complex_evidence", END)
    graph.add_edge("wait_for_evidence", "inspect_training")
    return graph.compile(checkpointer=checkpointer)


_PHASES = (
    ("恢复", re.compile(r"\b(?:resuming|resume|restore|restoring)\b|断点|续训|恢复训练", re.I)),
    ("验证", re.compile(r"\b(?:val|eval|validating|validation|evaluating|evaluation)\b|验证|评估", re.I)),
    ("启动", re.compile(r"\b(?:startup|initializing|initialization)\b|初始化|启动", re.I)),
    ("训练", re.compile(r"\b(?:train|training|backward)\b|训练|反向传播", re.I)),
)


def _phase_hints(values):
    """Attach coarse labels to the response only. Preserve original evidence and graph inputs."""
    log = values["details"].get("logTail", values["start"]["materials"].get("logTail")) or ""
    lines = log.splitlines()
    for item in values["findings"]:
        locator = item["evidence"]["locator"]
        position = re.fullmatch(r"(?:diagnosis|materials)\.logTail:(\d+)", locator)
        if position:
            end = int(position[1])
            for line in reversed(lines[max(0, end - 3):end]):
                phase = next((name for name, pattern in _PHASES if pattern.search(line)), None)
                if phase:
                    item = {**item, "phase": phase}
                    break
        yield item


def _format_result(run_id, values):
    return {
        **{key: values[key] for key in ("status", "message", "suggestions", "questions", "revision", "retrievalMode")},
        "findings": list(_phase_hints(values)),
        "runId": str(run_id),
        "materialVersion": values["start"]["materialVersion"],
        "modelNote": values.get("modelNote"),
        "trace": values.get("trace"),
        "caseReview": values.get("caseReview"),
        "matchedCases": values.get("matchedCases") or [],
    }


def mount_diagnosis(app, sections):
    default_db = Path(__file__).parent.parent / "data" / "diagnosis.sqlite"
    database = Path(os.getenv("RELAY_GRAPH_DB", str(default_db)))
    mode = os.getenv("RELAY_DIAG_RETRIEVAL", "keyword").lower()
    model_settings = NoteSettings.from_environment()
    review_settings = ReviewSettings.from_environment()
    locks = [Lock() for _ in range(32)]

    def execute(run_id, request_id, operation, start=None, resume=None):
        database.parent.mkdir(parents=True, exist_ok=True)
        config = {"configurable": {"thread_id": str(run_id), "request_id": request_id, "operation": operation}}
        with locks[run_id.int % len(locks)], SqliteSaver.from_conn_string(str(database)) as saver:
            if start is None and not make_graph(saver, sections, mode, model_settings).get_state(config).values:
                raise HTTPException(404, "diagnosis_not_found")
            snapshot = start.model_dump(mode="json") if start is not None else None
            try:
                runtime = Runtime(
                    str(database) + ".runtime.sqlite", run_id, snapshot, trace_id=request_id,
                    seconds=42 if review_settings else 8,
                )
            except HarnessError as error:
                raise HTTPException(409, str(error)) from error
            graph = make_graph(saver, sections, mode, model_settings, runtime, review_settings)
            current = graph.get_state(config)
            if start is not None and not current.values:
                data = start.model_dump(mode="json", exclude={"details"})
                graph.invoke({"start": data, "details": start.details.model_dump(exclude_none=True), "revision": 1}, config)
                current = graph.get_state(config)
            elif start is not None and current.next and not current.interrupts:
                graph.invoke(None, config)
                current = graph.get_state(config)
            if not current.values:
                raise HTTPException(404, "diagnosis_not_found")
            if "retrievalMode" not in current.values:
                raise HTTPException(503, "diagnosis_incomplete")
            if resume is not None:
                if not current.interrupts or current.values["revision"] != resume.expectedRevision:
                    raise HTTPException(409, "diagnosis_revision_conflict")
                details = resume.details.model_dump(exclude_none=True)
                if not details:
                    raise HTTPException(400, "diagnosis_evidence_required")
                graph.invoke(Command(resume=details), config)
                current = graph.get_state(config)
            return _format_result(run_id, current.values)

    def handle(run_id, request_id, operation, **arguments):
        started = perf_counter()
        correlation = str(request_id or uuid4())
        outcome = "failed"
        try:
            result = execute(run_id, correlation, operation, **arguments)
            outcome = result["status"]
            return result
        except HTTPException as error:
            outcome = f"http_{error.status_code}"
            raise
        except HarnessError as error:
            outcome = str(error)
            raise HTTPException(409, str(error)) from error
        finally:
            logger.info(
                "diagnosis_request request_id=%s run_id=%s operation=%s outcome=%s duration_ms=%s",
                correlation, run_id, operation, outcome, elapsed_ms(started),
            )

    def stream_execute(run_id, request_id, start):
        started = perf_counter()
        correlation = str(request_id or uuid4())

        def sse(event_name, payload):
            return f"event: {event_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"

        def generator():
            outcome = "failed"
            try:
                database.parent.mkdir(parents=True, exist_ok=True)
                config = {"configurable": {"thread_id": str(run_id), "request_id": correlation, "operation": "start"}}
                with locks[run_id.int % len(locks)], SqliteSaver.from_conn_string(str(database)) as saver:
                    snapshot = start.model_dump(mode="json")
                    runtime = Runtime(
                        str(database) + ".runtime.sqlite", run_id, snapshot, trace_id=correlation,
                        seconds=42 if review_settings else 8,
                    )
                    graph = make_graph(saver, sections, mode, model_settings, runtime, review_settings)
                    current = graph.get_state(config)
                    if not current.values:
                        data = start.model_dump(mode="json", exclude={"details"})
                        for update in graph.stream(
                            {"start": data, "details": start.details.model_dump(exclude_none=True), "revision": 1},
                            config,
                            stream_mode="updates",
                        ):
                            for node_name, delta in update.items():
                                if node_name == "__interrupt__":
                                    continue
                                stage_summary = {
                                    "node": node_name,
                                    "elapsedMs": elapsed_ms(started),
                                    "requestId": correlation,
                                }
                                if isinstance(delta, dict):
                                    if "status" in delta:
                                        stage_summary["status"] = delta["status"]
                                    if "findings" in delta:
                                        stage_summary["findingCodes"] = [f["code"] for f in delta["findings"]]
                                    if "matchedCases" in delta:
                                        stage_summary["matchedCaseCount"] = len(delta["matchedCases"])
                                    if delta.get("caseReview"):
                                        stage_summary["reviewReason"] = delta["caseReview"].get("reason")
                                yield sse("stage", stage_summary)
                        current = graph.get_state(config)
                    result = _format_result(run_id, current.values)
                    outcome = result["status"]
                    yield sse("complete", result)
            except HarnessError as error:
                outcome = str(error)
                yield sse("error", {"code": str(error), "status": 409})
            except Exception as error:
                outcome = type(error).__name__
                yield sse("error", {"code": "diagnosis_stream_error", "status": 500})
            finally:
                logger.info(
                    "diagnosis_request request_id=%s run_id=%s operation=stream outcome=%s duration_ms=%s",
                    correlation, run_id, outcome, elapsed_ms(started),
                )

        return StreamingResponse(generator(), media_type="text/event-stream")

    @app.post("/internal/diagnosis/{run_id}")
    def start_diagnosis(
        run_id: UUID, request: StartDiagnosis,
        request_id: Annotated[UUID | None, Header(alias="X-Request-Id")] = None,
    ):
        return handle(run_id, request_id, "start", start=request)

    @app.post("/internal/diagnosis/{run_id}/stream")
    def stream_diagnosis(
        run_id: UUID, request: StartDiagnosis,
        request_id: Annotated[UUID | None, Header(alias="X-Request-Id")] = None,
    ):
        return stream_execute(run_id, request_id, request)

    @app.get("/internal/diagnosis/{run_id}")
    def diagnosis_status(
        run_id: UUID,
        request_id: Annotated[UUID | None, Header(alias="X-Request-Id")] = None,
    ):
        return handle(run_id, request_id, "read")

    @app.post("/internal/diagnosis/{run_id}/resume")
    def resume_diagnosis(
        run_id: UUID, request: ResumeDiagnosis,
        request_id: Annotated[UUID | None, Header(alias="X-Request-Id")] = None,
    ):
        return handle(run_id, request_id, "resume", resume=request)

    @app.get("/internal/diagnosis/{run_id}/runtime")
    def runtime_status(run_id: UUID):
        result = handle(run_id, None, "read")
        runtime = Runtime(str(database) + ".runtime.sqlite", run_id, None)
        with runtime.connect() as db:
            stopped = bool(db.execute("SELECT id FROM runtime_stop WHERE id=?", (str(run_id),)).fetchone())
            events = db.execute(
                "SELECT tool,outcome,elapsed_ms,trace_id,total_tokens FROM runtime_event WHERE run_id=? ORDER BY id DESC LIMIT 100",
                (str(run_id),),
            ).fetchall()
        return {
            **runtime.summary(),
            "executionStatus": "TERMINATED" if stopped else ("WAITING" if result["status"] == "NEEDS_INFO" else "COMPLETED"),
            "events": [
                {"tool": t, "outcome": o, "durationMs": d, "traceId": trace, **({"totalTokens": tok} if tok is not None else {})}
                for t, o, d, trace, tok in events
            ],
        }

    @app.post("/internal/diagnosis/{run_id}/terminate")
    def terminate(run_id: UUID):
        handle(run_id, None, "read")
        return Runtime(str(database) + ".runtime.sqlite", run_id, None).terminate()
