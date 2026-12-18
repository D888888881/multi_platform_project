<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue'
import PageHero from '../../components/PageHero.vue'
import Pagination from '../../components/Pagination.vue'
import {
  api,
  type PriceAdjustListingRow,
  type PriceAdjustPreviewItem,
  type PriceAdjustRuleValues,
  type PriceAdjustSkuRow,
} from '../../api/client'
import { useAuth } from '../../stores/auth'
import { toast } from '../../composables/toast'

type SkuGroup = PriceAdjustSkuRow & {
  links: PriceAdjustListingRow[]
  links_loaded: boolean
  community_members: string[]
  product_name?: string
  limit_price_mxn?: number | null
  price_cached_at?: string | null
}

const { isSuperAdmin, isFinance } = useAuth()
const canExecute = computed(() => isSuperAdmin.value || isFinance.value)

const q = ref('')
const page = ref(1)
const pageSize = ref(30)
const total = ref(0)
const loading = ref(false)

function applyExecutedPrices(
  results: Array<{
    shop_id: string
    product_id: string
    sku_id: string
    local_sku?: string
    new_price_mxn?: number | null
    ok?: boolean
    dry_run?: boolean
  }>,
  dryRun: boolean,
) {
  if (dryRun) return
  const nowIso = new Date().toISOString()
  const byKey = new Map<string, number>()
  const touchedSkus = new Set<string>()
  for (const r of results) {
    if (!r.ok || r.new_price_mxn == null || !(Number(r.new_price_mxn) > 0)) continue
    byKey.set(linkKey(r), Number(r.new_price_mxn))
    const sku = String(r.local_sku || '').trim()
    if (sku) touchedSkus.add(sku)
  }
  if (!byKey.size) return

  for (const g of items.value) {
    if (!g.links_loaded || !g.links.length) continue
    let hit = false
    g.links = g.links.map((row) => {
      const price = byKey.get(linkKey(row))
      if (price == null) return row
      hit = true
      return {
        ...row,
        current_price_mxn: price,
        price_source: 'adjusted',
        price_cached_at: nowIso,
      }
    })
    if (hit || touchedSkus.has(g.local_sku)) {
      g.price_cached_at = nowIso
    }
  }
}

const items = ref<SkuGroup[]>([])
const expanded = ref<Record<string, boolean>>({})
const linksLoading = reactive<Record<string, boolean>>({})
const priceLoading = reactive<Record<string, boolean>>({})
const selectedBySku = reactive<Record<string, Set<string>>>({})

const mode = ref<'absolute' | 'pct' | 'delta'>('absolute')
const valueText = ref('')
const allowBelowLimit = ref(false)
const executeLoading = ref(false)

const ruleDraft = ref<PriceAdjustRuleValues>({
  DRY_RUN: true,
  SYNC_PROMOTION_PRICE: true,
  PROMO_SYNC_MODE: 'target',
  PROMO_ONGOING_FLASH_FALLBACK: 'remove',
})
const ruleMeta = ref({ updated_by: '', updated_at: null as string | null })
const ruleLoading = ref(false)
const ruleSaving = ref(false)
const configOpen = ref(false)
const dryRunOn = computed(() => !!ruleDraft.value.DRY_RUN)

function skuTitleText(g: { local_sku: string; seller_mark?: string; listing_count: number; shop_count: number }) {
  const mark = String(g.seller_mark || '').trim().toUpperCase()
  const sku = String(g.local_sku || '').trim()
  const head = mark ? `(${mark}) ${sku}` : sku
  return `${head} ${g.listing_count}链 ${g.shop_count}店`
}

async function copyLocalSku(sku: string, ev?: Event) {
  ev?.stopPropagation()
  const text = String(sku || '').trim()
  if (!text) return
  try {
    await navigator.clipboard.writeText(text)
  } catch {
    const ta = document.createElement('textarea')
    ta.value = text
    ta.style.position = 'fixed'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.select()
    document.execCommand('copy')
    document.body.removeChild(ta)
  }
  toast.ok(`已复制 ${text}`)
}

function linkKey(r: { shop_id: string; product_id: string; sku_id: string }) {
  return `${r.shop_id}|${r.product_id}|${r.sku_id}`
}

