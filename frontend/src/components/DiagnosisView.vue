<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  experiment: Object,
  diagnosis: Object,
  busy: Boolean,
})
const emit = defineEmits(['start-diagnosis', 'resume-diagnosis', 'confirm-diagnosis', 'retry-diagnosis', 'terminate-diagnosis', 'open-trace'])

const showForm = ref(false)
const diagForm = ref({
  exitCode: '',
  configSummary: '',
  logTail: '',
  expectedArtifacts: '',
  observedArtifacts: '',
  checkedArtifacts: false,
})

const result = computed(() => props.diagnosis?.result ?? null)
const stale = computed(() => !!props.diagnosis?.stale)
const statusLabelMap = { NEEDS_INFO: '证据不足', ISSUE_FOUND: '发现异常', NO_KNOWN_ISSUE: '未发现已知异常', STALE: '排查已过期' }
const retrievalLabelMap = { none: '未检索', keyword: '关键词', vector: 'Chroma 向量', hybrid: 'Chroma 混合' }

const badgeTone = computed(() => {
  if (!result.value) return ''
  if (stale.value || result.value.status === 'NEEDS_INFO') return 'pill-amber'
  if (result.value.status === 'ISSUE_FOUND') return 'pill-rose'
  return 'pill-emerald'
})

const pipelineSteps = computed(() => {
  const stages = result.value?.trace?.stages ?? []
  const byName = Object.fromEntries(stages.map(s => [s.name, s]))
  const done = (n) => byName[n] && byName[n].outcome !== 'skipped'
  return [
    { key: 'inspect', label: '日志取证', sub: result.value ? `${result.value.findings.length} 项异常` : '待运行', state: byName.inspect_evidence ? 'done' : 'idle' },
    { key: 'retrieve', label: 'Chroma 检索', sub: result.value ? (retrievalLabelMap[result.value.retrievalMode] || '已跳过') : '待运行', state: done('retrieve_runbooks') ? 'done' : (byName.retrieve_runbooks ? 'skip' : 'idle') },
    { key: 'review', label: '双角色复核', sub: result.value?.caseReview ? (result.value.caseReview.reason === 'agreement' ? '达成一致' : (result.value.caseReview.reason === 'disagreement' ? '分歧降级' : '已复核')) : '单异常旁路', state: result.value?.caseReview ? 'done' : (result.value ? 'skip' : 'idle') },
    { key: 'verify', label: '引用核验', sub: byName.verify_references ? '行级出处已验' : '待运行', state: byName.verify_references ? 'done' : 'idle' },
    { key: 'confirm', label: '人工确认', sub: props.diagnosis?.confirmedAt ? `${props.diagnosis.confirmedBy} 已确认` : (result.value ? '待确认' : '—'), state: props.diagnosis?.confirmedAt ? 'done' : (result.value ? 'active' : 'idle') },
  ]
})

function buildDetails() {
  const d = {}
  if (diagForm.value.exitCode !== '') d.exitCode = Number(diagForm.value.exitCode)
  if (diagForm.value.configSummary.trim()) d.configSummary = diagForm.value.configSummary.trim()
  if (diagForm.value.logTail.trim()) d.logTail = diagForm.value.logTail
  const exp = diagForm.value.expectedArtifacts.split(/\r?\n/).map(s => s.trim()).filter(Boolean)
  if (exp.length) d.expectedArtifacts = exp
  const obs = diagForm.value.observedArtifacts.split(/\r?\n/).map(s => s.trim()).filter(Boolean)
  if (obs.length || diagForm.value.checkedArtifacts) d.observedArtifacts = obs
  return d
}

function submitStart() {
  emit('start-diagnosis', buildDetails())
  showForm.value = false
}
function submitResume() {
  emit('resume-diagnosis', buildDetails())
  showForm.value = false
}

const reportUrl = computed(() =>
  props.experiment && result.value
    ? `/api/experiments/${props.experiment.id}/diagnoses/${result.value.runId}/report`
    : '#'
)
</script>

