export type ApiOk<T> = { ok: true; data: T }
export type ApiFail = { ok: false; error: string; data?: unknown }
export type ApiResult<T> = ApiOk<T> | ApiFail

export class ApiRequestError extends Error {
  status: number
  data?: unknown
  constructor(message: string, status: number, data?: unknown) {
    super(message)
    this.name = 'ApiRequestError'
    this.status = status
    this.data = data
  }
}

/** 与 stores/auth.ts 中 STORAGE_KEY 保持一致，401 时清掉避免登录页死循环 */
const AUTH_STORAGE_KEY = 'alfonso_auth'

async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  const res = await fetch(path, {
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(options.body ? { 'Content-Type': 'application/json' } : {}),
      ...options.headers,
    },
    ...options,
  })
  let body: ApiResult<T>
  try {
    body = (await res.json()) as ApiResult<T>
  } catch {
    throw new ApiRequestError(`请求失败（HTTP ${res.status}）`, res.status)
  }
  if (!res.ok || !body.ok) {
    const msg = !body.ok ? body.error : `HTTP ${res.status}`
    const data = !body.ok ? body.data : undefined
    if (
      res.status === 401 ||
      msg === '未登录' ||
      msg.includes('未登录')
    ) {
      // Session 失效但 localStorage 仍显示已登录 → /login ↔ /app 闪烁；先清本地缓存
      localStorage.removeItem(AUTH_STORAGE_KEY)
      const path = window.location.pathname
      if (path !== '/login' && path !== '/register') {
        const redirect = encodeURIComponent(
          window.location.pathname + window.location.search,
        )
        window.location.assign(`/login?redirect=${redirect}`)
      }
    }
    throw new ApiRequestError(msg, res.status, data)
  }
  return body.data
}

export type AuthUser = {
  id: number
  username: string
  email: string
  display_name: string
  role: string
  role_label?: string
  operator_type: string
  operator_type_label: string
  team?: string
  team_label?: string
  status: string
  is_super_admin: boolean
  is_team_admin?: boolean
  is_finance?: boolean
  can_view_all_shops?: boolean
  can_edit_inventory?: boolean
  team_filter_locked?: boolean
  shop_id: string | null
  shop_ids: string[]
  feishu_notify_name?: string
  feishu_receive_ids?: string
  feishu_receive_id_type?: string
}

export type ShopManageRow = {
  shop_id: string
  name: string
  platform: string
  enabled: boolean
  bind_status: string
  operator: {
    user_id: number
    username: string
    display_name: string
  } | null
  pending: {
    id: number
    action: string
    user_id: number
    username: string
    created_at: string | null
  } | null
  team?: string
  team_label?: string
  shop_commission_rate?: number
  effective_shop_commission_rate?: number
  commission_exempt?: boolean
  need_account_fee?: boolean
  account_fee_cny?: number
  registered_at?: string | null
  can_edit_finance_fields?: boolean
}

export type HomeShopStatRow = {
  shop_id: string
  shop_name: string
  operator: string
  operator_user_id?: number | null
  today_orders: number
  today_sales: number
  today_profit: number
  profit_ready?: boolean
  sales_source?: 'profit' | 'order_estimate' | 'none'
  yesterday_orders?: number
  yesterday_sales?: number
  yesterday_profit?: number
  d7_orders: number
  d7_sales: number
  d7_profit: number
  refund_rate?: number | null
  roi?: number | null
}

export type HomeOperatorOption = {
  user_id: number
  display_name: string
  username: string
}

export type HomeDailyTrendPoint = {
  date: string
  sales: number
  profit: number
  orders: number
  sales_value?: number
  refund?: number
  profit_rate?: number | null
  refund_rate?: number | null
  roi?: number | null
}

export type HomePerformanceTrendTotals = {
  sales: number
  profit: number
  orders: number
  sales_value?: number
  refund?: number
  profit_rate: number | null
  refund_rate?: number | null
  avg_order_sales: number
  roi?: number | null
  day_count?: number
}

export type HomePerformanceTrendDailyAvg = {
  sales: number
  profit: number
  orders: number
  refund: number
  profit_rate: number | null
  refund_rate: number | null
  roi: number | null
  avg_order_sales: number
  day_count: number
}

export type HomeOperatorPerformanceRow = {
  user_id: number
  display_name: string
  username: string
  shop_count: number
  actual_sales: number
  actual_profit: number
  actual_orders: number
  target_sales: number
  target_profit: number
  target_orders: number
  sales_progress_pct: number | null
  profit_progress_pct: number | null
  orders_progress_pct: number | null
}

export type HomeProductStructureCharts = {
  start: string
  end: string
  mexico_today: string
  dimension: 'sku' | 'spu' | 'project_group'
  kpis: {
    avg_age_days: number | null
    fresh_60_value_pct: number | null
    fresh_60_value: number
    aged_90_sku_count: number
    total_avail: number
    total_value: number
  }
  top: Array<{
    name: string
    sales: number
    profit: number
    orders: number
    stock_age_days: number | null
    days_left: number | null
    avail: number
    stock_value: number
  }>
  age_buckets: {
    qty: Array<{ name: string; value: number }>
    value: Array<{ name: string; value: number }>
  }
  counts: { sku: number; spu: number; project_group: number }
}

export type HomeOrderGeoRegion = {
  name: string
  orders: number
  sales: number
  value: number
  pct: number
}

export type HomeOrderGeoDistribution = {
  start: string
  end: string
  mexico_today: string
  metric: 'orders' | 'sales'
  total_orders: number
  mapped_orders: number
  geo_coverage_pct: number | null
  total_value: number
  regions: HomeOrderGeoRegion[]
  map_data: Array<{ name: string; value: number }>
}

export type HomeOrderProfitSlice = {
  key: string
  label: string
  amount: number
  pct: number
}

export type HomeOrderProfitBreakdown = {
  start: string
  end: string
  mexico_today: string
  income: number
  expense: number
  gross_profit: number
  gross_margin_pct: number | null
  order_count: number
  slices: HomeOrderProfitSlice[]
  platform_net_receipt: number
}

export type AgeChartBucketOption = {
  key: string
  label: string
  min_days: number
  max_days: number | null
}

export type StockAgeBatchRow = {
  days: number
  qty: number
  bucket_key: string
  bucket_label: string
}

export type HomeStockAgeDetailItem = {
  local_sku: string
  spu: string
  spu_name: string
  project_group: string
  stock_age_days: number
  avail: number
  batch_qty: number
  batches: StockAgeBatchRow[]
  age_source: string | null
}

export type HomeStockAgeDetail = {
  items: HomeStockAgeDetailItem[]
  total: number
  page: number
  page_size: number
  bucket: string | null
  q: string | null
  bucket_options: AgeChartBucketOption[]
  summary: {
    sku_count: number
    batch_count: number
    batch_qty: number
  }
}

export type HomeProductDimMetrics = {
  sales: number
  profit: number
  refund: number
  return_qty: number
  orders: number
  sales_value: number
  gross_margin_rate: number | null
  refund_rate: number | null
  roi: number | null
  affiliate_commission_rate: number | null
  last_mile_rate: number | null
  tax_rate: number | null
  sales_value_rate: number | null
  inventory_turnover_days: number | null
}

export type HomeProductDimSkuRow = HomeProductDimMetrics & {
  local_sku: string
  spu: string
  spu_name: string
  project_group: string
}

export type HomeProductDimSpuRow = HomeProductDimMetrics & {
  spu: string
  spu_name: string
  project_group: string
  sku_count: number
}

export type HomeProductDimProjectGroupRow = HomeProductDimMetrics & {
  project_group: string
  spu_count: number
  sku_count: number
}

export type OperatorPerformanceConfigRow = {
  user_id: number
  username: string
  display_name: string
  target_sales: number
  target_profit: number
  target_orders: number
  note: string
}

export type HomeProfitDetailRow = {
  shop_id: string
  shop_name: string
  order_id?: string
  seller_sku?: string
  local_sku?: string
  status?: string
  create_date?: string
  sales: number
  gross_profit: number
  tracking_id?: string
  is_inactive?: boolean
  orders?: number
  profit_orders?: number
  profit_ready?: boolean
  profit_skip_reason?: string
}

export type HomeProfitShopRow = {
  shop_id: string
  shop_name: string
  orders: number
  sales: number
  gross_profit: number
}

export type LeaderboardHourlyBucket = {
  hour: number
  label: string
  orders: number
}

export type LeaderboardHourlyOrders = {
  date: string
  mexico_today?: string
  operator_user_id?: number | null
  timezone: string
  timezone_label: string
  total_orders: number
  tracked_orders: number
  untracked_orders: number
  hours: LeaderboardHourlyBucket[]
  peak_hour: number | null
  peak_orders: number
  min_hour: number | null
  min_orders: number
}

export type LeaderboardRow = {
  rank: number
  user_id: number
  username: string
  display_name: string
  operator_type: string
  operator_type_label: string
  shop_id: string
  shop_name: string
  shop_count?: number
  today_sales: number
  today_profit: number
  today_orders: number
  avg_order_sales: number
  profit_rate: number
  refund_rate?: number | null
  roi?: number | null
  refund?: number
  sales_value?: number
  profit_ready?: boolean
  sales_growth_pct?: number | null
  profit_coverage_pct?: number
  low_stock_listings?: number
  stockout_skus?: number
  map_conflict_rows?: number
  health_score?: number
}

export type WarehouseSlotRow = {
  key: string
  label: string
  avail: number
  value: number
  sku_count?: number
}

export type WarehouseAvailMap = Record<string, number>

export type SupplyDashboardData = {
  inventory: HomeRiskStats['inventory']
  link_health: HomeRiskStats['link_health']
  top_low_days: Array<{
    local_sku: string
    days_left: number
    avail: number
    sales_tag: string
    life_tag?: string
    product_tag?: string
  }>
  top_daily_sales: Array<{
    local_sku: string
    v: number
    days_left: number
    avail: number
    sales_tag?: string
    product_tag?: string
  }>
  tag_dimensions?: {
    by_sales_tag: Record<string, TagDimensionRow>
    by_product_tag: Record<string, TagDimensionRow>
    custom_product_tags: string[]
  }
}

export type Sku360ProductInfo = {
  local_sku: string
  product_name?: string
  product_tag?: string
  warehouse_source?: string
  spu?: string
  project_group?: string
}

export type Sku360Data = {
  local_sku: string
  product_info?: Sku360ProductInfo | null
  metrics: {
    avail: number
    v: number
    days_left: number
    sales_tag: string
    life_tag: string
    sold_3d: number
    sold_7d: number
    is_stockout: boolean
    is_clearance: boolean
  } | null
  stock: {
    avail: number
    langex_avail: number
    lingxing_avail: number
    xinhong_avail: number
    source: string
    updated_at: string | null
  } | null
  seller_maps: Array<{ shop_id: string; seller_sku: string; hits: number; updated_at?: string }>
  as_seller_sku: Array<{ shop_id: string; local_sku: string; hits: number }>
  listings: Array<{ shop_id: string; seller_sku: string; product_title: string; match_source: string }>
  profit_7d: { sales: number; profit: number; orders: number }
  orders_today: { qty: number; lines: number }
  stockout_open: boolean
}

export type OrderPriceLimitLine = {
  sku: string
  amount: number
  unitPrice: number | null
  lineMinPrice: number | null
}

export type OrderListRow = {
  shop_id: string
  shop_name: string
  operator_name?: string
  order_id: string
  create_date: string
  create_time: string
  order_type?: string
  status: string
  langex_pack_state: string
  order_info_text?: string
  outbound_sku_text?: string
  outbound_sku_parts?: string[]
  tracking_id: string
  outbound_order_number?: string
  seller_sku: string
  local_sku: string
  local_skus?: string[]
  sku_qty?: Record<string, number>
  qty: number
  product_name?: string
  product_images?: string[]
  warehouse?: string
  origin_sale_price_mxn: number | null
  seller_discount_mxn: number | null
  order_sale_price_mxn: number | null
  user_payment_amount_mxn?: number | null
  gross_profit?: number | null
  avail?: number | null
  lock_qty?: number | null
  days_left?: number | null
  sales_tag?: string
  advertising_fee?: number | null
  influencer_commission?: number | null
  influencer_ad_commission?: number | null
  platform_commission?: number | null
  last_mile_fee?: number | null
  tax_total?: number | null
  platform_net_receipt?: number | null
  order_roi?: number | null
  profit_margin?: number | null
  gross_profit_mxn?: number | null
  gross_profit_rmb?: number | null
  purchase_cost_total?: number | null
  headway_cost_total?: number | null
  warehousing_fee?: number | null
  outbound_fee?: number | null
  storage_fee?: number | null
  price_limit_status: string
  low_price_sale: string
  min_sale_price_limit: number | null
  below_price_amount: number | null
  above_price_amount: number | null
  price_limit_formula: string | null
  price_limit_detail_lines: OrderPriceLimitLine[]
}

export type OrderListSummary = {
  count: number
  scanned?: number
  truncated?: boolean
  origin_sale_price_sum: number
  order_sale_price_sum: number
  below_price_sum: number
  above_price_sum: number
  advertising_fee_sum?: number
  price_limit_status_counts?: Record<string, number>
  price_limit_config?: {
    multi_piece_qty_threshold: number
    multi_piece_limit_discount_mxn: number
  }
  job_last_end?: string
  job_last_status?: string
}

export type OrderDetailData = {
  shop_id: string
  shop_name: string
  operator_name?: string
  order_id: string
  create_date: string
  create_time: string
  status: string
  langex_pack_state: string
  tracking_id: string
  recipient_state?: string
  recipient_city?: string
  product_name?: string
  origin_sale_price_mxn: number | null
  seller_discount_mxn: number | null
  order_sale_price_mxn: number | null
  lines: Array<{
    line_key: string
    seller_sku: string
    local_sku: string
    map_status: string
    qty: number
    tracking_id: string
    product_id?: string
    sku_id?: string
    product_name: string
    status: string
    paid_at: string
    recipient_state?: string
    recipient_city?: string
    stock_deducted: boolean
    avail?: number | null
    days_left?: number | null
    sales_tag?: string
  }>
  oversell_skus: Array<{
    local_sku: string
    order_qty?: number
    avail?: number | null
    stock_avail?: number | null
    langex_avail?: number | null
    v?: number | null
    days_left?: number | null
    sales_tag?: string
    life_tag?: string
    sold_3d?: number | null
    sold_7d?: number | null
    sold_14d?: number | null
    is_clearance?: boolean
    is_stockout?: boolean
  }>
  price_limit: {
    price_limit_status: string
    low_price_sale: string
    min_sale_price_limit: number | null
    below_price_amount: number | null
    above_price_amount: number | null
    price_limit_formula: string | null
    price_limit_detail_lines: OrderPriceLimitLine[]
    multi_piece_discount?: number
    total_qty?: number
  }
  profit: Record<string, number | string | null> | null
  price_limit_config?: {
    multi_piece_qty_threshold: number
    multi_piece_limit_discount_mxn: number
  }
  job_last_end?: string
  job_last_status?: string
}

