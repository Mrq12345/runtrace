"use strict";

const el = (id) => document.getElementById(id);
const form = el("materials");
const labels = { NEEDS_INFO: "待补材料", READY: "待确认", CONFIRMED: "已确认", STALE: "草稿已过期" };
const textFields = ["name", "projectVersion", "codeVersion", "launchCommand", "configSummary", "logTail", "selectedCheckpoint"];
const sample = {
  name: "FFTAT 续跑演示（模拟）", goal: "RESUME", projectVersion: "fftat-demo-1",
  codeVersion: "demo-042", launchCommand: "python train.py --config configs/demo.yaml",
  configSummary: "configs/demo.yaml，batch_size=8", logTail: "模拟日志：第 12 轮结束，已写出两个权重文件。",
  artifacts: ["outputs/epoch-12.pt", "outputs/best.pt", "outputs/metrics.json"],
  selectedCheckpoint: "", simulated: true,
};
let experiment = null;
let handover = null;
let diagnosis = null;
let diagnosisHistory = null;
let diagnosisSelection = null;
let page = 0;
let total = 0;
let dirty = false;
let busy = false;
let session = null;
const pageSize = 10;

async function request(path, method = "GET", payload, onHeaders) {
  const multipart = payload instanceof FormData;
  const headers = payload === undefined || multipart ? {} : { "Content-Type": "application/json" };
  if (method !== "GET" && session) headers[session.csrfHeader] = session.csrfToken;
  const response = await fetch("/api" + path, {
    method, headers,
    body: payload === undefined || multipart ? payload : JSON.stringify(payload),
  });
  if (response.status === 401 && session?.groupMode) {
    await loadSession();
    throw new Error("会话已过期，请重新登录。");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(body.detail || "请求失败。");
    error.status = response.status;
    error.code = body.code;
    error.runId = body.runId;
    throw error;
  }
  onHeaders?.(response.headers);
  return body;
}

function showMessage(text, isError = false) {
  el("message").textContent = text;
  el("message").hidden = !text;
  el("message").classList.toggle("error", isError);
}

async function perform(task) {
  if (busy) return;
  busy = true;
  updateControls();
  showMessage("");
  try {
    await task();
  } catch (error) {
    showMessage(error.message, true);
  } finally {
    busy = false;
    updateControls();
  }
}

function readForm() {
  const materials = Object.fromEntries(textFields.map((name) => [name, form.elements[name].value.trim()]));
  materials.goal = form.elements.goal.value;
  materials.artifacts = form.elements.artifacts.value.split(/\r?\n/).map((value) => value.trim()).filter(Boolean);
  materials.simulated = form.elements.simulated.checked;
  for (const [field, attachment] of [["logTail", "logAttachmentId"], ["configSummary", "configAttachmentId"]]) {
    const stored = experiment?.materials[field];
    const unchanged = stored != null && form.elements[field].value === stored.replace(/\r\n?/g, "\n");
    materials[field] = unchanged ? stored : form.elements[field].value;
    materials[attachment] = unchanged ? experiment.materials[attachment] : null;
  }
  return materials;
}

function writeForm(materials) {
  form.reset();
  if (materials) {
    for (const name of textFields) form.elements[name].value = materials[name] ?? "";
    form.elements.goal.value = materials.goal;
    form.elements.artifacts.value = materials.artifacts.join("\n");
    form.elements.simulated.checked = materials.simulated;
  }
}

function updateControls() {
  const confirmed = handover?.status === "CONFIRMED" && !handover.stale;
  el("fields").disabled = confirmed || busy;
  el("save").hidden = confirmed;
  el("save").disabled = busy || (!!experiment && !dirty);
  el("generate").hidden = !experiment || confirmed;
  el("generate").disabled = busy || dirty;
  el("confirm").hidden = handover?.status !== "READY" || handover.stale;
  el("confirm").disabled = busy || dirty;
  el("reopen").hidden = !confirmed || !ownsExperiment();
  el("reopen").disabled = busy;
  el("diagnosis-fields").disabled = busy || dirty;
  el("diagnosis-start").disabled = busy || dirty;
  el("diagnosis-resume").disabled = busy || dirty;
  el("diagnosis-confirm").disabled = busy || dirty;
  el("diagnosis-retry").disabled = busy || dirty;
  el("diagnosis-previous").disabled = busy || !diagnosisHistory?.page;
  el("diagnosis-next").disabled = busy || !diagnosisHistory?.hasMore;
  el("diagnosis-latest").disabled = busy || !diagnosisSelection;
  el("upload-form").hidden = confirmed;
  for (const input of el("upload-form").elements) input.disabled = busy || dirty;
  for (const input of el("share-form").elements) input.disabled = busy;
  el("sample").hidden = !!experiment;
  el("sample").disabled = busy;
  el("new").disabled = busy;
  el("previous").disabled = busy || page === 0;
  el("next").disabled = busy || (page + 1) * pageSize >= total;
}