function fmtMoney(v: number | null | undefined) {
  if (v == null || Number.isNaN(Number(v))) return '—'
  return Number(v).toLocaleString('en-US', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })
}

function fmtCacheAt(iso: string | null | undefined) {
  if (!iso) return '暂无现价缓存'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

function parseValue() {
  const n = Number(valueText.value)
  if (!Number.isFinite(n)) throw new Error('请输入有效数字')
  if (mode.value === 'absolute' && n <= 0) throw new Error('目标价须大于 0')
  return n
}

function computeNewPrice(current: number | null | undefined, value: number) {
  if (mode.value === 'absolute') return value > 0 ? Math.round(value * 100) / 100 : null
  if (current == null || !(current > 0)) return null
  if (mode.value === 'pct') return Math.round(current * (1 + value / 100) * 100) / 100
  return Math.round((current + value) * 100) / 100
}

function trialNewPriceLabel(current: number | null | undefined) {
  try {
    return fmtMoney(computeNewPrice(current, parseValue()))
  } catch {
    return '—'
  }
}

function selectedCountFor(g: SkuGroup) {
  return selectedBySku[g.local_sku]?.size || 0
}

function allSelectedTargets() {
  const out: Array<{
    shop_id: string
    product_id: string
    sku_id: string
    local_sku: string
    seller_sku: string
    shop_name?: string
    current_price_mxn: number | null
  }> = []
  for (const g of items.value) {
    const set = selectedBySku[g.local_sku]
    if (!set?.size || !g.links_loaded) continue
    for (const r of g.links) {
      if (!set.has(linkKey(r))) continue
      out.push({
        shop_id: r.shop_id,
        product_id: r.product_id,
        sku_id: r.sku_id,
        local_sku: r.local_sku || g.local_sku,
        seller_sku: r.seller_sku,
        shop_name: r.shop_name,
        current_price_mxn: r.current_price_mxn,
      })
    }
  }
  return out
}

const selectedTotal = computed(() => allSelectedTargets().length)

async function loadSkus() {
  loading.value = true
  try {
    const data = await api.priceAdjustSkus({
      q: q.value.trim() || undefined,
      page: page.value,
      page_size: pageSize.value,
    })
    const prevExpanded = { ...expanded.value }
    items.value = data.items.map((r) => ({
      ...r,
      links: [],
      links_loaded: false,
      community_members: [],
      price_cached_at: r.price_cached_at || null,
    }))
    total.value = data.total
    expanded.value = {}
    for (const g of items.value) {
      if (prevExpanded[g.local_sku]) {
        expanded.value[g.local_sku] = true
        void loadLinksForSku(g)
      }
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载失败')
    items.value = []
    total.value = 0
  } finally {
    loading.value = false
  }
}

function search() {
  page.value = 1
  void loadSkus()
}

function applyListingsToGroup(
  g: SkuGroup,
  data: {
    items: PriceAdjustListingRow[]
    listing_count: number
    product_name?: string
    limit_price_mxn?: number | null
    community_members?: string[]
    price_cached_at?: string | null
  },
  keepSelection = true,
) {
  const prev = keepSelection ? selectedBySku[g.local_sku] : null
  g.links = data.items
  g.listing_count = data.listing_count
  g.product_name = data.product_name || ''
  g.limit_price_mxn = data.limit_price_mxn
  g.community_members = data.community_members || []
  g.price_cached_at = data.price_cached_at || null
  g.links_loaded = true
  if (prev?.size) {
    const keys = new Set(data.items.map(linkKey))
    selectedBySku[g.local_sku] = new Set([...prev].filter((k) => keys.has(k)))
    if (!selectedBySku[g.local_sku].size) {
      selectedBySku[g.local_sku] = new Set(data.items.map(linkKey))
    }
  } else {
    selectedBySku[g.local_sku] = new Set(data.items.map(linkKey))
  }
}

async function loadLinksForSku(g: SkuGroup) {
  linksLoading[g.local_sku] = true
  try {
    const data = await api.priceAdjustListings(g.local_sku)
    applyListingsToGroup(g, data)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载链接失败')
    g.links = []
    g.links_loaded = true
    selectedBySku[g.local_sku] = new Set()
  } finally {
    linksLoading[g.local_sku] = false
  }
}

async function refreshPricesForSku(g: SkuGroup, ev?: Event) {
  ev?.stopPropagation()
  if (!expanded.value[g.local_sku]) {
    expanded.value = { ...expanded.value, [g.local_sku]: true }
  }
  if (!g.links_loaded) {
    await loadLinksForSku(g)
  }
  priceLoading[g.local_sku] = true
  try {
    const data = await api.priceAdjustRefreshPrices(g.local_sku)
    applyListingsToGroup(g, data, true)
    toast.ok(`已更新现价缓存 · ${g.local_sku} · ${fmtCacheAt(data.price_cached_at)}`)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载现价失败')
  } finally {
    priceLoading[g.local_sku] = false
  }
}

function toggleExpand(g: SkuGroup) {
  const next = !expanded.value[g.local_sku]
  expanded.value = { ...expanded.value, [g.local_sku]: next }
  if (next && !g.links_loaded) void loadLinksForSku(g)
}

function toggleLink(g: SkuGroup, key: string) {
  const cur = new Set(selectedBySku[g.local_sku] || [])
  if (cur.has(key)) cur.delete(key)
  else cur.add(key)
  selectedBySku[g.local_sku] = cur
}

function toggleAllLinks(g: SkuGroup) {
  const keys = g.links.map(linkKey)
  const cur = selectedBySku[g.local_sku] || new Set()
  const allOn = keys.length > 0 && keys.every((k) => cur.has(k))
  selectedBySku[g.local_sku] = allOn ? new Set() : new Set(keys)
}

async function loadRules() {
  if (!canExecute.value) return
  ruleLoading.value = true
  try {
    const data = await api.priceAdjustRules()
    ruleDraft.value = {
      DRY_RUN: !!data.values.DRY_RUN,
      SYNC_PROMOTION_PRICE: !!data.values.SYNC_PROMOTION_PRICE,
      PROMO_SYNC_MODE: data.values.PROMO_SYNC_MODE || 'target',
      PROMO_ONGOING_FLASH_FALLBACK:
        data.values.PROMO_ONGOING_FLASH_FALLBACK || 'remove',
    }
    ruleMeta.value = {
      updated_by: data.updated_by || '',
      updated_at: data.updated_at || null,
    }
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '加载调价配置失败')
  } finally {
    ruleLoading.value = false
  }
}

async function openConfig() {
  if (!canExecute.value) return
  configOpen.value = true
  await loadRules()
}

async function saveRules() {
  if (!canExecute.value) return
  ruleSaving.value = true
  try {
    const data = await api.priceAdjustRulesUpdate({ values: ruleDraft.value })
    ruleDraft.value = {
      DRY_RUN: !!data.values.DRY_RUN,
      SYNC_PROMOTION_PRICE: !!data.values.SYNC_PROMOTION_PRICE,
      PROMO_SYNC_MODE: data.values.PROMO_SYNC_MODE || 'target',
      PROMO_ONGOING_FLASH_FALLBACK:
        data.values.PROMO_ONGOING_FLASH_FALLBACK || 'remove',
    }
    ruleMeta.value = {
      updated_by: data.updated_by || '',
      updated_at: data.updated_at || null,
    }
    toast.ok(
      dryRunOn.value
        ? '已保存：当前为 DRY_RUN 演练，不会真实改价'
        : '已保存：当前为实改 LIVE，执行将调用 TikTok API',
    )
    configOpen.value = false
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '保存调价配置失败')
  } finally {
    ruleSaving.value = false
  }
}