<template>
  <div id="diagnostics" class="diag-wrap">
    <!-- 5-Stage Visual Pipeline Stepper -->
    <section class="card stepper-card">
      <div class="stepper">
        <template v-for="(step, idx) in pipelineSteps" :key="step.key">
          <div class="step" :class="step.state">
            <div class="step-dot">
              <svg v-if="step.state === 'done'" width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3"><polyline points="20 6 9 17 4 12"/></svg>
              <span v-else>{{ idx + 1 }}</span>
            </div>
            <div class="step-meta">
              <strong>{{ step.label }}</strong>
              <span>{{ step.sub }}</span>
            </div>
          </div>
          <div v-if="idx < pipelineSteps.length - 1" class="step-line" :class="{ filled: step.state === 'done' }"></div>
        </template>
      </div>
    </section>

    <!-- KPI Row -->
    <section v-if="result" id="diagnosis-kpis" class="kpi-row">
      <div class="kpi-tile" :class="result.findings.length ? 'tone-rose' : 'tone-emerald'">
        <div class="kpi-head">检出异常 <span class="pill" :class="badgeTone">{{ statusLabelMap[stale ? 'STALE' : result.status] }}</span></div>
        <div class="kpi-big">{{ result.findings.length }} <span>项</span></div>
        <div class="kpi-sub">全部绑定原始行号或清单字段</div>
      </div>
      <div class="kpi-tile tone-indigo">
        <div class="kpi-head">命中排障建议</div>
        <div class="kpi-big">{{ result.suggestions.length }} <span>条</span></div>
        <div class="kpi-sub">Markdown Runbook 原文核验</div>
      </div>
      <div class="kpi-tile tone-sky">
        <div class="kpi-head">实际检索模式</div>
        <div class="kpi-big kpi-text">{{ retrievalLabelMap[result.retrievalMode] || result.retrievalMode }}</div>
        <div class="kpi-sub">候选 {{ result.trace?.candidateCount ?? 0 }} · 引用 {{ result.trace?.citationCount ?? 0 }}</div>
      </div>
      <div class="kpi-tile" :class="diagnosis?.confirmedAt ? 'tone-emerald' : 'tone-amber'">
        <div class="kpi-head">版本与确认状态</div>
        <div class="kpi-big kpi-text">{{ diagnosis?.confirmedAt ? '已确认快照' : (stale ? '已过期' : (result.status === 'NEEDS_INFO' ? '待补证' : '待人工确认')) }}</div>
        <div class="kpi-sub">排查 v{{ result.revision }} · 材料 v{{ result.materialVersion }}</div>
      </div>
    </section>

    <!-- Dual-Role Consensus Verdict Banner -->
    <section v-if="result?.caseReview" id="case-review" class="verdict-banner" :class="result.caseReview.reason">
      <div class="verdict-left">
        <div class="verdict-icon">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
        </div>
        <div>
          <div class="verdict-title">
            <strong>优先排查复核结论：</strong>
            <span class="pill" :class="result.caseReview.primary === 'UNDETERMINED' ? 'pill-amber' : 'pill-indigo'">
              {{ result.caseReview.primary === 'UNDETERMINED' ? '待人工判定 (UNDETERMINED)' : result.caseReview.primary }}
            </span>
            <span class="verdict-mode">{{ result.caseReview.mode === 'multi' ? '并行双角色互判' : result.caseReview.mode }}</span>
          </div>
          <p>{{ result.caseReview.note }}</p>
        </div>
      </div>
      <div v-if="result.caseReview.votes?.length" class="vote-chips">
        <div v-for="v in result.caseReview.votes" :key="v.role" class="vote-chip">
          <span class="vote-role">{{ v.role === 'analyst' ? 'Analyst' : (v.role === 'reviewer' ? 'Reviewer' : v.role) }}</span>
          <strong class="mono">{{ v.primary || 'INVALID' }}</strong>
          <span v-if="v.tokens?.total_tokens" class="vote-tok">{{ v.tokens.total_tokens }} tok</span>
        </div>
      </div>
    </section>

    <!-- Missing Info Prompt -->
    <div v-if="result?.questions?.length && !stale" id="diagnosis-questions" class="warn-box">
      <strong>需要补充以下证据后继续同一运行：</strong>
      <p v-for="(q, i) in result.questions" :key="i">• {{ q.question }}</p>
    </div>

    <!-- Evidence & Runbooks Split -->
    <div v-if="result" id="diagnosis-evidence" class="evidence-grid">
      <!-- Left: Findings with IDE dark code viewer -->
      <div class="card card-pad">
        <div class="col-head">
          <h3><span class="dot-rose"></span>有证据的异常发现</h3>
          <span class="count-chip">{{ result.findings.length }}</span>
        </div>
        <div id="diagnosis-findings" class="stack">
          <article v-for="(f, i) in result.findings" :key="i" class="finding-card">
            <div class="finding-top">
              <span class="code-tag">{{ f.code }}</span>
              <span class="loc-chip mono">{{ f.evidence.locator }}</span>
            </div>
            <p class="finding-text">{{ f.text }}</p>
            <div class="terminal-box">
              <div class="term-bar">
                <span class="term-dots"><i></i><i></i><i></i></span>
                <span class="mono term-src">{{ f.evidence.source }}</span>
              </div>
              <pre class="term-pre"><code>{{ f.evidence.excerpt }}</code></pre>
            </div>
          </article>
          <p v-if="!result.findings.length" class="empty-tip">当前未检出已知异常证据。</p>
        </div>
      </div>

      <!-- Right: Runbook Suggestions -->
      <div class="card card-pad">
        <div class="col-head">
          <h3><span class="dot-indigo"></span>Runbook 排查建议与出处</h3>
          <span class="count-chip">{{ result.suggestions.length }}</span>
        </div>
        <div id="diagnosis-suggestions" class="stack">
          <article v-for="(s, i) in result.suggestions" :key="i" class="runbook-card">
            <div class="rb-head">
              <span class="rb-src mono">{{ s.evidence.source }}</span>
              <span class="rb-loc">{{ s.evidence.locator }}</span>
            </div>
            <p class="rb-text">{{ s.text }}</p>
          </article>
          <p v-if="!result.suggestions.length" class="empty-tip">当前无适用排查资料。</p>
        </div>
      </div>
    </div>

    <!-- Empty state before first diagnosis -->
    <div v-else class="card card-pad empty-hero">
      <p>当前实验尚未执行异常排查，点击下方「发起新排查」自动定位日志证据与 Runbook 建议。</p>
    </div>

    <!-- Action Toolbar -->
    <div class="card toolbar-card">
      <div class="toolbar-left">
        <button id="diagnosis-start" class="btn btn-primary" :disabled="busy" @click="showForm = !showForm">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
          {{ showForm ? '收起输入面板' : '发起新排查 / 补充证据' }}
        </button>
        <button v-if="result && result.status === 'NEEDS_INFO' && !stale" id="diagnosis-resume" class="btn btn-soft" :disabled="busy" @click="submitResume">
          提交证据并恢复
        </button>
        <button v-if="result && result.status !== 'NEEDS_INFO' && !stale && !diagnosis?.confirmedAt" id="diagnosis-confirm" class="btn btn-emerald" :disabled="busy" @click="emit('confirm-diagnosis')">
          确认并保存排查
        </button>
        <button v-if="result" class="btn" @click="emit('open-trace')">查看链路瀑布图</button>
        <a v-if="result" id="diagnosis-report" class="btn btn-soft" :href="reportUrl" download="diagnosis-report.md">导出 Markdown 报告</a>
      </div>
      <div class="toolbar-right">
        <button v-if="!result && experiment" id="diagnosis-retry" class="btn" :disabled="busy" @click="emit('retry-diagnosis')">重试原排查</button>
        <button v-if="result && !diagnosis?.confirmedAt && !stale" id="diagnosis-terminate" class="btn btn-danger-soft btn-sm" :disabled="busy" @click="emit('terminate-diagnosis')">终止执行</button>
      </div>
    </div>

    <!-- Collapsible Diagnosis Input Drawer -->
    <section v-if="showForm" id="diagnosis-form" class="card card-pad">
      <h3 style="margin-bottom:12px">本轮排查输入（留空则沿用已登记材料）</h3>
      <div class="form-grid">
        <label class="field">退出码<input v-model="diagForm.exitCode" name="exitCode" type="number" placeholder="例如 1" /></label>
        <label class="field">配置摘要<input v-model="diagForm.configSummary" name="configSummary" placeholder="batch_size=16, amp=fp16" /></label>
        <label class="field span-2">补充日志尾部<textarea v-model="diagForm.logTail" name="logTail" class="mono" rows="4" placeholder="粘贴关键报错日志…"></textarea></label>
        <label class="field">预期产物（每行一个）<textarea v-model="diagForm.expectedArtifacts" name="expectedArtifacts" rows="2" placeholder="outputs/final.pt"></textarea></label>
        <label class="field">实际产物（每行一个）<textarea v-model="diagForm.observedArtifacts" name="observedArtifacts" rows="2" placeholder="outputs/metrics.json"></textarea></label>
      </div>
      <label class="check-row"><input v-model="diagForm.checkedArtifacts" type="checkbox" /> 我已核查实际产物清单（留空表示确认无产物）</label>
      <div style="display:flex;gap:10px;margin-top:12px">
        <button class="btn btn-primary" :disabled="busy" @click="submitStart">开始执行排查</button>
        <button class="btn" @click="showForm = false">取消</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.diag-wrap { display: grid; gap: 16px; }
