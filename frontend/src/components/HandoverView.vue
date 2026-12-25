<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  experiment: Object,
  handover: Object,
  attachments: Array,
  history: Array,
  shares: Array,
  groupMode: Boolean,
  owns: Boolean,
  teamMemoryEnabled: Boolean,
  busy: Boolean,
})
const emit = defineEmits(['generate', 'confirm', 'reopen', 'open-edit', 'upload-attachment', 'add-share', 'remove-share'])

const shareName = ref('')
const uploadKind = ref('LOG')
const fileInput = ref(null)

const labels = { NEEDS_INFO: '待补材料', READY: '待确认', CONFIRMED: '已确认快照', STALE: '草稿已过期' }
const statusKey = computed(() => props.handover ? (props.handover.stale ? 'STALE' : props.handover.status) : '')
const statusTone = computed(() => statusKey.value === 'CONFIRMED' ? 'pill-emerald' : (statusKey.value === 'READY' ? 'pill-indigo' : 'pill-amber'))

function handleUpload(e) {
  const file = e.target.files?.[0]
  if (file) emit('upload-attachment', { kind: uploadKind.value, file })
  if (fileInput.value) fileInput.value.value = ''
}
function handleShare() {
  if (!shareName.value.trim()) return
  emit('add-share', shareName.value.trim())
  shareName.value = ''
}
</script>

<template>
  <div id="sheet" class="ho-split">
    <!-- Left 64%: Editorial Document Sheet -->
    <article class="card doc-sheet">
      <div class="doc-ribbon">
        <div>
          <span class="doc-eyebrow">HANDOVER SPECIFICATION DOCUMENT</span>
          <h2>{{ experiment?.materials?.name || experiment?.name || '实验交接单' }}</h2>
        </div>
        <span v-if="handover" id="status" class="pill" :class="statusTone">{{ labels[statusKey] }}</span>
      </div>

      <!-- Experiment Metadata Grid -->
      <div v-if="experiment" class="meta-grid">
        <div class="meta-cell"><span>交接目标</span><strong>{{ experiment.materials.goal === 'RESUME' ? '从 checkpoint 续跑' : '从头复跑' }}</strong></div>
        <div class="meta-cell"><span>项目版本</span><strong class="mono">{{ experiment.materials.projectVersion || '—' }}</strong></div>
        <div class="meta-cell"><span>代码版本</span><strong class="mono">{{ experiment.materials.codeVersion || '—' }}</strong></div>
        <div class="meta-cell"><span>选定权重</span><strong class="mono">{{ experiment.materials.selectedCheckpoint || '待选定' }}</strong></div>
      </div>

      <div v-if="experiment?.materials.launchCommand" class="cmd-box">
        <span class="cmd-lbl">LAUNCH COMMAND</span>
        <code class="mono">$ {{ experiment.materials.launchCommand }}</code>
      </div>

      <!-- Facts & Suggestions -->
      <div v-if="handover" class="doc-cols">
        <section>
          <h3 class="doc-h3 emerald">已核验实验事实</h3>
          <div id="facts" class="doc-list">
            <div v-for="(f, i) in handover.draft.facts" :key="i" class="doc-entry fact">
              <p>{{ f.text }}</p>
              <span class="doc-chip mono">{{ f.evidence.locator }}</span>
            </div>
          </div>
        </section>
        <section>
          <h3 class="doc-h3 teal">后续操作建议</h3>
          <div id="suggestions" class="doc-list">
            <div v-for="(s, i) in handover.draft.suggestions" :key="i" class="doc-entry sug">
              <p>{{ s.text }}</p>
              <span class="doc-chip mono">{{ s.evidence.source }} · {{ s.evidence.locator }}</span>
            </div>
          </div>
        </section>
      </div>
      <div v-else class="doc-empty">
        <p>尚未生成交接单草稿，点击下方按钮从当前实验材料提取事实与建议。</p>
      </div>

      <!-- Sheet Actions -->
      <div class="doc-actions">
        <button id="generate" class="btn btn-primary" :disabled="busy" @click="emit('generate')">{{ handover ? '重新生成草稿' : '生成交接单' }}</button>
        <button v-if="handover && handover.status === 'READY' && !handover.stale" id="confirm" class="btn btn-emerald" :disabled="busy" @click="emit('confirm')">确认并固化快照</button>
        <button v-if="handover && handover.status === 'CONFIRMED'" id="reopen" class="btn btn-soft" :disabled="busy" @click="emit('reopen')">开启新一轮交接</button>
        <button class="btn" @click="emit('open-edit')">编辑运行材料</button>
      </div>
    </article>

    <!-- Right 36%: Artifact Manifest, Attachments, History & Collaboration -->
    <aside class="side-stack">
      <section class="card card-pad">
        <h3 class="side-h3">产物清单 (Artifacts)</h3>
        <ul class="file-list">
          <li v-for="(a, i) in experiment?.materials.artifacts ?? []" :key="i">
            <span class="file-ic">📄</span>
            <span class="mono file-name">{{ a }}</span>
            <span v-if="a === experiment?.materials.selectedCheckpoint" class="pill pill-emerald pill-no-dot" style="font-size:10.5px">续跑权重</span>
          </li>
          <li v-if="!experiment?.materials.artifacts?.length" class="muted-sm">暂无产物记录</li>
        </ul>
      </section>

      <section class="card card-pad">
        <h3 class="side-h3">已确认历史快照</h3>
        <ul class="snap-list">
          <li v-for="h in history" :key="h.version" class="snap-item">
            <div>
              <strong>交接单 v{{ h.version }}</strong>
              <span>材料 v{{ h.materialVersion }} · {{ h.confirmedBy }}</span>
            </div>
            <a class="btn btn-soft btn-sm" :href="`/api/experiments/${experiment.id}/handover/history/${h.version}/markdown`" download>MD</a>
          </li>
          <li v-if="!history?.length" class="muted-sm">确认后将固化为不可变历史快照</li>
        </ul>
      </section>

      <section class="card card-pad">
        <h3 class="side-h3">原始附件上传 (UTF-8)</h3>
        <div class="upload-row">
          <select v-model="uploadKind" class="mini-sel">
            <option value="LOG">训练日志</option>
            <option value="CONFIG">配置摘要</option>
          </select>
          <label class="btn btn-soft btn-sm" style="cursor:pointer">
            上传文件
            <input ref="fileInput" type="file" hidden accept=".log,.txt,.yaml,.yml,.json,.toml,.ini,.md" @change="handleUpload" />
          </label>
        </div>
        <ul v-if="attachments?.length" class="att-list">
          <li v-for="att in attachments" :key="att.id" class="mono">{{ att.fileName }}</li>
        </ul>
      </section>

      <section v-if="groupMode && owns" class="card card-pad">
        <h3 class="side-h3">组内共享成员</h3>
        <div class="upload-row">
          <input v-model="shareName" class="mini-inp" placeholder="输入成员账号" />
          <button class="btn btn-primary btn-sm" @click="handleShare">共享</button>
        </div>
        <div v-if="shares?.length" class="share-chips">
          <span v-for="u in shares" :key="u" class="pill pill-indigo pill-no-dot">
            {{ u }} <button class="x-btn" @click="emit('remove-share', u)">×</button>
          </span>
        </div>
      </section>
    </aside>
  </div>