async function executeSelected() {
  if (!canExecute.value) {
    toast.warn('仅超管/财务可执行改价')
    return
  }
  const targets = allSelectedTargets()
  if (!targets.length) {
    toast.warn('请先展开 SKU 并勾选要改价的链接')
    return
  }
  let value: number
  try {
    value = parseValue()
  } catch (e) {
    toast.warn(e instanceof Error ? e.message : '参数错误')
    return
  }

  const modeLabel = dryRunOn.value ? 'DRY_RUN 演练（不改线上）' : '实改 LIVE（会调 TikTok）'
  if (
    !window.confirm(
      `确认对已选 ${targets.length} 条链接改价？\n模式：${modeLabel}\n口径：仅本地 SKU 下已勾选链接。`,
    )
  ) {
    return
  }

  executeLoading.value = true
  try {
    const preview = await api.priceAdjustPreview({
      targets,
      mode: mode.value,
      value,
      allow_below_limit: allowBelowLimit.value,
      variant_scope: 'selected',
    })
    const ready = preview.items.filter((x) => x.status === 'ready')
    const blocked = preview.blocked_count
    if (!ready.length) {
      toast.warn(
        `没有可执行链接（拦截 ${blocked}）。可先点「加载现价」补全现价，或检查限价。`,
      )
      return
    }
    if (
      blocked > 0 &&
      !window.confirm(`可执行 ${ready.length} 条，拦截 ${blocked} 条（将跳过）。继续执行？`)
    ) {
      return
    }

    const data = await api.priceAdjustExecute({
      items: ready as PriceAdjustPreviewItem[],
      allow_below_limit: allowBelowLimit.value,
    })
    const dry = !!data.dry_run
    applyExecutedPrices(data.results || [], dry)

    const tip = dry
      ? `演练完成：成功 ${data.success} / 失败 ${data.failed}（未改线上）`
      : data.failed > 0
        ? `改价完成：成功 ${data.success}，失败 ${data.failed}`
        : `改价成功：已更新 ${data.success} 条链接现价`
    if (data.failed > 0) toast.warn(tip)
    else toast.ok(tip)
  } catch (e) {
    toast.err(e instanceof Error ? e.message : '执行失败')
  } finally {
    executeLoading.value = false
  }
}