function ownsExperiment() {
  return experiment && experiment.owner === session?.username;
}

function experimentPath() {
  return "/experiments/" + experiment.id;
}

function makeElement(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function renderEntries(target, entries, empty) {
  target.replaceChildren();
  if (!entries.length) target.append(makeElement("p", empty, "empty"));
  for (const entry of entries) {
    const item = makeElement("div", entry.text, "entry");
    const details = document.createElement("details");
    details.append(makeElement("summary", entry.evidence.source + " · " + entry.evidence.locator));
    details.append(makeElement("p", entry.evidence.excerpt));
    if (entry.evidence.source.startsWith("attachment:")) {
      const id = entry.evidence.source.slice("attachment:".length);
      details.append(downloadLink("下载引用附件", experimentPath() + "/attachments/" + encodeURIComponent(id)));
    }
    item.append(details);
    target.append(item);
  }
}

function downloadLink(text, path) {
  const link = makeElement("a", text);
  link.href = "/api" + path;
  return link;
}

function renderNote(id, note) {
  const target = el(id);
  target.hidden = !note;
  target.replaceChildren();
  if (note) {
    target.append(makeElement("h3", "模型归纳 · 供核对"));
    target.append(makeElement("p", note.text + "\n日志原文：" + note.logQuote
      + "\n参考段落：" + note.knowledgeSource + " · " + note.knowledgeLocator));
  }
}

function render() {
  el("title").textContent = experiment?.materials.name || "登记一次实验";
  el("form-title").textContent = experiment ? "核对与补充" : "实验登记";
  el("save").textContent = experiment ? "保存材料" : "登记实验";
  el("sheet").hidden = !handover;
  el("diagnostics").hidden = !experiment;
  el("attachments").hidden = !experiment;
  el("history").hidden = !experiment;
  el("collaborators").hidden = !session?.groupMode || !ownsExperiment();
  if (handover) {
    const state = handover.stale ? "STALE" : handover.status;
    el("status").dataset.status = state;
    el("status").textContent = labels[state];
    const confirmedDate = handover.confirmedAt ? " · " + handover.confirmedBy + " 确认于 "
      + new Date(handover.confirmedAt).toLocaleString() : "";
    el("revision").textContent = "交接单 v" + handover.version + " · 依据材料 v" + handover.materialVersion + confirmedDate;
    el("missing").replaceChildren();
    if (handover.stale) el("missing").append(makeElement("p", "材料已更新，请重新生成交接单。"));
    for (const field of handover.stale ? [] : handover.draft.missing) {
      el("missing").append(makeElement("p", field.question));
      for (const option of field.options) {
        const button = makeElement("button", option);
        button.type = "button";
        button.addEventListener("click", () => {
          form.elements.selectedCheckpoint.value = option;
          dirty = true;
          updateControls();
          el("save").focus();
        });
        el("missing").append(button);
      }
    }
    renderEntries(el("facts"), handover.draft.facts, "尚无可引用的实验事实。");
    renderEntries(el("suggestions"), handover.draft.suggestions, "暂未检索到适用说明。");
    renderNote("model-note", handover.draft.modelNote);
  }
  renderDiagnosis();
  updateControls();
}

const diagnosisLabels = { NEEDS_INFO: "证据不足", ISSUE_FOUND: "发现异常", NO_KNOWN_ISSUE: "未发现已知异常", STALE: "排查已过期" };

function renderDiagnosis() {
  const result = diagnosis?.result;
  showRelatedMemories(result);
  for (const id of ["diagnosis-report","diagnosis-runtime","diagnosis-terminate"]) el(id).hidden=!result;
  if (result) {
    el("diagnosis-report").href=experimentPath()+"/diagnoses/"+result.runId+"/report";
    el("diagnosis-terminate").hidden=!!diagnosis.confirmedAt || diagnosis.stale;
  }
  const status = el("diagnosis-status");
  status.hidden = !result;
  el("diagnosis-evidence").hidden = !result;
  el("diagnosis-resume").hidden = !result || result.status !== "NEEDS_INFO" || diagnosis.stale;
  el("diagnosis-confirm").hidden = !result || result.status === "NEEDS_INFO" || diagnosis.stale || !!diagnosis.confirmedAt;
  el("diagnosis-questions").replaceChildren();
  renderNote("diagnosis-note", result?.modelNote);
  const review = el("case-review");
  review.hidden = !result?.caseReview;
  review.textContent = result?.caseReview?.note ?? "";
  const matchedBox = el("matched-cases");
  const matched = result?.matchedCases ?? [];
  matchedBox.hidden = !matched.length;
  matchedBox.replaceChildren();
  if (matched.length) {
    matchedBox.append(makeElement("h3", "参考历史复盘记忆（仅限本人有权限记录）"));
    for (const item of matched) {
      const summary = "历史运行 " + item.runId.slice(0, 8) + " · 异常 " + (item.codes || []).join("/")
        + " · 复盘 " + item.verdict + (item.primary ? " · 原优先项 " + item.primary : "")
        + (item.remarks ? " · 备注：" + item.remarks : "");
      matchedBox.append(makeElement("p", summary));
    }
  }
  const feedback = el("diagnosis-feedback");
  const feedbackRun = diagnosis?.confirmedAt && result ? result.runId : "";
  showPublishedReview(session?.teamMemoryEnabled ? feedbackRun : "");
  feedback.hidden = !feedbackRun;
  if (feedback.dataset.run !== feedbackRun) {
    feedback.dataset.run = feedbackRun;
    feedback.open = false;
    el("feedback-verdict").value = "USEFUL";
    el("feedback-remarks").value = "";
  }
  renderDiagnosisTrace(result?.trace);
  renderDiagnosisHistory();
  el("diagnosis-message").textContent = result
    ? (diagnosis.stale ? "实验材料已更新，请基于最新材料开始新排查。" : result.message)
      + " · 排查 v" + result.revision + " · 材料 v" + result.materialVersion
      + (diagnosis.confirmedAt ? " · 已由 " + diagnosis.confirmedBy + " 确认" : "")
      + (result.retrievalMode !== "none" ? " · " + ({ keyword: "关键词检索", vector: "向量检索", hybrid: "混合检索" })[result.retrievalMode] : "")
    : "使用保存的实验材料，也可补充本轮排查专用的日志、退出码和产物。";
  if (!result) {
    el("diagnosis-kpis").hidden = true;
    return;
  }
  const retrievalNames = { none: "未检索", keyword: "关键词", vector: "Chroma 向量", hybrid: "Chroma 混合" };
  const kpiBox = el("diagnosis-kpis");
  kpiBox.replaceChildren();
  const kpis = [
    { label: "检出异常", value: String(result.findings.length) + " 项", sub: "已绑定原文行号", tone: result.findings.length ? "rose" : "emerald" },
    { label: "命中建议", value: String(result.suggestions.length) + " 条", sub: "Runbook 出处核验", tone: "indigo" },
    { label: "检索模式", value: retrievalNames[result.retrievalMode] || result.retrievalMode, sub: result.trace ? ("候选 " + result.trace.candidateCount + " 条") : "确定性链路", tone: "indigo" },
    { label: "排查状态", value: diagnosis.confirmedAt ? "已确认" : (diagnosis.stale ? "已过期" : (result.status === "NEEDS_INFO" ? "待补证" : "待确认")), sub: "排查 v" + result.revision + " · 材料 v" + result.materialVersion, tone: diagnosis.confirmedAt ? "emerald" : (diagnosis.stale || result.status === "NEEDS_INFO" ? "amber" : "indigo") },
  ];
  for (const item of kpis) {
    const tile = makeElement("div", "", "kpi-tile");
    tile.dataset.tone = item.tone;
    tile.append(makeElement("span", item.label, "kpi-label"), makeElement("strong", item.value, "kpi-value"), makeElement("span", item.sub, "kpi-sub"));
    kpiBox.append(tile);
  }
  kpiBox.hidden = false;
  status.dataset.status = diagnosis.stale ? "STALE" : result.status;
  status.textContent = diagnosisLabels[status.dataset.status];
  if (!diagnosis.stale) {
    for (const question of result.questions) el("diagnosis-questions").append(makeElement("p", question.question));
  }
  renderEntries(el("diagnosis-findings"), result.findings, "当前没有可确认的异常证据。");
  renderEntries(el("diagnosis-suggestions"), result.suggestions, "当前没有适用的排障资料。");
}

function appendMemory(list, entry, reason) {
  const item = makeElement("div", "", "entry");
  const link = makeElement("a", entry.source.name + " · 查看已确认排查与原始证据");
  link.href = entry.pageUrl;
  link.target = "_blank";
  link.rel = "noopener";
  if (reason) item.append(makeElement("small", "匹配依据 · " + reason));
  item.append(link, makeElement("p", entry.summary),
    makeElement("small", "确认人 " + entry.source.confirmedBy + " · 材料 v" + entry.source.materialVersion));
  list.append(item);
}

let relatedRequest = 0;
async function showRelatedMemories(result, refresh = false) {
  const panel = el("memory-related");
  const list = el("memory-matches");
  const eligible = session?.signedIn && session.teamMemoryEnabled && experiment && !diagnosis?.stale
    && result?.status === "ISSUE_FOUND" && result.findings?.length;
  const key = eligible ? [session.username, experiment.id, result.runId, result.revision].join("/") : "";
  if (!refresh && panel.dataset.key === key) return;
  const ticket = ++relatedRequest;
  if (panel.dataset.key !== key) el("memory-refine").reset();
  panel.dataset.key = key;
  panel.hidden = !eligible;
  list.replaceChildren();
  if (!eligible) return;
  const context = el("memory-context").value.trim();
  const suffix = context ? "?context=" + encodeURIComponent(context) : "";
  list.textContent = "正在查找有权查看的已确认案例…";
  try {
    const found = await request(experimentPath() + "/diagnoses/" + result.runId + "/related-memories" + suffix);
    if (ticket !== relatedRequest) return;
    if (found.revision !== result.revision || found.state === "SKIPPED") {
      panel.hidden = true;
      return;
    }
    list.replaceChildren();
    if (found.partial) list.append(makeElement("p", "本次仅检索了部分实验，未覆盖全部可见复盘。"));
    if (found.state === "NEEDS_CONTEXT")
      list.append(makeElement("p", "线索不足，请补充发生阶段或关键词，也可手动搜索。"));
    if (found.state === "EMPTY")
      list.append(makeElement("p", "未匹配到适用的团队复盘。"));
    for (const match of found.matches) appendMemory(list, match.entry, match.reason);
  } catch (error) {
    if (ticket === relatedRequest)
      list.textContent = error.message + " 可重新匹配，当前排查不受影响。";
  }
}

function showPublishedReview(run) {
  const panel = el("published-memory");
  if (panel.dataset.run === run) return;
  panel.dataset.run = run;
  panel.hidden = true;
  panel.replaceChildren();
  const form = el("memory-publish");
  form.reset();
  form.hidden = true;
  if (!run) return;
  request(experimentPath() + "/diagnoses/" + run + "/team-memory").then(entry => {
    if (panel.dataset.run !== run) return;
    if (entry.summary) {
      panel.append(makeElement("strong", "已发布的团队复盘"), makeElement("p", entry.summary));
      panel.hidden = false;
    } else {
      form.hidden = !ownsExperiment();
    }
  }).catch(error => {
    if (panel.dataset.run !== run) return;
    delete panel.dataset.run;
    panel.textContent = error.message;
    panel.hidden = false;
  });
}

function renderDiagnosisTrace(trace) {
  const panel = el("diagnosis-trace");
  const body = el("diagnosis-trace-body");
  panel.hidden = !trace;
  body.replaceChildren();
  if (!trace) {
    panel.open = false;
    return;
  }
  const modes = { none: "未检索", keyword: "关键词", vector: "向量", hybrid: "混合" };
  const sources = { attachment: "上传附件", submitted_log: "本轮补充日志", saved_log: "已登记日志", artifact_manifest: "产物清单" };
  const names = { inspect_evidence: "检查证据", retrieve_runbooks: "检索排障说明", summarize_evidence: "生成补充归纳", verify_references:"核验引用", review_complex_evidence: "复核排查顺序" };
  const outcomes = {
    completed: "完成", skipped: "跳过", no_candidates: "无适用候选",
    keyword_fallback: "降级为关键词", accepted: "归纳通过校验", no_valid_note: "未取得有效归纳",
    human_semantic_review_required:"来源已核验，结论仍需人工审核",
  };
  const request = makeElement("p", (trace.operation === "resume" ? "补充证据" : "开始排查") + " · 请求 ID ");
  request.append(makeElement("code", trace.requestId));
  body.append(request,
    makeElement("p", "计划检索 " + modes[trace.requestedRetrieval] + " · 实际 " + modes[trace.effectiveRetrieval]
      + " · " + trace.candidateCount + " 个候选 · " + trace.citationCount + " 条引用", "muted"),
    makeElement("p", "证据来源 " + (trace.evidenceSources.map(source => sources[source]).join("、") || "暂无"), "muted"));
  const stages = document.createElement("ul");
  for (const stage of trace.stages) {
    const li = document.createElement("li");
    li.append(
      makeElement("span", names[stage.name] ?? stage.name, "stage-name"),
      makeElement("span", outcomes[stage.outcome] ?? stage.outcome, "stage-outcome"),
      makeElement("span", stage.durationMs.toLocaleString(undefined, { maximumFractionDigits: 2 }) + " ms", "stage-ms")
    );
    stages.append(li);
  }
  body.append(stages);
}

async function refreshDiagnosis() {
  if (!experiment) return;
  await Promise.all([refreshDiagnosisView(), refreshDiagnosisHistory()]);
}

async function refreshDiagnosisView() {
  el("diagnosis-retry").hidden = true;
  try {
    diagnosis = await request(experimentPath() + "/diagnoses/" + (diagnosisSelection || "latest"));
  } catch (error) {
    if (error.code !== "diagnosis_not_found" && error.code !== "diagnosis_unavailable") throw error;
    diagnosis = null;
    renderDiagnosis();
    if (diagnosisSelection || error.code === "diagnosis_unavailable") {
      el("diagnosis-message").textContent = error.message + " 可在排查历史中选择其他记录。";
    }
    el("diagnosis-retry").hidden = !diagnosisSelection;
    return;
  }
  renderDiagnosis();
}

async function refreshDiagnosisHistory(pageNumber = diagnosisHistory?.page ?? 0) {
  diagnosisHistory = await request(experimentPath() + "/diagnoses?page=" + pageNumber);
  renderDiagnosisHistory();
}

function renderDiagnosisHistory() {
  const history = el("diagnosis-history");
  history.hidden = !diagnosisHistory || (!diagnosisHistory.items.length && diagnosisHistory.page === 0);
  const list = el("diagnosis-history-runs");
  list.replaceChildren();
  for (const run of diagnosisHistory?.items ?? []) {
    const button = makeElement("button", new Date(run.createdAt).toLocaleString(), "run");
    button.type = "button";
    button.setAttribute("aria-current", String(run.runId === (diagnosisSelection || diagnosis?.result.runId)));
    button.append(makeElement("span", "材料 v" + run.materialVersion
      + (run.stale ? " · 已过期" : "")
      + (run.confirmedBy ? " · 已由 " + run.confirmedBy + " 确认" : " · 未确认")));
    button.addEventListener("click", () => perform(async () => {
      diagnosisSelection = run.runId;
      rememberExperiment(experiment.id, diagnosisSelection);
      el("diagnosis-form").reset();
      await refreshDiagnosisView();
    }));
    list.append(button);
  }
}

function resetDiagnosis() {
  el("diagnosis-retry").hidden = true;
  diagnosis = null;
  showRelatedMemories(null);
  diagnosisHistory = null;
  diagnosisSelection = null;
  el("diagnosis-history").open = false;
  el("diagnosis-form").reset();
}

async function refreshDetails() {
  if (!experiment) return;
  const path = experimentPath();
  const [attachments, history, shares] = await Promise.all([
    request(path + "/attachments"), request(path + "/handover/history"),
    session.groupMode && ownsExperiment() ? request(path + "/shares") : [],
  ]);
  el("attachment-list").replaceChildren();
  for (const attachment of attachments) {
    const item = document.createElement("li");
    item.append(downloadLink(attachment.fileName, path + "/attachments/" + attachment.id),
      makeElement("span", (attachment.kind === "LOG" ? "日志" : "配置") + " · " + attachment.uploadedBy, "muted"));
    el("attachment-list").append(item);
  }
  el("history-list").replaceChildren();
  if (!history.length) el("history-list").append(makeElement("li", "暂无已确认版本。", "empty"));
  for (const entry of history) {
    const item = makeElement("li", "v" + entry.version + " · " + entry.confirmedBy + " · "
      + new Date(entry.confirmedAt).toLocaleString());
    const snapshotPath = path + "/handover/history/" + entry.version;
    const view = makeElement("button", "查看快照");
    view.type = "button";
    view.addEventListener("click", () => perform(async () => {
      const snapshot = await request(snapshotPath);
      el("archive-title").textContent = snapshot.materials.name + " · 交接单 v" + snapshot.handover.version;
      renderEntries(el("archive-facts"), snapshot.handover.draft.facts, "无记录。");
      renderEntries(el("archive-suggestions"), snapshot.handover.draft.suggestions, "无记录。");
      renderNote("archive-note", snapshot.handover.draft.modelNote);
      el("archive").hidden = false;
    }));
    item.append(view, downloadLink("导出 Markdown", snapshotPath + "/markdown"));
    el("history-list").append(item);
  }
  el("share-list").replaceChildren();
  for (const member of shares) {
    const item = makeElement("li", member);
    const remove = makeElement("button", "取消共享");
    remove.type = "button";
    remove.addEventListener("click", () => perform(async () => {
      await request(path + "/shares/" + encodeURIComponent(member), "DELETE");
      await refreshDetails();
    }));
    item.append(remove);
    el("share-list").append(item);
  }
}

async function refreshList(nextPage = page) {
  const listing = await request("/experiments?page=" + nextPage + "&size=" + pageSize);
  page = listing.page;
  total = listing.total;
  el("page").textContent = (page + 1) + " / " + Math.max(1, Math.ceil(total / pageSize));
  el("runs").replaceChildren();
  if (!listing.items.length) el("runs").append(makeElement("p", "还没有实验。", "empty"));
  for (const item of listing.items) {
    const button = makeElement("button", item.name, "run");
    button.type = "button";
    button.setAttribute("aria-current", String(item.id === experiment?.id));
    const status = item.handoverStale ? "STALE" : item.handoverStatus;
    button.append(makeElement("span", (labels[status] || "尚未生成交接单") + " · 材料 v" + item.materialVersion));
    button.addEventListener("click", () => {
      if (canNavigate()) perform(() => openExperiment(item.id));
    });
    el("runs").append(button);
  }
}

async function openExperiment(id, selectedRun = null) {
  const nextExperiment = await request("/experiments/" + id);
  let nextHandover;
  try {
    nextHandover = await request("/experiments/" + id + "/handover");
  } catch (error) {
    if (error.code !== "handover_not_found") throw error;
    nextHandover = null;
  }
  experiment = nextExperiment;
  handover = nextHandover;
  resetDiagnosis();
  diagnosisSelection = selectedRun;
  dirty = false;
  el("archive").hidden = true;
  el("upload-form").reset();
  el("share-form").reset();
  writeForm(experiment.materials);
  render();
  rememberExperiment(experiment.id, selectedRun);
  await Promise.all([refreshList(), refreshDetails(), refreshDiagnosis()]);
}

function rememberExperiment(id, selectedRun = null) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("experiment", id);
  else url.searchParams.delete("experiment");
  if (selectedRun) url.searchParams.set("diagnosis", selectedRun);
  else url.searchParams.delete("diagnosis");
  window.history.replaceState(null, "", url);
}