export type SellingPriceRow = {
  local_sku: string
  cost_id?: number | null
  image_url?: string
  multi_sku?: string
  tk_sku?: string
  product_name: string
  project_group: string
  product_tag?: string
  spu?: string
  spu_name?: string
  status: string
  weight_kg?: number
  length_cm?: number
  width_cm?: number
  height_cm?: number
  size_cm?: string
  pack_info?: string
  selling_price_mxn: number | null
  pre_sale_price_mxn: number | null
  cost_cny?: number | null
  headway_cny?: number | null
  in_transit_qty?: number | null
  avail: number | null
  lock_qty?: number
  broken?: number
  over_age_qty?: number
  stock_age_days?: number | null
  storage_fee_today?: number | null
  sold_yesterday?: number | null
  sold_7d: number | null
  sold_14d: number | null
  daily_sales_7d?: Array<{ date: string; qty: number }>
  trend_7d?: number[]
  arrival_14d_qty?: number
  latest_arrival_date?: string | null
  forecast_7d?: number | null
  sales_tag?: string
  days_left?: number | null
  depart_at?: string | null
  eta_at?: string | null
  eta_is_default?: boolean
  listing_count: number
  low_count: number
  high_count: number
  priced_link_count: number
  price_changed_at?: string | null
  price_synced_at?: string | null
  batch_count?: number
  open_batch_count?: number
  next_batch_qty?: number
  logistics_in_transit_qty?: number
  source?: string
}

export type SellingPriceShopRow = {
  shop_id: string
  shop_name?: string
  team?: string
  team_label?: string
  seller_sku?: string
  product_title?: string
  status: 'listed' | 'missing' | string
}

export type SellingPriceShopsData = {
  ok?: boolean
  local_sku?: string
  listed_shops?: SellingPriceShopRow[]
  missing_shops?: SellingPriceShopRow[]
  shops?: SellingPriceShopRow[]
  listed_shop_count?: number
  missing_shop_count?: number
  bound_shop_count?: number
  community_avail?: number | null
  days_left?: number | null
  reason?: string
  actionable?: boolean
  error?: string
  team?: string
}

export type SellingPriceSyncState = {
  source_key: string
  last_ok: boolean
  last_error: string
  last_finished_at: string | null
  last_upserted: number
  last_row_count: number
  last_stats?: Record<string, unknown>
}

export type SellingPriceSyncPayload = {
  price: SellingPriceSyncState
  logistics: SellingPriceSyncState
  eta_months: number
  order_lookback_days: number
  pre_sale_divisor: number
}

export type SellingPriceListData = {
  items: SellingPriceRow[]
  total: number
  priced_total?: number
  page: number
  page_size: number
  day_keys?: string[]
  filter_options: {
    project_groups: string[]
    product_tags?: string[]
    statuses: string[]
  }
  sync: SellingPriceSyncPayload
}

export type SellingPriceLinkRow = {
  shop_id: string
  shop_name?: string
  operator_name?: string
  order_id: string
  product_images?: string[]
  outbound_sku_text?: string
  origin_sale_price_mxn?: number | null
  order_sale_price_mxn?: number | null
  min_sale_price_limit?: number | null
  below_price_amount?: number | null
  above_price_amount?: number | null
  price_limit_status?: string
  create_date?: string
  create_time?: string
  local_sku?: string
  // 旧链接维度字段（兼容）
  product_id?: string
  sku_id?: string
  seller_sku?: string
  product_name?: string
  unit_price_mxn?: number
  diff_mxn?: number
}

export type SellingPriceLinksData = {
  local_sku: string
  side: string
  start?: string
  end?: string
  limit_price_mxn: number | null
  product_name: string
  links: SellingPriceLinkRow[]
  items?: SellingPriceLinkRow[]
  orders?: SellingPriceLinkRow[]
  low_count: number
  high_count: number
  priced_link_count: number
  total?: number
  page?: number
  page_size?: number
  lookback_days?: number
  note?: string
  source?: string
}

export type SellingPriceAlertCard = {
  local_sku: string
  raw_sku?: string
  product_name?: string
  product_tag?: string
  product_status?: string
  project_group?: string
  image_url?: string
  selling_price_mxn?: number | null
  price_changed_at?: string | null
  synced_at?: string | null
  changed_at?: string | null
  updated_by?: string
  source?: string
  depart_at?: string | null
  eta_at?: string | null
  eta_is_default?: boolean
  qty?: number | null
  batch_count?: number
}

export type SellingPriceAlertsData = {
  arrival_alerts: SellingPriceAlertCard[]
  arrival_alert_days: number
  arrival_sku_count?: number
  price_update_alerts: SellingPriceAlertCard[]
  price_update_alert_days: number
  price_update_sku_count?: number
}

export type TagDimensionRow = {
  sku_count: number
  units: number
  value: number
  sold_7d: number
  v_sum: number
}

export type HomeRiskStats = {
  inventory: {
    total_avail: number
    in_stock_sku_count?: number
    warehouse_unassigned_sku?: number
    inventory_value?: number
    sku_with_price?: number
    low_stock_sku: number
    urgent_stock_sku: number
    stockout_open: number
    clearance_sku: number
    backlog_sku: number
    by_sales_tag: Record<string, number>
    by_sales_tag_detail?: Record<string, TagDimensionRow>
    by_product_tag?: Record<string, TagDimensionRow>
    custom_product_tags?: string[]
    days_left_buckets: Record<string, number>
    warehouse_slots?: WarehouseSlotRow[]
    warehouse_avail: WarehouseAvailMap
    warehouse_sku?: WarehouseAvailMap
    warehouse_value?: WarehouseAvailMap
    warehouse_breakdown_ready?: boolean
    last_stock_sync: { source: string; finished_at: string } | null
  }
  link_health: {
    cross_shop_conflict_rows: number
    cross_shop_conflict_sku: number
    pending_map_lines: number
    tracking_unmapped_lines: number
  }
  todos: Array<{
    kind: string
    id?: number
    title: string
    summary?: string
    level?: string
    href: string
  }>
}

export type LeaderboardInsights = {
  date: string
  shop_health: Array<{
    shop_id: string
    sales_growth_pct: number | null
    profit_coverage_pct: number
    low_stock_listings: number
    stockout_skus: number
    map_conflict_rows: number
    health_score: number
  }>
  warnings: {
    short_days_left: Array<{ local_sku: string; days_left: number; avail: number; sales_tag: string; v: number }>
    sales_surge: Array<{ local_sku: string; v: number; sold_3d: number; days_left: number; surge_pct?: number }>
    profit_alert_shops: Array<{ shop_id: string; today_profit: number; today_sales: number; profit_rate: number }>
  }
}

export type LeaderboardOperatorOption = {
  user_id: number
  display_name: string
  username: string
}

export type OversellSummary = {
  sku_total: number
  stock_sku_total: number
  stock_langex_total?: number
  stock_synced_at?: string | null
  low_stock_count: number
  low_stock_threshold: number
  by_sales_tag: Record<string, number>
  clearance_count: number
  stockout_count?: number
  pending_map_count: number
  unpaid_pending_count: number
  unpaid_reserved_count: number
  pending_replenish_count?: number
}

export type PendingReplenishExecuteFilter = 'not_executed' | 'executed' | 'all'

export type PendingReplenishItem = {
  local_sku: string
  delta: number
  from_langex: number
  to_langex: number
  current_langex: number
  marked_at: string | null
  replenish_eligible?: boolean
  replenish_note?: string | null
  attempt_status?: 'dry_ok' | 'failed' | 'partial' | 'skipped' | 'success' | string | null
  attempt_msg?: string | null
  attempt_at?: string | null
}

export type PendingReplenishAttemptHistoryItem = {
  id: number
  local_sku: string
  executed_at: string | null
  status: string
  message?: string | null
  delta?: number | null
  from_langex?: number | null
  to_langex?: number | null
  success_link_count?: number | null
  job_id?: number | null
  dry_run?: boolean
}

export type PendingReplenishLink = {
  shop_id: string
  local_sku: string
  seller_sku: string
  product_id: string
}

export type PendingReplenishDetail = {
  local_sku: string
  delta: number
  from_langex: number
  to_langex: number
  current_langex: number
  replenish_eligible?: boolean
  replenish_note?: string | null
  link_count: number
  links: PendingReplenishLink[]
  incomplete_count: number
  rejected_cross_community_count: number
}

export type ComboBundleInfo = {
  members: string[]
  member_avails: Record<string, number>
  bundle_avail: number
  bottleneck: string
  seller_examples?: string[]
}

export type SkuMetric = {
  local_sku: string
  canonical_sku?: string
  community_members?: string[]
  avail: number | null
  community_avail?: number | null
  combo_bundles?: ComboBundleInfo[]
  sold_3d: number | null
  sold_7d: number | null
  sold_14d: number | null
  v: number | null
  days_left: number | null
  sales_tag: string
  product_tag?: string
  life_tag: string
  v_band: string
  days_band: string
  first_sale_date: string | null
  is_clearance: boolean
  clearance_set_at: string | null
  is_stockout?: boolean
  stockout_set_at?: string | null
  stockout_adjusted?: boolean
  stockout_adjusted_at?: string | null
  updated_at: string | null
}

export type StockZeroEventRow = {
  id: number
  local_sku: string
  canonical_sku: string
  community_members: string[]
  prev_avail: number
  current_avail: number
  zeroed_at: string | null
  event_date: string | null
  is_open: boolean
  restocked_at: string | null
  adjusted_at: string | null
  todo_seen: boolean
  v: number | null
  days_left: number | null
  sales_tag: string
}

export type StockoutEpisodeRow = {
  id: number
  local_sku: string
  canonical_sku: string
  community_members: string[]
  opened_at: string | null
  opened_by_user_id: number | null
  opened_by_username: string
  opened_by_display_name: string
  canceled_at: string | null
  cancel_source: string
  cancel_source_label: string
  canceled_by_user_id: number | null
  canceled_by_username: string
  canceled_by_display_name: string
  cancel_note: string
  is_open: boolean
  status: string
  status_label: string
}

export type InventoryAdjustLogRow = {
  id: number
  shop_id: string
  shop_name: string
  local_sku: string
  seller_sku: string
  product_id: string
  sku_id: string
  qty_before: number | null
  qty_after: number
  dry_run: boolean
  ok: boolean
  skipped: boolean
  error: string
  trigger: string
  action_code: string
  computed_at: string | null
}

export type ActionItem = {
  id: number
  local_sku: string
  sales_tag: string
  level: string
  action: string
  detail: string
  dry_run: boolean
  created_at: string | null
}

export type OversellJobStatus = {
  label: string
  hint: string
  loop_alive: boolean
  controller_running?: boolean
  scheduler?: string
  celery_hint?: string
  loop_mode: string | null
  poll_interval_minutes: number
  last_start: string | null
  last_end: string | null
  last_status: string | null
  last_error: string | null
  last_duration_sec: string | null
  stale_seconds: number | null
}

export type OversellStatus = {
  dry_run: boolean
  dry_run_note: string
  cursors: Record<string, string>
  job?: OversellJobStatus
}

export type ShopItem = {
  shop_id: string
  platform: string
  name: string
  team?: string
  team_label?: string
  timezone_offset_hours: number
}

export type ProfitColumnTotals = {
  refund: number
  platform_commission: number
  influencer_commission: number
  influencer_ad_commission: number
  last_mile_fee: number
  last_mile_extra_fee: number
  iva_tax: number
  isr_tax: number
  platform_net_receipt: number
  ad_fee: number
  warehouse_op_fee: number
  warehouse_storage_fee: number
  purchase_cost_total: number
  headway_cost_total: number
  gross_profit: number
}

export type ProfitSummary = {
  shop_id: string
  start: string | null
  end: string | null
  order_count: number
  active_order_count: number
  cancelled_count: number
  counted_order_count?: number
  profit_sum: number
  avg_profit: number
  sales_sum: number
  column_totals?: ProfitColumnTotals
}

export type ProfitMergedShopBreakdown = {
  run_id: number
  shop_id: string
  shop_name: string
  start_date: string
  end_date: string
  order_count: number
  active_order_count: number
  cancelled_count: number
  counted_order_count: number
  profit_sum: number
  sales_sum: number
  avg_profit: number
}

export type TikTokFinanceRefreshMode = 'quick' | 'full'

export type TikTokFinanceOverview = {
  shop_id: string
  start: string
  end: string
  currency: string
  fetched_at?: string
  /** 周期指标（待打款/已回款）上次完整刷新的时间，快速刷新时由前端合并 */
  period_fetched_at?: string
  refresh_mode?: TikTokFinanceRefreshMode
  partial?: boolean
  net_earnings: number
  net_earnings_revenue?: number
  paid_out: number
  processing: number
  unsettled: number
  unsettled_revenue?: number
  statement_count?: number
  paid_payment_count?: number
  processing_payment_count?: number
  unsettled_transaction_count?: number
  unsettled_items?: TikTokFinanceUnsettledOrderRow[]
  unsettled_items_partial?: boolean
  warnings?: string[]
  notes?: Record<string, string>
}

export type TikTokFinanceUnsettledSummaryRow = {
  shop_id: string
  shop_name?: string
  shop_label: string
  unsettled_amount: number | null
  unsettled_count: number
  currency: string
  error?: string
}

export type TikTokFinanceUnsettledOrderRow = {
  order_id: string
  order_create_time: string
  order_create_time_unix?: number
  unsettled_reason_code?: string
  unsettled_reason: string
  status: string
  currency: string
  est_settlement_amount: number
  est_revenue_amount?: number
  est_fee_amount?: number
  estimated_settlement: string
}

export type TikTokFinancePaymentRow = {
  payment_id: string
  amount: number
  currency: string
  bank_account: string
  status: string
  create_time: number | null
  paid_time: number | null
  exchange_rate?: number | string | null
  payment_amount_before_exchange?: number | null
  settlement_amount?: number | null
  reserve_amount?: number | null
}

export type TikTokFinancePaymentsResult = {
  shop_id: string
  start: string | null
  end: string | null
  payment_status: string | null
  items: TikTokFinancePaymentRow[]
  page: number
  page_size: number
  total: number
  has_more?: boolean
}

export type FinanceSettlementExportJob = {
  id: number
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | string
  is_all_shops: boolean
  shop_id: string
  settle_start: string
  settle_end: string
  shop_ids: string[]
  total_shops: number
  done_shops: number
  failed_shops: number
  total_statements: number
  done_statements: number
  progress_pct: number
  current_shop_id: string
  row_count: number
  total_amount: number
  currency: string
  file_path: string
  warnings?: string[]
  message: string
  error: string
  reused_from_job_id: number | null
  reused: boolean
  force_refresh: boolean
  cancel_requested: boolean
  created_by: string
  created_by_user_id: number | null
  celery_task_id: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  updated_at: string | null
  is_active: boolean
}

