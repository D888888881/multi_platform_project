<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type SkuAliasGroupItem,
  type SkuAliasMemberItem,
  type SkuNamingRuleItem,
} from '../../api/client'
import { useAuth } from '../../stores/auth'

const { isSuperAdmin, isFinance } = useAuth()
const canEdit = computed(() => isSuperAdmin.value || isFinance.value)

const ROLE_OPTIONS = [
  { value: 'multi', label: '多平台SKU' },
  { value: 'tk', label: 'TK平台SKU' },
  { value: 'supplier', label: '新供应商SKU' },
  { value: 'extra', label: '其它别名' },
] as const

function roleLabel(role: string) {
  return ROLE_OPTIONS.find((o) => o.value === role)?.label || role
}

function defaultMemberRows(): SkuAliasMemberItem[] {
  return [
    { local_sku: '', role: 'multi' },
    { local_sku: '', role: 'tk' },
    { local_sku: '', role: 'supplier' },
  ]
}

function membersFromRow(row: SkuAliasGroupItem): SkuAliasMemberItem[] {
  if (row.members?.length) {
    return row.members.map((m) => ({ local_sku: m.local_sku, role: m.role }))
  }
  const out: SkuAliasMemberItem[] = []
  if (row.multi_sku) out.push({ local_sku: row.multi_sku, role: 'multi' })
  if (row.tk_sku) out.push({ local_sku: row.tk_sku, role: 'tk' })
  if (row.supplier_sku) out.push({ local_sku: row.supplier_sku, role: 'supplier' })
  return out.length ? out : defaultMemberRows()
}

const tab = ref<'alias' | 'naming'>('alias')
const loading = ref(false)
const error = ref<string | null>(null)
const msg = ref<string | null>(null)