function canNavigate() {
  return !dirty || window.confirm("有未保存的材料。确定离开当前记录？");
}

form.addEventListener("input", () => {
  dirty = true;
  updateControls();
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    const materials = readForm();
    const wasNew = !experiment;
    if (wasNew) {
      experiment = await request("/experiments", "POST", materials);
      rememberExperiment(experiment.id);
    } else {
      experiment = await request("/experiments/" + experiment.id + "/materials", "PUT", {
        expectedMaterialVersion: experiment.materialVersion, materials,
      });
      if (handover) handover.stale = true;
    }
    dirty = false;
    render();
    await Promise.all([refreshList(wasNew ? 0 : page), refreshDetails(), refreshDiagnosis()]);
    showMessage("实验材料已保存。可以生成交接单。");
  });
});

el("generate").addEventListener("click", () => perform(async () => {
  handover = await request("/experiments/" + experiment.id + "/handover/generate", "POST");
  render();
  await refreshList();
  showMessage(handover.status === "NEEDS_INFO" ? "草稿已保存，请补充交接单标出的材料。" : "草稿已保存，请核对后确认。");
}));

el("confirm").addEventListener("click", () => perform(async () => {
  handover = await request("/experiments/" + experiment.id + "/handover/confirm", "POST", {
    expectedVersion: handover.version,
  });
  render();
  await Promise.all([refreshList(), refreshDetails()]);
  showMessage("交接单已确认并保存。");
}));

