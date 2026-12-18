<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import PageHero from '../../components/PageHero.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type LangexProductItem,
  type PurchaseHeadwayItem,
  type RefundRateMatrix,
  type RefundRateMonthCol,
  type RefundRateRow,
} from '../../api/client'
import { toast } from '../../composables/toast'
import { useAuth } from '../../stores/auth'
import { formatBeijingTime } from '../../time'

const { isSuperAdmin, isTeamAdmin, isFinance } = useAuth()
const allowed = computed(
  () => isSuperAdmin.value || isTeamAdmin.value || isFinance.value,
)
const route = useRoute()
const router = useRouter()

const tab = ref<'purchase' | 'product' | 'refund'>('purchase')

const items = ref<PurchaseHeadwayItem[]>([])
const page = ref(1)
const pageSize = ref(20)
const total = ref(0)
const q = ref('')
const qDraft = ref('')
const spu = ref('')
const spuDraft = ref('')
const projectGroup = ref('')
const productStatus = ref('')
const productTag = ref('')
const stockAttention = ref('')
const filterOptions = ref<{
  project_groups: string[]
  product_statuses: string[]
  product_tags: string[]
}>({
  project_groups: [],
  product_statuses: [],
  product_tags: [],
})

const loading = ref(false)
const saving = ref(false)
const importing = ref(false)
const sourceFile = ref('')
const sourceExists = ref(false)
const skuInfoFile = ref('')
const skuInfoExists = ref(false)

const imagePreviewOpen = ref(false)
const imagePreviewUrl = ref('')
const imagePreviewTitle = ref('')

function openImagePreview(url: string | undefined | null, title = '') {
  if (!url) return
  imagePreviewUrl.value = url
  imagePreviewTitle.value = title
  imagePreviewOpen.value = true
}

const editOpen = ref(false)
const editMode = ref<'create' | 'edit'>('create')
const formSku = ref('')
const formPlatform = ref('')
const formPurchase = ref<number | ''>('')
const formHeadway = ref<number | ''>('')
const fileInput = ref<HTMLInputElement | null>(null)

const productItems = ref<LangexProductItem[]>([])
const productPage = ref(1)
const productPageSize = ref(20)
const productTotal = ref(0)
const productQ = ref('')
const productQDraft = ref('')
const productSource = ref('')
const productSourceOptions = ref<string[]>([])
const productLoading = ref(false)
const productSyncing = ref(false)
const productLastSync = ref<string | null>(null)

const productEditOpen = ref(false)
const productEditMode = ref<'create' | 'edit'>('create')
const formProductSku = ref('')
const formProductName = ref('')
const formWeightKg = ref<number | ''>('')
const formLengthCm = ref<number | ''>('')
const formWidthCm = ref<number | ''>('')
const formHeightCm = ref<number | ''>('')

const refundMatrix = ref<RefundRateMatrix | null>(null)
const refundLoading = ref(false)
const refundSaving = ref(false)
const refundImporting = ref(false)
const refundGroupDraft = ref('')
const refundMonthYear = ref(2025)
const refundMonthNum = ref<number | ''>('')
const refundFileInput = ref<HTMLInputElement | null>(null)
const cellDraft = ref<Record<string, string>>({})

function refundCellKey(group: string, monthId: number) {
  return `${group}::${monthId}`
}

function formatRefundPct(rate: number | null | undefined) {
  if (rate == null || Number.isNaN(rate)) return '—'
  return `${(rate * 100).toFixed(2)}%`
}

function cellDraftValue(row: RefundRateRow, month: RefundRateMonthCol) {
  const key = refundCellKey(row.project_group, month.id)
  if (cellDraft.value[key] !== undefined) {
    return cellDraft.value[key]
  }
  const raw = row.rates[String(month.id)]
  if (raw == null || Number.isNaN(raw)) return ''
  return (raw * 100).toFixed(4)
}

async function loadRefundRates() {
  if (!allowed.value) return
  refundLoading.value = true
  try {
    refundMatrix.value = await api.profitRefundRates()
    cellDraft.value = {}
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载退货率失败')
  } finally {
    refundLoading.value = false
  }
}

async function saveRefundCell(row: RefundRateRow, month: RefundRateMonthCol) {
  const key = refundCellKey(row.project_group, month.id)
  const text = (cellDraft.value[key] ?? cellDraftValue(row, month)).trim()
  if (!text) return
  const pct = Number(text)
  if (Number.isNaN(pct)) {
    toast.warn('退货率必须是数字（百分数，如 -1.36）')
    return
  }
  refundSaving.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesMutate({
      action: 'update_cell',
      project_group: row.project_group,
      month_id: month.id,
      rate: pct / 100,
    })
    delete cellDraft.value[key]
    showMsg(`已更新 ${row.project_group} · ${month.label}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '保存失败')
  } finally {
    refundSaving.value = false
  }
}

async function addRefundGroup() {
  const name = refundGroupDraft.value.trim()
  if (!name) {
    toast.warn('请输入项目组名称')
    return
  }
  refundSaving.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesMutate({
      action: 'add_group',
      project_group: name,
    })
    refundGroupDraft.value = ''
    showMsg(`已添加项目组 ${name}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '添加失败')
  } finally {
    refundSaving.value = false
  }
}

