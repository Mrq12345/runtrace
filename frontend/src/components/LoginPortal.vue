<script setup>
import { ref } from 'vue'
const emit = defineEmits(['submit'])
const props = defineProps({ error: String, busy: Boolean })
const username = ref('')
const password = ref('')
function onSubmit() {
  emit('submit', { username: username.value.trim(), password: password.value })
}
</script>

<template>
  <div class="login-split">
    <!-- Left Dark Hero -->
    <section class="login-hero">
      <div class="hero-grid-bg" aria-hidden="true"></div>
      <div class="hero-inner">
        <div class="hero-brand">
          <span class="hero-logo">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/></svg>
          </span>
          <strong>RunTrace</strong>
          <span class="hero-ver">v0.5.1</span>
        </div>

        <div class="hero-copy">
          <h1>证据优先的科研训练<br/><span>异常排查与交接平台</span></h1>
          <p>串联日志取证、Chroma 混合检索、并行双角色模型复核与不可变交接快照，让每次训练中断都能快速定位、可靠续跑。</p>
        </div>

        <div class="hero-metrics">
          <div class="hm-card">
            <span class="hm-val">97.2%</span>
            <span class="hm-lbl">多异常优先项命中</span>
            <span class="hm-sub">云端 DeepSeek 双角色</span>
          </div>
          <div class="hm-card">
            <span class="hm-val">94.4%</span>
            <span class="hm-lbl">分桶混合 Recall@1</span>
            <span class="hm-sub">BGE + Chroma RRF</span>
          </div>
          <div class="hm-card">
            <span class="hm-val">67.7 ms</span>
            <span class="hm-lbl">SSE 首事件 TTFE</span>
            <span class="hm-sub">SQLite 断点补证恢复</span>
          </div>
        </div>

        <div class="hero-pipeline">
          <span>日志取证</span><i>→</i>
          <span>Chroma 检索</span><i>→</i>
          <span>双角色复核</span><i>→</i>
          <span>引用核验</span><i>→</i>
          <span>快照固化</span>
        </div>
      </div>
    </section>

    <!-- Right Sign-In Form -->
    <section class="login-pane">
      <div class="login-card" id="login-panel">
        <div class="login-card-top">
          <span class="pill pill-indigo">组内安全工作台</span>
          <h2>登录 RunTrace</h2>
          <p>使用课题组成员账号访问共享实验、异常排查与团队复盘。</p>
        </div>

        <form id="login-form" @submit.prevent="onSubmit">
          <label class="field">
            成员账号
            <input v-model="username" name="username" required autocomplete="username" placeholder="例如 alice" />
          </label>
          <label class="field">
            密码
            <input v-model="password" name="password" type="password" required autocomplete="current-password" placeholder="输入成员密码" />
          </label>
          <div v-if="props.error" id="login-error" class="rt-toast err" role="status">{{ props.error }}</div>
          <button class="btn btn-primary login-submit" type="submit" :disabled="props.busy">
            {{ props.busy ? '验证中…' : '进入控制台' }}
          </button>
        </form>

        <div class="login-foot">
          <span class="sec-dot"></span>
          <span>Spring Security 会话与 CSRF 保护 · 撤销共享即时生效</span>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.login-split {
  display: grid;
  grid-template-columns: 1.15fr 0.85fr;
  min-height: 100vh;
}
.login-hero {
  position: relative;
  overflow: hidden;
  background: linear-gradient(145deg, #070d19 0%, #0e172a 52%, #171f42 100%);
  color: #f8fafc;
  display: flex;
  align-items: center;
  padding: 56px clamp(36px, 6vw, 84px);
}
.hero-grid-bg {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(148, 163, 184, 0.08) 1px, transparent 1px),
    linear-gradient(90deg, rgba(148, 163, 184, 0.08) 1px, transparent 1px);
  background-size: 38px 38px;
  mask-image: radial-gradient(ellipse at 35% 40%, black 35%, transparent 80%);
}
.hero-inner {
  position: relative;
  z-index: 1;
  display: grid;
  gap: 32px;
  max-width: 600px;
}
.hero-brand { display: flex; align-items: center; gap: 12px; }
.hero-logo {
  width: 42px; height: 42px; border-radius: 12px;
  display: grid; place-items: center;
  background: linear-gradient(135deg, #6366f1 0%, #4f46e5 55%, #06b6d4 100%);
  box-shadow: 0 10px 28px -6px rgba(99, 102, 241, 0.65);
}
.hero-brand strong { font-size: 22px; letter-spacing: -0.01em; }
.hero-ver {
  font-family: var(--font-mono);
  font-size: 11px;
  padding: 3px 9px;
  border-radius: 999px;
  color: #c7d2fe;
  background: rgba(99, 102, 241, 0.22);
  border: 1px solid rgba(129, 140, 248, 0.35);
}
.hero-copy h1 {
  font-size: clamp(30px, 3.6vw, 42px);
  font-weight: 800;
  line-height: 1.2;
  letter-spacing: -0.025em;
}
.hero-copy h1 span {
  background: linear-gradient(90deg, #a5b4fc 0%, #38bdf8 100%);
  -webkit-background-clip: text;
  background-clip: text;
  color: transparent;
}
.hero-copy p {
  margin-top: 14px;
  color: #cbd5e1;
  font-size: 15px;
  line-height: 1.65;
  max-width: 520px;
}
.hero-metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
}
.hm-card {
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid rgba(148, 163, 184, 0.2);
  border-radius: 13px;
  padding: 15px 14px;
  display: grid;
  gap: 3px;
  backdrop-filter: blur(8px);
}
.hm-val { font-size: 22px; font-weight: 700; color: #ffffff; font-variant-numeric: tabular-nums; }
.hm-lbl { font-size: 12px; font-weight: 600; color: #e2e8f0; }
.hm-sub { font-size: 11px; color: #94a3b8; }
.hero-pipeline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: #cbd5e1;
}
.hero-pipeline span {
  padding: 5px 11px;
  border-radius: 999px;
  background: rgba(99, 102, 241, 0.14);
  border: 1px solid rgba(129, 140, 248, 0.28);
}
.hero-pipeline i { font-style: normal; color: #64748b; }

.login-pane {
  display: grid;
  place-items: center;
  padding: 40px;
  background: #f5f7fc;
}
.login-card {
  width: min(410px, 100%);
  background: #ffffff;
  border: 1px solid var(--line);
  border-radius: 18px;
  padding: 36px 32px;
  box-shadow: 0 24px 60px -28px rgba(15, 23, 42, 0.22);
}
.login-card-top { display: grid; gap: 10px; justify-items: start; margin-bottom: 24px; }
.login-card-top h2 { font-size: 24px; font-weight: 700; letter-spacing: -0.02em; }
.login-card-top p { font-size: 13.5px; color: var(--muted); }
.login-card form { display: grid; gap: 16px; }
.login-submit { width: 100%; padding: 11px; font-size: 14px; margin-top: 4px; }
.login-foot {
  margin-top: 22px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--muted);
}
.sec-dot {
  width: 7px; height: 7px; border-radius: 999px; background: var(--emerald);
  box-shadow: 0 0 0 3px rgba(5, 150, 105, 0.16);
}
@media (max-width: 900px) {
  .login-split { grid-template-columns: 1fr; }
  .login-hero { padding: 36px 24px; }
}
</style>