watch([page, pageSize], () => {
  void loadSkus()
})

onMounted(() => {
  void loadSkus()
  void loadRules()
})
</script>

<template>
  <div class="page">
    <PageHero
      eyebrow="TikTok · 经营概览"
      title="价格调整"
      accent="amber"
      description="按本地 SKU 收纳展开；现价走缓存，按需「加载现价」。不含同商品其它货号。"
    >
      <template #extra>
        <div class="hero-stats">
          <div class="stat">
            <span class="stat-k">SKU</span>
            <strong>{{ total.toLocaleString() }}</strong>
          </div>
          <div class="stat">
            <span class="stat-k">已选链接</span>
            <strong>{{ selectedTotal }}</strong>
          </div>
          <div class="stat" :class="dryRunOn ? 'is-dry' : 'is-live'">
            <span class="stat-k">模式</span>
            <strong>{{ dryRunOn ? 'DRY_RUN' : 'LIVE' }}</strong>
          </div>
        </div>
      </template>
    </PageHero>

    <section class="sticky-bar">
      <div class="toolbar panel">
        <form class="search-row" @submit.prevent="search">
          <input
            v-model="q"
            type="search"
            placeholder="搜索本地 SKU"
            aria-label="搜索本地 SKU"
          />
          <button type="submit" class="btn btn-sm btn-primary" :disabled="loading">
            {{ loading ? '…' : '搜索' }}
          </button>
        </form>
        <label class="field">
          <span>方式</span>
          <select v-model="mode">
            <option value="absolute">目标价</option>
            <option value="pct">涨跌 %</option>
            <option value="delta">加减额</option>
          </select>
        </label>
        <label class="field">
          <span>{{ mode === 'absolute' ? '目标价' : mode === 'pct' ? '%' : '加减' }}</span>
          <input v-model="valueText" type="number" step="0.01" placeholder="199" />
        </label>
        <label class="check">
          <input v-model="allowBelowLimit" type="checkbox" :disabled="!canExecute" />
          <span>允许低于限价</span>
        </label>
        <div class="toolbar-actions">
          <button
            v-if="canExecute"
            type="button"
            class="btn btn-ghost"
            @click="openConfig"
          >
            配置
          </button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="!canExecute || executeLoading || selectedTotal <= 0"
            @click="executeSelected"
          >
            {{
              !canExecute
                ? '无权限'
                : executeLoading
                  ? '执行中…'
                  : `执行（${selectedTotal}）`
            }}
          </button>
        </div>
      </div>
    </section>

    <section v-if="loading" class="panel skeleton-panel">
      <div class="skel-line" />
      <div class="skel-line short" />
      <div class="skel-line" />
    </section>

    <section v-else class="sku-list">
      <article v-if="!items.length" class="panel empty">暂无本地 SKU</article>
      <article
        v-for="g in items"
        :key="g.local_sku"
        class="sku-card"
        :class="{ 'is-expanded': expanded[g.local_sku] }"
      >
        <div class="sku-head-row">
          <button
            type="button"
            class="sku-head"
            :aria-expanded="!!expanded[g.local_sku]"
            @click="toggleExpand(g)"
          >
            <span class="chev" aria-hidden="true">{{
              expanded[g.local_sku] ? '▼' : '▶'
            }}</span>
            <div class="sku-main">
              <div class="sku-title-row" :title="skuTitleText(g)">
                <span v-if="g.seller_mark" class="sku-mark">({{ g.seller_mark }})</span>
                <button
                  type="button"
                  class="mono sku-name sku-copy"
                  :title="`点击复制 ${g.local_sku}`"
                  @click.stop="copyLocalSku(g.local_sku, $event)"
                >
                  {{ g.local_sku }}
                </button>
                <span class="sku-stat">{{ g.listing_count }}链</span>
                <span class="sku-stat soft">{{ g.shop_count }}店</span>
              </div>
              <div class="sku-meta">
                <span class="cache-time" :class="{ miss: !g.price_cached_at }">
                  现价缓存 {{ fmtCacheAt(g.price_cached_at) }}
                </span>
                <span v-if="g.limit_price_mxn != null" class="meta-sep">
                  · 限价 {{ fmtMoney(g.limit_price_mxn) }}
                </span>
              </div>
            </div>
          </button>
          <div class="sku-head-actions" @click.stop>
            <button
              type="button"
              class="btn btn-sm btn-accent"
              :disabled="!!priceLoading[g.local_sku] || !!linksLoading[g.local_sku]"
              @click="refreshPricesForSku(g, $event)"
            >
              {{
                priceLoading[g.local_sku]
                  ? '拉现价…'
                  : g.price_cached_at
                    ? '刷新现价'
                    : '加载现价'
              }}
            </button>
            <span v-if="g.links_loaded" class="muted tiny">
              已选 {{ selectedCountFor(g) }}/{{ g.links.length }}
            </span>
            <button
              v-if="expanded[g.local_sku] && g.links_loaded"
              type="button"
              class="btn btn-sm btn-ghost"
              @click="toggleAllLinks(g)"
            >
              全选
            </button>
          </div>
        </div>

        <div v-if="expanded[g.local_sku]" class="sku-body">
          <p v-if="linksLoading[g.local_sku]" class="muted small">加载链接…</p>
          <p v-else-if="g.links_loaded && !g.links.length" class="muted small">
            该本地 SKU 下暂无可改价链接
          </p>
          <div v-if="g.links_loaded && g.links.length" class="table-wrap">
            <table class="links-table">
              <colgroup>
                <col class="w-check" />
                <col class="w-shop" />
                <col class="w-pid" />
                <col class="w-seller" />
                <col class="w-num" />
                <col class="w-num" />
                <col class="w-num" />
                <col class="w-src" />
              </colgroup>
              <thead>
                <tr>
                  <th class="col-check"></th>
                  <th>店铺</th>
                  <th>Product ID</th>
                  <th>卖家 SKU</th>
                  <th class="num">现价</th>
                  <th class="num">试算</th>
                  <th class="num">限价</th>
                  <th class="src">来源</th>
                </tr>
              </thead>
              <tbody>
                <tr v-for="r in g.links" :key="linkKey(r)">
                  <td class="col-check">
                    <input
                      type="checkbox"
                      :checked="selectedBySku[g.local_sku]?.has(linkKey(r))"
                      @change="toggleLink(g, linkKey(r))"
                    />
                  </td>
                  <td class="cell-shop">
                    <div class="shop-name">{{ r.shop_name || r.shop_id }}</div>
                    <div class="mono tiny muted">{{ r.shop_id }}</div>
                  </td>
                  <td class="mono cell-pid">{{ r.product_id || '—' }}</td>
                  <td class="mono cell-seller">{{ r.seller_sku || '—' }}</td>
                  <td class="num">{{ fmtMoney(r.current_price_mxn) }}</td>
                  <td class="num mono trial">{{ trialNewPriceLabel(r.current_price_mxn) }}</td>
                  <td class="num">{{ fmtMoney(r.limit_price_mxn ?? g.limit_price_mxn) }}</td>
                  <td class="src muted">
                    {{
                      r.price_source === 'cache'
                        ? '缓存'
                        : r.price_source === 'product_api'
                          ? '刚拉取'
                          : r.price_source === 'adjusted'
                            ? '刚改价'
                            : r.price_source === 'order_median'
                              ? '近单'
                              : '无价'
                    }}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </article>
    </section>

    <Pagination v-model:page="page" v-model:page-size="pageSize" :total="total" />

    <div v-if="configOpen" class="modal-mask" @click.self="configOpen = false">
      <div class="modal modal-config">
        <header class="modal-head">
          <div>
            <h3>改价配置</h3>
            <p class="muted sub">
              与防超卖库存 DRY_RUN 独立。
              <template v-if="ruleMeta.updated_by">
                · {{ ruleMeta.updated_by }}
                <template v-if="ruleMeta.updated_at"> @ {{ ruleMeta.updated_at }}</template>
              </template>
            </p>
          </div>
          <button type="button" class="btn btn-sm btn-ghost" @click="configOpen = false">
            关闭
          </button>
        </header>
        <div class="modal-body">
          <p v-if="ruleLoading" class="muted">加载中…</p>
          <div v-else class="config-grid">
            <label class="check">
              <input v-model="ruleDraft.DRY_RUN" type="checkbox" />
              <span>DRY_RUN 演练<em class="hint">开=不调 TikTok</em></span>
            </label>
            <label class="check">
              <input v-model="ruleDraft.SYNC_PROMOTION_PRICE" type="checkbox" />
              <span>同步促销/秒杀价</span>
            </label>
            <label class="field">
              <span>促销同步模式</span>
              <select v-model="ruleDraft.PROMO_SYNC_MODE">
                <option value="target">目标价</option>
                <option value="ratio">按比例</option>
                <option value="step">同幅阶梯</option>
              </select>
            </label>
            <label class="field">
              <span>进行中秒杀改不了时</span>
              <select v-model="ruleDraft.PROMO_ONGOING_FLASH_FALLBACK">
                <option value="remove">移出秒杀</option>
                <option value="error">报错</option>
              </select>
            </label>
          </div>
        </div>
        <footer class="modal-foot">
          <button type="button" class="btn btn-ghost" @click="configOpen = false">取消</button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="ruleLoading || ruleSaving"
            @click="saveRules"
          >
            {{ ruleSaving ? '保存中…' : '保存' }}
          </button>
        </footer>
      </div>
    </div>
  </div>
