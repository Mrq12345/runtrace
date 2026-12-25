from dataclasses import dataclass
from pathlib import Path
import os
import re
from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel, Field

from model_notes import ModelNote, NoteSettings, summarize
from diagnosis import mount_diagnosis
from diagnostic_search import ISSUE_TAG


class Materials(BaseModel):
    name: str
    projectVersion: str | None = None
    codeVersion: str | None = None
    goal: Literal["RESUME", "REPRODUCE"]
    launchCommand: str | None = None
    configSummary: str | None = None
    logTail: str | None = None
    artifacts: list[str] = Field(max_length=80)
    selectedCheckpoint: str | None = None
    simulated: bool = False
    logAttachmentId: str | None = None
    configAttachmentId: str | None = None


class DraftRequest(BaseModel):
    experimentId: str
    materialVersion: int = Field(ge=1)
    materials: Materials


class Evidence(BaseModel):
    kind: Literal["experiment", "knowledge"]
    source: str
    locator: str
    excerpt: str


class Entry(BaseModel):
    text: str
    evidence: Evidence


class MissingField(BaseModel):
    field: str
    question: str
    options: list[str] = Field(default_factory=list)


class Draft(BaseModel):
    status: Literal["NEEDS_INFO", "READY"]
    facts: list[Entry]
    suggestions: list[Entry]
    missing: list[MissingField]
    modelNote: ModelNote | None = None


@dataclass(frozen=True)
class Section:
    path: str
    title: str
    text: str
    scope: str
    versions: frozenset[str]


def read_sections(root: Path) -> list[Section]:
    sections = []
    for path in sorted(root.rglob("*.md")):
        text = path.read_text(encoding="utf-8")
        metadata, *parts = re.split(r"^##\s+", text, flags=re.MULTILINE)
        scope_match = re.search(r"<!-- scope: (general|demo|project) -->", metadata)
        version_match = re.search(r"<!-- versions: (.+?) -->", metadata)
        if not scope_match:
            continue
        versions = frozenset(
            value.strip() for value in version_match.group(1).split(",")
        ) if version_match else frozenset()
        for part in parts:
            title, _, body = part.partition("\n")
            body = body.strip()
            if title.strip() and body:
                sections.append(Section(
                    path.relative_to(root).as_posix(), title.strip(), body, scope_match.group(1), versions
                ))
    return sections


QUERY_TERMS = {
    "RESUME": ("续跑", "恢复", "checkpoint", "权重"),
    "REPRODUCE": ("复跑", "复现", "启动", "配置"),
}
CHECKPOINT_EXTENSIONS = (".pt", ".pth", ".ckpt", ".safetensors")


def retrieve(sections: list[Section], materials: Materials) -> list[Section]:
    terms = QUERY_TERMS[materials.goal]
    ranked = []
    for section in sections:
        if ISSUE_TAG.match(section.text):
            continue
        if section.scope == "demo" and not materials.simulated:
            continue
        if section.scope != "general" and materials.projectVersion not in section.versions:
            continue
        title = section.title.casefold()
        body = section.text.casefold()
        score = sum(3 * (term in title) + (term in body) for term in terms)
        if score:
            ranked.append((score, section))
    ranked.sort(key=lambda result: (-result[0], result[1].path, result[1].title))
    return [section for _, section in ranked[:2]]


def collect_missing(materials: Materials) -> list[MissingField]:
    required = {
        "projectVersion": "这次实验使用的是哪个项目版本？",
        "codeVersion": "请补充本次运行的代码版本或提交编号。",
        "launchCommand": "请补充本次运行的启动命令。",
        "configSummary": "请补充本次运行的配置路径或关键参数。",
    }
    missing = [
        MissingField(field=field, question=question)
        for field, question in required.items() if not (getattr(materials, field) or "").strip()
    ]
    if materials.goal == "RESUME":
        checkpoints = list(dict.fromkeys(
            path for path in materials.artifacts if path.casefold().endswith(CHECKPOINT_EXTENSIONS)
        ))
        if materials.selectedCheckpoint not in checkpoints:
            question = "这次续跑使用产物清单中的哪个 checkpoint？" if checkpoints else (
                "请在产物清单中补充可用于续跑的 checkpoint 路径，再选择该文件。"
            )
            missing.append(MissingField(field="selectedCheckpoint", question=question, options=checkpoints))
    return missing


def collect_facts(request: DraftRequest) -> list[Entry]:
    materials = request.materials
    source = f"experiment:{request.experimentId}@{request.materialVersion}"
    fields = {
        "projectVersion": ("记录的项目版本", materials.projectVersion),
        "codeVersion": ("记录的代码版本", materials.codeVersion),
        "launchCommand": ("记录的启动命令", materials.launchCommand),
        "configSummary": ("记录的配置摘要", materials.configSummary),
        "logTail": ("提交的日志尾部", materials.logTail),
        "selectedCheckpoint": ("提交者选定的续跑权重", materials.selectedCheckpoint),
    }
    facts = []
    attachments = {"configSummary": materials.configAttachmentId, "logTail": materials.logAttachmentId}
    for field, (label, value) in fields.items():
        if value and value.strip():
            attachment = attachments.get(field)
            facts.append(Entry(text=f"{label}：{value}", evidence=Evidence(
                kind="experiment", source=f"attachment:{attachment}" if attachment else source,
                locator=f"materials.{field}", excerpt=value
            )))
    for index, path in enumerate(materials.artifacts):
        facts.append(Entry(text=f"清单列出的产物：{path}", evidence=Evidence(
            kind="experiment", source=source, locator=f"materials.artifacts[{index}]", excerpt=path
        )))
    return facts


def make_draft(request: DraftRequest, sections: list[Section], settings: NoteSettings | None = None) -> Draft:
    missing = collect_missing(request.materials)
    matches = retrieve(sections, request.materials)
    suggestions = [
        Entry(text=section.text, evidence=Evidence(
            kind="knowledge", source=section.path, locator=section.title, excerpt=section.text
        ))
        for section in matches
    ]
    note = summarize(settings, request.materials.logTail or "", matches) if settings else None
    return Draft(status="NEEDS_INFO" if missing else "READY",
                 facts=collect_facts(request), suggestions=suggestions, missing=missing, modelNote=note)


KNOWLEDGE_DIR = Path(os.environ.get("KNOWLEDGE_DIR", Path(__file__).parent / "knowledge"))
NOTE_SETTINGS = NoteSettings.from_environment()
app = FastAPI(title="Experiment Relay Agent Service", version="0.5.1")
mount_diagnosis(app, lambda: read_sections(KNOWLEDGE_DIR))


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "up"}


@app.post("/internal/handover/draft")
def generate(request: DraftRequest) -> Draft:
    return make_draft(request, read_sections(KNOWLEDGE_DIR), NOTE_SETTINGS)
