"""Single-worker execution governance; never grants filesystem or shell access."""
import hashlib
import json
import sqlite3
from copy import deepcopy
from contextlib import contextmanager
from threading import Lock
from time import monotonic, time
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class HarnessError(ValueError):
    pass


class ToolSpec(BaseModel):
    model_config = ConfigDict(frozen=True)
    name: str
    purpose: str
    input_schema: str
    output_schema: str
    parameters_schema: dict = Field(default_factory=dict)
    read_only: bool = True
    retryable: bool = True
    timeout_seconds: float = Field(default=4, gt=0)


TOOLS = {
    name: ToolSpec(
        name=name,
        purpose=purpose,
        input_schema=inputs,
        output_schema=outputs,
        parameters_schema=params,
        timeout_seconds=timeout,
    )
    for name, purpose, inputs, outputs, params, timeout in [
        (
            "inspect_training",
            "检查已授权材料，不打开路径",
            "Start + Details",
            "Inspection",
            {
                "type": "object",
                "properties": {
                    "start": {"type": "object"},
                    "details": {"type": "object"},
                },
                "required": ["start", "details"],
            },
            4,
        ),
        (
            "retrieve_runbooks",
            "检索适用版本知识",
            "issue + scoped documents + mode",
            "Finding[]",
            {
                "type": "object",
                "properties": {
                    "mode": {"type": "string", "enum": ["keyword", "vector", "hybrid"]},
                },
            },
            6,
        ),
        (
            "summarize_evidence",
            "可选模型归纳，不赋予操作权",
            "bounded evidence",
            "ModelNote | null",
            {"type": "object"},
            25,
        ),
        (
            "read_log_window",
            "按行号窗口只读查看当前运行的已授权日志片段",
            "startLine + endLine",
            "LogWindow",
            {
                "type": "object",
                "properties": {
                    "start_line": {"type": "integer", "minimum": 1},
                    "end_line": {"type": "integer", "minimum": 1},
                },
                "required": ["start_line", "end_line"],
                "additionalProperties": False,
            },
            4,
        ),
        (
            "inspect_config_summary",
            "只读获取当前运行配置摘要、退出码与产物清单差异",
            "empty",
            "ConfigContext",
            {
                "type": "object",
                "properties": {},
                "additionalProperties": False,
            },
            4,
        ),
        (
            "search_runbooks",
            "按授权版本与异常代码检索排障知识库",
            "query + issueCode",
            "RunbookExcerpt[]",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "maxLength": 200},
                    "issue_code": {"type": "string", "maxLength": 32},
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            6,
        ),
        (
            "search_past_cases",
            "只读检索当前用户有权限的历史已确认复盘案例",
            "issueCodes",
            "PastCase[]",
            {
                "type": "object",
                "properties": {
                    "issue_codes": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 32},
                        "maxItems": 6,
                    },
                },
                "additionalProperties": False,
            },
            4,
        ),
    ]
}
for role in ("single", "analyst", "reviewer", "agent"):
    name = "case_" + role
    TOOLS[name] = ToolSpec(
        name=name,
        purpose="只读复杂证据优先级复核",
        input_schema="bounded complex evidence",
        output_schema="Vote + provider usage",
        parameters_schema={"type": "object"},
        timeout_seconds=25,
    )

AGENT_INVESTIGATION_TOOLS = (
    "read_log_window",
    "inspect_config_summary",
    "search_runbooks",
    "search_past_cases",
)

SUPPORTED_LOG_CODES = ("GPU_OOM", "FILE_NOT_FOUND", "NAN_LOSS", "NCCL_TIMEOUT", "CUDA_ASSERT")

_DB_LOCKS_GUARD = Lock()
_DB_LOCKS: dict[str, Lock] = {}


def _db_lock(path: str) -> Lock:
    with _DB_LOCKS_GUARD:
        lock = _DB_LOCKS.get(path)
        if lock is None:
            lock = Lock()
            _DB_LOCKS[path] = lock
        return lock