async function deleteRefundGroup(pg: string) {
  if (!confirm(`确定删除项目组「${pg}」的全部退货率？`)) return
  refundSaving.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesMutate({
      action: 'delete_group',
      project_group: pg,
    })
    showMsg(`已删除 ${pg}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '删除失败')
  } finally {
    refundSaving.value = false
  }
}

async function addRefundMonth() {
  const y = Number(refundMonthYear.value)
  const m = Number(refundMonthNum.value)
  if (!y || !m || m < 1 || m > 12) {
    toast.warn('请填写有效年份与月份（1~12）')
    return
  }
  refundSaving.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesMutate({
      action: 'add_month',
      year: y,
      month: m,
      label: `${m}月退款率`,
    })
    refundMonthNum.value = ''
    showMsg(`已添加 ${y} 年 ${m} 月`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '添加月份失败')
  } finally {
    refundSaving.value = false
  }
}

async function deleteRefundMonth(month: RefundRateMonthCol) {
  if (!confirm(`确定删除「${month.label}」列及全部数据？`)) return
  refundSaving.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesMutate({
      action: 'delete_month',
      month_id: month.id,
    })
    showMsg(`已删除 ${month.label}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '删除月份失败')
  } finally {
    refundSaving.value = false
  }
}

async function onRefundImportDefault() {
  refundImporting.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesImportDefault(refundMonthYear.value)
    showMsg('已从默认 Excel 导入项目组退货率')
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导入失败')
  } finally {
    refundImporting.value = false
  }
}