</template>

<style scoped>
.ho-split { display: grid; grid-template-columns: 1.55fr 0.9fr; gap: 16px; align-items: start; }
.doc-sheet { padding: 26px 28px; display: grid; gap: 18px; }
.doc-ribbon { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; padding-bottom: 14px; border-bottom: 2px solid var(--ink); }
.doc-eyebrow { font-family: var(--font-mono); font-size: 10.5px; letter-spacing: 0.12em; color: var(--brand); font-weight: 700; }
.doc-ribbon h2 { font-size: 21px; margin-top: 4px; letter-spacing: -0.02em; }

.meta-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; }
.meta-cell { background: var(--surface-2); border: 1px solid var(--line); border-radius: 9px; padding: 9px 11px; display: grid; gap: 2px; }
.meta-cell span { font-size: 11px; color: var(--muted); }
.meta-cell strong { font-size: 12.5px; color: var(--ink); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.cmd-box { background: #0f172a; border-radius: 10px; padding: 11px 14px; display: grid; gap: 4px; }
.cmd-lbl { font-family: var(--font-mono); font-size: 10px; color: #818cf8; letter-spacing: 0.08em; }
.cmd-box code { color: #e2e8f0; font-size: 12px; overflow-wrap: anywhere; }

.doc-cols { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.doc-h3 { font-size: 12.5px; font-weight: 700; letter-spacing: 0.04em; margin-bottom: 10px; padding-left: 9px; border-left: 3px solid var(--emerald); }
.doc-h3.teal { border-left-color: #0d9488; }
.doc-list { display: grid; gap: 9px; }
.doc-entry { border: 1px solid var(--line); border-radius: 9px; padding: 10px 12px; background: #fbfcfe; display: grid; gap: 6px; font-size: 12.5px; line-height: 1.5; }
.doc-entry.fact { background: #f6fdf9; border-color: #d1fae5; }
.doc-entry.sug { background: #f4fbfb; border-color: #ccfbf1; }
.doc-chip { font-size: 10.5px; color: var(--muted); background: #fff; border: 1px solid var(--line); border-radius: 5px; padding: 2px 6px; width: fit-content; max-width: 100%; overflow-wrap: anywhere; }

.doc-empty { padding: 32px; text-align: center; background: var(--surface-2); border: 1px dashed var(--line-strong); border-radius: 10px; color: var(--muted); }
.doc-actions { display: flex; gap: 9px; flex-wrap: wrap; padding-top: 14px; border-top: 1px solid var(--line); }

.side-stack { display: grid; gap: 14px; }
.side-h3 { font-size: 13px; font-weight: 700; margin-bottom: 10px; color: var(--ink); }
.file-list, .snap-list, .att-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 7px; }
.file-list li { display: flex; align-items: center; gap: 8px; padding: 7px 10px; border-radius: 8px; background: var(--surface-2); border: 1px solid var(--line); font-size: 12px; }
.file-name { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.snap-item { display: flex; align-items: center; justify-content: space-between; padding: 8px 10px; border-radius: 8px; background: var(--surface-2); border: 1px solid var(--line); }
.snap-item div { display: grid; gap: 2px; }
.snap-item strong { font-size: 12.5px; }
.snap-item span { font-size: 11px; color: var(--muted); }
.upload-row { display: flex; gap: 8px; align-items: center; }
.mini-sel, .mini-inp { flex: 1; border: 1px solid var(--line-strong); border-radius: 7px; padding: 5px 8px; font-size: 12.5px; background: #fff; }
.att-list li { font-size: 11.5px; color: var(--ink-2); padding: 4px 8px; background: #f8fafc; border-radius: 6px; }
.share-chips { display: flex; gap: 6px; flex-wrap: wrap; margin-top: 8px; }
.x-btn { border: 0; background: transparent; color: inherit; cursor: pointer; font-weight: 700; padding: 0 2px; }
.muted-sm { font-size: 12px; color: var(--muted); }
</style>
