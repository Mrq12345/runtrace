<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  diagnosis: Object,
  history: Object,
  busy: Boolean,
})
const emit = defineEmits(['select-run', 'save-feedback'])

const verdict = ref('USEFUL')
const remarks = ref('')

const trace = computed(() => props.diagnosis?.result?.trace ?? null)
const stageNames = {
  inspect_evidence: '检查日志与产物证据',
  retrieve_runbooks: 'Chroma Runbook 混合检索',
  summarize_evidence: '可选模型归纳摘要',
  verify_references: '引用出处与行号核验',
  review_complex_evidence: '并行双角色优先项复核',
}
const outcomes = {
  completed: '完成',
  skipped: '跳过',
  no_candidates: '无适用候选',
  keyword_fallback: '降级关键词',
  accepted: '通过校验',
  no_valid_note: '未启用',
  human_semantic_review_required: '待人工审核',
  agreement: '达成一致',
  disagreement: '分歧降级',
  single_vote: '单角色完成',
}
const modeNames = { none: '未检索', keyword: '关键词', vector: 'Chroma 向量', hybrid: 'Chroma 混合' }
const srcNames = { attachment: '上传附件', submitted_log: '补充日志', saved_log: '已登记日志', artifact_manifest: '产物清单' }
const barColors = ['#4f46e5', '#0ea5e9', '#6366f1', '#059669', '#8b5cf6']

const waterfallRows = computed(() => {
  const stages = trace.value?.stages ?? []
  const total = Math.max(0.01, stages.reduce((s, r) => s + Number(r.durationMs || 0), 0))
  let cursor = 0
  return stages.map((st, idx) => {
    const dur = Number(st.durationMs || 0)
    const widthPct = Math.max(2.5, (dur / total) * 100)
    const offsetPct = Math.min(97.5, (cursor / total) * 100)
    cursor += dur
    return {
      ...st,
      title: stageNames[st.name] || st.name,
      outcomeText: outcomes[st.outcome] || st.outcome,
      offsetPct: offsetPct.toFixed(1),
      widthPct: Math.min(100 - offsetPct, widthPct).toFixed(1),
      sharePct: ((dur / total) * 100).toFixed(1),
      color: st.outcome === 'skipped' ? '#cbd5e1' : barColors[idx % barColors.length],
    }
  })
})

const totalMs = computed(() =>
  (trace.value?.stages ?? []).reduce((s, r) => s + Number(r.durationMs || 0), 0).toFixed(2)
)
</script>

