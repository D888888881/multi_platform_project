<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api } from '../../api/client'
import { useAuth } from '../../stores/auth'

const { canEditInventory } = useAuth()
const allowed = computed(() => canEditInventory.value)

const loading = ref(false)
const saving = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)
const text = ref('')
const note = ref('')
const count = ref(0)
const updatedBy = ref('')
const updatedAt = ref<string | null>(null)

async function load() {
  if (!allowed.value) return
  loading.value = true
  error.value = null
  msg.value = null
  try {
    const data = await api.manualZeroWhitelistGet()
    text.value = data.text || (data.skus || []).join('\n')
    count.value = data.count ?? (data.skus || []).length
    note.value = data.note || ''
    updatedBy.value = data.updated_by || ''
    updatedAt.value = data.updated_at || null
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function save() {
  if (!allowed.value) return
  saving.value = true
  error.value = null
  msg.value = null
  try {
    const data = await api.manualZeroWhitelistSave({
      text: text.value,
      note: note.value,
    })
    count.value = data.count ?? (data.skus || []).length
    text.value = data.text || (data.skus || []).join('\n')
    updatedBy.value = data.updated_by || ''
    updatedAt.value = data.updated_at || null
    msg.value = `已保存 ${count.value} 个 SKU`
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="page">
    <header class="head hero-dark accent-blue">
      <div>
        <p class="eyebrow">TikTok · Inventory</p>
        <h1>库存调零白名单</h1>
        <p class="hero-desc muted">
          列入白名单的本地 SKU，在 SKU 链接页可无视共同体库存上限（默认 ≤10）执行一键调零。
          每行一个 SKU，支持粘贴逗号分隔列表。
        </p>
      </div>
      <div v-if="allowed" class="head-tools">
        <button type="button" class="btn btn-primary" :disabled="loading || saving" @click="save">
          {{ saving ? '保存中…' : '保存白名单' }}
        </button>
      </div>
    </header>

    <p v-if="!allowed" class="banner-warn">
      仅超级管理员或团队管理员可编辑调零白名单。若权限已变更，请重新登录后再试。
    </p>
    <p v-if="error" class="banner-err">{{ error }}</p>
    <p v-if="msg" class="banner-ok">{{ msg }}</p>

    <div v-if="allowed" class="panel">
      <div class="panel-head">
        <span>当前 {{ count }} 个 SKU</span>
        <span v-if="updatedAt" class="muted">
          上次保存：{{ updatedAt }}
          <template v-if="updatedBy"> · {{ updatedBy }}</template>
        </span>
      </div>
      <label class="field">
        <span>本地 SKU 列表</span>
        <textarea
          v-model="text"
          rows="18"
          spellcheck="false"
          placeholder="每行一个 local_sku&#10;例如：&#10;ABC-001&#10;ABC-002"
          :disabled="loading || saving"
        />
      </label>
      <label class="field">
        <span>备注（可选）</span>
        <input v-model="note" type="text" placeholder="例如：清仓 SKU" :disabled="loading || saving" />
      </label>
    </div>
  </div>
</template>

<style scoped>
.page {
  padding: 20px 24px 40px;
  max-width: 900px;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 16px;
}
.head h1 {
  margin: 0 0 6px;
  font-size: 22px;
}
.muted {
  color: #86868b;
  font-size: 13px;
}
.head-tools {
  display: flex;
  gap: 10px;
  align-items: flex-end;
}
.banner-warn,
.banner-err,
.banner-ok {
  padding: 10px 14px;
  border-radius: 10px;
  font-size: 13px;
  margin-bottom: 12px;
}
.banner-warn {
  background: #fff8eb;
  border: 1px solid rgba(255, 159, 10, 0.35);
  color: #7a5a00;
}
.banner-err {
  background: #fff2f2;
  border: 1px solid rgba(255, 59, 48, 0.35);
  color: #a01000;
}
.banner-ok {
  background: #edfbf3;
  border: 1px solid rgba(52, 199, 89, 0.35);
  color: #0a5c28;
}
.panel {
  background: #fff;
  border-radius: 14px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  padding: 16px;
}
.panel-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 12px;
  font-size: 13px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-bottom: 12px;
  font-size: 12px;
  color: #86868b;
}
.field textarea,
.field input {
  font-family: ui-monospace, monospace;
  font-size: 13px;
  padding: 10px 12px;
  border-radius: 10px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  resize: vertical;
}
.field input {
  font-family: inherit;
}
.btn {
  padding: 8px 16px;
  border-radius: 10px;
  border: none;
  cursor: pointer;
  font-size: 13px;
}
.btn-primary {
  background: #0071e3;
  color: #fff;
}
.btn-primary:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