el("reopen").addEventListener("click", () => {
  if (!window.confirm("开启新一轮交接？已确认的版本会保留在历史中。")) return;
  perform(async () => {
    experiment = await request(experimentPath() + "/handover/reopen", "POST", { expectedVersion: handover.version });
    handover.stale = true;
    render();
    await Promise.all([refreshList(), refreshDetails(), refreshDiagnosis()]);
    showMessage("新一轮已开启，可以补充材料或生成交接单。");
  });
});

el("upload-form").addEventListener("submit", event => {
  event.preventDefault();
  const data = new FormData(event.currentTarget);
  perform(async () => {
    data.set("expectedMaterialVersion", experiment.materialVersion);
    experiment = await request(experimentPath() + "/attachments", "POST", data);
    if (handover) handover.stale = true;
    writeForm(experiment.materials);
    el("upload-form").reset();
    render();
    await Promise.all([refreshList(), refreshDetails(), refreshDiagnosis()]);
    showMessage("附件已保存，材料已更新。");
  });
});

el("share-form").addEventListener("submit", event => {
  event.preventDefault();
  perform(async () => {
    const share = el("share-form");
    await request(experimentPath() + "/shares", "POST", { username: share.elements.username.value.trim() });
    share.reset();
    await refreshDetails();
    showMessage("共享成员已添加。");
  });
});
el("archive-close").addEventListener("click", () => { el("archive").hidden = true; });