.stepper-card { padding: 16px 22px; }
.stepper { display: flex; align-items: center; gap: 0; overflow-x: auto; }
.step { display: flex; align-items: center; gap: 10px; flex-shrink: 0; }
.step-dot {
  width: 26px; height: 26px; border-radius: 999px;
  display: grid; place-items: center;
  font-size: 12px; font-weight: 700;
  background: #f1f5f9; color: #64748b; border: 1.5px solid #cbd5e1;
}
.step.done .step-dot { background: var(--emerald); color: #fff; border-color: var(--emerald); }
.step.active .step-dot { background: var(--brand); color: #fff; border-color: var(--brand); box-shadow: 0 0 0 4px rgba(79,70,229,0.18); }
.step.skip .step-dot { background: #f8fafc; color: #94a3b8; border-style: dashed; }
.step-meta { display: grid; line-height: 1.25; }
.step-meta strong { font-size: 12.5px; color: var(--ink); }
.step-meta span { font-size: 11px; color: var(--muted); }
.step-line { flex: 1; min-width: 24px; height: 2px; background: #e2e8f0; margin: 0 12px; border-radius: 99px; }
.step-line.filled { background: var(--emerald); }

.kpi-row { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; }
.kpi-tile {
  background: #fff; border: 1px solid var(--line); border-radius: 13px;
  padding: 15px 17px; box-shadow: var(--shadow-md);
  display: grid; gap: 4px; border-top: 3px solid var(--brand);
}
.tone-rose { border-top-color: var(--rose); }
.tone-emerald { border-top-color: var(--emerald); }
.tone-amber { border-top-color: var(--amber); }
.tone-sky { border-top-color: var(--sky); }
.tone-indigo { border-top-color: var(--brand); }
.kpi-head { display: flex; align-items: center; justify-content: space-between; font-size: 12px; font-weight: 600; color: var(--muted); gap: 6px; }
.kpi-big { font-size: 26px; font-weight: 800; letter-spacing: -0.02em; font-variant-numeric: tabular-nums; color: var(--ink); line-height: 1.2; }
.kpi-big span { font-size: 13px; font-weight: 600; color: var(--muted); }
.kpi-text { font-size: 19px; padding-top: 4px; }
.kpi-sub { font-size: 11.5px; color: var(--muted); }

/* Dual Role Banner */
.verdict-banner {
  display: flex; align-items: center; justify-content: space-between; gap: 18px; flex-wrap: wrap;
  padding: 14px 18px; border-radius: 13px;
  background: linear-gradient(90deg, #eef2ff 0%, #f5f7ff 100%);
  border: 1px solid var(--brand-border);
  box-shadow: var(--shadow-sm);
}
.verdict-banner.disagreement {
  background: linear-gradient(90deg, #fffbeb 0%, #fefce8 100%);
  border-color: var(--amber-border);
}
.verdict-left { display: flex; align-items: center; gap: 13px; min-width: 0; }
.verdict-icon {
  width: 38px; height: 38px; border-radius: 10px; flex-shrink: 0;
  display: grid; place-items: center;
  background: var(--brand); color: #fff;
}
.verdict-banner.disagreement .verdict-icon { background: var(--amber); }
.verdict-title { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; font-size: 13.5px; }
.verdict-mode { font-size: 11.5px; color: #4338ca; background: #fff; border: 1px solid var(--brand-border); border-radius: 6px; padding: 1px 7px; font-weight: 600; }
.verdict-left p { margin-top: 3px; font-size: 12.5px; color: var(--ink-2); }
.vote-chips { display: flex; gap: 8px; flex-wrap: wrap; }
.vote-chip {
  display: grid; gap: 1px; background: #fff; border: 1px solid var(--brand-border);
  border-radius: 9px; padding: 6px 11px; min-width: 105px;
}
.vote-role { font-size: 10.5px; font-weight: 700; text-transform: uppercase; color: var(--muted); letter-spacing: 0.05em; }
.vote-chip strong { font-size: 12.5px; color: #312e81; }
.vote-tok { font-size: 10.5px; color: var(--muted); font-family: var(--font-mono); }

.warn-box {
  background: var(--amber-soft); border: 1px solid var(--amber-border);
  color: var(--amber-ink); border-radius: 12px; padding: 12px 16px; font-size: 13px;
}
.warn-box p { margin-top: 4px; }

.evidence-grid { display: grid; grid-template-columns: 1.08fr 0.92fr; gap: 16px; align-items: start; }
.col-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; padding-bottom: 10px; border-bottom: 1px solid var(--line); }
.col-head h3 { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 700; color: var(--ink); }
.dot-rose { width: 8px; height: 8px; border-radius: 999px; background: var(--rose); }
.dot-indigo { width: 8px; height: 8px; border-radius: 999px; background: var(--brand); }
.count-chip { font-size: 11.5px; font-weight: 700; background: var(--surface-2); border: 1px solid var(--line); border-radius: 999px; padding: 2px 9px; color: var(--ink-2); }
.stack { display: grid; gap: 12px; }

.finding-card {
  border: 1px solid var(--rose-border); border-left: 3.5px solid var(--rose);
  border-radius: 11px; padding: 12px 13px; background: #fffafb; display: grid; gap: 8px;
}
.finding-top { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.code-tag { font-family: var(--font-mono); font-size: 11.5px; font-weight: 700; color: var(--rose-ink); background: var(--rose-soft); border: 1px solid var(--rose-border); padding: 2px 8px; border-radius: 6px; }
.loc-chip { font-size: 11px; color: var(--muted); background: #fff; border: 1px solid var(--line); padding: 2px 7px; border-radius: 6px; max-width: 100%; overflow-wrap: anywhere; }
.finding-text { font-size: 13px; font-weight: 600; color: var(--ink); }

.terminal-box { border-radius: 9px; overflow: hidden; border: 1px solid #1e293b; background: #0f172a; }
.term-bar { display: flex; align-items: center; gap: 8px; padding: 5px 10px; background: #1e293b; border-bottom: 1px solid #334155; }
.term-dots { display: inline-flex; gap: 4px; }
.term-dots i { width: 7px; height: 7px; border-radius: 999px; background: #475569; }
.term-dots i:first-child { background: #fb7185; }
.term-dots i:nth-child(2) { background: #fbbf24; }
.term-dots i:nth-child(3) { background: #34d399; }
.term-src { font-size: 10.5px; color: #94a3b8; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.term-pre { margin: 0; padding: 9px 11px; font-family: var(--font-mono); font-size: 11.5px; line-height: 1.5; color: #e2e8f0; white-space: pre-wrap; overflow-wrap: anywhere; }

.runbook-card {
  border: 1px solid var(--line); border-left: 3.5px solid var(--brand);
  border-radius: 11px; padding: 12px 14px; background: #f9faff; display: grid; gap: 7px;
}
.rb-head { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.rb-src { font-size: 11px; font-weight: 600; color: #3730a3; background: var(--brand-soft); border: 1px solid var(--brand-border); padding: 2px 7px; border-radius: 6px; }
.rb-loc { font-size: 11.5px; font-weight: 600; color: var(--muted); }
.rb-text { font-size: 13px; color: var(--ink-2); line-height: 1.58; }

.empty-hero { text-align: center; color: var(--muted); padding: 38px 20px; }
.empty-tip { font-size: 13px; color: var(--muted); }
.toolbar-card { padding: 13px 16px; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.toolbar-left, .toolbar-right { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.check-row { display: flex; align-items: center; gap: 8px; margin-top: 12px; font-size: 13px; color: var(--ink-2); }
</style>