export type FinanceOverviewExportRecord = {
  id: number
  kind: 'overview' | 'unsettled' | string
  kind_label: string
  start: string
  end: string
  shop_id: string
  shop_count: number
  filename: string
  file_size: number
  warnings?: string[]
  created_by: string
  created_at: string | null
}

export type FinanceSettlementOrderRow = {
  shop_label: string
  statement_id: string
  statement_time: string
  order_id: string
  order_create_time: string
  type: string
  settlement_amount: number | string
  currency: string
  sku_id?: string
  product_name?: string
  sku_name?: string
  status_label?: string
  payment_id?: string
}

export type ProfitOrderRow = {
  shop_name?: string
  order_id: string
  shop_id?: string
  seller_sku: string
  local_sku: string
  qty: number
  status: string
  langex_pack_state?: string
  create_time: string
  create_date: string
  tracking_id: string
  product_name?: string
  warehouse?: string
  origin_sale_price_mxn?: number
  seller_discount_mxn?: number
  net_sales_mxn: number
  sales: number
  refund?: number
  platform_commission: number
  influencer_commission: number
  influencer_ad_commission?: number
  last_mile_fee?: number
  last_mile_extra_fee?: number
  iva_tax?: number
  isr_tax?: number
  platform_net_receipt?: number
  ad_fee?: number
  warehouse_op_fee: number
  warehouse_storage_fee?: number
  purchase_cost_total: number
  headway_cost_total: number
  gross_profit: number
  computed_at: string | null
  calc_version: string
}

export type ProfitComputeScope = 'all' | 'single' | 'multi'

export type ProfitComputeRun = {
  kind?: 'single' | 'batch'
  id: number
  portal_job_id?: number | null
  shop_id: string
  shop_name: string
  start_date: string
  end_date: string
  order_count: number
  active_order_count: number
  cancelled_count: number
  profit_sum: number
  sales_sum: number
  avg_profit: number
  source: string
  trigger?: string
  calc_version: string
  computed_at: string | null
  updated_at: string | null
  run_ids?: number[]
  shop_count?: number
  job_status?: string
}

export type ProfitJob = {
  id: number
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | string
  start_date: string
  end_date: string
  shop_ids: string[]
  total_shops: number
  done_shops: number
  failed_shops: number
  progress_pct: number
  current_shop_id: string
  message: string
  error: string
  shop_results?: Array<{
    shop_id: string
    ok: boolean
    written: number
    profit_sum: number
    sales_sum: number
    error: string
  }>
  cancel_requested: boolean
  created_by: string
  created_by_user_id: number | null
  celery_task_id: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  updated_at: string | null
  is_active: boolean
}

export type StockSyncJob = {
  id: number
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | string
  phase: string
  progress_pct: number
  total_units: number
  done_units: number
  force: boolean
  skip_replenish: boolean
  recompute: boolean
  stock_source?: 'langex' | 'lingxing' | 'xinhong' | 'replenish' | string
  trigger: string
  message: string
  error: string
  result?: {
    upserted?: number
    pruned?: number
    changed?: number
    metrics_rows?: number
    replenish_skipped?: boolean
    replenish_increases?: number
    replenish_skus?: number
    stock_synced_at?: string | null
    [key: string]: unknown
  }
  cancel_requested: boolean
  created_by: string
  created_by_user_id: number | null
  celery_task_id: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  updated_at: string | null
  is_active: boolean
}

export type SkuLinkItem = {
  shop_id: string
  product_id: string
  sku_id: string
  seller_sku: string
  v: number
  sold_3d: number
  sold_7d: number
  sold_qty: number
  incomplete?: boolean
  /** order | map | catalog */
  link_source?: string
  /** 订单 | 映射 | 商品同步 */
  link_source_label?: string
  is_combo_seller?: boolean
  combo_local_parts?: string[]
  combo_blocked?: boolean
  combo_bundle_avail?: number
  combo_bottleneck?: string
  combo_member_avails?: Record<string, number>
  inventory?: number | null
  inventory_error?: string | null
  product_status?: string | null
  inventory_fetched_at?: string | null
}

export type ManualZeroWhitelist = {
  skus: string[]
  count: number
  text: string
  updated_by?: string
  updated_at?: string | null
  note?: string
}

export type SkuLinkGroup = {
  local_sku: string
  avail: number
  community_avail?: number
  self_avail?: number
  community_members?: string[]
  manual_zero_whitelisted?: boolean
  combo_bundles?: ComboBundleInfo[]
  v: number | null
  days_left: number | null
  sales_tag: string
  life_tag: string
  is_clearance: boolean
  listing_count: number
  inventory_cached?: boolean
  inventory_fetched_at?: string | null
  links: SkuLinkItem[]
  links_loaded?: boolean
  match_sources?: string[]
}

export type SkuMissingShopItem = {
  shop_id: string
  shop_name: string
  team: string
  team_label: string
  reason_code: string
  reason: string
}

export type SkuMissingShopsResult = {
  local_sku: string
  canonical_sku?: string
  community_members?: string[]
  community_avail: number
  actionable: boolean
  team?: string
  team_label?: string
  bound_shop_count: number
  listed_shop_count: number
  missing_shop_count: number
  days_left?: number | null
  is_new_arrival?: boolean
  arrival_age_days?: number | null
  pending_replenish_from?: number | null
  pending_replenish_at?: string | null
  reason_code?: string
  reason?: string
  missing_shops: SkuMissingShopItem[]
  can_edit?: boolean
  team_filter_locked?: boolean
}

export type SkuLinkUnmapped = {
  shop_id: string
  product_id: string
  sku_id: string
  seller_sku: string
  product_status: string
  is_active: boolean
}

export type SkuLinkProductLookup = {
  product_id: string
  items: SkuLinkGroup[]
  unmapped: SkuLinkUnmapped[]
  total: number
  can_edit?: boolean
}

export type ZeroSimulateLinkRow = {
  local_sku: string
  shop_id?: string
  product_id?: string
  sku_id?: string
  seller_sku?: string
  inventory?: number | null
  inventory_error?: string | null
  target_qty?: number
  status: string
  reason?: string
}

export type ZeroSimulateSkuItem = {
  local_sku: string
  community_avail: number
  community_members: string[]
  blocked: boolean
  block_reason?: string | null
  would_zero_count: number
  skipped_already_zero_count: number
  incomplete_count: number
  rejected_cross_community_count: number
  links: ZeroSimulateLinkRow[]
  rejected_cross_community: ZeroSimulateLinkRow[]
  incomplete: ZeroSimulateLinkRow[]
}

export type ZeroSimulateResult = {
  ok: boolean
  dry_run: boolean
  sku_count: number
  blocked_sku_count: number
  would_zero_link_count: number
  unique_would_zero_link_count: number
  skipped_already_zero_count: number
  incomplete_count: number
  rejected_cross_community_count: number
  items: ZeroSimulateSkuItem[]
}

export type BulkZeroLinksJob = {
  id: number
  status: string
  phase: string
  progress_pct: number
  total_units: number
  done_units: number
  mode: string
  local_sku: string
  limit_skus: number
  dry_run: boolean
  message: string
  error: string
  result?: Record<string, unknown>
  cancel_requested: boolean
  started_at: string | null
  finished_at: string | null
}

export type PendingAddInvScanJob = {
  id: number
  status: string
  phase: string
  progress_pct: number
  total_units: number
  done_units: number
  message: string
  error: string
  result?: {
    items?: PendingAddInvSkuItem[]
    summary?: PendingAddInvSummary
  }
  cancel_requested: boolean
  started_at: string | null
  finished_at: string | null
  created_at?: string | null
}

export type PendingAddInvSkuItem = {
  local_sku: string
  langex_avail: number
  zero_link_count: number
  suggested_qty_per_link: number
}

export type PendingAddInvSummary = {
  stocked_skus?: number
  zero_link_skus?: number
  zero_links?: number
  visible_zero_link_skus?: number
  visible_zero_links?: number
  catalog_rows_scanned?: number
  candidate_links?: number
  zero_cache_hits?: number
  dismissed?: number
  excluded_low_stock_skus?: number
  skip_langex_max?: number
  scanned_at?: string
  note?: string
  refresh?: {
    stocked_skus?: number
    skipped_fresh_skus?: number
    skipped_fresh_links?: number
    skipped_low_stock_skus?: number
    skipped_low_stock_links?: number
    skip_refresh_langex_max?: number
    catalog_links?: number
    links_to_refresh?: number
    links_refreshed?: number
    products_to_refresh?: number
    products_refreshed?: number
    fresh_hours?: number
  }
}

export type PendingAddInvLinkDetail = {
  shop_id: string
  shop_name: string
  local_sku: string
  seller_sku: string
  product_id: string
  sku_id: string
  product_title?: string
  product_url: string
  tiktok_edit_url: string
  online_inventory: number
  suggested_add_qty: number
  operable: boolean
  combo_blocked?: boolean
  is_combo_seller?: boolean
}

export type PendingAddInvDetail = {
  local_sku: string
  langex_avail: number
  link_count: number
  operable_count: number
  rejected_cross_community_count?: number
  links: PendingAddInvLinkDetail[]
}

export type OversellRuleField = {
  key: string
  group: string
  group_label: string
  label: string
  hint: string
  type: 'bool' | 'number' | 'int' | 'string' | string
  min?: number
  max?: number
  secret?: boolean
}

export type OversellRuleConfig = {
  values: Record<string, number | boolean | string>
  fields: OversellRuleField[]
  groups: Array<{ id: string; label: string }>
  logic_summary: string
  note: string
  updated_by: string
  updated_at: string | null
  feishu_directory?: {
    user_count: number
    synced_at: string | null
    fresh: boolean
    last_error: string
    sync_hours?: number
    scope_dept_count?: number
  }
  product_catalog?: {
    configured_full_schedule?: string
    configured_timezone?: string
    listing_count?: number
    matched_count?: number
    full?: {
      enabled?: boolean
      last_run_at?: string | null
      live_schedule?: string | null
    }
    incremental?: {
      enabled?: boolean
      last_run_at?: string | null
    }
    sync_state?: {
      last_mode?: string
      last_ok?: boolean
      last_full_at?: string | null
      last_incremental_at?: string | null
      last_error?: string
    }
  }
}

export type SkuAliasMemberItem = {
  local_sku: string
  role: 'multi' | 'tk' | 'supplier' | 'extra' | string
}

export type SkuAliasChangeSnap = {
  canonical: string
  multi: string
  tk: string
  supplier: string
  extra: string[]
}

export type SkuAliasChangeItem = {
  id: number
  change_type: 'add' | 'modify' | 'remove' | 'baseline'
  change_label: string
  canonical_sku: string
  before: SkuAliasChangeSnap[]
  after: SkuAliasChangeSnap[]
  summary: string
  created_at: string
  unread: boolean
}

export type SkuAliasChangesResult = {
  items: SkuAliasChangeItem[]
  total: number
  page: number
  page_size: number
  total_pages: number
  unread_count: number
  keep_days: number
  sync: {
    last_ok: boolean
    last_finished_at: string
    last_error: string
    last_stats: Record<string, unknown>
    schedule: string
  }
}

export type SkuAliasGroupItem = {
  id: number
  canonical_sku: string
  multi_sku: string
  tk_sku: string
  supplier_sku: string
  multi_skus?: string[]
  tk_skus?: string[]
  supplier_skus?: string[]
  extra_skus?: string[]
  member_count?: number
  members: SkuAliasMemberItem[]
  note: string
  updated_by: string
  updated_at: string
}

export type SkuNamingRuleItem = {
  id: number
  sort_order: number
  category: string
  title: string
  rule_text: string
  example_text: string
  note: string
  updated_by: string
  updated_at: string
}

export type SellerSkuMapItem = {
  id: number
  shop_id: string
  seller_sku: string
  local_sku: string
  hits: number
  updated_at: string | null
  naming_local_sku: string
  naming_status: string
  tracking_local_sku: string
  tracking_samples: number
  tracking_confidence: number
  cross_shop_conflict: boolean
  cross_shop_locals: string[]
  suspicious: boolean
}

export type SellerSkuMapSummary = {
  total_rows: number
  distinct_seller_sku: number
  cross_shop_conflict_sku: number
}

export type ProfitFormulaField = {
  key: string
  label: string
  hint: string
  percent: boolean
}

export type ProfitFormulaConfig = {
  rates: Record<string, number>
  version_label: string
  fields: ProfitFormulaField[]
  formula_text: string
  note: string
  updated_by: string
  updated_at: string | null
  exchange_rate_updated_at?: string | null
  exchange_rate_source?: string
  refresh?: {
    exchange_rate: number
    previous_rate: number
    source: string
    exchange_rate_updated_at?: string
  }
}

export type PurchaseHeadwayItem = {
  id: number
  local_sku: string
  platform: string
  purchase_price: number
  headway_price: number
  total_cost: number
  product_name: string
  image_key: string
  image_url: string
  size_cm: string
  volume_m3: number
  weight_kg: number
  warehouse_op_fee_mxn: number
  listed_at: string | null
  spu: string
  spu_name: string
  project_group: string
  product_status: string
  product_tag: string
  stock_avail?: number | null
  days_left?: number | null
  stock_attention?: '' | 'urgent' | 'low'
  stock_age_days?: number | null
  updated_by: string
  updated_at: string | null
  created_at: string | null
}

export type RefundRateMonthCol = {
  id: number
  year: number
  month: number
  label: string
  is_latest: boolean
}

export type RefundRateRow = {
  project_group: string
  rates: Record<string, number>
  latest_rate: number | null
}

export type RefundRateMatrix = {
  months: RefundRateMonthCol[]
  latest_month_id: number | null
  default_rate: number
  rows: RefundRateRow[]
  source_file: string
  source_file_exists: boolean
  import?: Record<string, unknown>
}

export type LangexProductItem = {
  id: number
  local_sku: string
  product_name: string
  weight_kg: number
  length_cm: number
  width_cm: number
  height_cm: number
  langex_item_id: string
  source: string
  updated_by: string
  synced_at: string | null
  updated_at: string | null
  created_at: string | null
}

export type ProfitRecomputeResult = {
  total: number
  cancelled: number
  written: number
  profit_sum: number
  sales_sum?: number
  source?: string
  start_date: string
  end_date: string
  shop_id: string
}