el("diagnosis-form").addEventListener("submit", event => {
  event.preventDefault();
  const fields = event.currentTarget.elements;
  const details = {};
  for (const name of ["logTail", "configSummary"]) {
    if (fields[name].value.trim()) details[name] = fields[name].value;
  }
  if (fields.exitCode.value) details.exitCode = Number(fields.exitCode.value);
  const paths = field => fields[field].value.split(/\r?\n/).map(value => value.trim()).filter(Boolean);
  const expected = paths("expectedArtifacts");
  if (expected.length) details.expectedArtifacts = expected;
  if (fields.checkedArtifacts.checked) details.observedArtifacts = paths("observedArtifacts");
  const resume = event.submitter === el("diagnosis-resume");
  perform(async () => {
    const path = experimentPath() + "/diagnoses";
    try {
      diagnosis = resume
        ? await request(path + "/" + diagnosis.result.runId + "/resume", "POST", { expectedRevision: diagnosis.result.revision, details })
        : await request(path, "POST", details);
    } catch (error) {
      if (!resume && error.runId) {
        diagnosisSelection = error.runId;
        rememberExperiment(experiment.id, diagnosisSelection);
        diagnosis = null;
        renderDiagnosis();
        el("diagnosis-retry").hidden = false;
        await refreshDiagnosisHistory(0);
      }
      throw error;
    }
    el("diagnosis-retry").hidden = true;
    if (!resume) {
      diagnosisSelection = null;
      rememberExperiment(experiment.id);
    }
    el("diagnosis-form").reset();
    renderDiagnosis();
    await refreshDiagnosisHistory(resume ? diagnosisHistory?.page ?? 0 : 0);
  });
});