def openai_tool_schemas(names=AGENT_INVESTIGATION_TOOLS):
    """Export registered read-only tools as standard OpenAI JSON-Schema definitions."""
    schemas = []
    for name in names:
        spec = TOOLS[name]
        schemas.append({
            "type": "function",
            "function": {
                "name": spec.name,
                "description": spec.purpose,
                "parameters": spec.parameters_schema,
            },
        })
    return schemas


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Runtime:
    """Persistent run budget, operation deadlines and read-only result memoization.

    Deadlines are cooperative: an in-flight remote computation is NOT force-killed.
    Cache stores authorized evidence in the same local trust boundary as checkpoints.
    """

    def __init__(self, database, run_id, snapshot, *, calls=24, seconds=8, trace_id=None):
        self.database, self.run_id = str(database), str(run_id)
        self.limit, self.deadline = calls, monotonic() + seconds
        self.trace_id = trace_id or str(uuid4())
        self._lock = _db_lock(self.database)
        fingerprint = hashlib.sha256(canonical(snapshot).encode()).hexdigest() if snapshot is not None else ""
        with self._lock, self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runtime_run(
                  id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS runtime_event(
                  id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL,
                  tool TEXT NOT NULL, outcome TEXT NOT NULL, elapsed_ms REAL, created REAL NOT NULL,
                  trace_id TEXT, prompt_tokens INTEGER, completion_tokens INTEGER, total_tokens INTEGER);
                CREATE TABLE IF NOT EXISTS runtime_cache(
                  run_id TEXT NOT NULL, key TEXT NOT NULL, result TEXT NOT NULL,
                  PRIMARY KEY(run_id,key));
                CREATE TABLE IF NOT EXISTS runtime_stop(id TEXT PRIMARY KEY);
            """)
            db.execute("BEGIN IMMEDIATE")
            existing_cols = {row[1] for row in db.execute("PRAGMA table_info(runtime_event)")}
            for col, typ in (
                ("trace_id", "TEXT"),
                ("prompt_tokens", "INTEGER"),
                ("completion_tokens", "INTEGER"),
                ("total_tokens", "INTEGER"),
            ):
                if col not in existing_cols:
                    db.execute(f"ALTER TABLE runtime_event ADD COLUMN {col} {typ}")
            db.execute("INSERT OR IGNORE INTO runtime_run(id,fingerprint) VALUES (?,?)", (self.run_id, fingerprint))
            stored = db.execute("SELECT fingerprint FROM runtime_run WHERE id=?", (self.run_id,)).fetchone()[0]
            if snapshot is not None and stored == "":
                db.execute("UPDATE runtime_run SET fingerprint=? WHERE id=?", (fingerprint, self.run_id))
            elif snapshot is not None and stored != fingerprint:
                raise HarnessError("run_snapshot_conflict")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def event(self, name, outcome, started, tokens=None):
        prompt = tokens.get("prompt_tokens") if isinstance(tokens, dict) else None
        completion = tokens.get("completion_tokens") if isinstance(tokens, dict) else None
        total = tokens.get("total_tokens") if isinstance(tokens, dict) else None
        with self._lock, self.connect() as db:
            db.execute(
                "INSERT INTO runtime_event(run_id,tool,outcome,elapsed_ms,created,trace_id,"
                "prompt_tokens,completion_tokens,total_tokens) VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    self.run_id,
                    name,
                    outcome,
                    round((monotonic() - started) * 1000, 3),
                    time(),
                    self.trace_id,
                    prompt,
                    completion,
                    total,
                ),
            )

    def call(self, name, payload, function, *, cache=True):
        started = monotonic()
        spec = TOOLS.get(name)
        if spec is None or not spec.read_only:
            raise HarnessError("tool_not_authorized")
        if started >= self.deadline:
            raise HarnessError("operation_deadline_exceeded")
        key = hashlib.sha256((name + canonical(payload)).encode()).hexdigest()
        with self._lock, self.connect() as db:
            if db.execute("SELECT id FROM runtime_stop WHERE id=?", (self.run_id,)).fetchone():
                raise HarnessError("task_terminated")
            row = db.execute("SELECT result FROM runtime_cache WHERE run_id=? AND key=?", (self.run_id, key)).fetchone()
            if cache and row:
                db.execute(
                    "INSERT INTO runtime_event(run_id,tool,outcome,elapsed_ms,created,trace_id) VALUES (?,?,?,?,?,?)",
                    (self.run_id, name, "cache_hit", round((monotonic() - started) * 1000, 3), time(), self.trace_id),
                )
                return json.loads(row[0])
            changed = db.execute(
                "UPDATE runtime_run SET calls=calls+1 WHERE id=? AND calls<?",
                (self.run_id, self.limit),
            ).rowcount
            if not changed:
                raise HarnessError("tool_budget_exhausted")
        try:
            result = function()
            if monotonic() > min(self.deadline, started + spec.timeout_seconds):
                raise HarnessError("tool_deadline_exceeded")
            if cache:
                with self._lock, self.connect() as db:
                    db.execute("INSERT OR REPLACE INTO runtime_cache VALUES (?,?,?)", (self.run_id, key, canonical(result)))
            tokens = result.get("tokens") if isinstance(result, dict) and isinstance(result.get("tokens"), dict) else None
            self.event(name, "completed", started, tokens=tokens)
            return result
        except Exception:
            self.event(name, "failed", started)
            raise

    def summary(self):
        with self._lock, self.connect() as db:
            calls = db.execute("SELECT calls FROM runtime_run WHERE id=?", (self.run_id,)).fetchone()[0]
            usage_row = db.execute(
                "SELECT COUNT(total_tokens), COALESCE(SUM(prompt_tokens),0), "
                "COALESCE(SUM(completion_tokens),0), COALESCE(SUM(total_tokens),0) "
                "FROM runtime_event WHERE run_id=? AND total_tokens IS NOT NULL",
                (self.run_id,),
            ).fetchone()
        has_tokens = bool(usage_row and usage_row[0] > 0)
        usage = (
            {
                "available": True,
                "tokens": int(usage_row[3]),
                "promptTokens": int(usage_row[1]),
                "completionTokens": int(usage_row[2]),
                "cost": None,
            }
            if has_tokens
            else {"available": False, "tokens": None, "cost": None}
        )
        return {"taskId": self.run_id, "toolCalls": calls, "toolLimit": self.limit, "usage": usage}

    def terminate(self):
        with self._lock, self.connect() as db:
            db.execute("INSERT OR IGNORE INTO runtime_stop VALUES (?)", (self.run_id,))
        return {"taskId": self.run_id, "executionStatus": "TERMINATED"}


def bounded_context(findings, suggestions, limit=6000):
    """Bound MODEL context only. Original evidence and checkpoints remain intact."""
    facts, documents = deepcopy(findings), deepcopy(suggestions)
    for item in facts:
        item["evidence"]["excerpt"] = item["evidence"]["excerpt"][:400]
    selected = []
    if len(canonical(facts)) > limit:
        raise HarnessError("evidence_context_exceeds_budget")
    for document in documents:
        if len(canonical([facts, selected + [document]])) <= limit:
            selected.append(document)
    return facts, selected


def verify_evidence(state, documents):
    start, details = state["start"], state["details"]
    materials = start["materials"]
    source = f"experiment:{start['experimentId']}@{start['materialVersion']}"
    log = details.get("logTail", materials.get("logTail")) or ""
    locator = "diagnosis.logTail" if "logTail" in details else "materials.logTail"
    origin = source
    if materials.get("logAttachmentId") and "logTail" not in details:
        origin = "attachment:" + materials["logAttachmentId"]
    for item in state["findings"]:
        ref = item["evidence"]
        if ref["kind"] != "experiment":
            raise HarnessError("evidence_kind_invalid")
        if item["code"] == "MISSING_ARTIFACT":
            absent = list(dict.fromkeys(p for p in details.get("expectedArtifacts", [])
                                       if p not in details.get("observedArtifacts", [])))
            valid = (details.get("observedArtifacts") is not None and bool(absent)
                     and ref["source"] == source and ref["excerpt"] == "\n".join(absent)
                     and ref["locator"] == "diagnosis.expectedArtifacts / diagnosis.observedArtifacts")
        else:
            prefix, _, number = ref["locator"].rpartition(":")
            lines = log.splitlines()
            valid = (item["code"] in SUPPORTED_LOG_CODES and ref["source"] == origin
                     and prefix == locator and number.isdigit() and 0 < int(number) <= len(lines)
                     and ref["excerpt"] == lines[int(number) - 1])
        if not valid:
            raise HarnessError("evidence_reference_invalid")
    allowed = {(d.metadata["issue"], d.metadata["path"], d.metadata["title"], d.page_content) for d in documents}
    for item in state["suggestions"]:
        ref = item["evidence"]
        if ref["kind"] != "knowledge" or (item["code"], ref["source"], ref["locator"], ref["excerpt"]) not in allowed:
            raise HarnessError("knowledge_reference_invalid")
    return {"verified": True, "semanticReview": "human_required"}