export type PortalMessageItem = {
  id: number
  shop_id: string
  msg_type: 'notify' | 'command' | string
  category: string
  level: string
  title: string
  body: string
  local_sku: string
  action_code: string
  payload: Record<string, unknown>
  status: string
  /** 调库存部分成功（绝大多数链接已改） */
  exec_partial_success?: boolean
  action_log_id: number | null
  created_at: string | null
  updated_at: string | null
  executed_at: string | null
}

export type InventoryAdjustJob = {
  id: number
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled' | string
  phase: string
  progress_pct: number
  total_units: number
  done_units: number
  message_id: number
  local_sku: string
  keep_top_n: number | null
  avail: number | null
  dry_run: boolean
  auto: boolean
  trigger: string
  message: string
  error: string
  result?: Record<string, unknown>
  cancel_requested: boolean
  celery_task_id: string
  created_by: string
  started_at: string | null
  finished_at: string | null
  created_at: string | null
  updated_at: string | null
}

import { mexicoDefaultDateRange } from '../time'

function defaultDateRange(days = 14): { start: string; end: string } {
  return mexicoDefaultDateRange(days)
}

export { defaultDateRange }

export const api = {
  health: () => request<{ service: string; status: string }>('/api/health/'),
  shops: (platform = 'tiktok') =>
    request<{ items: ShopItem[]; count: number }>(
      `/api/tiktok/shops/?platform=${encodeURIComponent(platform)}`,
    ),
  summary: () => request<OversellSummary>('/api/tiktok/oversell/summary/'),
  metrics: (params: {
    sales_tag?: string
    product_tag?: string
    is_clearance?: boolean
    is_stockout?: boolean
    q?: string
    page?: number
    page_size?: number
    limit?: number
    sort?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.sales_tag) sp.set('sales_tag', params.sales_tag)
    if (params.product_tag) sp.set('product_tag', params.product_tag)
    if (params.is_clearance === true) sp.set('is_clearance', '1')
    if (params.is_clearance === false) sp.set('is_clearance', '0')
    if (params.is_stockout === true) sp.set('is_stockout', '1')
    if (params.is_stockout === false) sp.set('is_stockout', '0')
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    else if (params.limit) sp.set('limit', String(params.limit))
    if (params.sort) sp.set('sort', params.sort)
    const qs = sp.toString()
    return request<{
      items: SkuMetric[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      limit: number
      product_tag_options?: string[]
    }>(`/api/tiktok/oversell/metrics/${qs ? `?${qs}` : ''}`)
  },
  setClearance: (local_sku: string, is_clearance: boolean) =>
    request<{
      local_sku: string
      sales_tag: string
      is_clearance: boolean
      clearance_set_at: string | null
    }>('/api/tiktok/oversell/metrics/clearance/', {
      method: 'POST',
      body: JSON.stringify({ local_sku, is_clearance }),
    }),
  setStockout: (local_sku: string, is_stockout: boolean) =>
    request<{
      local_sku: string
      is_stockout: boolean
      stockout_adjusted: boolean
      stockout_set_at: string | null
      stockout_adjusted_at: string | null
      community_members?: string[]
      updated_count?: number
    }>('/api/tiktok/oversell/metrics/stockout/', {
      method: 'POST',
      body: JSON.stringify({ local_sku, is_stockout }),
    }),
  bulkSetStockout: (payload: {
    local_skus?: string[] | string
    text?: string
    is_stockout?: boolean
  }) =>
    request<{
      ok: boolean
      is_stockout: boolean
      total: number
      success_count: number
      skipped_count: number
      failed_count: number
      items: Array<{
        local_sku: string
        ok: boolean
        skipped?: string
        error?: string
        is_stockout?: boolean
        community_members?: string[]
        updated_count?: number
        episode_id?: number | null
      }>
    }>('/api/tiktok/oversell/metrics/stockout/bulk/', {
      method: 'POST',
      body: JSON.stringify({
        local_skus: payload.local_skus ?? payload.text ?? '',
        is_stockout: payload.is_stockout !== false,
      }),
    }),
  stockoutLogs: (params: {
    page?: number
    page_size?: number
    opened_by?: number | string
    q?: string
    status?: string
    id?: number | string
    episode_id?: number | string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.opened_by !== undefined && params.opened_by !== '') {
      sp.set('opened_by', String(params.opened_by))
    }
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    const eid = params.id ?? params.episode_id
    if (eid != null && String(eid).trim()) sp.set('id', String(eid))
    const qs = sp.toString()
    return request<{
      items: StockoutEpisodeRow[]
      total: number
      page: number
      page_size: number
      total_pages: number
      is_admin: boolean
      status?: string
      operators: Array<{
        user_id: number
        username: string
        display_name: string
      }>
    }>(`/api/tiktok/oversell/stockout/logs/${qs ? `?${qs}` : ''}`)
  },
  stockZeroList: (params: {
    page?: number
    page_size?: number
    q?: string
    date_from?: string
    date_to?: string
    status?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.q) sp.set('q', params.q)
    if (params.date_from) sp.set('date_from', params.date_from)
    if (params.date_to) sp.set('date_to', params.date_to)
    if (params.status) sp.set('status', params.status)
    const qs = sp.toString()
    return request<{
      items: StockZeroEventRow[]
      total: number
      page: number
      page_size: number
      total_pages: number
      unseen_open: number
    }>(`/api/tiktok/oversell/stock-zero/list/${qs ? `?${qs}` : ''}`)
  },
  stockZeroDetail: (params: { local_sku?: string; id?: number }) => {
    const sp = new URLSearchParams()
    if (params.local_sku) sp.set('local_sku', params.local_sku)
    if (params.id) sp.set('id', String(params.id))
    const qs = sp.toString()
    return request<{
      event: StockZeroEventRow
      links: SkuLinkItem[]
      listing_count: number
    }>(`/api/tiktok/oversell/stock-zero/detail/${qs ? `?${qs}` : ''}`)
  },
  stockZeroMarkSeen: (event_ids?: number[]) =>
    request<{ marked: number }>('/api/tiktok/oversell/stock-zero/mark-seen/', {
      method: 'POST',
      body: JSON.stringify({ event_ids: event_ids ?? undefined }),
    }),
  stockZeroDetect: () =>
    request<{ ok: boolean; created: number; closed: number; baseline_only?: boolean }>(
      '/api/tiktok/oversell/stock-zero/detect/',
      { method: 'POST', body: '{}' },
    ),
  stockZeroZeroOne: (
    local_sku: string,
    links?: Array<{ shop_id: string; product_id: string; sku_id: string }>,
  ) =>
    request<{
      async?: boolean
      job_id?: number
      job?: BulkZeroLinksJob
      enqueued?: boolean
      reason?: string
    }>('/api/tiktok/oversell/stock-zero/zero-one/', {
      method: 'POST',
      body: JSON.stringify({ local_sku, links: links ?? undefined }),
    }),
  adjustmentLogs: (params: {
    page?: number
    page_size?: number
    shop_id?: string
    local_sku?: string
    seller_sku?: string
    product_id?: string
    action_kind?: 'replenish' | 'zero' | ''
    action_code?:
      | 'replenish'
      | 'zero_one'
      | 'zero_empty'
      | 'allocate'
      | 'manual_one'
      | 'bulk_set'
      | ''
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.local_sku) sp.set('local_sku', params.local_sku)
    if (params.seller_sku) sp.set('seller_sku', params.seller_sku)
    if (params.product_id) sp.set('product_id', params.product_id)
    if (params.action_code) sp.set('action_code', params.action_code)
    else if (params.action_kind) sp.set('action_kind', params.action_kind)
    const qs = sp.toString()
    return request<{
      items: InventoryAdjustLogRow[]
      total: number
      page: number
      page_size: number
      total_pages: number
      shops: Array<{ shop_id: string; shop_name: string }>
      action_codes?: Array<{ code: string; label: string }>
    }>(`/api/tiktok/oversell/adjustment/logs/${qs ? `?${qs}` : ''}`)
  },
  actions: (limit = 20) =>
    request<{ items: ActionItem[]; count: number }>(
      `/api/tiktok/oversell/actions/?limit=${limit}`,
    ),
  status: () => request<OversellStatus>('/api/tiktok/oversell/status/'),
  manualZeroWhitelistGet: () =>
    request<ManualZeroWhitelist>('/api/tiktok/oversell/manual-zero-whitelist/'),
  manualZeroWhitelistSave: (body: { text?: string; skus?: string[]; note?: string }) =>
    request<ManualZeroWhitelist>('/api/tiktok/oversell/manual-zero-whitelist/update/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellRules: () =>
    request<OversellRuleConfig>('/api/tiktok/oversell/rules/'),
  oversellRulesUpdate: (body: {
    values: Record<string, number | boolean | string>
    note?: string
  }) =>
    request<OversellRuleConfig>('/api/tiktok/oversell/rules/update/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellFeishuDirectoryRefresh: () =>
    request<{
      refresh: Record<string, unknown>
      feishu_directory: OversellRuleConfig['feishu_directory']
    }>('/api/tiktok/oversell/feishu-directory/refresh/', {
      method: 'POST',
      body: '{}',
    }),
  skuAliasGroups: (params: { q?: string; page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: SkuAliasGroupItem[]
      total: number
      page: number
      page_size: number
      total_pages: number
      seed: Record<string, unknown>
      can_edit: boolean
    }>(`/api/tiktok/sku-alias/groups/${qs ? `?${qs}` : ''}`)
  },
  skuAliasGroupUpsert: (body: {
    id?: number
    members?: SkuAliasMemberItem[]
    multi_sku?: string
    tk_sku?: string
    supplier_sku?: string
    note?: string
  }) =>
    request<{ id: number; created: boolean; member_count?: number }>(
      '/api/tiktok/sku-alias/groups/upsert/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  skuAliasGroupDelete: (id: number) =>
    request<{ deleted: boolean }>('/api/tiktok/sku-alias/groups/delete/', {
      method: 'POST',
      body: JSON.stringify({ id }),
    }),
  skuAliasChanges: (params: { q?: string; page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<SkuAliasChangesResult>(
      `/api/tiktok/sku-alias/changes/${qs ? `?${qs}` : ''}`,
    )
  },
  skuAliasChangesUnread: () =>
    request<{ unread_count: number }>('/api/tiktok/sku-alias/changes/unread/'),
  skuAliasChangesSeen: () =>
    request<{ unread_count: number }>('/api/tiktok/sku-alias/changes/seen/', {
      method: 'POST',
      body: '{}',
    }),
  skuAliasSyncNow: () =>
    request<Record<string, unknown>>('/api/tiktok/sku-alias/sync/', {
      method: 'POST',
      body: '{}',
    }),
  skuAliasImportDefault: () =>
    request<{
      alias: { groups?: number; members?: number; ok?: boolean }
      naming: { count?: number; ok?: boolean }
    }>('/api/tiktok/sku-alias/import/', {
      method: 'POST',
      body: '{}',
    }),
  skuAliasImportFile: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch('/api/tiktok/sku-alias/import/', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    })
    const body = (await res.json()) as ApiResult<{
      alias: { groups?: number; members?: number; ok?: boolean }
      naming: { count?: number; ok?: boolean }
    }>
    if (!res.ok || !body.ok) {
      throw new Error(!body.ok ? body.error : `HTTP ${res.status}`)
    }
    return body.data
  },
  skuNamingRules: () =>
    request<{ items: SkuNamingRuleItem[]; can_edit: boolean }>(
      '/api/tiktok/sku-alias/naming-rules/',
    ),
  skuNamingParse: (seller_sku: string) => {
    const sp = new URLSearchParams({ seller_sku })
    return request<{
      raw: string
      body: string
      is_combo: boolean
      parts: string[]
      pcs: number
      deduct_targets: { local_sku: string; qty: number }[]
    }>(`/api/tiktok/sku-alias/naming-parse/?${sp}`)
  },
  sellerSkuMaps: (
    params: {
      q?: string
      shop_id?: string
      conflict_only?: boolean
      suspicious_only?: boolean
      page?: number
      page_size?: number
    } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.conflict_only) sp.set('conflict_only', '1')
    if (params.suspicious_only) sp.set('suspicious_only', '1')
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: SellerSkuMapItem[]
      total: number
      page: number
      page_size: number
      total_pages: number
      summary: SellerSkuMapSummary
      can_edit: boolean
    }>(`/api/tiktok/seller-sku-maps/${qs ? `?${qs}` : ''}`)
  },
  sellerSkuMapUpsert: (body: {
    shop_id: string
    seller_sku: string
    local_sku: string
    reapply_orders?: boolean
  }) =>
    request<{
      id: number
      shop_id: string
      seller_sku: string
      local_sku: string
      hits: number
      orders_updated: number
    }>('/api/tiktok/seller-sku-maps/upsert/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  sellerSkuMapFixAllShops: (body: { seller_sku: string; local_sku: string }) =>
    request<{ maps_updated: number; orders_updated: number }>(
      '/api/tiktok/seller-sku-maps/fix-all-shops/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  jobStart: (minutes?: number) =>
    request<{
      ok: boolean
      started: boolean
      message: string
      hint?: string
      controller_running: boolean
      interval_minutes: number
      scheduler?: string
    }>('/api/tiktok/oversell/job/start/', {
      method: 'POST',
      body: JSON.stringify(minutes != null ? { minutes } : {}),
    }),
  jobStop: () =>
    request<{
      ok: boolean
      stopped: boolean
      message: string
      controller_running: boolean
    }>('/api/tiktok/oversell/job/stop/', {
      method: 'POST',
      body: '{}',
    }),
  oversellStockSync: (body: { recompute?: boolean } = {}) =>
    request<{
      async: boolean
      job_id: number
      job: StockSyncJob
    }>('/api/tiktok/oversell/stock/sync/', {
      method: 'POST',
      body: JSON.stringify({
        recompute: body.recompute !== false,
      }),
    }),
  oversellPendingReplenishList: (
    params: {
      limit?: number
      q?: string
      execute_filter?: PendingReplenishExecuteFilter
      attempt_start?: string
      attempt_end?: string
    } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.limit) sp.set('limit', String(params.limit))
    if (params.q) sp.set('q', params.q)
    if (params.execute_filter) sp.set('execute_filter', params.execute_filter)
    if (params.attempt_start) sp.set('attempt_start', params.attempt_start)
    if (params.attempt_end) sp.set('attempt_end', params.attempt_end)
    const qs = sp.toString()
    return request<{
      total: number
      total_all: number
      not_executed_all?: number
      executed_all?: number
      eligible_total?: number
      eligible_all?: number
      eligible_not_executed_all?: number
      eligible_executed_all?: number
      q?: string | null
      execute_filter?: PendingReplenishExecuteFilter
      attempt_start?: string | null
      attempt_end?: string | null
      items: PendingReplenishItem[]
    }>(`/api/tiktok/oversell/pending_replenish/${qs ? `?${qs}` : ''}`)
  },
  oversellPendingReplenishHistory: (
    params: {
      q?: string
      limit?: number
      offset?: number
      executed_start?: string
      executed_end?: string
    } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.limit) sp.set('limit', String(params.limit))
    if (params.offset) sp.set('offset', String(params.offset))
    if (params.executed_start) sp.set('executed_start', params.executed_start)
    if (params.executed_end) sp.set('executed_end', params.executed_end)
    const qs = sp.toString()
    return request<{
      total: number
      offset: number
      limit: number
      q?: string | null
      executed_start?: string | null
      executed_end?: string | null
      items: PendingReplenishAttemptHistoryItem[]
    }>(`/api/tiktok/oversell/pending_replenish/history/${qs ? `?${qs}` : ''}`)
  },
  oversellPendingReplenishDetail: (local_sku: string) => {
    const sp = new URLSearchParams({ local_sku })
    return request<PendingReplenishDetail>(
      `/api/tiktok/oversell/pending_replenish/detail/?${sp.toString()}`,
    )
  },
  oversellPendingReplenishDismiss: (body: { local_skus?: string[]; all?: boolean } = {}) =>
    request<{ cleared: number; watermarks_advanced: number; skus: string[] }>(
      '/api/tiktok/oversell/pending_replenish/dismiss/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  oversellPendingReplenishExecute: (
    body: {
      local_skus?: string[]
      execute_filter?: PendingReplenishExecuteFilter
      q?: string
      attempt_start?: string
      attempt_end?: string
    } = {},
  ) =>
    request<{
      async: boolean
      job_id: number
      job: StockSyncJob
    }>('/api/tiktok/oversell/pending_replenish/execute/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellStockSyncLingxing: (body: { recompute?: boolean } = {}) =>
    request<{
      async: boolean
      job_id: number
      job: StockSyncJob
    }>('/api/tiktok/oversell/stock/sync-lingxing/', {
      method: 'POST',
      body: JSON.stringify({
        recompute: body.recompute !== false,
      }),
    }),
  oversellStockSyncXinhong: (body: { recompute?: boolean } = {}) =>
    request<{
      async: boolean
      job_id: number
      job: StockSyncJob
    }>('/api/tiktok/oversell/stock/sync-xinhong/', {
      method: 'POST',
      body: JSON.stringify({
        recompute: body.recompute !== false,
      }),
    }),
  oversellStockJobActive: () =>
    request<{ job: StockSyncJob | null }>('/api/tiktok/oversell/stock/jobs/active/'),
  oversellStockJobDetail: (jobId: number) =>
    request<{ job: StockSyncJob }>(`/api/tiktok/oversell/stock/jobs/${jobId}/`),
  oversellStockJobCancel: (jobId: number) =>
    request<{ job: StockSyncJob; forced?: boolean }>(
      `/api/tiktok/oversell/stock/jobs/${jobId}/cancel/`,
      { method: 'POST', body: '{}' },
    ),
  oversellSkuLinks: (params: {
    q?: string
    skus?: string[]
    avail_zero?: boolean
    page?: number
    page_size?: number
    sort?: string
    team?: string
    inv_cache?: 'never' | 'cached'
    inv_stale_hours?: number
    inv_fetched_start?: string
    inv_fetched_end?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.skus?.length) sp.set('skus', params.skus.join(','))
    if (params.avail_zero) sp.set('avail_zero', '1')
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.sort) sp.set('sort', params.sort)
    if (params.team) sp.set('team', params.team)
    if (params.inv_cache) sp.set('inv_cache', params.inv_cache)
    if (params.inv_stale_hours) sp.set('inv_stale_hours', String(params.inv_stale_hours))
    if (params.inv_fetched_start) sp.set('inv_fetched_start', params.inv_fetched_start)
    if (params.inv_fetched_end) sp.set('inv_fetched_end', params.inv_fetched_end)
    const qs = sp.toString()
    return request<{
      items: SkuLinkGroup[]
      total: number
      page: number
      page_size: number
      total_pages: number
      can_edit: boolean
      avail_zero_only: boolean
      q: string
      skus?: string[]
      sort?: string
      team?: string
      team_label?: string
      inv_cache?: string
      inv_stale_hours?: number | null
      inv_fetched_start?: string
      inv_fetched_end?: string
    }>(`/api/tiktok/oversell/sku-links/${qs ? `?${qs}` : ''}`)
  },
  oversellSkuLinksByProduct: (
    product_id: string,
    params: { team?: string } = {},
  ) => {
    const sp = new URLSearchParams({ product_id })
    if (params.team) sp.set('team', params.team)
    return request<SkuLinkProductLookup>(
      `/api/tiktok/oversell/sku-links/by-product/?${sp}`,
    )
  },
  oversellSkuLinksDetail: (
    local_sku: string,
    params: { team?: string } = {},
  ) => {
    const sp = new URLSearchParams({ local_sku })
    if (params.team) sp.set('team', params.team)
    return request<SkuLinkGroup & { can_edit?: boolean }>(
      `/api/tiktok/oversell/sku-links/detail/?${sp}`,
    )
  },
  oversellSkuLinksMissingShops: (
    local_sku: string,
    params: { team?: string } = {},
  ) => {
    const sp = new URLSearchParams({ local_sku })
    if (params.team) sp.set('team', params.team)
    return request<SkuMissingShopsResult>(
      `/api/tiktok/oversell/sku-links/missing-shops/?${sp}`,
    )
  },
  oversellSkuLinksFetchInventory: (links: Array<{
    shop_id: string
    product_id: string
    sku_id: string
  }>) =>
    request<{
      items: Array<{
        shop_id: string
        product_id: string
        sku_id: string
        ok: boolean
        inventory: number | null
        product_status?: string
        error?: string | null
      }>
      count: number
      requested?: number
      total_sent?: number
      truncated?: boolean
    }>('/api/tiktok/oversell/sku-links/inventory/fetch/', {
      method: 'POST',
      body: JSON.stringify({ links }),
    }),
  oversellSkuLinksUpdateInventory: (body: {
    shop_id: string
    product_id: string
    sku_id: string
    quantity: number
  }) =>
    request<Record<string, unknown>>(
      '/api/tiktok/oversell/sku-links/inventory/update/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  oversellSkuLinksBulkSetInventory: (body: {
    local_sku: string
    quantity: number
    source?: 'pending_add_inv' | 'manual'
    team?: string
  }) =>
    request<{
      ok: boolean
      local_sku: string
      quantity: number
      link_update_count: number
      success_count: number
      skipped_count: number
      incomplete_count: number
      rejected_cross_community_count?: number
      note?: string
      error?: string | null
      api_results?: Array<{
        shop_id: string
        product_id: string
        sku_id: string
        ok?: boolean
        skipped?: boolean
      }>
    }>('/api/tiktok/oversell/sku-links/inventory/bulk-set/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellSkuLinksPlanPreview: (params: {
    local_sku: string
    mode?: 'zero' | 'bulk_set' | 'allocate'
    quantity?: number
    keep_top_n?: number
    team?: string
  }) => {
    const qs = new URLSearchParams({ local_sku: params.local_sku })
    if (params.mode) qs.set('mode', params.mode)
    if (params.quantity != null) qs.set('quantity', String(params.quantity))
    if (params.keep_top_n != null) qs.set('keep_top_n', String(params.keep_top_n))
    if (params.team) qs.set('team', params.team)
    return request<{
      ok: boolean
      local_sku: string
      mode: string
      operable_count: number
      operable_keep_count?: number
      operable_zero_count?: number
      rejected_cross_community_count: number
      incomplete_count?: number
      total_link_count?: number
      quantity?: number
      team?: string
      team_label?: string
      team_skipped_count?: number
    }>(`/api/tiktok/oversell/sku-links/plan-preview/?${qs.toString()}`)
  },
  oversellSkuLinksZeroSimulate: (body: { local_skus?: string[]; text?: string } = {}) =>
    request<ZeroSimulateResult>('/api/tiktok/oversell/sku-links/zero-simulate/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellSkuLinksZeroEmpty: (body: { limit_skus?: number } = {}) =>
    request<{
      async?: boolean
      job_id?: number
      job?: BulkZeroLinksJob
      enqueued?: boolean
      reason?: string
      ok?: boolean
      sku_count?: number
      link_update_count?: number
      success_count?: number
      skipped_count?: number
      incomplete_count?: number
      error?: string | null
      warning?: string | null
    }>('/api/tiktok/oversell/sku-links/zero-empty/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  oversellSkuLinksZeroOne: (
    local_sku: string,
    links?: Array<{ shop_id: string; product_id: string; sku_id: string }>,
  ) =>
    request<{
      async?: boolean
      job_id?: number
      job?: BulkZeroLinksJob
      enqueued?: boolean
      reason?: string
      ok?: boolean
      local_sku?: string
      avail?: number
      link_update_count?: number
      success_count?: number
      skipped_count?: number
      incomplete_count?: number
      error?: string | null
      warning?: string | null
    }>('/api/tiktok/oversell/sku-links/zero-one/', {
      method: 'POST',
      body: JSON.stringify({ local_sku, links: links ?? undefined }),
    }),
  oversellBulkZeroJob: (jobId: number) =>
    request<{ job: BulkZeroLinksJob }>(
      `/api/tiktok/oversell/sku-links/zero-jobs/${jobId}/`,
    ),
  oversellBulkZeroJobActive: () =>
    request<{ job: BulkZeroLinksJob | null }>(
      '/api/tiktok/oversell/sku-links/zero-jobs/active/',
    ),
  oversellPendingAddInvList: () =>
    request<{
      items: PendingAddInvSkuItem[]
      summary: PendingAddInvSummary | null
      last_job: PendingAddInvScanJob | null
      dismissed_skus: string[]
    }>('/api/tiktok/oversell/sku-links/pending-add-inv/'),
  oversellPendingAddInvDetail: (local_sku: string) =>
    request<PendingAddInvDetail>(
      `/api/tiktok/oversell/sku-links/pending-add-inv/detail/?local_sku=${encodeURIComponent(local_sku)}`,
    ),
  oversellPendingAddInvScan: () =>
    request<{
      ok: boolean
      enqueued: boolean
      reason?: string
      job?: PendingAddInvScanJob
    }>('/api/tiktok/oversell/sku-links/pending-add-inv/scan/', {
      method: 'POST',
      body: JSON.stringify({}),
    }),
  oversellPendingAddInvDismiss: (local_sku: string, note?: string) =>
    request<{ local_sku: string; dismissed: boolean }>(
      '/api/tiktok/oversell/sku-links/pending-add-inv/dismiss/',
      {
        method: 'POST',
        body: JSON.stringify({ local_sku, note: note || '' }),
      },
    ),
  oversellPendingAddInvRestore: (local_sku: string) =>
    request<{ local_sku: string; dismissed: boolean }>(
      '/api/tiktok/oversell/sku-links/pending-add-inv/restore/',
      {
        method: 'POST',
        body: JSON.stringify({ local_sku }),
      },
    ),
  oversellPendingAddInvJob: (jobId: number) =>
    request<{ job: PendingAddInvScanJob }>(
      `/api/tiktok/oversell/sku-links/pending-add-inv/jobs/${jobId}/`,
    ),
  oversellPendingAddInvJobActive: () =>
    request<{ job: PendingAddInvScanJob | null }>(
      '/api/tiktok/oversell/sku-links/pending-add-inv/jobs/active/',
    ),
  oversellPendingAddInvJobCancel: (jobId: number) =>
    request<{ job: PendingAddInvScanJob; forced?: boolean }>(
      `/api/tiktok/oversell/sku-links/pending-add-inv/jobs/${jobId}/cancel/`,
      { method: 'POST', body: JSON.stringify({}) },
    ),
  tiktokFinanceOverview: (params: {
    shop_id: string
    start: string
    end: string
    mode?: TikTokFinanceRefreshMode
  }) => {
    const sp = new URLSearchParams({
      shop_id: params.shop_id,
      start: params.start,
      end: params.end,
    })
    if (params.mode) sp.set('mode', params.mode)
    return request<TikTokFinanceOverview>(`/api/tiktok/finance/overview/?${sp}`)
  },
  tiktokFinanceExport: async (params: { start: string; end: string }) => {
    const sp = new URLSearchParams({
      start: params.start,
      end: params.end,
    })
    const res = await fetch(`/api/tiktok/finance/export/?${sp}`, {
      credentials: 'include',
      headers: {
        Accept:
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      },
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    const warnings = res.headers.get('X-Finance-Export-Warnings')
    const workers = res.headers.get('X-Finance-Export-Workers')
    const shopCount = res.headers.get('X-Finance-Export-Shop-Count')
    const exportId = res.headers.get('X-Finance-Export-Id')
    return { blob: await res.blob(), warnings, workers, shopCount, exportId }
  },
  tiktokFinanceExportHistory: (params?: {
    kind?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams()
    if (params?.kind) sp.set('kind', params.kind)
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: FinanceOverviewExportRecord[]
      total: number
      page: number
      page_size: number
      retain_days: number
    }>(`/api/tiktok/finance/export/history/${qs ? `?${qs}` : ''}`)
  },
  tiktokFinanceExportHistoryDownload: async (recordId: number) => {
    const res = await fetch(
      `/api/tiktok/finance/export/history/${recordId}/download/`,
      {
        credentials: 'include',
        headers: {
          Accept:
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        },
      },
    )
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    const cd = res.headers.get('Content-Disposition') || ''
    const m = /filename="?([^";]+)"?/i.exec(cd)
    return {
      blob: await res.blob(),
      filename: m?.[1] || `finance_export_${recordId}.xlsx`,
    }
  },
  tiktokFinanceUnsettledSummary: () =>
    request<{
      items: TikTokFinanceUnsettledSummaryRow[]
      workers?: number
      shop_count?: number
    }>('/api/tiktok/finance/unsettled/summary/'),
  tiktokFinanceUnsettledDetail: (params: {
    shop_id: string
    start?: string
    end?: string
    reason?: string
    order_id?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams({ shop_id: params.shop_id })
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.reason) sp.set('reason', params.reason)
    if (params.order_id) sp.set('order_id', params.order_id)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<{
      shop_id: string
      shop_name: string
      items: TikTokFinanceUnsettledOrderRow[]
      total: number
      page: number
      page_size: number
      has_more: boolean
      warnings?: string[]
      reason_options?: { value: string; label: string }[]
    }>(`/api/tiktok/finance/unsettled/detail/?${sp}`)
  },
  tiktokFinanceUnsettledExport: async (params: {
    shop_id: string
    start?: string
    end?: string
    reason?: string
    order_id?: string
  }) => {
    const sp = new URLSearchParams({ shop_id: params.shop_id })
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.reason) sp.set('reason', params.reason)
    if (params.order_id) sp.set('order_id', params.order_id)
    const res = await fetch(`/api/tiktok/finance/unsettled/export/?${sp}`, {
      credentials: 'include',
      headers: {
        Accept:
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      },
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    return {
      blob: await res.blob(),
      warnings: res.headers.get('X-Finance-Export-Warnings'),
    }
  },
  tiktokFinancePayments: (params: {
    shop_id: string
    start?: string
    end?: string
    payment_status?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams({ shop_id: params.shop_id })
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.payment_status) sp.set('payment_status', params.payment_status)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<TikTokFinancePaymentsResult>(`/api/tiktok/finance/payments/?${sp}`)
  },
  tiktokFinanceSettlementJobs: (params?: {
    shop_id?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams()
    if (params?.shop_id) sp.set('shop_id', params.shop_id)
    if (params?.page) sp.set('page', String(params.page))
    if (params?.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: FinanceSettlementExportJob[]
      total: number
      page: number
      page_size: number
      has_more: boolean
    }>(`/api/tiktok/finance/settlement/jobs/${qs ? `?${qs}` : ''}`)
  },
  tiktokFinanceSettlementJobActive: () =>
    request<{ job: FinanceSettlementExportJob | null }>(
      '/api/tiktok/finance/settlement/jobs/active/',
    ),
  tiktokFinanceSettlementJobDetail: (jobId: number) =>
    request<{ job: FinanceSettlementExportJob }>(
      `/api/tiktok/finance/settlement/jobs/${jobId}/`,
    ),
  tiktokFinanceSettlementJobPreview: (params: {
    job_id: number
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      job: FinanceSettlementExportJob
      items: FinanceSettlementOrderRow[]
      total: number
      page: number
      page_size: number
      has_more: boolean
      meta?: Record<string, unknown>
    }>(
      `/api/tiktok/finance/settlement/jobs/${params.job_id}/preview/${qs ? `?${qs}` : ''}`,
    )
  },
  tiktokFinanceSettlementJobsCreate: (body: {
    settle_start: string
    settle_end: string
    shop_id?: string
    all_shops?: boolean
    force_refresh?: boolean
  }) =>
    request<{
      async: boolean
      reused: boolean
      job_id: number
      job: FinanceSettlementExportJob
    }>('/api/tiktok/finance/settlement/jobs/create/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  tiktokFinanceSettlementJobCancel: (jobId: number) =>
    request<{ job: FinanceSettlementExportJob }>(
      `/api/tiktok/finance/settlement/jobs/${jobId}/cancel/`,
      { method: 'POST', body: JSON.stringify({}) },
    ),
  tiktokFinanceSettlementJobDownload: async (jobId: number) => {
    const res = await fetch(
      `/api/tiktok/finance/settlement/jobs/${jobId}/download/`,
      {
        credentials: 'include',
        headers: {
          Accept:
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        },
      },
    )
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    const disp = res.headers.get('Content-Disposition') || ''
    const m = /filename="?([^";]+)"?/.exec(disp)
    return { blob: await res.blob(), filename: m?.[1] || `settlement_${jobId}.xlsx` }
  },
  profitSummary: (params: { shop_id: string; start?: string; end?: string }) => {
    const sp = new URLSearchParams()
    sp.set('shop_id', params.shop_id)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    return request<ProfitSummary>(`/api/tiktok/profit/summary/?${sp}`)
  },
  profitRuns: (params: {
    shop_id?: string
    team?: string
    start?: string
    end?: string
    computed_start?: string
    computed_end?: string
    compute_scope?: ProfitComputeScope
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.team) sp.set('team', params.team)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.computed_start) sp.set('computed_start', params.computed_start)
    if (params.computed_end) sp.set('computed_end', params.computed_end)
    if (params.compute_scope) sp.set('compute_scope', params.compute_scope)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: ProfitComputeRun[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
    }>(`/api/tiktok/profit/runs/${qs ? `?${qs}` : ''}`)
  },
  profitRunDetail: (
    runId: number,
    params: {
      q?: string
      status?: string
      langex_pack_state?: string
      include_inactive?: boolean
      page?: number
      page_size?: number
    } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.include_inactive) sp.set('include_inactive', '1')
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      run: ProfitComputeRun
      summary: ProfitSummary
      items: ProfitOrderRow[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
    }>(`/api/tiktok/profit/runs/${runId}/${qs ? `?${qs}` : ''}`)
  },
  profitRunsMergedDetail: (
    params: {
      job_id?: number
      run_ids?: number[]
      q?: string
      status?: string
      langex_pack_state?: string
      include_inactive?: boolean
      page?: number
      page_size?: number
      /** header：仅汇总/店铺 breakdown，不查订单行（首屏快） */
      phase?: 'header' | 'full'
    } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.phase) sp.set('phase', params.phase)
    if (params.job_id) sp.set('job_id', String(params.job_id))
    if (params.run_ids?.length) sp.set('run_ids', params.run_ids.join(','))
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.include_inactive) sp.set('include_inactive', '1')
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      merged: boolean
      job_id?: number | null
      run_ids: number[]
      shop_count: number
      start_date: string
      end_date: string
      shop_breakdown: ProfitMergedShopBreakdown[]
      summary: ProfitSummary
      items: ProfitOrderRow[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
    }>(`/api/tiktok/profit/runs/merged/${qs ? `?${qs}` : ''}`)
  },
  profitRunExportUrl: (runId: number) => `/api/tiktok/profit/runs/${runId}/export/`,
  profitRunsExportBatch: async (body: {
    run_ids?: number[]
    shop_id?: string
    team?: string
    start?: string
    end?: string
    computed_start?: string
    computed_end?: string
  }) => {
    const res = await fetch('/api/tiktok/profit/runs/export_batch/', {
      method: 'POST',
      credentials: 'include',
      headers: {
        Accept: 'application/zip',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    return res.blob()
  },
  profitRunsExportMerge: async (body: { run_ids: number[] }) => {
    const res = await fetch('/api/tiktok/profit/runs/export_merge/', {
      method: 'POST',
      credentials: 'include',
      headers: {
        Accept:
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify(body),
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    return res.blob()
  },
  profitOrders: (params: {
    shop_id: string
    start?: string
    end?: string
    q?: string
    status?: string
    langex_pack_state?: string
    page?: number
    page_size?: number
  }) => {
    const sp = new URLSearchParams()
    sp.set('shop_id', params.shop_id)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<{
      items: ProfitOrderRow[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      shop_id: string
    }>(`/api/tiktok/profit/orders/?${sp}`)
  },
  profitRecompute: (body: {
    shop_id?: string
    shop_ids?: string[]
    all_shops?: boolean
    start_date: string
    end_date: string
    fetch_alliance?: boolean
  }) =>
    request<{
      async: boolean
      job_id: number
      job: ProfitJob
    }>('/api/tiktok/profit/recompute/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  profitJobActive: () =>
    request<{ job: ProfitJob | null }>('/api/tiktok/profit/jobs/active/'),
  profitJobDetail: (jobId: number) =>
    request<{ job: ProfitJob }>(`/api/tiktok/profit/jobs/${jobId}/`),
  profitJobCancel: (jobId: number) =>
    request<{ job: ProfitJob; forced?: boolean }>(
      `/api/tiktok/profit/jobs/${jobId}/cancel/`,
      {
        method: 'POST',
        body: '{}',
      },
    ),
  profitJobExportMerged: async (jobId: number) => {
    const res = await fetch(`/api/tiktok/profit/jobs/${jobId}/export_merged/`, {
      method: 'GET',
      credentials: 'include',
      headers: {
        Accept:
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      },
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    return res.blob()
  },
  profitFormula: () =>
    request<ProfitFormulaConfig>('/api/tiktok/profit/formula/'),
  profitFormulaUpdate: (body: {
    rates: Record<string, number>
    version_label?: string
    note?: string
  }) =>
    request<ProfitFormulaConfig>('/api/tiktok/profit/formula/update/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  profitFormulaRefreshExchangeRate: () =>
    request<ProfitFormulaConfig>('/api/tiktok/profit/formula/refresh-exchange-rate/', {
      method: 'POST',
      body: '{}',
    }),
  profitCosts: (params: {
    q?: string
    local_sku?: string
    spu?: string
    project_group?: string
    product_status?: string
    product_tag?: string
    stock_attention?: string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.local_sku) sp.set('local_sku', params.local_sku)
    if (params.spu) sp.set('spu', params.spu)
    if (params.project_group) sp.set('project_group', params.project_group)
    if (params.product_status) sp.set('product_status', params.product_status)
    if (params.product_tag) sp.set('product_tag', params.product_tag)
    if (params.stock_attention) sp.set('stock_attention', params.stock_attention)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: PurchaseHeadwayItem[]
      total: number
      page: number
      page_size: number
      total_pages: number
      source_file: string
      source_file_exists: boolean
      sku_info_file?: string
      sku_info_file_exists?: boolean
      filter_options: {
        project_groups: string[]
        product_statuses: string[]
        product_tags: string[]
      }
      seed: Record<string, unknown> | null
    }>(`/api/tiktok/profit/costs/${qs ? `?${qs}` : ''}`)
  },
  profitCostUpsert: (body: {
    local_sku: string
    purchase_price: number
    headway_price: number
    platform?: string
    create_only?: boolean
  }) =>
    request<{ item: PurchaseHeadwayItem; created: boolean }>(
      '/api/tiktok/profit/costs/upsert/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  profitCostImportFile: async (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch('/api/tiktok/profit/costs/import/', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    })
    const body = (await res.json()) as ApiResult<{
      source: string
      parsed: number
      created: number
      updated: number
      skipped: number
      total: number
    }>
    if (!res.ok || !body.ok) {
      throw new Error(!body.ok ? body.error : `HTTP ${res.status}`)
    }
    return body.data
  },
  profitCostImportDefault: () =>
    request<{
      source: string
      parsed: number
      created: number
      updated: number
      skipped: number
      total: number
    }>('/api/tiktok/profit/costs/import/', {
      method: 'POST',
      body: JSON.stringify({ from_default: true }),
    }),
  profitRefundRates: () =>
    request<RefundRateMatrix>('/api/tiktok/profit/refund-rates/'),
  profitRefundRatesMutate: (body: Record<string, unknown>) =>
    request<RefundRateMatrix>('/api/tiktok/profit/refund-rates/mutate/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  profitRefundRatesImportDefault: (year = 2025) =>
    request<RefundRateMatrix>('/api/tiktok/profit/refund-rates/import/', {
      method: 'POST',
      body: JSON.stringify({ year }),
    }),
  profitRefundRatesImportFile: async (file: File, year = 2025) => {
    const fd = new FormData()
    fd.append('file', file)
    const res = await fetch(`/api/tiktok/profit/refund-rates/import/?year=${year}`, {
      method: 'POST',
      credentials: 'include',
      body: fd,
    })
    const body = (await res.json()) as ApiResult<RefundRateMatrix>
    if (!res.ok || !body.ok) {
      throw new Error(!body.ok ? body.error : `HTTP ${res.status}`)
    }
    return body.data
  },
  profitProducts: (params: {
    q?: string
    source?: string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.source) sp.set('source', params.source)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: LangexProductItem[]
      total: number
      page: number
      page_size: number
      total_pages: number
      last_synced_at: string | null
      source_options?: string[]
    }>(`/api/tiktok/profit/products/${qs ? `?${qs}` : ''}`)
  },
  profitProductUpsert: (body: {
    local_sku: string
    product_name?: string
    weight_kg: number
    length_cm?: number
    width_cm?: number
    height_cm?: number
    create_only?: boolean
  }) =>
    request<{ item: LangexProductItem; created: boolean }>(
      '/api/tiktok/profit/products/upsert/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  profitProductSync: () =>
    request<{
      total: number
      created: number
      updated: number
      fetched: number
      warehouses?: Record<
        string,
        { created: number; updated: number; fetched: number; warehouse?: string; error?: string }
      >
      errors?: Record<string, string>
    }>(
      '/api/tiktok/profit/products/sync/',
      {
        method: 'POST',
        body: '{}',
      },
    ),
  messages: (params: {
    shop_id?: string
    status?: string
    msg_type?: string
    category?: string
    local_sku?: string
    q?: string
    id?: number | string
    message_id?: number | string
    start?: string
    end?: string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.status) sp.set('status', params.status)
    if (params.msg_type) sp.set('msg_type', params.msg_type)
    if (params.category) sp.set('category', params.category)
    const sku = (params.local_sku || params.q || '').trim()
    if (sku) sp.set('local_sku', sku)
    const mid = params.id ?? params.message_id
    if (mid != null && String(mid).trim()) sp.set('id', String(mid))
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: PortalMessageItem[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      can_execute?: boolean
      counts?: {
        pending: number
        unread: number
        executed: number
        dismissed: number
        total: number
      }
    }>(`/api/tiktok/messages/${qs ? `?${qs}` : ''}`)
  },
  messagesUnreadCount: (shop_id?: string) => {
    const qs = shop_id ? `?shop_id=${encodeURIComponent(shop_id)}` : ''
    return request<{ unread_count: number }>(
      `/api/tiktok/messages/unread_count/${qs}`,
    )
  },
  messageRead: (id: number) =>
    request<PortalMessageItem>(`/api/tiktok/messages/${id}/read/`, {
      method: 'POST',
      body: '{}',
    }),
  messageExecute: (id: number, body: { acknowledge_stale?: boolean } = {}) =>
    request<{
      async?: boolean
      job_id?: number
      job?: InventoryAdjustJob
      message?: PortalMessageItem
      enqueued?: boolean
      reason?: string
      stale_message?: boolean
      message_age_hours?: number
    } & Partial<PortalMessageItem>>(`/api/tiktok/messages/${id}/execute/`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  inventoryAdjustJob: (jobId: number) =>
    request<{ job: InventoryAdjustJob; message: PortalMessageItem | null }>(
      `/api/tiktok/messages/adjust-jobs/${jobId}/`,
    ),
  messageDismiss: (id: number) =>
    request<PortalMessageItem>(`/api/tiktok/messages/${id}/dismiss/`, {
      method: 'POST',
      body: '{}',
    }),
  messagesClearAll: (body: { scope?: 'actionable' | 'all' } = {}) =>
    request<{ dismissed: number; scope: string }>(
      '/api/tiktok/messages/clear_all/',
      {
        method: 'POST',
        body: JSON.stringify(body),
      },
    ),
  messageRefresh: (id: number) =>
    request<{
      message: PortalMessageItem
      refreshed: boolean
      avail?: number
      keep_count?: number
      zero_count?: number
      listing_count?: number
      stale_message?: boolean
      message_age_hours?: number
      days_left?: number | null
      v?: number
    }>(`/api/tiktok/messages/${id}/refresh/`, {
      method: 'POST',
      body: '{}',
    }),

  authCsrf: () => request<{ csrf: boolean }>('/api/auth/csrf/'),
  authCaptcha: () =>
    request<{ captcha_key: string; image_base64: string }>('/api/auth/captcha/'),
  authSendEmailCode: (payload: {
    email: string
    captcha_key: string
    captcha_code: string
  }) =>
    request<{ sent: boolean; message: string }>('/api/auth/send_email_code/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  authRegister: (payload: Record<string, string>) =>
    request<{ pending: boolean; message: string }>('/api/auth/register/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  authLogin: (
    username: string,
    password: string,
    captcha: { captcha_key: string; captcha_code: string },
  ) =>
    request<{ user: AuthUser }>('/api/auth/login/', {
      method: 'POST',
      body: JSON.stringify({
        username,
        password,
        captcha_key: captcha.captcha_key,
        captcha_code: captcha.captcha_code,
      }),
    }),
  authLogout: () =>
    request<{ logged_out: boolean }>('/api/auth/logout/', {
      method: 'POST',
      body: '{}',
    }),
  authMe: () => request<{ user: AuthUser }>('/api/auth/me/'),
  authProfileUpdate: (body: {
    display_name?: string
    email?: string
    feishu_notify_name?: string
    feishu_receive_ids?: string
    feishu_receive_id_type?: string
  }) =>
    request<{ user: AuthUser }>('/api/auth/profile/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  authPendingCounts: () =>
    request<{ pending_registrations: number; pending_shop_binds: number }>(
      '/api/auth/pending_counts/',
    ),
  authPendingRegistrations: (params: { page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: Array<{
        user_id: number
        username: string
        email: string
        display_name: string
        operator_type: string
        operator_type_label: string
        team?: string
        team_label?: string
        created_at: string | null
      }>
      total: number
      page: number
      page_size: number
    }>(`/api/auth/registrations/pending/${qs ? `?${qs}` : ''}`)
  },
  authRegistrationHistory: (params: { page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: Array<{
        user_id: number
        username: string
        email: string
        display_name: string
        operator_type: string
        operator_type_label: string
        status: string
        status_label: string
        reject_reason: string
        reviewed_by: string
        reviewed_at: string | null
        created_at: string | null
      }>
      total: number
      page: number
      page_size: number
    }>(`/api/auth/registrations/history/${qs ? `?${qs}` : ''}`)
  },
  authReviewRegistration: (userId: number, approve: boolean, reason = '') =>
    request<{ status: string }>(`/api/auth/registrations/${userId}/review/`, {
      method: 'POST',
      body: JSON.stringify({ approve, reason }),
    }),
  authUsers: (params: { page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: Array<{
        user_id: number
        username: string
        email: string
        display_name: string
        role: string
        role_label: string
        operator_type: string
        operator_type_label: string
        status: string
        status_label: string
        is_active: boolean
        is_super_admin: boolean
        is_team_admin?: boolean
        team?: string
        team_label?: string
        shop_ids: string[]
        shop_count: number
        created_at: string | null
        last_login: string | null
      }>
      total: number
      page: number
      page_size: number
    }>(`/api/auth/users/${qs ? `?${qs}` : ''}`)
  },
  authUserSetRole: (
    userId: number,
    payload: { role: string; team?: string },
  ) =>
    request<{
      user_id: number
      role: string
      role_label: string
      team: string
      team_label: string
      is_team_admin: boolean
    }>(`/api/auth/users/${userId}/set_role/`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  authUserSetActive: (userId: number, is_active: boolean) =>
    request<{ user_id: number; is_active: boolean; status: string }>(
      `/api/auth/users/${userId}/set_active/`,
      {
        method: 'POST',
        body: JSON.stringify({ is_active }),
      },
    ),
  authUserDelete: (userId: number) =>
    request<{ deleted: boolean; user_id: number; username: string }>(
      `/api/auth/users/${userId}/delete/`,
      {
        method: 'POST',
        body: '{}',
      },
    ),

  shopsManage: (params: {
    status?: string
    team?: string
    q?: string
    enabled?: 'active' | 'disabled' | 'all'
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.status) sp.set('status', params.status)
    if (params.team) sp.set('team', params.team)
    if (params.q) sp.set('q', params.q)
    if (params.enabled) sp.set('enabled', params.enabled)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      items: ShopManageRow[]
      total: number
      page: number
      page_size: number
      my_shop_ids: string[]
      is_super_admin: boolean
      can_edit_finance_fields?: boolean
      team_options?: Array<{ value: string; label: string }>
    }>(`/api/tiktok/shops/manage/${qs ? `?${qs}` : ''}`)
  },
  shopUpdateFinance: (body: {
    shop_id: string
    team?: string
    shop_commission_rate?: number
    need_account_fee?: boolean
    account_fee_cny?: number
    registered_at?: string | null
  }) =>
    request<{
      shop_id: string
      message: string
      team: string
      team_label: string
      shop_commission_rate: number
      effective_shop_commission_rate: number
      commission_exempt: boolean
      need_account_fee: boolean
      account_fee_cny: number
      registered_at: string | null
      can_edit_finance_fields: boolean
      updated_fields: string[]
    }>('/api/tiktok/shops/update_finance/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  shopSetEnabled: (shop_id: string, enabled: boolean) =>
    request<{ shop_id: string; enabled: boolean; message: string }>(
      '/api/tiktok/shops/set_enabled/',
      {
        method: 'POST',
        body: JSON.stringify({ shop_id, enabled }),
      },
    ),
  shopBindRequest: (shop_id: string, action: 'bind' | 'unbind', reason = '') =>
    request<{ id: number; message: string }>('/api/tiktok/shops/bind_request/', {
      method: 'POST',
      body: JSON.stringify({ shop_id, action, reason }),
    }),
  shopBindReview: (requestId: number, approve: boolean, note = '') =>
    request<{ status: string }>(
      `/api/tiktok/shops/bind_requests/${requestId}/review/`,
      {
        method: 'POST',
        body: JSON.stringify({ approve, note }),
      },
    ),
  shopAdminAssign: (shop_id: string, user_id: number, note = '') =>
    request<{ shop_id: string; user_id: number }>(
      '/api/tiktok/shops/admin_assign/',
      {
        method: 'POST',
        body: JSON.stringify({ shop_id, user_id, note }),
      },
    ),
  shopAdminUnbind: (shop_id: string) =>
    request<{ unbound: boolean }>('/api/tiktok/shops/admin_unbind/', {
      method: 'POST',
      body: JSON.stringify({ shop_id }),
    }),
  shopOperators: () =>
    request<{
      items: Array<{
        user_id: number
        username: string
        display_name: string
        operator_type: string
        role?: string
        role_label?: string
        team?: string
        team_label?: string
        shop_ids: string[]
        shop_id: string | null
      }>
    }>('/api/tiktok/shops/operators/'),

  homeShopStats: (params: { date?: string; include_trend?: boolean } = {}) => {
    const sp = new URLSearchParams()
    if (params.date) sp.set('date', params.date)
    if (params.include_trend === false) sp.set('include_trend', '0')
    const qs = sp.toString()
    return request<{
      date: string
      mexico_today?: string
      is_super_admin: boolean
      profit_pending_shops?: number
      items: HomeShopStatRow[]
      operators?: HomeOperatorOption[]
      daily_trend?: HomeDailyTrendPoint[]
      monthly_trend?: HomeDailyTrendPoint[]
      totals: {
        today_sales: number
        today_profit: number
        today_orders: number
        yesterday_sales?: number
        yesterday_profit?: number
        yesterday_orders?: number
        lw_same_day_sales?: number
        lw_same_day_profit?: number
        lw_same_day_orders?: number
        yesterday_profit_rate?: number | null
        lw_same_day_profit_rate?: number | null
        profit_coverage_pct?: number
        avg_order_sales?: number
        sales_change_pct?: number | null
        profit_change_pct?: number | null
        orders_change_pct?: number | null
      }
    }>(`/api/tiktok/home/stats/${qs ? `?${qs}` : ''}`)
  },
  homePerformanceTrend: (params: {
    start: string
    end: string
    granularity?: 'day' | 'week' | 'month'
  }) => {
    const sp = new URLSearchParams({ start: params.start, end: params.end })
    if (params.granularity) sp.set('granularity', params.granularity)
    return request<{
      start: string
      end: string
      granularity: 'day' | 'week' | 'month'
      mexico_today: string
      points: HomeDailyTrendPoint[]
      totals: HomePerformanceTrendTotals
      daily_avg: HomePerformanceTrendDailyAvg
      daily_avg_basis?: 'range' | 'month_mtd'
      daily_avg_range?: { start: string; end: string }
      compare: {
        sales_change_pct: number | null
        profit_change_pct: number | null
        orders_change_pct: number | null
        profit_rate_change_pp?: number | null
        roi_change_pct?: number | null
        avg_order_sales_change_pct?: number | null
        refund_change_pct?: number | null
        refund_rate_change_pp?: number | null
      }
      compare_wow: {
        sales_change_pct: number | null
        profit_change_pct: number | null
        orders_change_pct: number | null
        profit_rate_change_pp?: number | null
        roi_change_pct?: number | null
        avg_order_sales_change_pct?: number | null
        refund_change_pct?: number | null
        refund_rate_change_pp?: number | null
        ref_start?: string
        ref_end?: string
      }
    }>(`/api/tiktok/home/performance_trend/?${sp}`)
  },
  homeOperatorPerformance: (
    params: { period?: string; end?: string; mine?: boolean } = {},
  ) => {
    const sp = new URLSearchParams()
    if (params.period) sp.set('period', params.period)
    if (params.end) sp.set('end', params.end)
    if (params.mine) sp.set('mine', '1')
    const qs = sp.toString()
    return request<{
      period: string
      range_start: string
      range_end: string
      mexico_today: string
      items: HomeOperatorPerformanceRow[]
    }>(`/api/tiktok/home/operator_performance/${qs ? `?${qs}` : ''}`)
  },
  homeProductDimensions: (params: {
    start?: string
    end?: string
    date?: string
    dimension?: 'sku' | 'spu' | 'project_group'
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.date) sp.set('date', params.date)
    if (params.dimension) sp.set('dimension', params.dimension)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<{
      start: string
      end: string
      mexico_today: string
      dimension: 'sku' | 'spu' | 'project_group'
      items: Array<
        HomeProductDimSkuRow | HomeProductDimSpuRow | HomeProductDimProjectGroupRow
      >
      page: number
      page_size: number
      total: number
      totals: HomeProductDimMetrics
      counts: { sku: number; spu: number; project_group: number }
    }>(`/api/tiktok/home/product_dimensions/${qs ? `?${qs}` : ''}`)
  },
  homeProductStructureCharts: (params: {
    start?: string
    end?: string
    date?: string
    dimension?: 'sku' | 'spu' | 'project_group'
    top_n?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.date) sp.set('date', params.date)
    if (params.dimension) sp.set('dimension', params.dimension)
    if (params.top_n) sp.set('top_n', String(params.top_n))
    const qs = sp.toString()
    return request<HomeProductStructureCharts>(
      `/api/tiktok/home/product_structure_charts/${qs ? `?${qs}` : ''}`,
    )
  },
  homeOrderGeoDistribution: (params: {
    start?: string
    end?: string
    date?: string
    metric?: 'orders' | 'sales'
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.date) sp.set('date', params.date)
    if (params.metric) sp.set('metric', params.metric)
    const qs = sp.toString()
    return request<HomeOrderGeoDistribution>(
      `/api/tiktok/home/order_geo_distribution/${qs ? `?${qs}` : ''}`,
    )
  },
  homeOrderProfitBreakdown: (params: {
    start?: string
    end?: string
    date?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.date) sp.set('date', params.date)
    const qs = sp.toString()
    return request<HomeOrderProfitBreakdown>(
      `/api/tiktok/home/order_profit_breakdown/${qs ? `?${qs}` : ''}`,
    )
  },
  homeStockAgeDetail: (params: {
    bucket?: string
    q?: string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.bucket) sp.set('bucket', params.bucket)
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    const qs = sp.toString()
    return request<HomeStockAgeDetail>(
      `/api/tiktok/home/stock_age_detail/${qs ? `?${qs}` : ''}`,
    )
  },
  operatorPerformanceConfigGet: (period: string) => {
    const sp = new URLSearchParams({ period })
    return request<{ period: string; items: OperatorPerformanceConfigRow[] }>(
      `/api/tiktok/config/operator_performance/?${sp}`,
    )
  },
  operatorPerformanceConfigSave: (payload: {
    period: string
    items: Array<{
      user_id: number
      target_sales: number
      target_profit: number
      target_orders: number
      note?: string
    }>
  }) =>
    request<{ period: string; saved: number }>(
      '/api/tiktok/config/operator_performance/',
      { method: 'POST', body: JSON.stringify(payload) },
    ),
  homeRiskStats: () => request<HomeRiskStats>('/api/tiktok/home/risk_stats/'),
  homeInventoryKpis: () =>
    request<HomeRiskStats['inventory']>('/api/tiktok/home/inventory_kpis/'),
  homeProfitDetail: (params: {
    shop_id?: string
    start?: string
    end?: string
    date?: string
    group_by?: 'order' | 'shop'
    seller_sku?: string
    local_sku?: string
    profit_skip?: string
    include_inactive?: boolean
    page?: number
    page_size?: number
    sort?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.date) sp.set('date', params.date)
    if (params.group_by) sp.set('group_by', params.group_by)
    if (params.seller_sku) sp.set('seller_sku', params.seller_sku)
    if (params.local_sku) sp.set('local_sku', params.local_sku)
    if (params.profit_skip) sp.set('profit_skip', params.profit_skip)
    if (params.include_inactive) sp.set('include_inactive', '1')
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    if (params.sort) sp.set('sort', params.sort)
    const qs = sp.toString()
    return request<{
      mexico_today: string
      start_date: string
      end_date: string
      date: string
      group_by: 'order' | 'shop'
      seller_sku: string
      local_sku: string
      profit_skip?: string
      include_inactive?: boolean
      page: number
      page_size: number
      total: number
      total_pages: number
      summary: { orders: number; sales: number; profit: number; profit_orders?: number }
      items: HomeProfitDetailRow[]
    }>(`/api/tiktok/home/profit_detail/${qs ? `?${qs}` : ''}`)
  },
  leaderboardToday: (params: {
    date?: string
    sort?: string
    operator_user_id?: number | string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.date) sp.set('date', params.date)
    if (params.sort) sp.set('sort', params.sort)
    if (params.operator_user_id !== undefined && params.operator_user_id !== '') {
      sp.set('operator_user_id', String(params.operator_user_id))
    }
    const qs = sp.toString()
    return request<{
      date: string
      mexico_today?: string
      sort: string
      operator_user_id?: number | null
      items: LeaderboardRow[]
      operator_items?: LeaderboardRow[]
      operators?: LeaderboardOperatorOption[]
      total: number
      operator_total?: number
    }>(`/api/tiktok/leaderboard/today/${qs ? `?${qs}` : ''}`)
  },
  leaderboardHourlyOrders: (params: {
    date?: string
    operator_user_id?: number | string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.date) sp.set('date', params.date)
    if (params.operator_user_id !== undefined && params.operator_user_id !== '') {
      sp.set('operator_user_id', String(params.operator_user_id))
    }
    const qs = sp.toString()
    return request<LeaderboardHourlyOrders>(
      `/api/tiktok/leaderboard/hourly_orders/${qs ? `?${qs}` : ''}`,
    )
  },
  leaderboardInsights: (params: { date?: string; warn_limit?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.date) sp.set('date', params.date)
    if (params.warn_limit) sp.set('warn_limit', String(params.warn_limit))
    const qs = sp.toString()
    return request<LeaderboardInsights>(
      `/api/tiktok/leaderboard/insights/${qs ? `?${qs}` : ''}`,
    )
  },
  supplyDashboard: () => request<SupplyDashboardData>('/api/tiktok/supply/dashboard/'),
  outboundSummary: () =>
    request<{
      tracking_maps: number
      lines_with_tracking: number
      mapped_lines: number
      pending_lines: number
      pack_state_pending: number
      sample_pending: Array<Record<string, unknown>>
    }>('/api/tiktok/outbound/summary/'),
  sku360: (local_sku: string) => {
    const sp = new URLSearchParams({ local_sku })
    return request<Sku360Data>(`/api/tiktok/sku-360/?${sp}`)
  },

  sellingPriceList: (params: {
    q?: string
    skus?: string
    project_group?: string
    product_tag?: string
    status?: string
    has_price?: string
    has_low?: string
    has_high?: string
    arrival_soon?: string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.skus) sp.set('skus', params.skus)
    if (params.project_group) sp.set('project_group', params.project_group)
    if (params.product_tag) sp.set('product_tag', params.product_tag)
    if (params.status) sp.set('status', params.status)
    if (params.has_price) sp.set('has_price', params.has_price)
    if (params.has_low) sp.set('has_low', params.has_low)
    if (params.has_high) sp.set('has_high', params.has_high)
    if (params.arrival_soon) sp.set('arrival_soon', params.arrival_soon)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<SellingPriceListData>(`/api/tiktok/selling-price/?${sp}`)
  },
  tiktokOrders: (params: {
    shop_id?: string
    shop_ids?: string
    start?: string
    end?: string
    q?: string
    status?: string
    langex_pack_state?: string
    price_limit_status?: string
    order_type?: string
    operator_user_id?: number | string
    page?: number
    page_size?: number
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.shop_ids) sp.set('shop_ids', params.shop_ids)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.price_limit_status) sp.set('price_limit_status', params.price_limit_status)
    if (params.order_type) sp.set('order_type', params.order_type)
    if (params.operator_user_id != null && params.operator_user_id !== '') {
      sp.set('operator_user_id', String(params.operator_user_id))
    }
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<{
      items: OrderListRow[]
      count: number
      total: number
      page: number
      page_size: number
      total_pages: number
      truncated?: boolean
      price_limit_config?: {
        multi_piece_qty_threshold: number
        multi_piece_limit_discount_mxn: number
      }
      job_last_end?: string
      job_last_status?: string
    }>(`/api/tiktok/orders/?${sp}`)
  },
  tiktokOrdersSummary: (params: {
    shop_id?: string
    shop_ids?: string
    start?: string
    end?: string
    q?: string
    status?: string
    langex_pack_state?: string
    price_limit_status?: string
    order_type?: string
    operator_user_id?: number | string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.shop_ids) sp.set('shop_ids', params.shop_ids)
    if (params.start) sp.set('start', params.start)
    if (params.end) sp.set('end', params.end)
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.price_limit_status) sp.set('price_limit_status', params.price_limit_status)
    if (params.order_type) sp.set('order_type', params.order_type)
    if (params.operator_user_id != null && params.operator_user_id !== '') {
      sp.set('operator_user_id', String(params.operator_user_id))
    }
    return request<OrderListSummary>(`/api/tiktok/orders/summary/?${sp}`)
  },
  tiktokOrdersExport: async (params: {
    shop_id?: string
    shop_ids?: string
    start: string
    end: string
    q?: string
    status?: string
    langex_pack_state?: string
    price_limit_status?: string
    order_type?: string
    operator_user_id?: number | string
  }) => {
    const sp = new URLSearchParams()
    if (params.shop_id) sp.set('shop_id', params.shop_id)
    if (params.shop_ids) sp.set('shop_ids', params.shop_ids)
    sp.set('start', params.start)
    sp.set('end', params.end)
    if (params.q) sp.set('q', params.q)
    if (params.status) sp.set('status', params.status)
    if (params.langex_pack_state) sp.set('langex_pack_state', params.langex_pack_state)
    if (params.price_limit_status) sp.set('price_limit_status', params.price_limit_status)
    if (params.order_type) sp.set('order_type', params.order_type)
    if (params.operator_user_id != null && params.operator_user_id !== '') {
      sp.set('operator_user_id', String(params.operator_user_id))
    }
    const res = await fetch(`/api/tiktok/orders/export/?${sp}`, {
      credentials: 'include',
      headers: {
        Accept:
          'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      },
    })
    if (!res.ok) {
      let msg = `HTTP ${res.status}`
      try {
        const j = (await res.json()) as { error?: string }
        if (j?.error) msg = j.error
      } catch {
        // ignore
      }
      throw new Error(msg)
    }
    const disp = res.headers.get('Content-Disposition') || ''
    const m = /filename="?([^";]+)"?/.exec(disp)
    return {
      blob: await res.blob(),
      filename: m?.[1] || `orders_${params.start}_${params.end}.xlsx`,
      count: Number(res.headers.get('X-Export-Count') || 0),
      total: Number(res.headers.get('X-Export-Total') || 0),
      truncated: res.headers.get('X-Export-Truncated') === '1',
    }
  },
  tiktokOrderDetail: (shop_id: string, order_id: string) => {
    const sp = new URLSearchParams({ shop_id, order_id })
    return request<OrderDetailData>(`/api/tiktok/orders/detail/?${sp}`)
  },
  sellingPriceLinks: (
    local_sku: string,
    side: 'low' | 'high' | 'equal' = 'low',
    opts?: { start?: string; end?: string; page?: number; page_size?: number },
  ) => {
    const sp = new URLSearchParams({ local_sku, side })
    if (opts?.start) sp.set('start', opts.start)
    if (opts?.end) sp.set('end', opts.end)
    if (opts?.page) sp.set('page', String(opts.page))
    if (opts?.page_size) sp.set('page_size', String(opts.page_size))
    return request<SellingPriceLinksData>(`/api/tiktok/selling-price/links/?${sp}`)
  },
  sellingPriceShops: (local_sku: string, team?: string) => {
    const sp = new URLSearchParams({ local_sku })
    if (team) sp.set('team', team)
    return request<SellingPriceShopsData>(`/api/tiktok/selling-price/shops/?${sp}`)
  },
  sellingPriceUpdate: (payload: {
    local_sku: string
    selling_price_mxn?: number | null
    product_name?: string
    project_group?: string
    product_tag?: string
    spu?: string
    spu_name?: string
  }) =>
    request<Partial<SellingPriceRow>>('/api/tiktok/selling-price/update/', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  sellingPriceUploadImage: async (local_sku: string, file: File) => {
    const fd = new FormData()
    fd.append('local_sku', local_sku)
    fd.append('file', file)
    const res = await fetch('/api/tiktok/selling-price/upload-image/', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    })
    const body = (await res.json()) as ApiResult<{
      local_sku: string
      cost_id: number
      image_url: string
      image_file?: string
    }>
    if (!res.ok || !body.ok) {
      throw new ApiRequestError(!body.ok ? body.error : `HTTP ${res.status}`, res.status)
    }
    return body.data
  },
  sellingPriceSyncStatus: () =>
    request<SellingPriceSyncPayload>('/api/tiktok/selling-price/sync-status/'),
  sellingPriceAlerts: () =>
    request<SellingPriceAlertsData>('/api/tiktok/selling-price/alerts/'),
  sellingPriceSync: (which: 'all' | 'price' | 'logistics' = 'all') =>
    request<{
      ok: boolean
      price?: Record<string, unknown> | null
      logistics?: Record<string, unknown> | null
    }>('/api/tiktok/selling-price/sync/', {
      method: 'POST',
      body: JSON.stringify({ which }),
    }),
  sellingPriceUpload: async (file: File, kind: 'price' | 'logistics') => {
    const fd = new FormData()
    fd.append('file', file)
    fd.append('kind', kind)
    const res = await fetch('/api/tiktok/selling-price/upload/', {
      method: 'POST',
      credentials: 'include',
      body: fd,
    })
    const body = (await res.json()) as ApiResult<Record<string, unknown>>
    if (!res.ok || !body.ok) {
      throw new ApiRequestError(!body.ok ? body.error : `HTTP ${res.status}`, res.status)
    }
    return body.data
  },
  sellingPriceExport: (params: {
    q?: string
    skus?: string
    project_group?: string
    product_tag?: string
    status?: string
    has_price?: string
    has_low?: string
    has_high?: string
    arrival_soon?: string
  } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.skus) sp.set('skus', params.skus)
    if (params.project_group) sp.set('project_group', params.project_group)
    if (params.product_tag) sp.set('product_tag', params.product_tag)
    if (params.status) sp.set('status', params.status)
    if (params.has_price) sp.set('has_price', params.has_price)
    if (params.has_low) sp.set('has_low', params.has_low)
    if (params.has_high) sp.set('has_high', params.has_high)
    if (params.arrival_soon) sp.set('arrival_soon', params.arrival_soon)
    return request<{ filename: string; csv: string }>(
      `/api/tiktok/selling-price/export/?${sp}`,
    )
  },

  priceAdjustSkus: (params: { q?: string; page?: number; page_size?: number } = {}) => {
    const sp = new URLSearchParams()
    if (params.q) sp.set('q', params.q)
    if (params.page) sp.set('page', String(params.page))
    if (params.page_size) sp.set('page_size', String(params.page_size))
    return request<{
      items: PriceAdjustSkuRow[]
      total: number
      page: number
      page_size: number
      total_pages: number
    }>(`/api/tiktok/price-adjust/skus/?${sp}`)
  },
  priceAdjustListings: (local_sku: string) => {
    const sp = new URLSearchParams({ local_sku })
    return request<PriceAdjustListingsData>(
      `/api/tiktok/price-adjust/listings/?${sp}`,
    )
  },
  priceAdjustRefreshPrices: (local_sku: string) =>
    request<PriceAdjustListingsData>('/api/tiktok/price-adjust/refresh-prices/', {
      method: 'POST',
      body: JSON.stringify({ local_sku }),
    }),
  priceAdjustPreview: (body: {
    targets: PriceAdjustTarget[]
    mode: 'absolute' | 'pct' | 'delta'
    value: number
    allow_below_limit?: boolean
    variant_scope?: 'selected' | 'local_sku' | 'sku' | 'product'
  }) =>
    request<PriceAdjustPreviewData>('/api/tiktok/price-adjust/preview/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  priceAdjustExecute: (body: {
    items: PriceAdjustPreviewItem[]
    allow_below_limit?: boolean
    dry_run?: boolean
    sync_promotion?: boolean
  }) =>
    request<PriceAdjustExecuteData>('/api/tiktok/price-adjust/execute/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  priceAdjustRules: () =>
    request<PriceAdjustRuleConfig>('/api/tiktok/price-adjust/rules/'),
  priceAdjustRulesUpdate: (body: {
    values: Partial<PriceAdjustRuleValues>
    note?: string
  }) =>
    request<PriceAdjustRuleConfig>('/api/tiktok/price-adjust/rules/update/', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
}

export type PriceAdjustSkuRow = {
  local_sku: string
  /** 卖家字母标，如 A/G；仅展示，复制/改价键仍用 local_sku */
  seller_mark?: string
  product_name: string
  listing_count: number
  shop_count: number
  limit_price_mxn: number | null
  price_cached_at?: string | null
}

export type PriceAdjustListingRow = {
  shop_id: string
  shop_name?: string
  product_id: string
  sku_id: string
  seller_sku: string
  product_title?: string
  local_sku: string
  current_price_mxn: number | null
  limit_price_mxn: number | null
  price_source?: string
  price_cached_at?: string | null
  link_source?: string
  sold_7d?: number | null
  v?: number | null
}

export type PriceAdjustListingsData = {
  local_sku: string
  product_name: string
  community_members?: string[]
  limit_price_mxn: number | null
  listing_count: number
  price_cached_at?: string | null
  items: PriceAdjustListingRow[]
  error?: string
}

export type PriceAdjustTarget = {
  shop_id: string
  product_id: string
  sku_id: string
  local_sku?: string
  seller_sku?: string
  shop_name?: string
  current_price_mxn?: number | null
}

export type PriceAdjustPreviewItem = PriceAdjustTarget & {
  new_price_mxn: number | null
  current_promo_mxn?: number | null
  new_promo_mxn?: number | null
  limit_price_mxn?: number | null
  status: 'ready' | 'blocked' | string
  note?: string
  variant_role?: 'anchor' | 'sibling' | string
  price_source?: string
  product_title?: string
}

export type PriceAdjustPreviewData = {
  ok: boolean
  error?: string
  mode: string
  value: number
  variant_scope?: 'selected' | 'local_sku' | string
  allow_below_limit: boolean
  items: PriceAdjustPreviewItem[]
  ready_count: number
  blocked_count: number
  total: number
  expanded_count?: number
}

export type PriceAdjustExecuteData = {
  ok: boolean
  error?: string
  dry_run: boolean
  success: number
  failed: number
  total: number
  note?: string
  results: Array<
    PriceAdjustPreviewItem & {
      ok: boolean
      error?: string | null
      dry_run?: boolean
      partial?: boolean
      note?: string
    }
  >
}

export type PriceAdjustRuleValues = {
  DRY_RUN: boolean
  SYNC_PROMOTION_PRICE: boolean
  PROMO_SYNC_MODE: 'target' | 'ratio' | 'step' | string
  PROMO_ONGOING_FLASH_FALLBACK: 'remove' | 'error' | string
}

export type PriceAdjustRuleField = {
  key: keyof PriceAdjustRuleValues | string
  group: string
  group_label: string
  label: string
  hint?: string
  type: 'bool' | 'choice' | 'string' | 'number'
  choices?: Array<{ value: string; label: string }>
}

export type PriceAdjustRuleConfig = {
  values: PriceAdjustRuleValues
  fields: PriceAdjustRuleField[]
  groups: Array<{ id: string; label: string }>
  logic_summary?: string
  note?: string
  updated_by?: string
  updated_at?: string | null
}