el("diagnosis-feedback").addEventListener("toggle", () => {
  const panel = el("diagnosis-feedback");
  if (!panel.open || !panel.dataset.run) return;
  const run = panel.dataset.run;
  const path = experimentPath() + "/diagnoses/" + run + "/feedback";
  request(path).then(value => {
    if (panel.dataset.run !== run) return;
    el("feedback-verdict").value = value.verdict;
    el("feedback-remarks").value = value.remarks;
  }).catch(error => {
    if (error.status !== 404) showMessage(error.message, true);
  });
});
el("feedback-save").addEventListener("click", () => perform(async () => {
  const run = el("diagnosis-feedback").dataset.run;
  if (!run) return;
  await request(experimentPath() + "/diagnoses/" + run + "/feedback", "PUT", {
    verdict: el("feedback-verdict").value,
    remarks: el("feedback-remarks").value,
  });
  showMessage("已保存本次排查的个人复盘反馈。");
}));
el("diagnosis-runtime").addEventListener("click", () => perform(async () => {
  const runtime=await request(experimentPath()+"/diagnoses/"+diagnosis.result.runId+"/runtime");
  showMessage("执行状态 "+runtime.executionStatus+" · 工具调用 "+runtime.toolCalls+" / "+runtime.toolLimit+" · 已记录 "+runtime.events.length+" 个执行事件");
}));
el("diagnosis-terminate").addEventListener("click", () => perform(async () => {
  await request(experimentPath()+"/diagnoses/"+diagnosis.result.runId+"/terminate","POST");
  showMessage("已终止后续工具调用，原始材料与结果继续保留。正在远端执行的计算不会被强制取消。");
}));
el("diagnosis-confirm").addEventListener("click", () => perform(async () => {
  const result = diagnosis.result;
  diagnosis = await request(experimentPath() + "/diagnoses/" + result.runId + "/confirm", "POST",
    { expectedRevision: result.revision });
  renderDiagnosis();
  await refreshDiagnosisHistory();
  showMessage("排查证据和建议已确认保存。");
}));