<template>
  <div id="diagnosis-trace" class="trace-wrap">
    <!-- Dark Observability Telemetry Header -->
    <section class="tele-header">
      <div class="tele-top">
        <div>
          <span class="tele-eyebrow">OBSERVABILITY TRACE · REQUEST TELEMETRY</span>
          <h2>{{ trace ? '诊断执行瀑布图' : '暂无排查链路记录' }}</h2>
        </div>
        <span v-if="trace" class="tele-total">{{ totalMs }} ms</span>
      </div>
      <div v-if="trace" class="tele-meta">
        <div class="tm-item"><span>Request ID</span><code class="mono">{{ trace.requestId }}</code></div>
        <div class="tm-item"><span>操作类型</span><strong>{{ trace.operation === 'resume' ? '补证恢复 (Command)' : '初始排查 (Start)' }}</strong></div>
        <div class="tm-item"><span>检索路径</span><strong>{{ modeNames[trace.requestedRetrieval] }} → {{ modeNames[trace.effectiveRetrieval] }}</strong></div>
        <div class="tm-item"><span>候选 / 引用</span><strong>{{ trace.candidateCount }} / {{ trace.citationCount }}</strong></div>
      </div>
    </section>

    <!-- Proportional Waterfall Gantt Chart -->
    <section v-if="trace" class="card card-pad">
      <div class="wf-head">
        <h3>各阶段耗时瀑布图（按执行顺序与占比缩放）</h3>
        <span class="wf-scale mono">0 ms ─────────── {{ totalMs }} ms</span>
      </div>
      <div class="wf-list">
        <div v-for="(row, i) in waterfallRows" :key="i" class="wf-row">
          <div class="wf-label">
            <strong>{{ row.title }}</strong>
            <span class="pill pill-no-dot" :class="row.outcome === 'skipped' ? '' : (row.outcome === 'keyword_fallback' ? 'pill-amber' : 'pill-indigo')">{{ row.outcomeText }}</span>
          </div>
          <div class="wf-track">
            <div class="wf-bar" :style="{ left: row.offsetPct + '%', width: row.widthPct + '%', background: row.color }"></div>
          </div>
          <div class="wf-time mono">
            <strong>{{ Number(row.durationMs).toFixed(2) }} ms</strong>
            <span>{{ row.sharePct }}%</span>
          </div>
        </div>
      </div>
    </section>

    <!-- Bottom 2-Column Split: History Timeline + Provenance / Feedback -->
    <div class="trace-split">
      <section class="card card-pad">
        <h3>排查历史运行时间线</h3>
        <div v-if="history?.items?.length" class="hist-list">
          <button
            v-for="run in history.items"
            :key="run.runId"
            class="hist-item"
            :class="{ active: run.runId === diagnosis?.result?.runId }"
            @click="emit('select-run', run.runId)"
          >
            <div class="hist-dot"></div>
            <div class="hist-body">
              <div class="hist-row">
                <strong class="mono">#{{ run.runId.slice(0, 8) }}</strong>
                <span class="pill" :class="run.confirmedBy ? 'pill-emerald' : (run.stale ? 'pill-amber' : 'pill-indigo')">
                  {{ run.confirmedBy ? '已确认' : (run.stale ? '已过期' : '未确认') }}
                </span>
              </div>
              <span>材料 v{{ run.materialVersion }} · {{ new Date(run.createdAt).toLocaleString() }}</span>
            </div>
          </button>
        </div>
        <p v-else class="empty-txt">当前实验暂无历史排查记录。</p>
      </section>

      <section class="card card-pad">
        <h3>证据来源与复盘反馈</h3>
        <div v-if="trace" class="src-chips">
          <span v-for="s in trace.evidenceSources" :key="s" class="pill pill-sky">{{ srcNames[s] || s }}</span>
          <span v-if="!trace.evidenceSources?.length" class="empty-txt">无外部证据源</span>
        </div>

        <div class="ledger-note">
          <strong>SQLite Harness 持久账本</strong>
          <p>工具白名单、调用预算、参数指纹缓存与引用行级核验均独立持久化至运行账本，跨重启保持幂等边界。</p>
        </div>

        <div v-if="diagnosis?.confirmedAt" class="fb-box">
          <h4>提交复盘评估（用于个人案例召回）</h4>
          <label class="field">
            判断结果
            <select v-model="verdict">
              <option value="USEFUL">排查顺序有帮助</option>
              <option value="WRONG_PRIORITY">排查优先项不正确</option>
              <option value="INSUFFICIENT_EVIDENCE">证据不足</option>
            </select>
          </label>
          <label class="field">
            备注说明
            <textarea v-model="remarks" rows="2" maxlength="400" placeholder="记录本次真实根因与优先排查经验…"></textarea>
          </label>
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="emit('save-feedback', { verdict, remarks })">保存复盘反馈</button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.trace-wrap { display: grid; gap: 16px; }
.tele-header {
  background: linear-gradient(120deg, #0b1120 0%, #16223a 100%);
  color: #f8fafc;
  border-radius: 14px;
  padding: 20px 24px;
  display: grid;
  gap: 16px;
  box-shadow: var(--shadow-md);
}
.tele-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
.tele-eyebrow { font-family: var(--font-mono); font-size: 11px; color: #818cf8; letter-spacing: 0.08em; font-weight: 600; }
.tele-header h2 { font-size: 20px; margin-top: 4px; }
.tele-total { font-family: var(--font-mono); font-size: 24px; font-weight: 700; color: #38bdf8; }
.tele-meta { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; padding-top: 14px; border-top: 1px solid rgba(148,163,184,0.2); }
.tm-item { display: grid; gap: 4px; }
.tm-item span { font-size: 11px; color: #94a3b8; }
.tm-item strong { font-size: 13px; color: #f1f5f9; }
.tm-item code { font-size: 11.5px; color: #a5b4fc; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.wf-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 14px; }
.wf-head h3 { font-size: 14px; font-weight: 700; }
.wf-scale { font-size: 11.5px; color: var(--muted); }
.wf-list { display: grid; gap: 11px; }
.wf-row { display: grid; grid-template-columns: 270px minmax(0, 1fr) 128px; gap: 14px; align-items: center; }
.wf-label { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.wf-label strong { font-size: 12.5px; color: var(--ink); }
.wf-track { position: relative; height: 18px; border-radius: 6px; background: #eef2f7; overflow: hidden; }
.wf-bar { position: absolute; top: 3px; bottom: 3px; border-radius: 4px; transition: width 0.3s ease; }
.wf-time { display: flex; align-items: baseline; justify-content: flex-end; gap: 8px; font-size: 12px; }
.wf-time strong { color: var(--ink); }
.wf-time span { color: var(--muted); font-size: 11px; min-width: 38px; text-align: right; }

.trace-split { display: grid; grid-template-columns: 0.95fr 1.05fr; gap: 16px; align-items: start; }
.trace-split h3 { font-size: 14px; font-weight: 700; margin-bottom: 12px; padding-bottom: 8px; border-bottom: 1px solid var(--line); }

.hist-list { display: grid; gap: 8px; position: relative; }
.hist-item {
  display: flex; align-items: center; gap: 11px; width: 100%; text-align: left;
  padding: 10px 12px; border-radius: 10px; border: 1px solid var(--line);
  background: var(--surface-2); cursor: pointer;
}
.hist-item.active { background: var(--brand-soft); border-color: var(--brand-border); }
.hist-dot { width: 9px; height: 9px; border-radius: 999px; background: var(--brand); flex-shrink: 0; }
.hist-body { display: grid; gap: 3px; width: 100%; font-size: 12px; color: var(--muted); }
.hist-row { display: flex; align-items: center; justify-content: space-between; }
.hist-row strong { color: var(--ink); font-size: 12.5px; }

.src-chips { display: flex; gap: 8px; flex-wrap: wrap; margin-bottom: 14px; }
.ledger-note {
  background: #f8faff; border: 1px solid #dbeafe; border-radius: 10px; padding: 12px 14px; margin-bottom: 14px;
}
.ledger-note strong { font-size: 12.5px; color: #1e3a8a; }
.ledger-note p { font-size: 12px; color: var(--ink-2); margin-top: 4px; line-height: 1.5; }
.fb-box { display: grid; gap: 10px; padding-top: 12px; border-top: 1px solid var(--line); }
.fb-box h4 { font-size: 13px; color: var(--ink); }
.empty-txt { font-size: 13px; color: var(--muted); }
</style>