</template>

<style scoped>
.page {
  --gap: 12px;
  --pad: 14px;
  --radius: 14px;
  --line: #efe8df;
  --ink: #1c1917;
  --muted: #a8a29e;
  --soft: #78716c;
  display: flex;
  flex-direction: column;
  gap: var(--gap);
  padding-bottom: 2rem;
}
.hero-stats {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}
.stat {
  min-width: 76px;
  padding: 8px 12px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.5);
  backdrop-filter: blur(6px);
}
.stat-k {
  display: block;
  font-size: 0.68rem;
  letter-spacing: 0.04em;
  text-transform: uppercase;
  color: var(--soft);
}
.stat strong {
  font-size: 1.05rem;
  font-variant-numeric: tabular-nums;
}
.stat.is-dry {
  background: rgba(255, 237, 213, 0.85);
}
.stat.is-live {
  background: rgba(209, 250, 229, 0.85);
}

.sticky-bar {
  position: sticky;
  top: 0;
  z-index: 40;
  margin: 0 -2px;
  padding: 2px;
}
.toolbar {
  display: grid;
  grid-template-columns: minmax(200px, 1.4fr) 108px 108px auto auto;
  gap: 10px 12px;
  align-items: end;
  background: rgba(255, 252, 248, 0.94);
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: 12px 14px;
  box-shadow: 0 8px 24px rgba(68, 40, 12, 0.06);
  backdrop-filter: blur(10px);
}
.search-row {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 8px;
  min-width: 0;
}
.search-row input,
.field select,
.field input[type='number'] {
  height: 36px;
  box-sizing: border-box;
  border: 1px solid #e7ddd0;
  border-radius: 10px;
  padding: 0 10px;
  background: #fff;
  font-size: 0.88rem;
  width: 100%;
}
.search-row .btn {
  height: 36px;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 0.72rem;
  color: var(--soft);
  min-width: 0;
}
.check {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  font-size: 0.78rem;
  color: #57534e;
  white-space: nowrap;
}
.toolbar-actions {
  display: flex;
  gap: 8px;
  align-items: center;
  height: 36px;
  justify-content: flex-end;
}
.toolbar-actions .btn {
  height: 36px;
}