el("diagnosis-retry").addEventListener("click", () => perform(async () => {
  diagnosis = await request(experimentPath() + "/diagnoses/" + diagnosisSelection + "/retry", "POST");
  el("diagnosis-retry").hidden = true;
  renderDiagnosis();
  await refreshDiagnosisHistory();
  showMessage("已读取或恢复原排查，排查 ID 保持不变。");
}));

el("diagnosis-previous").addEventListener("click", () => perform(() => refreshDiagnosisHistory(diagnosisHistory.page - 1)));
el("diagnosis-next").addEventListener("click", () => perform(() => refreshDiagnosisHistory(diagnosisHistory.page + 1)));
el("diagnosis-latest").addEventListener("click", () => perform(async () => {
  diagnosisSelection = null;
  rememberExperiment(experiment.id);
  el("diagnosis-form").reset();
  await Promise.all([refreshDiagnosisView(), refreshDiagnosisHistory(0)]);
}));

el("new").addEventListener("click", () => {
  if (!canNavigate()) return;
  perform(async () => {
    experiment = null;
    handover = null;
    resetDiagnosis();
    dirty = false;
    rememberExperiment(null);
    el("archive").hidden = true;
    writeForm(null);
    render();
    await refreshList(0);
    form.elements.name.focus();
  });
});
el("sample").addEventListener("click", () => {
  if (!canNavigate()) return;
  writeForm(sample);
  dirty = true;
  updateControls();
});
el("previous").addEventListener("click", () => perform(() => refreshList(page - 1)));
el("next").addEventListener("click", () => perform(() => refreshList(page + 1)));

