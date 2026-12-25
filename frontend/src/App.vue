<script setup>
import { computed, onMounted, ref } from 'vue'
import { apiRequest, loginGroup, logoutGroup, setSession } from './api'
import LoginPortal from './components/LoginPortal.vue'
import DiagnosisView from './components/DiagnosisView.vue'
import TraceView from './components/TraceView.vue'
import HandoverView from './components/HandoverView.vue'

const session = ref(null)
const loginError = ref('')
const busy = ref(false)
const toast = ref({ text: '', err: false })

const view = ref('diagnosis') // 'diagnosis' | 'trace' | 'handover'
const experiments = ref([])
const experiment = ref(null)
const handover = ref(null)
const diagnosis = ref(null)
const diagHistory = ref({ items: [], page: 0 })
const attachments = ref([])
const hoHistory = ref([])
const shares = ref([])

const showModal = ref(false)
const editing = ref(false)
const form = ref({
  name: '', goal: 'RESUME', projectVersion: 'fftat-demo-1', codeVersion: 'v0.5.1',
  launchCommand: '', configSummary: '', logTail: '', artifacts: '', selectedCheckpoint: '', simulated: true,
})

const needsLogin = computed(() => session.value?.groupMode && !session.value?.signedIn)
const owns = computed(() => !session.value?.groupMode || experiment.value?.owner === session.value?.username)
const pageTitle = computed(() => {
  if (!experiment.value) return '登记一次实验'
  return experiment.value.materials?.name || experiment.value.name || '实验详情'
})

function notify(text, err = false) {
  toast.value = { text, err }
  if (text && !err) setTimeout(() => { if (toast.value.text === text) toast.value.text = '' }, 3200)
}

function syncUrl() {
  const url = new URL(window.location.href)
  if (experiment.value?.id) url.searchParams.set('experiment', experiment.value.id)
  else url.searchParams.delete('experiment')
  if (diagnosis.value?.result?.runId) url.searchParams.set('diagnosis', diagnosis.value.result.runId)
  else url.searchParams.delete('diagnosis')
  url.searchParams.set('view', view.value)
  window.history.replaceState(null, '', url)
}

async function loadSession() {
  const s = await apiRequest('/session')
  setSession(s)
  session.value = s
  if (!needsLogin.value) {
    await loadExperiments()
  }
}

async function loadExperiments() {
  const res = await apiRequest('/experiments?page=0&size=20')
  experiments.value = res.items || []
  const qsExp = new URL(window.location.href).searchParams.get('experiment')
  const qsView = new URL(window.location.href).searchParams.get('view')
  if (['diagnosis', 'trace', 'handover'].includes(qsView)) view.value = qsView
  const pick = experiments.value.find(e => e.id === qsExp) || experiments.value[0]
  if (pick) await selectExperiment(pick.id, new URL(window.location.href).searchParams.get('diagnosis'))
}

async function selectExperiment(id, runId = null) {
  experiment.value = await apiRequest(`/experiments/${id}`)
  handover.value = await apiRequest(`/experiments/${id}/handover`).catch(() => null)
  attachments.value = await apiRequest(`/experiments/${id}/attachments`).catch(() => [])
  hoHistory.value = await apiRequest(`/experiments/${id}/handover/history`).catch(() => [])
  shares.value = (session.value?.groupMode && owns.value) ? await apiRequest(`/experiments/${id}/shares`).catch(() => []) : []
  diagHistory.value = await apiRequest(`/experiments/${id}/diagnoses?page=0`).catch(() => ({ items: [], page: 0 }))
  await loadDiagnosis(runId || 'latest')
  syncUrl()
}

async function loadDiagnosis(target) {
  if (!experiment.value) return
  try {
    diagnosis.value = await apiRequest(`/experiments/${experiment.value.id}/diagnoses/${target}`)
  } catch (e) {
    diagnosis.value = null
  }
}