async function onRefundImportFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  refundImporting.value = true
  try {
    refundMatrix.value = await api.profitRefundRatesImportFile(file, refundMonthYear.value)
    showMsg(`已导入 ${file.name}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导入失败')
  } finally {
    refundImporting.value = false
    input.value = ''
  }
}

function showMsg(text: string) {
  toast.ok(text)
}

const stockAttentionLabel = computed(() => {
  switch (stockAttention.value) {
    case 'attention':
      return '需关注（可卖 ≤7 天）'
    case 'urgent':
      return '紧急（可卖 ≤3 天）'
    case 'low':
      return '低库存（4–7 天）'
    default:
      return ''
  }
})

function applyRouteQuery() {
  const qtab = String(route.query.tab || '')
  if (qtab === 'product' || qtab === 'refund' || qtab === 'purchase') {
    tab.value = qtab
  }
  stockAttention.value = String(route.query.stock_attention || '').trim()
}

function sku360To(localSku: string) {
  return { name: 'tiktok-sku-360', query: { q: localSku } }
}

function fmtDaysLeft(v: number | null | undefined) {
  if (v == null || Number.isNaN(v)) return '—'
  return `${Number(v).toFixed(1)} 天`
}

async function load() {
  if (!allowed.value) return
  loading.value = true
  try {
    const data = await api.profitCosts({
      q: q.value || undefined,
      spu: spu.value || undefined,
      project_group: projectGroup.value || undefined,
      product_status: productStatus.value || undefined,
      product_tag: productTag.value || undefined,
      stock_attention: stockAttention.value || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    items.value = data.items
    total.value = data.total
    page.value = data.page
    pageSize.value = data.page_size
    sourceFile.value = data.source_file
    sourceExists.value = data.source_file_exists
    skuInfoFile.value = data.sku_info_file || data.source_file
    skuInfoExists.value = data.sku_info_file_exists ?? data.source_file_exists
    if (data.filter_options) {
      filterOptions.value = data.filter_options
    }
    if (data.seed && (data.seed as { seeded?: boolean }).seeded) {
      showMsg(
        `已从默认 Excel 首次灌入 ${Number((data.seed as { created?: number }).created || 0)} 条`,
      )
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载失败')
  } finally {
    loading.value = false
  }
}

function onSearch(e: Event) {
  e.preventDefault()
  q.value = qDraft.value.trim()
  spu.value = spuDraft.value.trim()
  page.value = 1
  void load()
}

function resetFilters() {
  qDraft.value = ''
  spuDraft.value = ''
  q.value = ''
  spu.value = ''
  projectGroup.value = ''
  productStatus.value = ''
  productTag.value = ''
  stockAttention.value = ''
  page.value = 1
  router.replace({ path: route.path, query: { tab: 'purchase' } })
  void load()
}

function clearStockAttention() {
  stockAttention.value = ''
  const nextQuery: Record<string, string> = {}
  if (tab.value !== 'purchase') nextQuery.tab = tab.value
  router.replace({ path: route.path, query: nextQuery })
  page.value = 1
  void load()
}

function openCreate() {
  editMode.value = 'create'
  formSku.value = ''
  formPlatform.value = ''
  formPurchase.value = ''
  formHeadway.value = ''
  editOpen.value = true
}

function openEdit(row: PurchaseHeadwayItem) {
  editMode.value = 'edit'
  formSku.value = row.local_sku
  formPlatform.value = row.platform || ''
  formPurchase.value = row.purchase_price
  formHeadway.value = row.headway_price
  editOpen.value = true
}

function closeEdit() {
  if (saving.value) return
  editOpen.value = false
}

async function saveRow() {
  const sku = formSku.value.trim()
  if (!sku) {
    toast.warn('请填写 SKU')
    return
  }
  if (formPurchase.value === '' || formHeadway.value === '') {
    toast.warn('请填写采购价与头程')
    return
  }
  saving.value = true
  try {
    const result = await api.profitCostUpsert({
      local_sku: sku,
      platform: formPlatform.value.trim(),
      purchase_price: Number(formPurchase.value),
      headway_price: Number(formHeadway.value),
      create_only: editMode.value === 'create',
    })
    showMsg(result.created ? `已新增 ${sku}` : `已更新 ${sku}`)
    editOpen.value = false
    await load()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

async function onImportDefault() {
  importing.value = true
  try {
    const r = await api.profitCostImportDefault()
    showMsg(
      `已从默认文件追加：新增 ${r.created}，更新 ${r.updated}，合计 ${r.total} 条`,
    )
    page.value = 1
    await load()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导入失败')
  } finally {
    importing.value = false
  }
}

async function onImportFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  importing.value = true
  try {
    const r = await api.profitCostImportFile(file)
    showMsg(
      `已追加导入 ${file.name}：新增 ${r.created}，更新 ${r.updated}，合计 ${r.total} 条`,
    )
    page.value = 1
    await load()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '导入失败')
  } finally {
    importing.value = false
    input.value = ''
  }
}

async function loadProducts() {
  if (!allowed.value) return
  productLoading.value = true
  try {
    const data = await api.profitProducts({
      q: productQ.value || undefined,
      source: productSource.value || undefined,
      page: productPage.value,
      page_size: productPageSize.value,
    })
    productItems.value = data.items
    productTotal.value = data.total
    productPage.value = data.page
    productPageSize.value = data.page_size
    productLastSync.value = data.last_synced_at
    if (data.source_options?.length) {
      productSourceOptions.value = data.source_options
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载产品失败')
  } finally {
    productLoading.value = false
  }
}

function onProductSearch(e: Event) {
  e.preventDefault()
  productQ.value = productQDraft.value.trim()
  productPage.value = 1
}

async function syncProducts() {
  productSyncing.value = true
  try {
    const r = await api.profitProductSync()
    const parts: string[] = []
    const wh = r.warehouses || {}
    for (const key of ['langex', 'xinhong', 'lingxing'] as const) {
      const p = wh[key]
      if (!p) continue
      const label =
        key === 'langex' ? '蓝舸' : key === 'xinhong' ? '芯宏' : '领星'
      if (p.error) {
        parts.push(`${label}失败：${p.error}`)
      } else {
        parts.push(`${label} ${p.fetched} 条`)
      }
    }
    showMsg(
      `同步完成：新增 ${r.created}，更新 ${r.updated}，库内合计 ${r.total} 条` +
        (parts.length ? `（${parts.join(' · ')}）` : ''),
    )
    productPage.value = 1
    await loadProducts()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '同步失败')
  } finally {
    productSyncing.value = false
  }
}

function openProductCreate() {
  productEditMode.value = 'create'
  formProductSku.value = ''
  formProductName.value = ''
  formWeightKg.value = ''
  formLengthCm.value = ''
  formWidthCm.value = ''
  formHeightCm.value = ''
  productEditOpen.value = true
}

function openProductEdit(row: LangexProductItem) {
  productEditMode.value = 'edit'
  formProductSku.value = row.local_sku
  formProductName.value = row.product_name || ''
  formWeightKg.value = row.weight_kg
  formLengthCm.value = row.length_cm
  formWidthCm.value = row.width_cm
  formHeightCm.value = row.height_cm
  productEditOpen.value = true
}

function closeProductEdit() {
  if (saving.value) return
  productEditOpen.value = false
}

async function saveProductRow() {
  const sku = formProductSku.value.trim()
  if (!sku) {
    toast.warn('请填写 SKU')
    return
  }
  if (formWeightKg.value === '') {
    toast.warn('请填写重量(kg)')
    return
  }
  saving.value = true
  try {
    const result = await api.profitProductUpsert({
      local_sku: sku,
      product_name: formProductName.value.trim(),
      weight_kg: Number(formWeightKg.value),
      length_cm: formLengthCm.value === '' ? 0 : Number(formLengthCm.value),
      width_cm: formWidthCm.value === '' ? 0 : Number(formWidthCm.value),
      height_cm: formHeightCm.value === '' ? 0 : Number(formHeightCm.value),
      create_only: productEditMode.value === 'create',
    })
    showMsg(result.created ? `已新增 ${sku}` : `已更新 ${sku}`)
    productEditOpen.value = false
    await loadProducts()
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '保存失败')
  } finally {
    saving.value = false
  }
}

watch([page, pageSize, q, spu, projectGroup, productStatus, productTag, stockAttention], () => {
  if (tab.value === 'purchase') void load()
})

watch([productPage, productPageSize, productQ, productSource], () => {
  if (tab.value === 'product') void loadProducts()
})

watch(tab, (t) => {
  if (t === 'purchase') void load()
  else if (t === 'product') void loadProducts()
  else if (t === 'refund') void loadRefundRates()
})

onMounted(() => {
  applyRouteQuery()
  if (tab.value === 'purchase') void load()
  else if (tab.value === 'product') void loadProducts()
  else if (tab.value === 'refund') void loadRefundRates()
})

watch(
  () => route.query,
  () => {
    applyRouteQuery()
    if (tab.value === 'purchase') void load()
  },
)
</script>

<template>
  <div class="profit-config">
    <PageHero
      eyebrow="TikTok · Finance"
      title="毛利配置"
      description="管理毛利核算用的产品信息与成本：sku_info 产品主数据（含图片、SPU、项目组）、采购/头程单价、蓝舸 SKU 重量。仅财务与超级管理员可访问。"
      accent="green"
    />

    <div v-if="!allowed" class="banner-error fade-up" role="alert">
      当前账号无权访问此模块。
    </div>
    <template v-else>

      <div class="tabs fade-up" role="tablist">
        <button
          type="button"
          class="tab"
          :class="{ active: tab === 'purchase' }"
          role="tab"
          @click="tab = 'purchase'"
        >
          产品信息
        </button>
        <button
          type="button"
          class="tab"
          :class="{ active: tab === 'product' }"
          role="tab"
          @click="tab = 'product'"
        >
          产品管理
        </button>
        <button
          type="button"
          class="tab"
          :class="{ active: tab === 'refund' }"
          role="tab"
          @click="tab = 'refund'"
        >
          退货率
        </button>
      </div>

      <!-- 板块一：产品信息 -->
      <template v-if="tab === 'purchase'">
        <section class="panel filters-panel fade-up">
          <div class="filters">
            <form class="search" @submit="onSearch">
              <input
                v-model="qDraft"
                placeholder="SKU / 品名"
                aria-label="搜索 SKU"
              />
              <input
                v-model="spuDraft"
                placeholder="SPU"
                aria-label="搜索 SPU"
              />
              <button type="submit" class="btn btn-primary btn-sm">筛选</button>
            </form>
            <label class="field compact">
              <span>项目组</span>
              <select v-model="projectGroup" aria-label="项目组">
                <option value="">全部</option>
                <option v-for="v in filterOptions.project_groups" :key="v" :value="v">
                  {{ v }}
                </option>
              </select>
            </label>
            <label class="field compact">
              <span>产品状态</span>
              <select v-model="productStatus" aria-label="产品状态">
                <option value="">全部</option>
                <option v-for="v in filterOptions.product_statuses" :key="v" :value="v">
                  {{ v }}
                </option>
              </select>
            </label>
            <label class="field compact">
              <span>产品标签</span>
              <select v-model="productTag" aria-label="产品标签">
                <option value="">全部</option>
                <option v-for="v in filterOptions.product_tags" :key="v" :value="v">
                  {{ v }}
                </option>
              </select>
            </label>
            <button type="button" class="btn btn-sm" @click="resetFilters">重置</button>
            <button type="button" class="btn btn-sm btn-primary" @click="openCreate">
              新增
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="importing || !sourceExists"
              @click="onImportDefault"
            >
              {{ importing ? '导入中…' : '从 sku_info 追加' }}
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="importing"
              @click="fileInput?.click()"
            >
              上传 Excel 追加
            </button>
            <input
              ref="fileInput"
              type="file"
              accept=".xlsx,.xlsm,.xls"
              class="hidden-file"
              @change="onImportFile"
            />
          </div>
          <p v-if="stockAttentionLabel" class="active-filter">
            当前筛选：<strong>{{ stockAttentionLabel }}</strong>
            <button type="button" class="link-btn" @click="clearStockAttention">清除</button>
          </p>
        </section>

        <section class="panel fade-up">
          <div class="panel-toolbar">
            <h2>产品明细</h2>
            <span class="muted small">共 {{ total }} 条</span>
          </div>
          <p v-if="loading" class="muted">加载中…</p>
          <div v-else class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>图片</th>
                  <th>SKU</th>
                  <th>库存</th>
                  <th>中文名称</th>
                  <th>SPU</th>
                  <th>项目组</th>
                  <th>产品状态</th>
                  <th>产品标签</th>
                  <th>重量(kg)</th>
                  <th>上架时间</th>
                  <th>采购￥</th>
                  <th>头程￥</th>
                  <th>合计￥</th>
                  <th>更新</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="items.length === 0">
                  <td colspan="15" class="muted">
                    暂无数据。可点「从 sku_info 追加」或「上传 Excel 追加」。
                  </td>
                </tr>
                <tr v-for="r in items" :key="r.id">
                  <td class="thumb-cell">
                    <button
                      v-if="r.image_url"
                      type="button"
                      class="thumb-btn"
                      title="点击放大"
                      @click="openImagePreview(r.image_url, r.local_sku)"
                    >
                      <img :src="r.image_url" :alt="r.local_sku" class="sku-thumb" loading="lazy" />
                    </button>
                    <span v-else class="muted">—</span>
                  </td>
                  <td class="mono">
                    <RouterLink :to="sku360To(r.local_sku)" class="sku-link">{{ r.local_sku }}</RouterLink>
                  </td>
                  <td class="stock-cell">
                    <template v-if="r.stock_avail != null">
                      <strong>{{ r.stock_avail.toLocaleString() }}</strong>
                      <span class="muted"> · {{ fmtDaysLeft(r.days_left) }}</span>
                      <span v-if="r.stock_attention === 'urgent'" class="stock-tag urgent">紧急</span>
                      <span v-else-if="r.stock_attention === 'low'" class="stock-tag low">低库存</span>
                    </template>
                    <span v-else class="muted">—</span>
                  </td>
                  <td>{{ r.product_name || r.spu_name || '—' }}</td>
                  <td class="mono">{{ r.spu || '—' }}</td>
                  <td>{{ r.project_group || '—' }}</td>
                  <td>{{ r.product_status || '—' }}</td>
                  <td>{{ r.product_tag || '—' }}</td>
                  <td class="num">
                    {{ r.weight_kg > 0 ? r.weight_kg.toFixed(3) : '—' }}
                  </td>
                  <td class="muted mono">
                    {{ r.listed_at ? formatBeijingTime(r.listed_at).slice(0, 10) : '—' }}
                  </td>
                  <td>{{ r.purchase_price.toFixed(2) }}</td>
                  <td>{{ r.headway_price.toFixed(2) }}</td>
                  <td>{{ (r.total_cost || r.purchase_price + r.headway_price).toFixed(2) }}</td>
                  <td class="muted mono">
                    {{ r.updated_at ? formatBeijingTime(r.updated_at) : '—' }}
                  </td>
                  <td class="actions">
                    <button type="button" class="btn btn-sm" @click="openEdit(r)">
                      修改
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <Pagination
            v-model:page="page"
            v-model:page-size="pageSize"
            :total="total"
          />
        </section>
      </template>

      <!-- 板块二：产品管理（蓝舸 / 芯宏 / 领星 SKU 主数据） -->
      <template v-else-if="tab === 'product'">
        <section class="panel filters-panel fade-up">
          <div class="filters">
            <form class="search" @submit="onProductSearch">
              <input
                v-model="productQDraft"
                placeholder="搜索 SKU / 品名"
                aria-label="搜索产品"
              />
              <button type="submit" class="btn btn-primary btn-sm">搜索</button>
            </form>
            <label class="field compact">
              <span>来源</span>
              <select v-model="productSource" aria-label="来源筛选">
                <option value="">全部</option>
                <option v-for="s in productSourceOptions" :key="s" :value="s">
                  {{ s }}
                </option>
              </select>
            </label>
            <button type="button" class="btn btn-sm btn-primary" @click="openProductCreate">
              新增
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="productSyncing"
              @click="syncProducts"
            >
              {{ productSyncing ? '同步中…' : '同步全部仓库' }}
            </button>
          </div>
          <p class="muted hint">
            重量/尺寸来自各仓 API；来源列标注 SKU 所属仓库（多仓 SKU 会合并显示）。
            脏 SKU 判定：产品信息与产品管理<strong>均无</strong>记录时才视为脏数据。
            上次同步：
            <span class="mono">{{
              productLastSync ? formatBeijingTime(productLastSync) : '尚未同步'
            }}</span>
          </p>
        </section>

        <section class="panel fade-up">
          <div class="panel-toolbar">
            <h2>产品明细</h2>
            <span class="muted small">共 {{ productTotal }} 条</span>
          </div>
          <p v-if="productLoading" class="muted">加载中…</p>
          <div v-else class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>SKU</th>
                  <th>品名</th>
                  <th>重量(kg)</th>
                  <th>长×宽×高(cm)</th>
                  <th>来源</th>
                  <th>同步/更新</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="productItems.length === 0">
                  <td colspan="7" class="muted">
                    暂无数据。请点击「同步全部仓库」拉取蓝舸 / 芯宏 / 领星 SKU 主数据。
                  </td>
                </tr>
                <tr v-for="r in productItems" :key="r.id">
                  <td class="mono">{{ r.local_sku }}</td>
                  <td>{{ r.product_name || '—' }}</td>
                  <td>{{ r.weight_kg > 0 ? r.weight_kg.toFixed(3) : '—' }}</td>
                  <td class="mono muted">
                    {{
                      r.length_cm || r.width_cm || r.height_cm
                        ? `${r.length_cm}×${r.width_cm}×${r.height_cm}`
                        : '—'
                    }}
                  </td>
                  <td class="muted">{{ r.source || '—' }}</td>
                  <td class="muted mono">
                    {{
                      r.synced_at
                        ? formatBeijingTime(r.synced_at)
                        : r.updated_at
                          ? formatBeijingTime(r.updated_at)
                          : '—'
                    }}
                  </td>
                  <td class="actions">
                    <button type="button" class="btn btn-sm" @click="openProductEdit(r)">
                      修改
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <Pagination
            v-model:page="productPage"
            v-model:page-size="productPageSize"
            :total="productTotal"
          />
        </section>
      </template>

      <!-- 板块三：项目组退货率 -->
      <template v-else-if="tab === 'refund'">
        <section class="panel filters-panel fade-up">
          <div class="filters">
            <input
              v-model="refundGroupDraft"
              placeholder="新项目组名称"
              class="inline-input"
              aria-label="新项目组"
            />
            <button
              type="button"
              class="btn btn-sm btn-primary"
              :disabled="refundSaving"
              @click="addRefundGroup"
            >
              添加项目组
            </button>
            <label class="field compact">
              <span>年份</span>
              <input v-model.number="refundMonthYear" type="number" class="mini-input" />
            </label>
            <input
              v-model.number="refundMonthNum"
              type="number"
              min="1"
              max="12"
              placeholder="月 1-12"
              class="inline-input narrow"
              aria-label="新月份"
            />
            <button
              type="button"
              class="btn btn-sm"
              :disabled="refundSaving"
              @click="addRefundMonth"
            >
              添加月份
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="refundImporting || !refundMatrix?.source_file_exists"
              @click="onRefundImportDefault"
            >
              {{ refundImporting ? '导入中…' : '从 Excel 导入' }}
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="refundImporting"
              @click="refundFileInput?.click()"
            >
              上传 Excel
            </button>
            <input
              ref="refundFileInput"
              type="file"
              accept=".xlsx,.xlsm,.xls"
              class="hidden-file"
              @change="onRefundImportFile"
            />
          </div>
          <p class="muted hint">
            数据源：<span class="mono">{{ refundMatrix?.source_file || '项目组退货率.xlsx' }}</span>。
            毛利计算：本地 SKU → 产品信息「项目组」→ 取<strong>最近月份</strong>退货率；匹配不上则用默认
            {{ formatRefundPct(refundMatrix?.default_rate ?? 0.02) }}（公式配置）。
            关系：SKU → SPU → 项目组（见「产品信息」Tab）。
          </p>
        </section>

        <section class="panel fade-up">
          <div class="panel-toolbar">
            <h2>项目组 × 月份</h2>
            <span v-if="refundMatrix" class="muted small">
              {{ refundMatrix.rows.length }} 个项目组 ·
              {{ refundMatrix.months.length }} 个月份
            </span>
          </div>
          <p v-if="refundLoading" class="muted">加载中…</p>
          <div v-else-if="refundMatrix" class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th class="sticky-col">项目组</th>
                  <th>最新月（计毛利）</th>
                  <th
                    v-for="m in refundMatrix.months"
                    :key="m.id"
                    :class="{ 'col-latest': m.is_latest }"
                  >
                    <span>{{ m.label }}</span>
                    <button
                      type="button"
                      class="btn-link danger"
                      title="删除此月份列"
                      @click="deleteRefundMonth(m)"
                    >
                      ×
                    </button>
                  </th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="refundMatrix.rows.length === 0">
                  <td :colspan="refundMatrix.months.length + 3" class="muted">
                    暂无数据，请从 Excel 导入或添加项目组。
                  </td>
                </tr>
                <tr v-for="row in refundMatrix.rows" :key="row.project_group">
                  <td class="sticky-col group-name">{{ row.project_group }}</td>
                  <td class="mono latest-val">
                    {{ formatRefundPct(row.latest_rate) }}
                  </td>
                  <td
                    v-for="m in refundMatrix.months"
                    :key="`${row.project_group}-${m.id}`"
                    :class="{ 'col-latest': m.is_latest }"
                  >
                    <input
                      class="rate-input"
                      :value="cellDraftValue(row, m)"
                      :disabled="refundSaving"
                      @input="
                        cellDraft[refundCellKey(row.project_group, m.id)] =
                          ($event.target as HTMLInputElement).value
                      "
                      @change="saveRefundCell(row, m)"
                    />
                  </td>
                  <td class="actions">
                    <button
                      type="button"
                      class="btn btn-sm danger-text"
                      :disabled="refundSaving"
                      @click="deleteRefundGroup(row.project_group)"
                    >
                      删除
                    </button>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </template>
    </template>

    <!-- 增改弹窗 -->
    <div
      v-if="editOpen"
      class="modal-mask"
      role="dialog"
      aria-modal="true"
      @click.self="closeEdit"
    >
      <div class="modal-card">
        <header class="modal-head">
          <h2>{{ editMode === 'create' ? '新增 SKU 成本' : '修改 SKU 成本' }}</h2>
          <button type="button" class="btn btn-sm" :disabled="saving" @click="closeEdit">
            关闭
          </button>
        </header>
        <div class="modal-body">
          <label>
            SKU
            <input
              v-model="formSku"
              type="text"
              :disabled="editMode === 'edit' || saving"
              placeholder="本地 / 仓库 SKU"
            />
          </label>
          <label>
            平台
            <input
              v-model="formPlatform"
              type="text"
              :disabled="saving"
              placeholder="可选"
            />
          </label>
          <label>
            采购单价￥
            <input
              v-model.number="formPurchase"
              type="number"
              step="any"
              :disabled="saving"
            />
          </label>
          <label>
            头程单价￥
            <input
              v-model.number="formHeadway"
              type="number"
              step="any"
              :disabled="saving"
            />
          </label>
        </div>
        <footer class="modal-foot">
          <button type="button" class="btn btn-sm" :disabled="saving" @click="closeEdit">
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="saving"
            @click="saveRow"
          >
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </footer>
      </div>
    </div>

    <!-- 产品增改弹窗 -->
    <div
      v-if="productEditOpen"
      class="modal-mask"
      role="dialog"
      aria-modal="true"
      @click.self="closeProductEdit"
    >
      <div class="modal-card">
        <header class="modal-head">
          <h2>{{ productEditMode === 'create' ? '新增产品' : '修改产品' }}</h2>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="saving"
            @click="closeProductEdit"
          >
            关闭
          </button>
        </header>
        <div class="modal-body">
          <label>
            SKU
            <input
              v-model="formProductSku"
              type="text"
              :disabled="productEditMode === 'edit' || saving"
              placeholder="蓝舸本地 SKU"
            />
          </label>
          <label>
            品名
            <input v-model="formProductName" type="text" :disabled="saving" placeholder="可选" />
          </label>
          <label>
            重量(kg)
            <input
              v-model.number="formWeightKg"
              type="number"
              step="any"
              min="0"
              :disabled="saving"
            />
          </label>
          <label>
            长(cm)
            <input
              v-model.number="formLengthCm"
              type="number"
              step="any"
              min="0"
              :disabled="saving"
            />
          </label>
          <label>
            宽(cm)
            <input
              v-model.number="formWidthCm"
              type="number"
              step="any"
              min="0"
              :disabled="saving"
            />
          </label>
          <label>
            高(cm)
            <input
              v-model.number="formHeightCm"
              type="number"
              step="any"
              min="0"
              :disabled="saving"
            />
          </label>
        </div>
        <footer class="modal-foot">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="saving"
            @click="closeProductEdit"
          >
            取消
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            :disabled="saving"
            @click="saveProductRow"
          >
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </footer>
      </div>
    </div>
    <div v-if="imagePreviewOpen" class="lightbox-mask" @click.self="imagePreviewOpen = false">
      <div class="lightbox">
        <header>
          <h2>{{ imagePreviewTitle || '图片预览' }}</h2>
          <button type="button" class="btn" @click="imagePreviewOpen = false">关闭</button>
        </header>
        <img :src="imagePreviewUrl" alt="" class="lightbox-img" />
      </div>
    </div>
  </div>
</template>

<style scoped>
.page-header {
  margin-bottom: 8px;
}
.section-title {
  margin: 0 0 6px;
  font-size: 22px;
  font-weight: 600;
}
.section-desc {
  margin: 0;
  font-size: 14px;
  color: var(--text-secondary);
  max-width: 48em;
}
.banner-error {
  background: rgba(255, 59, 48, 0.08);
  color: #d70015;
  padding: 14px 18px;
  border-radius: 12px;
  margin: 16px 0;
  font-size: 14px;
}
.banner-ok {
  background: rgba(52, 199, 89, 0.12);
  color: #1b7a3d;
  padding: 14px 18px;
  border-radius: 12px;
  margin: 16px 0;
  font-size: 14px;
}
.tabs {
  display: flex;
  gap: 6px;
  margin: 16px 0 8px;
}
.tab {
  border: 1px solid var(--border, #e5e5ea);
  background: #fff;
  border-radius: 980px;
  padding: 8px 16px;
  font-size: 13px;
  cursor: pointer;
  color: var(--text-secondary, #666);
}
.tab.active {
  background: #1d1d1f;
  border-color: #1d1d1f;
  color: #f5f5f7;
  font-weight: 550;
}
.filters-panel {
  margin: 12px 0;
  padding: 16px 18px;
}
.filters {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: center;
}
.active-filter {
  margin: 8px 0 0;
  padding: 8px 12px;
  border-radius: 8px;
  background: #fff8eb;
  border: 1px solid rgba(255, 159, 10, 0.35);
  font-size: 13px;
  color: #7a5a00;
}
.active-filter strong { font-weight: 650; }
.link-btn {
  margin-left: 10px;
  border: none;
  background: none;
  color: #0071e3;
  cursor: pointer;
  font-size: 13px;
  padding: 0;
}
.sku-link {
  color: #0071e3;
  text-decoration: none;
  font-weight: 550;
}
.sku-link:hover { text-decoration: underline; }
.stock-cell {
  font-size: 13px;
  white-space: nowrap;
}
.stock-cell strong { font-variant-numeric: tabular-nums; }
.stock-tag {
  display: inline-block;
  margin-left: 4px;
  padding: 1px 6px;
  border-radius: 999px;
  font-size: 10px;
  font-weight: 600;
}
.stock-tag.urgent { background: #ffeceb; color: #ff3b30; }
.stock-tag.low { background: #fff4e5; color: #ff9f0a; }
.search {
  display: flex;
  gap: 8px;
  align-items: center;
}
.search input {
  min-width: 200px;
  padding: 7px 10px;
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 8px;
}
.hint {
  margin: 12px 0 0;
  font-size: 12px;
}
.panel-toolbar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}
.panel-toolbar h2 {
  margin: 0;
  font-size: 16px;
}
.small {
  font-size: 12px;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
}
.actions {
  white-space: nowrap;
}
.hidden-file {
  display: none;
}
.field.compact {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-secondary, #666);
}
.field.compact select {
  min-height: 32px;
  padding: 6px 8px;
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 8px;
  max-width: 140px;
}
.thumb-cell {
  width: 52px;
}
.thumb-btn {
  padding: 0;
  border: none;
  background: none;
  cursor: zoom-in;
  display: inline-block;
  line-height: 0;
}
.lightbox-mask {
  position: fixed;
  inset: 0;
  z-index: 90;
  background: rgba(12, 10, 9, 0.72);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  backdrop-filter: blur(3px);
}
.lightbox {
  width: min(920px, 100%);
  max-height: 90vh;
  overflow: auto;
  background: #1c1917;
  color: #fafaf9;
  border-radius: 16px;
  padding: 14px 16px 18px;
  box-shadow: 0 28px 70px -24px rgba(0, 0, 0, 0.7);
}
.lightbox header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  margin-bottom: 12px;
}
.lightbox h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
}
.lightbox .btn {
  background: rgba(255, 255, 255, 0.1);
  border-color: rgba(255, 255, 255, 0.2);
  color: #fafaf9;
}
.lightbox-img {
  display: block;
  width: 100%;
  max-height: min(78vh, 860px);
  object-fit: contain;
  border-radius: 10px;
  background: #0c0a09;
}
.sku-thumb {
  width: 44px;
  height: 44px;
  object-fit: cover;
  border-radius: 8px;
  border: 1px solid var(--border, #e5e5ea);
  background: #fafafa;
}
.inline-input {
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 8px;
  padding: 6px 10px;
  min-height: 32px;
  min-width: 140px;
}
.inline-input.narrow {
  min-width: 72px;
  width: 72px;
}
.mini-input {
  width: 72px;
  padding: 4px 8px;
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 8px;
}
.rate-input {
  width: 72px;
  padding: 4px 6px;
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 6px;
  font-size: 12px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.col-latest {
  background: rgba(0, 113, 227, 0.06);
}
.latest-val {
  font-weight: 650;
  color: #0071e3;
}
.sticky-col {
  position: sticky;
  left: 0;
  background: #fff;
  z-index: 1;
}
.group-name {
  font-weight: 600;
  white-space: nowrap;
}
.btn-link {
  border: none;
  background: none;
  cursor: pointer;
  margin-left: 4px;
  color: var(--text-secondary, #666);
  font-size: 14px;
  line-height: 1;
}
.btn-link.danger:hover {
  color: #d70015;
}
.danger-text {
  color: #d70015;
}
.empty-panel {
  padding: 28px 22px;
  margin-top: 12px;
}
.empty-panel h2 {
  margin: 0 0 8px;
  font-size: 16px;
}
.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 50;
  background: rgba(0, 0, 0, 0.4);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 16px;
}
.modal-card {
  width: min(440px, 100%);
  background: var(--bg-elevated, #fff);
  border-radius: 14px;
  box-shadow: 0 16px 48px rgba(0, 0, 0, 0.18);
  overflow: hidden;
}
.modal-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 14px 16px;
  border-bottom: 1px solid var(--border, #e5e5ea);
}
.modal-head h2 {
  margin: 0;
  font-size: 16px;
}
.modal-body {
  padding: 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.modal-body label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: var(--text-secondary, #666);
}
.modal-body input {
  padding: 8px 10px;
  border: 1px solid var(--border, #e5e5ea);
  border-radius: 8px;
  font-size: 14px;
}
.modal-foot {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid var(--border, #e5e5ea);
}
</style>