async function loadSession() {
  session = await request("/session");
  showRelatedMemories(null);
  showPublishedReview("");
  el("memory-search").reset();
  el("team-memory").hidden = !session.signedIn || !session.teamMemoryEnabled;
  el("memory-results").replaceChildren();
  el("workspace").hidden = !session.signedIn;
  el("login-panel").hidden = session.signedIn;
  el("logout").hidden = !session.groupMode || !session.signedIn;
  el("account").textContent = session.groupMode && session.signedIn ? session.username : "实验工作台";
  if (!session.signedIn) return;
  const id = new URL(window.location.href).searchParams.get("experiment");
  if (!id) {
    await refreshList(0);
    return;
  }
  try {
    if (!/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(id)) {
      throw Object.assign(new Error("实验链接格式有误。"), { code: "experiment_not_found" });
    }
    const selected = new URL(window.location.href).searchParams.get("diagnosis");
    await openExperiment(id, selected && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(selected) ? selected : null);
  } catch (error) {
    if (error.code !== "experiment_not_found") throw error;
    rememberExperiment(null);
    await refreshList(0);
    showMessage(error.message, true);
  }
}

el("login-form").addEventListener("submit", async event => {
  event.preventDefault();
  const login = event.currentTarget;
  const button = login.querySelector("button");
  const error = el("login-error");
  button.disabled = true;
  error.hidden = true;
  try {
    const response = await fetch("/login", { method: "POST", headers: { [session.csrfHeader]: session.csrfToken },
      body: new URLSearchParams(new FormData(login)) });
    if (response.status !== 204) {
      await loadSession();
      throw new Error("登录失败，请检查账号和密码。");
    }
    login.reset();
    window.location.reload();
  } catch (failure) {
    error.textContent = failure.message;
    error.hidden = false;
  } finally {
    button.disabled = false;
  }
});

el("logout").addEventListener("click", () => perform(async () => {
  if (!canNavigate()) return;
  const response = await fetch("/logout", { method: "POST", headers: { [session.csrfHeader]: session.csrfToken } });
  if (response.status !== 204) throw new Error("退出失败，请刷新页面后重试。");
  window.location.reload();
}));

el("memory-publish").addEventListener("submit", event => {
  event.preventDefault();
  perform(async () => {
    await request(experimentPath() + "/diagnoses/" + diagnosis.result.runId + "/team-memory",
      "PUT", {summary: el("memory-summary").value.trim()});
    delete el("published-memory").dataset.run;
    renderDiagnosis();
    showMessage("复盘已发布，有权查看本实验的成员和 Agent 可以检索。");
  });
});

el("memory-refine").addEventListener("submit", event => {
  event.preventDefault();
  showRelatedMemories(diagnosis?.result, true);
});

el("memory-similar").addEventListener("click", () => {
  const panel = el("team-memory");
  panel.open = true;
  el("memory-query").value = el("memory-context").value.trim();
  el("memory-results").replaceChildren();
  panel.scrollIntoView({block: "start"});
  el("memory-query").focus();
});

el("memory-search").addEventListener("submit", event => {
  event.preventDefault();
  perform(async () => {
    const list = el("memory-results");
    list.replaceChildren();
    const account = session;
    let partial = false;
    const entries = await request("/team-memory?q=" + encodeURIComponent(el("memory-query").value.trim()),
      "GET", undefined, headers => { partial = headers.get("X-Search-Partial") === "true"; });
    if (session !== account) return;
    if (partial) list.append(makeElement("p", "部分实验未完成检索，请稍后重试。"));
    if (!entries.length && !partial) list.append(makeElement("p", "没有找到当前账号可查看的相关复盘。"));
    for (const entry of entries) appendMemory(list, entry);
  });
});

render();
loadSession().catch(error => {
  el("workspace").hidden = false;
  showMessage(error.message, true);
});
