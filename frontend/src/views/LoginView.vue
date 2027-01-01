<script setup lang="ts">
import { ref, reactive, computed } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { useAuthStore } from '@/stores'
import type { FormInstance, FormRules } from 'element-plus'
import mascotUrl from '@/assets/mascot.png'

const router = useRouter()
const authStore = useAuthStore()

const activeTab = ref<'login' | 'register'>('login')
const loading = ref(false)

// ========== 登录 ==========
const loginFormRef = ref<FormInstance>()
const loginForm = reactive({ username: '', password: '' })
const loginRules: FormRules = {
  username: [{ required: true, message: '请输入用户名', trigger: 'blur' }],
  password: [{ required: true, message: '请输入密码', trigger: 'blur' }],
}

async function handleLogin() {
  const valid = await loginFormRef.value?.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    await authStore.login({ username: loginForm.username, password: loginForm.password })
    router.push('/dashboard')
  } catch (e: any) {
    ElMessage.error(e.message || '登录失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

// ========== 注册 ==========
const registerFormRef = ref<FormInstance>()
const registerForm = reactive({ username: '', password: '', confirmPassword: '' })

/** 用户名（昵称）规则：去除首尾空白后 3-20 位，仅含字母、数字、下划线，不能以下划线开头 */
const USERNAME_PATTERN = /^[A-Za-z0-9][A-Za-z0-9_]{2,19}$/

const usernameValidator = (_rule: any, value: string, cb: (err?: Error) => void) => {
  const trimmed = (value || '').trim()
  if (!trimmed) { cb(new Error('请输入用户名')); return }
  if (!USERNAME_PATTERN.test(trimmed)) {
    cb(new Error('用户名 3-20 位，仅含字母、数字、下划线，不以下划线开头'))
    return
  }
  cb()
}

/** 密码规则：8-20 位，且必须同时包含字母和数字 */
const passwordValidator = (_rule: any, value: string, cb: (err?: Error) => void) => {
  if (!value) { cb(new Error('请输入密码')); return }
  if (value.length < 8 || value.length > 20) { cb(new Error('密码长度需为 8-20 位')); return }
  if (!/[A-Za-z]/.test(value) || !/\d/.test(value)) { cb(new Error('密码必须同时包含字母和数字')); return }
  cb()
}

const registerRules: FormRules = {
  username: [{ validator: usernameValidator, trigger: 'blur' }],
  password: [{ validator: passwordValidator, trigger: 'blur' }],
  confirmPassword: [
    { required: true, message: '请再次输入密码', trigger: 'blur' },
    { validator: (_rule, value, cb) => {
        if (value !== registerForm.password) cb(new Error('两次输入的密码不一致'))
        else cb()
      }, trigger: 'blur' },
  ],
}

async function handleRegister() {
  const valid = await registerFormRef.value?.validate().catch(() => false)
  if (!valid) return
  loading.value = true
  try {
    await authStore.register({
      username: registerForm.username.trim(),
      password: registerForm.password,
      confirmPassword: registerForm.confirmPassword,
    })
    ElMessage.success('注册成功，请登录')
    registerForm.username = ''
    registerForm.password = ''
    registerForm.confirmPassword = ''
    registerFormRef.value?.resetFields()
    activeTab.value = 'login'
  } catch (e: any) {
    ElMessage.error(e.message || '注册失败，请稍后重试')
  } finally {
    loading.value = false
  }
}

const cardTitle = computed(() => (activeTab.value === 'login' ? '欢迎登录' : '创建账号'))
const cardSubtitle = computed(() =>
  activeTab.value === 'login' ? '开启你的智能会议助手之旅' : '加入言有迹，让每一次交流都有迹可循'
)
</script>

<template>
  <div class="login-page">
    <!-- 背景：淡蓝水彩光晕与波浪 -->
    <div class="bg-layer" aria-hidden="true">
      <span class="bg-blob bg-blob-1"></span>
      <span class="bg-blob bg-blob-2"></span>
      <span class="bg-blob bg-blob-3"></span>
      <span class="bg-wave bg-wave-1"></span>
      <span class="bg-wave bg-wave-2"></span>
      <span class="bg-leaf bg-leaf-1"></span>
      <span class="bg-leaf bg-leaf-2"></span>
    </div>

    <!-- 顶部：品牌 -->
    <header class="top-bar">
      <button type="button" class="brand" aria-label="返回登录" @click="activeTab = 'login'">
        <span class="brand-logo-wrap">
          <img src="/logo.png" alt="言有迹" class="brand-logo-img" />
        </span>
        <span class="brand-name">言有迹</span>
      </button>
    </header>

    <div class="login-content">
      <!-- ===== 左侧品牌与插画区 ===== -->
      <section class="hero-area">
        <h1 class="hero-title">
          <span class="hero-line">让每一次交流，</span>
          <span class="hero-line">都有<span class="hero-accent">迹</span>可循</span>
          <svg class="hero-swoosh" viewBox="0 0 260 26" fill="none" aria-hidden="true">
            <path d="M4 17C58 6 150 3 236 10" stroke="url(#swooshGrad)" stroke-width="3.5" stroke-linecap="round" />
            <path d="M96 21C140 16 188 15 230 17" stroke="url(#swooshGrad)" stroke-width="2" stroke-linecap="round" opacity="0.7" />
            <defs>
              <linearGradient id="swooshGrad" x1="0" y1="0" x2="260" y2="0" gradientUnits="userSpaceOnUse">
                <stop offset="0" stop-color="#4B9CF5" stop-opacity="0" />
                <stop offset="0.45" stop-color="#2F8FFF" />
                <stop offset="1" stop-color="#7EC4FF" stop-opacity="0.2" />
              </linearGradient>
            </defs>
          </svg>
        </h1>
        <p class="hero-subtitle">
          <span>实时转录</span>
          <i aria-hidden="true">·</i>
          <span>智能纪要</span>
          <i aria-hidden="true">·</i>
          <span>知识问答</span>
        </p>

        <div class="hero-illustration">
          <!-- 漂浮小卡片 -->
          <span class="float-card float-card-audio" aria-hidden="true">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">
              <rect x="9" y="2.5" width="6" height="11" rx="3" />
              <path d="M6 11a6 6 0 0 0 12 0M12 17v4M9 21h6" />
            </svg>
            <span class="mini-wave">
              <i></i><i></i><i></i><i></i><i></i><i></i>
            </span>
          </span>
          <span class="float-card float-card-doc" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
              <rect x="4" y="3" width="16" height="18" rx="3" />
              <path d="M8 8h8M8 12h6M8 16h4" />
            </svg>
          </span>
          <span class="float-card float-card-qa" aria-hidden="true">
            <span class="qa-bubble">Q</span>
            <span class="qa-bubble qa-b" >A</span>
          </span>
          <span class="float-card float-card-note" aria-hidden="true">
            <span class="note-line"></span>
            <span class="note-line short"></span>
            <span class="note-line"></span>
          </span>

          <span class="hero-glow" aria-hidden="true"></span>
          <span class="hero-ring" aria-hidden="true"></span>
          <img :src="mascotUrl" alt="言有迹助手" class="hero-mascot" />
        </div>
      </section>

      <!-- ===== 右侧登录卡片 ===== -->
      <main class="login-card">
        <div class="card-header">
          <h2>{{ cardTitle }}</h2>
          <p>{{ cardSubtitle }}</p>
        </div>

        <!-- 登录表单 -->
        <section v-show="activeTab === 'login'" class="form-section">
          <el-form ref="loginFormRef" :model="loginForm" :rules="loginRules" label-position="top" @keyup.enter="handleLogin">
            <el-form-item prop="username">
              <el-input v-model="loginForm.username" placeholder="请输入用户名" size="large">
                <template #prefix>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <circle cx="12" cy="8" r="4" />
                    <path d="M4.5 20a7.5 7.5 0 0 1 15 0" />
                  </svg>
                </template>
              </el-input>
            </el-form-item>
            <el-form-item prop="password">
              <el-input v-model="loginForm.password" type="password" placeholder="请输入密码" size="large" show-password>
                <template #prefix>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="4" y="10" width="16" height="10" rx="3" />
                    <path d="M8 10V7a4 4 0 0 1 8 0v3" />
                  </svg>
                </template>
              </el-input>
            </el-form-item>
            <button type="button" class="login-submit-btn" :disabled="loading" @click="handleLogin">
              <span v-if="loading" class="btn-spinner"></span>
              {{ loading ? '登录中...' : '登录' }}
            </button>
          </el-form>
          <div class="card-switch">
            <span>还没有账号？</span>
            <button type="button" class="card-switch-link" @click="activeTab = 'register'">
              立即注册
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M5 12h14M13 6l6 6-6 6" />
              </svg>
            </button>
          </div>
        </section>

        <!-- 注册表单 -->
        <section v-show="activeTab === 'register'" class="form-section">
          <el-form ref="registerFormRef" :model="registerForm" :rules="registerRules" label-position="top" @keyup.enter="handleRegister">
            <el-form-item prop="username">
              <el-input v-model="registerForm.username" placeholder="请输入用户名（3-20位，字母/数字开头，含字母、数字、下划线）" size="large">
                <template #prefix>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <circle cx="12" cy="8" r="4" />
                    <path d="M4.5 20a7.5 7.5 0 0 1 15 0" />
                  </svg>
                </template>
              </el-input>
            </el-form-item>
            <el-form-item prop="password">
              <el-input v-model="registerForm.password" type="password" placeholder="设置密码（8-20位，含字母和数字）" size="large" show-password>
                <template #prefix>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="4" y="10" width="16" height="10" rx="3" />
                    <path d="M8 10V7a4 4 0 0 1 8 0v3" />
                  </svg>
                </template>
              </el-input>
            </el-form-item>
            <el-form-item prop="confirmPassword">
              <el-input v-model="registerForm.confirmPassword" type="password" placeholder="请再次输入密码" size="large" show-password>
                <template #prefix>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
                    <rect x="4" y="10" width="16" height="10" rx="3" />
                    <path d="M8 10V7a4 4 0 0 1 8 0v3" />
                    <path d="M9.5 15l1.8 1.8 3.4-3.4" />
                  </svg>
                </template>
              </el-input>
            </el-form-item>
            <button type="button" class="login-submit-btn" :disabled="loading" @click="handleRegister">
              <span v-if="loading" class="btn-spinner"></span>
              {{ loading ? '注册中...' : '注册' }}
            </button>
          </el-form>
          <div class="card-switch">
            <span>已有账号？</span>
            <button type="button" class="card-switch-link" @click="activeTab = 'login'">
              立即登录
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
                <path d="M5 12h14M13 6l6 6-6 6" />
              </svg>
            </button>
          </div>
        </section>
      </main>
    </div>

    <footer class="page-footer">
      <a href="https://beian.miit.gov.cn" target="_blank" rel="noopener noreferrer">
        赣ICP备2026019589号-1
      </a>
    </footer>
  </div>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

$blue-50: #F5FAFF;
$blue-100: #E9F4FF;
$blue-200: #D3E8FF;
$blue-400: #63AEFF;
$blue-500: #3D9BFF;
$blue-600: #2E8BFF;
$navy-900: #142A5C;
$navy-800: #1B376E;
$ink-500: #5D6B85;

// ============================================================
// 页面容器 & 背景
// ============================================================
.login-page {
  position: relative;
  flex: 1;
  min-height: 100dvh;
  display: flex;
  flex-direction: column;
  padding: 28px 64px 18px;
  overflow: hidden;
  background: linear-gradient(140deg, #F4F9FF 0%, #EAF4FF 38%, #F8FBFF 68%, #E4F1FF 100%);
}

.bg-layer {
  position: absolute;
  inset: 0;
  pointer-events: none;
  overflow: hidden;
}

.bg-blob {
  position: absolute;
  border-radius: 50%;
  filter: blur(70px);
}

.bg-blob-1 {
  top: -180px;
  left: 18%;
  width: 620px;
  height: 460px;
  background: radial-gradient(circle, rgba(90, 168, 255, 0.30) 0%, rgba(90, 168, 255, 0) 70%);
}

.bg-blob-2 {
  bottom: -200px;
  left: -120px;
  width: 640px;
  height: 520px;
  background: radial-gradient(circle, rgba(63, 140, 255, 0.26) 0%, rgba(63, 140, 255, 0) 70%);
}

.bg-blob-3 {
  top: 22%;
  right: -160px;
  width: 520px;
  height: 520px;
  background: radial-gradient(circle, rgba(140, 198, 255, 0.28) 0%, rgba(140, 198, 255, 0) 70%);
}

.bg-wave {
  position: absolute;
  border-radius: 50%;
  border: 2px solid rgba(126, 184, 255, 0.28);
  pointer-events: none;
}

.bg-wave-1 {
  width: 1180px;
  height: 1180px;
  left: 24%;
  top: 46%;
  border-color: rgba(126, 184, 255, 0.22);
}

.bg-wave-2 {
  width: 860px;
  height: 860px;
  left: 30%;
  top: 56%;
  border-color: rgba(126, 184, 255, 0.18);
}

.bg-leaf {
  position: absolute;
  background: linear-gradient(160deg, rgba(99, 168, 255, 0.34), rgba(126, 198, 255, 0.12));
  border-radius: 100% 0 100% 0;
  filter: blur(1px);
}

.bg-leaf-1 {
  bottom: -60px;
  left: -70px;
  width: 230px;
  height: 330px;
  transform: rotate(18deg);
}

.bg-leaf-2 {
  bottom: -110px;
  left: 70px;
  width: 170px;
  height: 260px;
  transform: rotate(-12deg);
  opacity: 0.7;
}

// ============================================================
// 顶部栏
// ============================================================
.top-bar {
  position: relative;
  z-index: 2;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  border: none;
  background: transparent;
  cursor: pointer;
  padding: 0;
}

.brand-logo-wrap {
  width: 58px;
  height: 58px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}

.brand-logo-img {
  width: 100%;
  height: 100%;
  object-fit: contain;
  filter: drop-shadow(0 8px 14px rgba(47, 143, 255, 0.28));
}

.brand-name {
  font-family: 'Ma Shan Zheng', 'Noto Serif SC', 'STKaiti', 'KaiTi', serif;
  font-size: 40px;
  line-height: 1;
  color: $navy-900;
  letter-spacing: 0.04em;
}

// ============================================================
// 主体：左插画 + 右卡片
// ============================================================
.login-content {
  position: relative;
  z-index: 2;
  flex: 1;
  width: 100%;
  max-width: 1360px;
  margin: 0 auto;
  display: grid;
  grid-template-columns: minmax(0, 1.15fr) minmax(380px, 440px);
  align-items: center;
  gap: 24px;
  padding: 6px 0 12px;
}

// ---- 左侧 ----
.hero-area {
  min-width: 0;
  padding: 0 8px 0 96px;
}

.hero-title {
  margin: 0;
  position: relative;
  display: inline-flex;
  flex-direction: column;
  font-family: 'Ma Shan Zheng', 'Noto Serif SC', 'STKaiti', 'KaiTi', serif;
  font-size: clamp(42px, 4.6vw, 64px);
  font-weight: 400;
  line-height: 1.22;
  color: $navy-900;
  letter-spacing: 0.02em;
}

.hero-line {
  display: block;
}

.hero-accent {
  color: $blue-600;
}

.hero-swoosh {
  position: absolute;
  right: -26px;
  bottom: -16px;
  width: 240px;
  height: 26px;
  pointer-events: none;
}

.hero-subtitle {
  margin: 20px 0 0;
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 17px;
  font-weight: 500;
  color: #4B5F85;
  letter-spacing: 0.08em;

  i {
    font-style: normal;
    color: #8FB4E8;
  }
}

.hero-illustration {
  position: relative;
  margin-top: 6px;
  width: 100%;
  max-width: 520px;
  height: clamp(300px, 32vw, 410px);
  display: flex;
  align-items: center;
  justify-content: center;
}

.hero-glow {
  position: absolute;
  inset: 12% 10%;
  border-radius: 50%;
  background: radial-gradient(circle at 50% 50%, rgba(90, 168, 255, 0.24) 0%, rgba(90, 168, 255, 0) 70%);
  filter: blur(6px);
}

.hero-ring {
  position: absolute;
  width: 78%;
  aspect-ratio: 1 / 0.62;
  border-radius: 50%;
  border: 2px solid rgba(126, 184, 255, 0.34);
  transform: rotate(-8deg);
  top: 34%;
}

.hero-mascot {
  position: relative;
  z-index: 1;
  display: block;
  max-width: 86%;
  max-height: 100%;
  object-fit: contain;
  filter: drop-shadow(0 18px 26px rgba(30, 80, 160, 0.16));
  animation: mascotFloat 5s ease-in-out infinite;
}

@keyframes mascotFloat {
  0%, 100% { transform: translateY(0); }
  50% { transform: translateY(-6px); }
}

.float-card {
  position: absolute;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 6px;
  border-radius: 16px;
  background: rgba(255, 255, 255, 0.82);
  border: 1.5px solid rgba(150, 200, 255, 0.65);
  box-shadow: 0 10px 24px rgba(60, 130, 230, 0.12);
  color: #4E8DEB;
  backdrop-filter: blur(4px);
}

.float-card-audio {
  top: 24%;
  left: 6%;
  padding: 12px 14px;
  transform: rotate(-4deg);
  animation: cardFloat 6s ease-in-out infinite;
}

.mini-wave {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  height: 22px;

  i {
    width: 3px;
    border-radius: 2px;
    background: #74B2FF;

    &:nth-child(1) { height: 7px; }
    &:nth-child(2) { height: 13px; }
    &:nth-child(3) { height: 20px; }
    &:nth-child(4) { height: 12px; }
    &:nth-child(5) { height: 16px; }
    &:nth-child(6) { height: 8px; }
  }
}

.float-card-doc {
  top: 4%;
  left: 52%;
  padding: 12px;
  transform: rotate(5deg);
  animation: cardFloat 7s ease-in-out infinite 0.6s;
}

.float-card-qa {
  top: 26%;
  right: 4%;
  padding: 10px 12px;
  gap: 4px;
  transform: rotate(6deg);
  animation: cardFloat 6.5s ease-in-out infinite 0.3s;
}

.qa-bubble {
  width: 26px;
  height: 26px;
  border-radius: 9px 9px 9px 3px;
  background: #4B9BFF;
  color: #FFFFFF;
  font-size: 13px;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.qa-b {
  background: #74B8FF;
  border-radius: 9px 9px 3px 9px;
}

.float-card-note {
  bottom: 16%;
  left: 14%;
  flex-direction: column;
  align-items: flex-start;
  padding: 14px 14px;
  gap: 6px;
  transform: rotate(-5deg);
  animation: cardFloat 7.5s ease-in-out infinite 0.9s;
}

.note-line {
  display: block;
  width: 40px;
  height: 4px;
  border-radius: 3px;
  background: #B9D8FF;

  &.short { width: 24px; }
}

@keyframes cardFloat {
  0%, 100% { translate: 0 0; }
  50% { translate: 0 -7px; }
}

// ---- 右侧卡片 ----
.login-card {
  position: relative;
  display: flex;
  flex-direction: column;
  background: rgba(255, 255, 255, 0.96);
  border: 1px solid rgba(255, 255, 255, 0.9);
  border-radius: 24px;
  padding: 44px 44px 42px;
  box-shadow: 0 28px 64px rgba(38, 100, 190, 0.14), 0 2px 8px rgba(38, 100, 190, 0.05);
  backdrop-filter: blur(8px);
  align-self: center;
}

.card-header {
  margin-bottom: 30px;

  h2 {
    margin: 0 0 8px;
    font-family: var(--font-body);
    font-size: 30px;
    font-weight: 800;
    color: $navy-900;
    letter-spacing: 0.01em;
  }

  p {
    margin: 0;
    font-size: 15px;
    color: $ink-500;
    line-height: 1.6;
  }
}

.form-section {
  animation: fadeSlideIn 0.3s ease-out;
}

@keyframes fadeSlideIn {
  from { opacity: 0; transform: translateY(8px); }
  to { opacity: 1; transform: translateY(0); }
}

// 卡片右下角切换链接
.card-switch {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 4px;
  margin-top: 18px;
  font-size: 13.5px;
  color: $ink-500;
}

.card-switch-link {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 0;
  border: none;
  background: transparent;
  color: $blue-600;
  font-size: 13.5px;
  font-weight: 600;
  font-family: var(--font-body);
  cursor: pointer;
  transition: color 0.15s ease;

  svg {
    transition: transform 0.15s ease;
  }

  &:hover {
    color: #1F7BFF;

    svg {
      transform: translateX(2px);
    }
  }
}

// ---- Element Plus 表单覆盖 ----
:deep(.el-form-item) {
  margin-bottom: 18px;
}

:deep(.el-form-item__label) {
  display: none;
}

:deep(.el-input__wrapper) {
  border-radius: 12px !important;
  border: 1.5px solid #DCE9F8 !important;
  background: #FAFCFF !important;
  box-shadow: none !important;
  padding: 4px 14px !important;
  transition: border-color 0.18s ease, background 0.18s ease, box-shadow 0.18s ease;
}

:deep(.el-input.is-focus .el-input__wrapper) {
  border-color: $blue-500 !important;
  background: #FFFFFF !important;
  box-shadow: 0 0 0 3px rgba(61, 155, 255, 0.14) !important;
}

:deep(.el-input.is-error .el-input__wrapper) {
  border-color: var(--color-error) !important;
}

:deep(.el-input__prefix) {
  color: #7C9BC4;
  margin-right: 4px;
}

:deep(.el-input__inner) {
  font-size: 15px !important;
  font-family: var(--font-body) !important;
  color: $navy-900 !important;
  height: 42px !important;
  line-height: 42px !important;

  &::placeholder {
    color: #9AAAC4 !important;
  }
}

:deep(.el-input__suffix) {
  color: #8FA3C0;
}

:deep(.el-input__suffix-inner) {
  font-size: 17px;
}

:deep(.el-form-item__error) {
  font-size: 12.5px;
  padding-top: 4px;
}

// ---- 提交按钮 ----
.login-submit-btn {
  width: 100%;
  height: 48px;
  margin-top: 8px;
  border: none;
  border-radius: 999px;
  background: linear-gradient(120deg, #1E86FF 0%, #45A4FF 100%);
  color: #FFFFFF;
  font-size: 16px;
  font-weight: 600;
  font-family: var(--font-body);
  letter-spacing: 0.06em;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  box-shadow: 0 10px 22px rgba(46, 139, 255, 0.28);
  transition: transform 0.15s ease, box-shadow 0.15s ease, filter 0.15s ease;

  &:hover:not(:disabled) {
    transform: translateY(-1px);
    box-shadow: 0 14px 28px rgba(46, 139, 255, 0.34);
    filter: brightness(1.03);
  }

  &:active:not(:disabled) {
    transform: translateY(0);
  }

  &:disabled {
    opacity: 0.66;
    cursor: not-allowed;
  }
}

.btn-spinner {
  display: inline-block;
  width: 16px;
  height: 16px;
  border: 2px solid rgba(255, 255, 255, 0.35);
  border-top-color: #FFFFFF;
  border-radius: 50%;
  animation: spin 0.6s linear infinite;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}

// ---- 底部备案 ----
.page-footer {
  position: relative;
  z-index: 2;
  text-align: center;
  font-size: 13px;
  line-height: 20px;
  color: #7F95B5;

  a {
    color: inherit;

    &:hover {
      color: $navy-800;
    }
  }
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(lg) {
  .login-page {
    padding: 22px 32px 14px;
  }

  .hero-area {
    padding-left: 24px;
  }
}

@include respond-to(md) {
  .login-page {
    padding: 18px 20px 12px;
    min-height: 100dvh;
  }

  .brand-logo-wrap {
    width: 46px;
    height: 46px;
  }

  .brand-name {
    font-size: 30px;
  }

  .login-content {
    grid-template-columns: 1fr;
    gap: 14px;
    padding-top: 10px;
  }

  .hero-area {
    padding: 0 4px;
    text-align: center;
  }

  .hero-title {
    font-size: clamp(32px, 7vw, 44px);
    align-items: center;
  }

  .hero-swoosh {
    width: 180px;
    right: -12px;
    bottom: -12px;
  }

  .hero-subtitle {
    justify-content: center;
    font-size: 14px;
    margin-top: 14px;
  }

  .hero-illustration {
    height: 200px;
    margin: 0 auto;
  }

  .float-card-doc {
    display: none;
  }

  .float-card-audio {
    top: 10%;
    left: 2%;
    transform: scale(0.86) rotate(-4deg);
  }

  .float-card-qa {
    top: 12%;
    right: 2%;
    transform: scale(0.86) rotate(6deg);
  }

  .float-card-note {
    display: none;
  }

  .login-card {
    padding: 30px 22px 30px;
    border-radius: 22px;
  }

  .card-header h2 {
    font-size: 24px;
  }
}

@include respond-to(sm) {
  .login-page {
    padding: 14px 14px 10px;
  }

  .top-bar {
    gap: 10px;
  }

  .hero-illustration {
    height: 170px;
  }

  .hero-subtitle {
    gap: 7px;
    letter-spacing: 0.04em;
  }

  .card-header {
    margin-bottom: 20px;

    p {
      font-size: 14px;
    }
  }

  .login-card {
    padding: 26px 18px 26px;
  }
}
</style>