async function handleLogin({ username, password }) {
  busy.value = true
  loginError.value = ''
  try {
    await loginGroup(username, password)
    await loadSession()
  } catch (e) {
    loginError.value = e.message
  } finally {
    busy.value = false
  }
}

async function handleLogout() {
  await logoutGroup()
  experiment.value = null
  experiments.value = []
  await loadSession()
}

function openCreate() {
  editing.value = false
  form.value = {
    name: 'FFTAT 基线试验', goal: 'RESUME', projectVersion: 'fftat-demo-1', codeVersion: 'v0.5.1',
    launchCommand: 'python train.py --config configs/demo.yaml', configSummary: 'configs/demo.yaml, batch_size=8',
    logTail: '模拟日志：第 12 轮结束，已写出两个权重文件。', artifacts: 'outputs/epoch-12.pt\noutputs/best.pt\noutputs/metrics.json',
    selectedCheckpoint: 'outputs/best.pt', simulated: true,
  }
  showModal.value = true
}

function openEdit() {
  if (!experiment.value) return
  const m = experiment.value.materials
  editing.value = true
  form.value = {
    name: experiment.value.materials?.name || experiment.value.name || '', goal: m.goal, projectVersion: m.projectVersion || '', codeVersion: m.codeVersion || '',
    launchCommand: m.launchCommand || '', configSummary: m.configSummary || '', logTail: m.logTail || '',
    artifacts: (m.artifacts || []).join('\n'), selectedCheckpoint: m.selectedCheckpoint || '', simulated: !!m.simulated,
  }
  showModal.value = true
}

async function saveExperiment() {
  busy.value = true
  try {
    const payload = {
      ...form.value,
      artifacts: form.value.artifacts.split(/\r?\n/).map(s => s.trim()).filter(Boolean),
    }
    const rec = editing.value
      ? await apiRequest(`/experiments/${experiment.value.id}/materials`, 'PUT', { expectedMaterialVersion: experiment.value.materialVersion, materials: payload })
      : await apiRequest('/experiments', 'POST', payload)
    showModal.value = false
    notify(editing.value ? '材料已更新' : '实验已登记')
    await loadExperiments()
    await selectExperiment(rec.id)
  } catch (e) { notify(e.message, true) }
  finally { busy.value = false }
}

async function runAction(fn, okMsg) {
  busy.value = true
  try {
    await fn()
    if (okMsg) notify(okMsg)
    await selectExperiment(experiment.value.id, diagnosis.value?.result?.runId)
  } catch (e) { notify(e.message, true) }
  finally { busy.value = false }
}

const onStartDiag = (details) => runAction(async () => {
  const res = await apiRequest(`/experiments/${experiment.value.id}/diagnoses`, 'POST', details)
  diagnosis.value = res
}, '异常排查已完成')

const onResumeDiag = (details) => runAction(async () => {
  diagnosis.value = await apiRequest(`/experiments/${experiment.value.id}/diagnoses/${diagnosis.value.result.runId}/resume`, 'POST', { expectedRevision: diagnosis.value.result.revision, details })
}, '补证恢复完成')

const onConfirmDiag = () => runAction(() => apiRequest(`/experiments/${experiment.value.id}/diagnoses/${diagnosis.value.result.runId}/confirm`, 'POST', { expectedRevision: diagnosis.value.result.revision }), '排查结果已确认为不可变快照')
const onRetryDiag = () => runAction(async () => {
  const runId = new URL(window.location.href).searchParams.get('diagnosis')
  if (runId) diagnosis.value = await apiRequest(`/experiments/${experiment.value.id}/diagnoses/${runId}/retry`, 'POST')
}, '已按原 ID 重试')
const onTerminateDiag = () => runAction(() => apiRequest(`/experiments/${experiment.value.id}/diagnoses/${diagnosis.value.result.runId}/terminate`, 'POST'), '已终止后续执行')
const onSaveFeedback = (data) => runAction(() => apiRequest(`/experiments/${experiment.value.id}/diagnoses/${diagnosis.value.result.runId}/feedback`, 'PUT', data), '复盘反馈已保存')