.panel {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  padding: var(--pad);
}
.banner {
  margin: 0;
  padding: 10px 14px;
  border-radius: 12px;
  font-size: 0.86rem;
}
.banner.error {
  background: #fef2f2;
  color: #b91c1c;
}
.banner.ok {
  background: #ecfdf5;
  color: #166534;
}
.empty {
  color: var(--muted);
  text-align: center;
  padding: 2rem;
}
.skeleton-panel {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.skel-line {
  height: 12px;
  border-radius: 6px;
  background: linear-gradient(90deg, #f5f0ea, #fff7ed, #f5f0ea);
  background-size: 200% 100%;
  animation: shimmer 1.2s infinite;
}
.skel-line.short {
  width: 42%;
}
@keyframes shimmer {
  0% {
    background-position: 100% 0;
  }
  100% {
    background-position: -100% 0;
  }
}

.sku-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}
.sku-card {
  background: #fff;
  border: 1px solid var(--line);
  border-radius: var(--radius);
  overflow: hidden;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
.sku-card.is-expanded {
  border-color: #fdba74;
  box-shadow: 0 10px 28px rgba(234, 88, 12, 0.08);
}
.sku-head-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding-right: 14px;
  min-height: 64px;
  background: linear-gradient(180deg, #fffdfb 0%, #fff 100%);
}
.sku-head {
  flex: 1 1 auto;
  width: 100%;
  min-width: 0;
  display: flex;
  gap: 10px;
  align-items: flex-start;
  justify-content: flex-start;
  text-align: left;
  border: 0;
  background: transparent;
  padding: 14px;
  cursor: pointer;
}
.chev {
  color: #c4b5a5;
  width: 1.2em;
  flex-shrink: 0;
  line-height: 1.4;
  text-align: left;
  margin-top: 2px;
}
.sku-main {
  flex: 1 1 auto;
  min-width: 0;
  width: 100%;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 4px;
  text-align: left;
}
.sku-title-row {
  display: flex;
  flex-wrap: nowrap;
  align-items: center;
  justify-content: flex-start;
  gap: 8px;
  width: 100%;
  min-width: 0;
  text-align: left;
}
.sku-mark {
  flex-shrink: 0;
  font-size: 0.88rem;
  font-weight: 650;
  color: #9a3412;
  letter-spacing: 0.02em;
}
.sku-name {
  flex: 0 1 auto;
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 0.95rem;
  color: var(--ink);
  text-align: left;
}
.sku-copy {
  appearance: none;
  border: 0;
  background: transparent;
  padding: 0;
  margin: 0;
  cursor: pointer;
  border-radius: 4px;
}
.sku-copy:hover {
  color: #c2410c;
  text-decoration: underline;
  text-underline-offset: 3px;
}
.sku-stat {
  flex-shrink: 0;
  font-size: 0.78rem;
  font-weight: 600;
  color: #c2410c;
  white-space: nowrap;
}
.sku-stat.soft {
  color: var(--soft);
  font-weight: 550;
}
.pill {
  flex-shrink: 0;
  font-size: 0.68rem;
  line-height: 1;
  padding: 4px 8px;
  border-radius: 999px;
  background: #fff7ed;
  color: #c2410c;
  border: 1px solid #fed7aa;
}
.pill.soft {
  background: #f5f5f4;
  color: var(--soft);
  border-color: #e7e5e4;
}
.sku-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-start;
  gap: 0 8px;
  width: 100%;
  font-size: 0.75rem;
  color: var(--muted);
  line-height: 1.35;
  text-align: left;
}
.cache-time.miss {
  color: #d97706;
}
.meta-sep {
  color: var(--muted);
}
.sku-head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
  white-space: nowrap;
  margin-left: auto;
}
.sku-body {
  border-top: 1px solid #f5efe8;
  padding: 12px 14px 14px;
  background: #fffcf8;
}
.table-wrap {
  overflow: auto;
  max-height: min(52vh, 520px);
  border-radius: 12px;
  border: 1px solid var(--line);
  background: #fff;
}
.links-table {
  width: 100%;
  min-width: 760px;
  border-collapse: collapse;
  table-layout: fixed;
  font-size: 0.8rem;
}
.links-table .w-check {
  width: 40px;
}
.links-table .w-shop {
  width: 18%;
}
.links-table .w-pid {
  width: 16%;
}
.links-table .w-seller {
  width: 22%;
}
.links-table .w-num {
  width: 11%;
}
.links-table .w-src {
  width: 64px;
}
.links-table th,
.links-table td {
  padding: 10px 12px;
  border-bottom: 1px solid #f3ece4;
  text-align: left;
  vertical-align: middle;
}
.links-table th {
  position: sticky;
  top: 0;
  background: #faf6f1;
  z-index: 1;
  font-weight: 600;
  color: var(--soft);
  font-size: 0.72rem;
  letter-spacing: 0.02em;
}
.links-table tbody tr:last-child td {
  border-bottom: 0;
}
.col-check {
  width: 40px;
  text-align: center;
  padding-left: 8px !important;
  padding-right: 8px !important;
}
.cell-shop,
.cell-pid,
.cell-seller {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.shop-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--ink);
}
.num {
  text-align: right !important;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.src {
  text-align: center !important;
  white-space: nowrap;
  font-size: 0.72rem;
}
.trial {
  color: #c2410c;
  font-weight: 600;
}
.mono {
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
}
.tiny {
  font-size: 0.7rem;
}
.small {
  font-size: 0.78rem;
}
.muted {
  color: var(--muted);
}
.btn {
  border: 1px solid #e7ddd0;
  background: #fff;
  border-radius: 10px;
  padding: 0 12px;
  height: 32px;
  cursor: pointer;
  font-size: 0.82rem;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
}
.btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
.btn-primary {
  background: #ea580c;
  border-color: #ea580c;
  color: #fff;
}
.btn-accent {
  background: #fff7ed;
  border-color: #fdba74;
  color: #c2410c;
}
.btn-ghost {
  background: #fafaf9;
}
.btn-sm {
  height: 30px;
  padding: 0 10px;
  font-size: 0.75rem;
}
.modal-mask {
  position: fixed;
  inset: 0;
  background: rgba(28, 25, 23, 0.42);
  z-index: 80;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 1rem;
}
.modal {
  width: min(520px, 96vw);
  background: #fff;
  border-radius: 16px;
  border: 1px solid var(--line);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.modal-head,
.modal-foot {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border-bottom: 1px solid #f5f5f4;
}
.modal-foot {
  border-bottom: 0;
  border-top: 1px solid #f5f5f4;
  justify-content: flex-end;
}
.modal-body {
  padding: 14px 16px;
}
.sub {
  margin: 4px 0 0;
  font-size: 0.75rem;
}
.config-grid {
  display: grid;
  gap: 12px;
}
.hint {
  display: block;
  font-style: normal;
  font-size: 0.7rem;
  color: var(--muted);
}
@media (max-width: 960px) {
  .toolbar {
    grid-template-columns: minmax(0, 1fr) 108px 108px;
  }
  .check,
  .toolbar-actions {
    grid-column: 1 / -1;
  }
  .toolbar-actions {
    justify-content: flex-start;
  }
}
@media (max-width: 720px) {
  .sku-head-row {
    flex-wrap: wrap;
    padding-right: 0;
  }
  .sku-head-actions {
    width: 100%;
    padding: 0 14px 14px;
    margin-left: 0;
    justify-content: flex-start;
    flex-wrap: wrap;
  }
  .toolbar {
    grid-template-columns: 1fr;
  }
  .check,
  .toolbar-actions {
    grid-column: auto;
  }
}
</style>