const items = ref<SkuAliasGroupItem[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const q = ref('')
const qDraft = ref('')

const namingRules = ref<SkuNamingRuleItem[]>([])
const parseInput = ref('')
const parseResult = ref<string>('')

const editOpen = ref(false)
const editId = ref<number | null>(null)
const formMembers = ref<SkuAliasMemberItem[]>(defaultMemberRows())
const formNote = ref('')
const saving = ref(false)
const importing = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

function showMsg(t: string) {
  msg.value = t
  error.value = null
}

async function loadAlias() {
  loading.value = true
  error.value = null
  try {
    const data = await api.skuAliasGroups({
      q: q.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    if (data.seed?.alias && (data.seed.alias as { ok?: boolean }).ok) {
      showMsg(`已从 Excel 灌入映射 ${(data.seed.alias as { groups?: number }).groups || 0} 组`)
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function loadNaming() {
  loading.value = true
  error.value = null
  try {
    const data = await api.skuNamingRules()
    namingRules.value = data.items
  } catch (e) {
    error.value = e instanceof Error ? e.message : '加载失败'
  } finally {
    loading.value = false
  }
}

async function load() {
  if (tab.value === 'alias') await loadAlias()
  else await loadNaming()
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  page.value = 1
  void loadAlias()
}

function onClearSearch() {
  qDraft.value = ''
  q.value = ''
  page.value = 1
  void loadAlias()
}

function openCreate() {
  editId.value = null
  formMembers.value = defaultMemberRows()
  formNote.value = ''
  editOpen.value = true
}

function openEdit(row: SkuAliasGroupItem) {
  editId.value = row.id
  formMembers.value = membersFromRow(row)
  formNote.value = row.note || ''
  editOpen.value = true
}

function addMemberRow() {
  if (formMembers.value.length >= 20) return
  formMembers.value.push({ local_sku: '', role: 'extra' })
}

function removeMemberRow(index: number) {
  if (formMembers.value.length <= 1) return
  formMembers.value.splice(index, 1)
}

async function saveGroup() {
  if (!canEdit.value) return
  const members = formMembers.value
    .map((m) => ({ local_sku: m.local_sku.trim(), role: m.role || 'extra' }))
    .filter((m) => m.local_sku)
  if (!members.length) {
    error.value = '至少添加一个 SKU 成员'
    return
  }
  saving.value = true
  error.value = null
  try {
    await api.skuAliasGroupUpsert({
      id: editId.value || undefined,
      members,
      note: formNote.value.trim(),
    })
    editOpen.value = false
    showMsg('已保存')
    await loadAlias()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '保存失败'
  } finally {
    saving.value = false
  }
}

async function removeGroup(row: SkuAliasGroupItem) {
  if (!canEdit.value) return
  if (!confirm(`删除共同体 ${row.canonical_sku}？`)) return
  try {
    await api.skuAliasGroupDelete(row.id)
    showMsg('已删除')
    await loadAlias()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '删除失败'
  }
}

async function importDefault() {
  if (!canEdit.value) return
  if (!confirm('将用默认 Excel 全量覆盖映射与命名规则，确认？')) return
  importing.value = true
  try {
    const data = await api.skuAliasImportDefault()
    showMsg(
      `导入完成：映射 ${data.alias?.groups ?? 0} 组 / 规则 ${data.naming?.count ?? 0} 条`,
    )
    await load()
  } catch (e) {
    error.value = e instanceof Error ? e.message : '导入失败'
  } finally {
    importing.value = false
  }
}

async function onFile(e: Event) {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file || !canEdit.value) return
  importing.value = true
  try {
    const data = await api.skuAliasImportFile(file)
    showMsg(
      `导入完成：映射 ${data.alias?.groups ?? 0} 组 / 规则 ${data.naming?.count ?? 0} 条`,
    )
    await load()
  } catch (err) {
    error.value = err instanceof Error ? err.message : '导入失败'
  } finally {
    importing.value = false
    input.value = ''
  }
}

async function runParse() {
  const s = parseInput.value.trim()
  if (!s) return
  try {
    const data = await api.skuNamingParse(s)
    parseResult.value = JSON.stringify(data, null, 2)
  } catch (e) {
    parseResult.value = e instanceof Error ? e.message : '解析失败'
  }
}

watch([page, pageSize, tab], () => {
  void load()
})

onMounted(() => {
  void load()
})
</script>

<template>
  <div class="map-rules">
    <header class="head hero-dark accent-cyan">
      <div>
        <p class="eyebrow">TikTok · Config</p>
        <h1 class="section-title">映射和规则</h1>
        <p class="muted">
          多产品库存共同体（多个别名 SKU 共享库存，支持 3～20 个成员）与商家 SKU 命名规则。解析逻辑以代码为准，说明可在此维护。
        </p>
      </div>
      <div class="head-actions" v-if="canEdit">
        <button type="button" class="btn btn-sm" :disabled="importing" @click="importDefault">
          {{ importing ? '导入中…' : '从默认 Excel 覆盖导入' }}
        </button>
        <button type="button" class="btn btn-sm" @click="fileInput?.click()">上传 Excel</button>
        <input ref="fileInput" type="file" accept=".xlsx,.xls" hidden @change="onFile" />
      </div>
    </header>

    <div class="tabs">
      <button type="button" :class="{ active: tab === 'alias' }" @click="tab = 'alias'">
        多产品映射
      </button>
      <button type="button" :class="{ active: tab === 'naming' }" @click="tab = 'naming'">
        命名规则
      </button>
    </div>

    <p v-if="msg" class="ok">{{ msg }}</p>
    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="loading" class="muted">加载中…</p>

    <section v-show="tab === 'alias'">
      <form class="toolbar" @submit="onSearch">
        <input
          v-model="qDraft"
          type="search"
          placeholder="搜索本地/别名 SKU"
        />
        <button type="submit" class="btn btn-sm btn-primary">搜索</button>
        <button
          v-if="q"
          type="button"
          class="btn btn-sm"
          @click="onClearSearch"
        >
          清除
        </button>
        <button v-if="canEdit" type="button" class="btn btn-sm btn-primary" @click="openCreate">
          新增共同体
        </button>
      </form>

      <div class="table-wrap">
        <table class="data-table">
          <thead>
            <tr>
              <th>成员 SKU</th>
              <th>主SKU</th>
              <th>备注</th>
              <th v-if="canEdit">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="!loading && items.length === 0">
              <td :colspan="canEdit ? 4 : 3" class="muted">暂无映射</td>
            </tr>
            <tr v-for="r in items" :key="r.id">
              <td>
                <ul class="member-list">
                  <li v-for="(m, idx) in membersFromRow(r)" :key="`${r.id}-${idx}`">
                    <span class="role-tag" :data-role="m.role">{{ roleLabel(m.role) }}</span>
                    <span class="mono">{{ m.local_sku }}</span>
                  </li>
                </ul>
              </td>
              <td class="mono">{{ r.canonical_sku }}</td>
              <td class="muted note-cell">{{ r.note || '—' }}</td>
              <td v-if="canEdit">
                <button type="button" class="btn btn-sm" @click="openEdit(r)">编辑</button>
                <button type="button" class="btn btn-sm" @click="removeGroup(r)">删除</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />
    </section>

    <section v-show="tab === 'naming'" class="naming">
      <div class="parse-box">
        <label>
          试解析卖家 SKU
          <input v-model="parseInput" type="text" placeholder="如 AFS-MX108-4-1pcs--k1" />
        </label>
        <button type="button" class="btn btn-sm btn-primary" @click="runParse">解析</button>
        <pre v-if="parseResult" class="parse-out">{{ parseResult }}</pre>
      </div>

      <div class="rule-list">
        <article v-for="r in namingRules" :key="r.id" class="rule-card">
          <h3>{{ r.title || r.category || `规则 #${r.id}` }}</h3>
          <pre class="rule-body">{{ r.rule_text }}</pre>
          <p v-if="r.example_text" class="muted"><b>举例</b>：{{ r.example_text }}</p>
          <p v-if="r.note" class="muted"><b>备注</b>：{{ r.note }}</p>
        </article>
        <p v-if="!loading && namingRules.length === 0" class="muted">暂无命名规则说明</p>
      </div>
    </section>

    <div v-if="editOpen" class="modal-mask" @click.self="editOpen = false">
      <div class="modal" role="dialog">
        <h2>{{ editId ? '编辑共同体' : '新增共同体' }}</h2>
        <p class="muted modal-hint">可添加 3～20 个 SKU 成员；Excel 导入时第 4、5 列及以后自动记为「其它别名」。</p>

        <div class="member-editor">
          <div v-for="(m, idx) in formMembers" :key="idx" class="member-row">
            <select v-model="m.role" class="role-select">
              <option v-for="opt in ROLE_OPTIONS" :key="opt.value" :value="opt.value">
                {{ opt.label }}
              </option>
            </select>
            <input v-model="m.local_sku" type="text" placeholder="本地 SKU" />
            <button
              type="button"
              class="btn btn-sm btn-icon"
              title="移除"
              :disabled="formMembers.length <= 1"
              @click="removeMemberRow(idx)"
            >
              ×
            </button>
          </div>
          <button
            type="button"
            class="btn btn-sm add-member-btn"
            :disabled="formMembers.length >= 20"
            @click="addMemberRow"
          >
            + 添加成员
          </button>
        </div>

        <label>备注<input v-model="formNote" /></label>
        <div class="modal-actions">
          <button type="button" class="btn btn-sm" @click="editOpen = false">取消</button>
          <button type="button" class="btn btn-sm btn-primary" :disabled="saving" @click="saveGroup">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.map-rules {
  width: 100%;
  box-sizing: border-box;
  padding: 20px 24px 40px;
}
.head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  margin-bottom: 16px;
}
.head > div:first-child {
  flex: 1;
  min-width: 0;
}
.head .muted {
  max-width: 52em;
}
.head-actions {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  flex-shrink: 0;
}
.tabs {
  display: flex;
  gap: 8px;
  margin-bottom: 14px;
}
.tabs button {
  border: 1px solid var(--border);
  background: #fff;
  padding: 8px 14px;
  border-radius: 8px;
  cursor: pointer;
}
.tabs button.active {
  background: var(--menu-active-bg, #f0f0f0);
  font-weight: 600;
}
.toolbar {
  display: flex;
  gap: 8px;
  margin-bottom: 12px;
  align-items: center;
}
.toolbar input {
  flex: 1;
  max-width: 420px;
  min-width: 200px;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.table-wrap {
  width: 100%;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #fff;
}
.map-rules :deep(.data-table) {
  width: 100%;
  margin: 0;
}
.map-rules :deep(.data-table th),
.map-rules :deep(.data-table td) {
  padding: 10px 14px;
  vertical-align: top;
}
.member-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
.member-list li {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.role-tag {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  background: #eef2ff;
  color: #3730a3;
  white-space: nowrap;
}
.role-tag[data-role='multi'] {
  background: #ecfdf5;
  color: #047857;
}
.role-tag[data-role='tk'] {
  background: #fef3c7;
  color: #b45309;
}
.role-tag[data-role='supplier'] {
  background: #fce7f3;
  color: #be185d;
}
.role-tag[data-role='extra'] {
  background: #f3f4f6;
  color: #4b5563;
}
.note-cell {
  max-width: 160px;
  word-break: break-word;
}
.mono {
  font-family: ui-monospace, monospace;
  font-size: 13px;
}
.ok {
  color: #1a7f37;
}
.err {
  color: #cf222e;
}
.naming {
  display: grid;
  grid-template-columns: minmax(280px, 360px) 1fr;
  gap: 16px;
  align-items: start;
}
.parse-box {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
  background: #fafafa;
  border-radius: 12px;
  border: 1px solid var(--border);
  position: sticky;
  top: 12px;
}
.parse-box label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  width: 100%;
}
.parse-box input {
  width: 100%;
  box-sizing: border-box;
  padding: 8px 10px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.parse-out {
  width: 100%;
  box-sizing: border-box;
  background: #111;
  color: #e6e6e6;
  padding: 10px;
  border-radius: 8px;
  font-size: 12px;
  overflow: auto;
  max-height: 320px;
  margin: 0;
}
.rule-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.rule-card {
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 14px 16px;
  background: #fff;
}
.rule-card h3 {
  margin: 0 0 8px;
  font-size: 15px;
}
.rule-body {
  white-space: pre-wrap;
  font-size: 13px;
  margin: 0 0 8px;
}
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(0, 0, 0, 0.35);
  display: grid;
  place-items: center;
  z-index: 50;
}
.modal {
  width: min(560px, 92vw);
  max-height: 90vh;
  overflow-y: auto;
  background: #fff;
  border-radius: 12px;
  padding: 18px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.modal-hint {
  margin: 0;
  font-size: 12px;
}
.modal label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}
.modal input {
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.member-editor {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.member-row {
  display: grid;
  grid-template-columns: 130px 1fr 36px;
  gap: 8px;
  align-items: center;
}
.role-select {
  padding: 8px 6px;
  border: 1px solid var(--border);
  border-radius: 8px;
  font-size: 12px;
}
.member-row input {
  padding: 8px;
  border: 1px solid var(--border);
  border-radius: 8px;
}
.btn-icon {
  min-width: 36px;
  padding: 6px;
  font-size: 18px;
  line-height: 1;
}
.add-member-btn {
  align-self: flex-start;
}
.modal-actions {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  margin-top: 8px;
}
@media (max-width: 900px) {
  .naming {
    grid-template-columns: 1fr;
  }
  .parse-box {
    position: static;
  }
  .member-row {
    grid-template-columns: 1fr 36px;
  }
  .role-select {
    grid-column: 1 / -1;
  }
}
</style>