const onGenerateHo = () => runAction(async () => {
  handover.value = await apiRequest(`/experiments/${experiment.value.id}/handover/generate`, 'POST', { expectedMaterialVersion: experiment.value.materialVersion })
}, '交接单草稿已生成')
const onConfirmHo = () => runAction(() => apiRequest(`/experiments/${experiment.value.id}/handover/confirm`, 'POST', { expectedVersion: handover.value.version }), '交接单已固化')
const onReopenHo = () => runAction(() => apiRequest(`/experiments/${experiment.value.id}/handover/reopen`, 'POST'), '已开启新一轮交接')
const onUpload = ({ kind, file }) => runAction(async () => {
  const fd = new FormData()
  fd.append('expectedMaterialVersion', String(experiment.value.materialVersion))
  fd.append('kind', kind)
  fd.append('file', file)
  await apiRequest(`/experiments/${experiment.value.id}/attachments`, 'POST', fd)
}, '附件已上传')
const onAddShare = (username) => runAction(() => apiRequest(`/experiments/${experiment.value.id}/shares`, 'POST', { username }), `已共享给 ${username}`)
const onRemoveShare = (username) => runAction(() => apiRequest(`/experiments/${experiment.value.id}/shares/${username}`, 'DELETE'), `已撤销 ${username}`)

function setView(v) { view.value = v; syncUrl() }

onMounted(loadSession)
</script>

