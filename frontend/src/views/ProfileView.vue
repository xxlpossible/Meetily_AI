<script setup lang="ts">
// ============================================================
// ProfileView — 用户信息编辑
// 功能：可编辑用户头像、昵称、修改密码、绑定的电话号码
// ============================================================
import { ref, reactive, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import type { FormInstance, FormRules, UploadRequestOptions } from 'element-plus'
import DefaultLayout from '@/layouts/DefaultLayout.vue'
import { useAuthStore, useMeetingStore } from '@/stores'
import defaultAvatarUrl from '@/assets/default-avatar.png'

const router = useRouter()
const auth = useAuthStore()
const meetingStore = useMeetingStore()

function getErrorMessage(e: any, fallback: string): string {
  return e?.response?.data?.detail || e?.message || fallback
}

const activeTab = ref<'profile' | 'password' | 'phone'>('profile')

// ========== 资料编辑 ==========
const profileFormRef = ref<FormInstance>()
const profileForm = reactive({ username: '' })
const savingProfile = ref(false)
const uploadingAvatar = ref(false)

const profileRules: FormRules = {
  username: [
    { required: true, message: '请输入昵称', trigger: 'blur' },
    { pattern: /^[a-zA-Z][a-zA-Z0-9_]{2,19}$/, message: '3-20位，字母开头，仅含字母、数字、下划线', trigger: 'blur' },
  ],
}

function beforeAvatarUpload(file: File): boolean {
  if (!/^image\/(png|jpe?g|gif|webp)$/.test(file.type)) {
    ElMessage.error('请上传 png/jpg/gif/webp 格式图片')
    return false
  }
  if (file.size > 2 * 1024 * 1024) {
    ElMessage.error('图片大小不能超过 2MB')
    return false
  }
  return true
}

async function handleAvatarUpload(options: UploadRequestOptions) {
  uploadingAvatar.value = true
  try {
    await auth.uploadAvatar(options.file as File)
    ElMessage.success('头像已更新')
    options.onSuccess?.({})
  } catch (e: any) {
    ElMessage.error(getErrorMessage(e, '头像上传失败，请稍后重试'))
    options.onError?.(e)
  } finally {
    uploadingAvatar.value = false
  }
}

async function handleSaveProfile() {
  const valid = await profileFormRef.value?.validate().catch(() => false)
  if (!valid) return
  savingProfile.value = true
  try {
    const payload: { username?: string } = {}
    if (profileForm.username !== auth.username) payload.username = profileForm.username
    if (Object.keys(payload).length === 0) {
      ElMessage.info('没有需要保存的修改')
      return
    }
    await auth.updateProfile(payload)
    ElMessage.success('资料已更新')
  } catch (e: any) {
    ElMessage.error(getErrorMessage(e, '保存失败，请稍后重试'))
  } finally {
    savingProfile.value = false
  }
}

// ========== 修改密码 ==========
const pwdFormRef = ref<FormInstance>()
const pwdForm = reactive({ oldPassword: '', newPassword: '', confirmPassword: '' })
const changingPwd = ref(false)

const newPasswordValidator = (_rule: any, value: string, cb: (err?: Error) => void) => {
  if (!value) {
    cb(new Error('请输入新密码'))
    return
  }
  if (value.length < 8 || value.length > 20) {
    cb(new Error('新密码长度需为 8-20 位'))
    return
  }
  if (!/[A-Za-z]/.test(value) || !/\d/.test(value)) {
    cb(new Error('新密码必须同时包含字母和数字'))
    return
  }
  cb()
}

const pwdRules: FormRules = {
  oldPassword: [{ required: true, message: '请输入原密码', trigger: 'blur' }],
  newPassword: [{ validator: newPasswordValidator, trigger: 'blur' }],
  confirmPassword: [
    { required: true, message: '请再次输入新密码', trigger: 'blur' },
    {
      validator: (_rule, value, cb) => {
        if (value !== pwdForm.newPassword) cb(new Error('两次输入的新密码不一致'))
        else cb()
      },
      trigger: 'blur',
    },
  ],
}

async function handleChangePassword() {
  const valid = await pwdFormRef.value?.validate().catch(() => false)
  if (!valid) return
  changingPwd.value = true
  try {
    await auth.changePassword({
      old_password: pwdForm.oldPassword,
      new_password: pwdForm.newPassword,
      confirm_password: pwdForm.confirmPassword,
    })
    ElMessage.success('密码修改成功，请重新登录')
    pwdFormRef.value?.resetFields()
    pwdForm.oldPassword = ''
    pwdForm.newPassword = ''
    pwdForm.confirmPassword = ''
    auth.logout()
    meetingStore.clearRecentMeetings()
    router.push('/login')
  } catch (e: any) {
    ElMessage.error(getErrorMessage(e, '修改密码失败，请稍后重试'))
  } finally {
    changingPwd.value = false
  }
}

// ========== 绑定手机号 ==========
const phoneFormRef = ref<FormInstance>()
const phoneForm = reactive({ phoneNumber: '' })
const bindingPhone = ref(false)
const phoneRules: FormRules = {
  phoneNumber: [
    { required: true, message: '请输入手机号', trigger: 'blur' },
    { pattern: /^1[3-9]\d{9}$/, message: '请输入正确的 11 位手机号', trigger: 'blur' },
  ],
}

const displayPhone = computed(() => auth.phoneMasked || '未绑定手机号')
const phoneActionLabel = computed(() => (auth.phoneBound ? '更换手机号' : '绑定手机号'))

async function handleBindPhone() {
  const valid = await phoneFormRef.value?.validate().catch(() => false)
  if (!valid) return
  bindingPhone.value = true
  try {
    await auth.updatePhone(phoneForm.phoneNumber.trim())
    ElMessage.success(auth.phoneBound ? '手机号已更新' : '手机号已绑定')
    phoneForm.phoneNumber = ''
    phoneFormRef.value?.resetFields()
  } catch (e: any) {
    ElMessage.error(getErrorMessage(e, '手机号更新失败，请稍后重试'))
  } finally {
    bindingPhone.value = false
  }
}

onMounted(() => {
  profileForm.username = auth.username
  auth.fetchProfile()
})
</script>

<template>
  <DefaultLayout>
    <div class="profile-page">
      <!-- ========== 页头 ========== -->
      <div class="page-head">
        <h1 class="page-title">用户中心</h1>
        <p class="page-subtitle">管理您的头像、昵称、密码与绑定手机号</p>
      </div>

      <div class="profile-grid">
        <!-- 左侧：用户资料摘要卡 -->
        <aside class="profile-summary">
          <div class="summary-avatar">
            <img :src="auth.avatar || defaultAvatarUrl" alt="头像" />
          </div>
          <div class="summary-name">{{ auth.username || '未登录用户' }}</div>
          <div class="summary-phone">{{ displayPhone }}</div>
          <div class="summary-badges">
            <span class="summary-badge" :class="{ on: auth.phoneBound }">
              {{ auth.phoneBound ? '已绑定手机号' : '未绑定手机号' }}
            </span>
          </div>
        </aside>

        <!-- 右侧：编辑区 -->
        <section class="profile-content">
          <nav class="profile-tabs">
            <button
              type="button"
              class="profile-tab"
              :class="{ active: activeTab === 'profile' }"
              @click="activeTab = 'profile'"
            >
              基础资料
            </button>
            <button
              type="button"
              class="profile-tab"
              :class="{ active: activeTab === 'password' }"
              @click="activeTab = 'password'"
            >
              修改密码
            </button>
            <button
              type="button"
              class="profile-tab"
              :class="{ active: activeTab === 'phone' }"
              @click="activeTab = 'phone'"
            >
              绑定手机号
            </button>
          </nav>

          <!-- ===== 基础资料 ===== -->
          <div v-show="activeTab === 'profile'" class="tab-panel">
            <div class="panel-section">
              <h2 class="section-title">头像</h2>
              <div class="avatar-row">
                <div class="avatar-preview">
                  <img :src="auth.avatar || defaultAvatarUrl" class="avatar-img" alt="头像" />
                </div>
                <div class="avatar-actions">
                  <el-upload
                    :show-file-list="false"
                    :auto-upload="true"
                    accept=".png,.jpg,.jpeg,.gif,.webp"
                    :before-upload="beforeAvatarUpload"
                    :http-request="handleAvatarUpload"
                  >
                    <el-button :loading="uploadingAvatar">更换头像</el-button>
                  </el-upload>
                  <p class="avatar-tip">支持 png/jpg/gif/webp，大小不超过 2MB</p>
                </div>
              </div>
            </div>

            <div class="panel-section">
              <h2 class="section-title">昵称</h2>
              <el-form ref="profileFormRef" :model="profileForm" :rules="profileRules" label-position="top">
                <el-form-item prop="username">
                  <template #label><span class="form-label">昵称</span></template>
                  <el-input v-model="profileForm.username" placeholder="3-20位，字母开头" />
                </el-form-item>
                <div class="form-actions">
                  <el-button type="primary" :loading="savingProfile" @click="handleSaveProfile">
                    保存资料
                  </el-button>
                </div>
              </el-form>
            </div>
          </div>

          <!-- ===== 修改密码 ===== -->
          <div v-show="activeTab === 'password'" class="tab-panel">
            <div class="panel-section">
              <h2 class="section-title">修改密码</h2>
              <el-form ref="pwdFormRef" :model="pwdForm" :rules="pwdRules" label-position="top">
                <el-form-item prop="oldPassword">
                  <template #label><span class="form-label">原密码</span></template>
                  <el-input v-model="pwdForm.oldPassword" type="password" show-password placeholder="请输入原密码" />
                </el-form-item>
                <el-form-item prop="newPassword">
                  <template #label><span class="form-label">新密码</span></template>
                  <el-input v-model="pwdForm.newPassword" type="password" show-password placeholder="8-20位，含字母和数字" />
                </el-form-item>
                <el-form-item prop="confirmPassword">
                  <template #label><span class="form-label">确认新密码</span></template>
                  <el-input
                    v-model="pwdForm.confirmPassword"
                    type="password"
                    show-password
                    placeholder="再次输入新密码"
                    @keyup.enter="handleChangePassword"
                  />
                </el-form-item>
                <div class="form-actions">
                  <el-button type="primary" :loading="changingPwd" @click="handleChangePassword">
                    确认修改
                  </el-button>
                </div>
              </el-form>
            </div>
          </div>

          <!-- ===== 绑定手机号 ===== -->
          <div v-show="activeTab === 'phone'" class="tab-panel">
            <div class="panel-section">
              <h2 class="section-title">绑定的电话号码</h2>
              <div class="current-phone-box">
                <div class="current-phone-label">当前绑定号码</div>
                <div class="current-phone-value" :class="{ unbound: !auth.phoneBound }">
                  {{ displayPhone }}
                </div>
              </div>
              <el-form ref="phoneFormRef" :model="phoneForm" :rules="phoneRules" label-position="top">
                <el-form-item prop="phoneNumber">
                  <template #label><span class="form-label">{{ phoneActionLabel }}</span></template>
                  <el-input
                    v-model="phoneForm.phoneNumber"
                    maxlength="11"
                    placeholder="请输入 11 位手机号"
                    @keyup.enter="handleBindPhone"
                  />
                </el-form-item>
                <p class="phone-tip">手机号仅用于账号安全验证与通知，页面中只展示脱敏后的号码。</p>
                <div class="form-actions">
                  <el-button type="primary" :loading="bindingPhone" @click="handleBindPhone">
                    {{ auth.phoneBound ? '更换手机号' : '绑定手机号' }}
                  </el-button>
                </div>
              </el-form>
            </div>
          </div>
        </section>
      </div>
    </div>
  </DefaultLayout>
</template>

<style scoped lang="scss">
@use '@/styles/mixins.scss' as *;

.profile-page {
  max-width: 980px;
  margin: 0 auto;
  padding: 28px 32px 48px;
}

.page-head {
  margin-bottom: 22px;
}

.page-title {
  font-family: var(--font-body);
  font-size: 22px;
  font-weight: 700;
  color: var(--color-stone-800);
}

.page-subtitle {
  font-size: 14px;
  color: var(--color-stone-500);
  margin-top: 4px;
}

.profile-grid {
  display: grid;
  grid-template-columns: 260px 1fr;
  gap: 18px;
  align-items: start;
}

// ============================================================
// 左侧摘要卡
// ============================================================
.profile-summary {
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: var(--radius-xl);
  padding: 26px 20px;
  text-align: center;
  box-shadow: var(--shadow-sm);
}

.summary-avatar {
  width: 78px;
  height: 78px;
  border-radius: 50%;
  overflow: hidden;
  margin: 0 auto 14px;
  border: 2px solid var(--color-stone-100);
  background: var(--color-stone-100);

  img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
}

.summary-name {
  font-size: 17px;
  font-weight: 600;
  color: var(--color-stone-800);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.summary-phone {
  font-size: 13px;
  color: var(--color-stone-500);
  margin-top: 4px;
}

.summary-badges {
  margin-top: 14px;
  display: flex;
  justify-content: center;
}

.summary-badge {
  padding: 4px 12px;
  border-radius: 20px;
  font-size: 12px;
  font-weight: 600;
  background: var(--color-stone-100);
  color: var(--color-stone-500);

  &.on {
    background: #ECFDF5;
    color: #065F46;
  }
}

// ============================================================
// 右侧编辑区
// ============================================================
.profile-content {
  background: #FFFFFF;
  border: 1px solid var(--color-stone-200);
  border-radius: var(--radius-xl);
  box-shadow: var(--shadow-sm);
  overflow: hidden;
}

.profile-tabs {
  display: flex;
  gap: 4px;
  padding: 14px 18px 0;
  border-bottom: 1px solid var(--color-stone-100);
}

.profile-tab {
  padding: 10px 16px;
  border: none;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--color-stone-500);
  font-size: 15px;
  font-weight: 500;
  font-family: var(--font-body);
  cursor: pointer;
  transition: all 0.15s;
  margin-bottom: -1px;

  &:hover { color: var(--color-stone-800); }

  &.active {
    color: var(--color-stone-900);
    font-weight: 600;
    border-bottom-color: var(--color-stone-900);
  }
}

.tab-panel {
  padding: 24px 26px 28px;
}

.panel-section {
  margin-bottom: 26px;

  &:last-child { margin-bottom: 0; }
}

.section-title {
  font-family: var(--font-body);
  font-size: 15px;
  font-weight: 600;
  color: var(--color-stone-700);
  margin-bottom: 14px;
}

.avatar-row {
  display: flex;
  align-items: center;
  gap: 20px;
}

.avatar-preview {
  width: 72px;
  height: 72px;
  border-radius: 50%;
  overflow: hidden;
  flex-shrink: 0;
  border: 1px solid var(--color-stone-200);
  background: var(--color-stone-50);
}

.avatar-img {
  width: 100%;
  height: 100%;
  object-fit: cover;
  display: block;
}

.avatar-tip {
  font-size: 13px;
  color: var(--color-stone-400);
  margin-top: 8px;
}

.form-label {
  font-size: 14px;
  font-weight: 600;
  color: var(--color-stone-600);
}

.form-actions {
  margin-top: 4px;
}

.current-phone-box {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 14px 16px;
  border-radius: 12px;
  background: var(--color-stone-50);
  border: 1px solid var(--color-stone-200);
  margin-bottom: 16px;
}

.current-phone-label {
  font-size: 13px;
  color: var(--color-stone-500);
}

.current-phone-value {
  font-size: 16px;
  font-weight: 600;
  color: var(--color-stone-800);
  letter-spacing: 0.04em;

  &.unbound {
    color: var(--color-stone-400);
    font-weight: 500;
    font-size: 14px;
    letter-spacing: 0;
  }
}

.phone-tip {
  font-size: 13px;
  color: var(--color-stone-400);
  margin: -6px 0 14px;
}

:deep(.el-form-item) {
  margin-bottom: 20px;
}

:deep(.el-form-item__label) {
  margin-bottom: 6px;
  padding-bottom: 0;
}

:deep(.el-input__wrapper) {
  border-radius: 12px !important;
  border: 1px solid var(--color-stone-200) !important;
  background: var(--color-stone-50) !important;
  box-shadow: none !important;
  padding: 4px 14px !important;
  transition: all 0.2s;
}

:deep(.el-input.is-focus .el-input__wrapper) {
  border-color: var(--color-stone-500) !important;
  background: #FFFFFF !important;
  box-shadow: 0 0 0 3px rgba(16, 18, 22, 0.05) !important;
}

:deep(.el-input__inner) {
  font-size: 15px !important;
  font-family: var(--font-body) !important;
  color: var(--color-stone-800) !important;
  height: 40px !important;
  line-height: 40px !important;

  &::placeholder { color: var(--color-stone-400) !important; }
}

:deep(.el-form-item__error) {
  font-size: 13px;
  padding-top: 4px;
}

:deep(.el-button--primary) {
  border-radius: 10px;
  padding: 9px 22px;
  font-weight: 600;
}

// ============================================================
// 响应式
// ============================================================
@include respond-to(md) {
  .profile-page {
    padding: 22px 20px 40px;
  }

  .profile-grid {
    grid-template-columns: 1fr;
  }

  .profile-summary {
    display: flex;
    align-items: center;
    gap: 14px;
    text-align: left;
    padding: 18px;
  }

  .summary-avatar {
    width: 56px;
    height: 56px;
    margin: 0;
    flex-shrink: 0;
  }

  .summary-badges {
    margin-top: 0;
    margin-left: auto;
  }
}

@include respond-to(sm) {
  .profile-page {
    padding: 16px 14px 30px;
  }

  .profile-tabs {
    overflow-x: auto;
    @include scroll-x;
  }

  .profile-tab {
    flex-shrink: 0;
    padding: 9px 12px;
    font-size: 14px;
  }

  .tab-panel {
    padding: 18px 16px 22px;
  }

  .avatar-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 12px;
  }

  .avatar-preview {
    width: 64px;
    height: 64px;
  }

  .summary-badges {
    display: none;
  }
}
</style>