<template>
  <LoginPortal v-if="needsLogin" :error="loginError" :busy="busy" @submit="handleLogin" />

  <div v-else id="workspace" class="rt-shell">
    <!-- Far-Left Dark Icon Rail -->
    <nav class="rt-rail" aria-label="主导航">
      <div class="rt-rail-logo" title="RunTrace">
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
      </div>
      <button class="rt-rail-btn" :class="{ active: view === 'diagnosis' }" title="异常排查" @click="setView('diagnosis')">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>
      </button>
      <button class="rt-rail-btn" :class="{ active: view === 'trace' }" title="链路瀑布" @click="setView('trace')">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>
      </button>
      <button class="rt-rail-btn" :class="{ active: view === 'handover' }" title="交接快照" @click="setView('handover')">
        <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/></svg>
      </button>
      <div class="rt-rail-spacer"></div>
      <div class="rt-rail-avatar" :title="session?.username || 'local'">{{ (session?.username?.[0] || 'L').toUpperCase() }}</div>
      <button v-if="session?.groupMode" id="logout" class="rt-rail-btn" title="退出登录" @click="handleLogout">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>
      </button>
    </nav>

    <!-- Experiment List Sidebar -->
    <aside class="rt-sidebar">
      <div class="rt-side-head">
        <div class="rt-side-brand">
          <strong>RunTrace</strong>
          <span>v0.5.1 · {{ session?.username || 'local' }}</span>
        </div>
        <button id="new" class="btn btn-soft btn-sm" @click="openCreate">+ 新建</button>
      </div>
      <div id="runs" class="rt-exp-list">
        <button
          v-for="item in experiments"
          :key="item.id"
          class="rt-exp-item"
          :class="{ active: experiment?.id === item.id }"
          @click="selectExperiment(item.id)"
        >
          <span class="rt-exp-name">{{ item.materials?.name || item.name }}</span>
          <span class="rt-exp-meta">
            <span>材料 v{{ item.materialVersion }}</span>
            <span>{{ item.handoverStatus === 'CONFIRMED' ? '已确认' : (item.handoverStatus === 'READY' ? '待确认' : '草稿') }}</span>
          </span>
        </button>
        <p v-if="!experiments.length" style="font-size:12.5px;color:#64748b;padding:8px">点击「+ 新建」登记第一条实验记录。</p>
      </div>
    </aside>

    <!-- Main Dynamic Workspace -->
    <main class="rt-main">
      <header class="rt-topbar">
        <div class="rt-topbar-title">
          <span class="rt-eyebrow">Research Console / {{ view === 'diagnosis' ? 'Evidence Diagnosis' : (view === 'trace' ? 'Observability Trace' : 'Handover Document') }}</span>
          <h1 id="title">{{ pageTitle }}</h1>
        </div>
        <div class="rt-view-tabs" role="tablist">
          <button class="rt-tab" :class="{ active: view === 'diagnosis' }" @click="setView('diagnosis')">异常排查</button>
          <button class="rt-tab" :class="{ active: view === 'trace' }" @click="setView('trace')">链路瀑布</button>
          <button class="rt-tab" :class="{ active: view === 'handover' }" @click="setView('handover')">交接快照</button>
        </div>
      </header>

      <div v-if="toast.text" id="message" class="rt-toast" :class="{ err: toast.err }" role="status">{{ toast.text }}</div>

      <DiagnosisView
        v-if="experiment && view === 'diagnosis'"
        :experiment="experiment"
        :diagnosis="diagnosis"
        :busy="busy"
        @start-diagnosis="onStartDiag"
        @resume-diagnosis="onResumeDiag"
        @confirm-diagnosis="onConfirmDiag"
        @retry-diagnosis="onRetryDiag"
        @terminate-diagnosis="onTerminateDiag"
        @open-trace="setView('trace')"
      />

      <TraceView
        v-else-if="experiment && view === 'trace'"
        :diagnosis="diagnosis"
        :history="diagHistory"
        :busy="busy"
        @select-run="(id) => loadDiagnosis(id)"
        @save-feedback="onSaveFeedback"
      />

      <HandoverView
        v-else-if="experiment && view === 'handover'"
        :experiment="experiment"
        :handover="handover"
        :attachments="attachments"
        :history="hoHistory"
        :shares="shares"
        :group-mode="!!session?.groupMode"
        :owns="owns"
        :team-memory-enabled="!!session?.teamMemoryEnabled"
        :busy="busy"
        @generate="onGenerateHo"
        @confirm="onConfirmHo"
        @reopen="onReopenHo"
        @open-edit="openEdit"
        @upload-attachment="onUpload"
        @add-share="onAddShare"
        @remove-share="onRemoveShare"
      />

      <div v-else class="card card-pad" style="text-align:center;padding:56px 24px">
        <p style="color:#64748b;margin-bottom:14px">暂无实验记录，登记一次运行即可开始交接与证据排查。</p>
        <button class="btn btn-primary" @click="openCreate">+ 登记实验</button>
      </div>
    </main>

    <!-- Create / Edit Experiment Modal -->
    <div v-if="showModal" class="modal-backdrop" @click.self="showModal = false">
      <div class="modal-box">
        <h2 style="margin-bottom:16px">{{ editing ? '编辑运行材料' : '登记新实验' }}</h2>
        <div class="form-grid">
          <label class="field">实验名称<input v-model="form.name" required /></label>
          <label class="field">交接目标<select v-model="form.goal"><option value="RESUME">从 checkpoint 续跑</option><option value="REPRODUCE">从头复跑</option></select></label>
          <label class="field">项目版本<input v-model="form.projectVersion" /></label>
          <label class="field">代码版本<input v-model="form.codeVersion" /></label>
          <label class="field span-2">启动命令<textarea v-model="form.launchCommand" class="mono" rows="2"></textarea></label>
          <label class="field">配置摘要<textarea v-model="form.configSummary" rows="2"></textarea></label>
          <label class="field">选定续跑权重<input v-model="form.selectedCheckpoint" class="mono" /></label>
          <label class="field span-2">日志尾部<textarea v-model="form.logTail" class="mono" rows="3"></textarea></label>
          <label class="field span-2">产物清单（每行一个）<textarea v-model="form.artifacts" class="mono" rows="3"></textarea></label>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:10px;margin-top:16px">
          <button class="btn" @click="showModal = false">取消</button>
          <button class="btn btn-primary" :disabled="busy" @click="saveExperiment">保存</button>
        </div>
      </div>
    </div>
  </div>
</template>
