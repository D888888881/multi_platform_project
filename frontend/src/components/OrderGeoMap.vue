<script setup lang="ts">
import { onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { MapChart } from 'echarts/charts'
import {
  TooltipComponent,
  VisualMapComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsCoreOption } from 'echarts/core'

echarts.use([
  MapChart,
  TooltipComponent,
  VisualMapComponent,
  CanvasRenderer,
])

const MAP_NAME_ALIASES: Record<string, string> = {
  'Distrito Federal': 'Ciudad de México',
  'Estado de México': 'México',
  'Estado de Mexico': 'México',
  'Mexico City': 'Ciudad de México',
  'Veracruz de Ignacio de la Llave': 'Veracruz',
  'Michoacan de Ocampo': 'Michoacán',
  'Nuevo Leon': 'Nuevo León',
  'Queretaro': 'Querétaro',
  'San Luis Potosi': 'San Luis Potosí',
  Yucatan: 'Yucatán',
}

const DEFAULT_VIEW = {
  center: [-102, 23] as [number, number],
  zoom: 6.2,
  layoutCenter: ['38%', '52%'] as [string, string],
  layoutSize: '148%',
}

/** 无订单数据的区域底色（比 visualMap outOfRange 略深，便于辨认国界） */
const BASE_AREA_COLOR = '#b8c8d8'
const BASE_BORDER_COLOR = '#8fa3b8'

function toMapGeoName(name: string) {
  const s = String(name || '').trim()
  return MAP_NAME_ALIASES[s] || s
}

const props = withDefaults(
  defineProps<{
    mapData: Array<{ name: string; value: number; map_name?: string }>
    metric?: 'orders' | 'sales'
    fill?: boolean
  }>(),
  { metric: 'orders', fill: true },
)

const wrap = ref<HTMLElement | null>(null)
const el = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null
let mapReady = false
let valueByRegion = new Map<string, number>()
let renderSeq = 0
let resizeRaf = 0
let resizeQueued = false

function chartAlive() {
  return chart != null && !(chart as { isDisposed?: () => boolean }).isDisposed?.()
}

function containerReady() {
  const node = wrap.value || el.value
  if (!node) return false
  return node.clientWidth > 0 && node.clientHeight > 0
}

async function ensureMapRegistered() {
  if (mapReady) return
  const resp = await fetch('/geo/world-admin1.geojson')
  if (!resp.ok) {
    const fallback = await fetch('/geo/world-mx-states.geojson')
    echarts.registerMap('world-admin1', await fallback.json())
  } else {
    echarts.registerMap('world-admin1', await resp.json())
  }
  mapReady = true
}

function normalizedMapData() {
  const merged = new Map<string, number>()
  for (const row of props.mapData ?? []) {
    const name = toMapGeoName(String(row.map_name || row.name || ''))
    const value = Number(row.value ?? (row as { orders?: number }).orders) || 0
    if (!name || value <= 0) continue
    merged.set(name, (merged.get(name) ?? 0) + value)
  }
  valueByRegion = merged
  return [...merged.entries()].map(([name, value]) => ({
    name,
    value,
    admin0: 'Mexico',
  }))
}

function buildOption(): EChartsCoreOption {
  const data = normalizedMapData()
  const values = data.map((d) => d.value)
  const maxVal = values.length ? Math.max(...values) : 0
  const metricLabel = props.metric === 'sales' ? '销售额' : '订单量'

  return {
    tooltip: {
      trigger: 'item',
      backgroundColor: 'rgba(255,255,255,0.96)',
      borderColor: 'rgba(0, 0, 0, 0.08)',
      textStyle: { color: '#1d1d1f', fontSize: 12 },
      formatter: (p: unknown) => {
        const row = p as {
          name?: string
          value?: number
          data?: { admin0?: string; level?: string }
        }
        const name = row.name || ''
        const val = Number(row.value) || valueByRegion.get(name) || 0
        const admin0 = row.data?.admin0
        const place = admin0 && admin0 !== name ? `${admin0} · ${name}` : name
        if (!val) return `${place}<br/>暂无订单数据`
        const formatted =
          props.metric === 'sales'
            ? `¥${val.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`
            : `${val.toLocaleString()} 单`
        return `${place}<br/>${metricLabel}：${formatted}`
      },
    },
    visualMap: {
      show: data.length > 0,
      seriesIndex: 0,
      min: 0,
      max: maxVal || 1,
      left: 10,
      bottom: 12,
      itemWidth: 10,
      itemHeight: 80,
      calculable: false,
      text: [String(maxVal || 0), '0'],
      textStyle: { fontSize: 10, color: '#86868b' },
      inRange: {
        color: ['#e8f4fd', '#9fd0f7', '#3d9cf0', '#0071e3', '#004999'],
      },
      outOfRange: {
        color: BASE_AREA_COLOR,
      },
    },
    series: [
      {
        id: 'world-map',
        name: '订单分布',
        type: 'map',
        map: 'world-admin1',
        roam: true,
        animation: false,
        animationDurationUpdate: 0,
        scaleLimit: { min: 1.2, max: 18 },
        ...DEFAULT_VIEW,
        data,
        label: { show: false },
        emphasis: {
          label: { show: true, fontSize: 10, color: '#1d1d1f' },
          itemStyle: { areaColor: '#ff9f0a', borderColor: '#fff' },
        },
        itemStyle: {
          borderColor: BASE_BORDER_COLOR,
          borderWidth: 0.75,
        },
      },
    ],
  }
}

function ensureChart() {
  if (!el.value) return null
  if (chartAlive()) return chart
  chart?.dispose()
  chart = echarts.init(el.value)
  return chart
}

/** 合并 resize 请求，避免 ResizeObserver / resize 回调互相触发死循环 */
function scheduleResize() {
  if (resizeQueued) return
  resizeQueued = true
  cancelAnimationFrame(resizeRaf)
  resizeRaf = requestAnimationFrame(() => {
    resizeQueued = false
    if (!chartAlive() || !containerReady()) return
    chart!.resize()
  })
}

async function render(resetView = false, full = false) {
  if (!el.value || !containerReady()) return
  const seq = ++renderSeq
  await ensureMapRegistered()
  if (seq !== renderSeq || !el.value || !containerReady()) return

  const inst = ensureChart()
  if (!inst) return
  inst.setOption(buildOption(), { notMerge: full })
  if (resetView) resetViewToMexico()
  scheduleResize()
}

function patchOption() {
  if (!el.value || !containerReady()) return
  const inst = ensureChart()
  if (!inst) {
    void render(false, true)
    return
  }
  inst.setOption(buildOption(), { notMerge: false, lazyUpdate: true, silent: true })
}

function resetViewToMexico() {
  if (!chartAlive()) return
  chart!.setOption({
    series: [
      {
        id: 'world-map',
        center: DEFAULT_VIEW.center,
        zoom: DEFAULT_VIEW.zoom,
        layoutCenter: DEFAULT_VIEW.layoutCenter,
        layoutSize: DEFAULT_VIEW.layoutSize,
      },
    ],
  })
}

function onWindowResize() {
  scheduleResize()
}

function revive(retry = 0) {
  if (!el.value) return
  if (!containerReady()) {
    if (retry < 6) {
      requestAnimationFrame(() => revive(retry + 1))
    }
    return
  }
  if (!chartAlive()) {
    chart = null
    void render(false, true)
    return
  }
  chart!.setOption(buildOption(), { notMerge: false, lazyUpdate: false })
  scheduleResize()
}

onMounted(() => {
  void render(true, true)
  window.addEventListener('resize', onWindowResize)
})

onActivated(() => revive())

onUnmounted(() => {
  window.removeEventListener('resize', onWindowResize)
  cancelAnimationFrame(resizeRaf)
  resizeQueued = false
  renderSeq += 1
  chart?.dispose()
  chart = null
})

watch(
  () => [props.metric, props.mapData] as const,
  () => {
    if (!chartAlive()) {
      void render(false, true)
      return
    }
    patchOption()
  },
)
</script>

<template>
  <div ref="wrap" class="order-geo-map-wrap" :class="{ fill }">
    <div ref="el" class="order-geo-map" />
    <button type="button" class="geo-reset-btn" title="回到墨西哥" @click="resetViewToMexico">
      <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
        <path
          fill="currentColor"
          d="M12 5V1L7 6l5 5V7c3.31 0 6 2.69 6 6 0 1.01-.25 1.97-.7 2.8l1.46 1.46A7.93 7.93 0 0 0 20 13c0-4.42-3.58-8-8-8zm0 14c-3.31 0-6-2.69-6-6 0-1.01.25-1.97.7-2.8L5.24 10.74A7.93 7.93 0 0 0 4 13c0 4.42 3.58 8 8 8v3l5-5-5-5v3z"
        />
      </svg>
      复位
    </button>
  </div>
</template>

<style scoped>
.order-geo-map-wrap {
  position: relative;
  width: 100%;
  height: 100%;
  min-height: 352px;
}
.order-geo-map-wrap.fill {
  position: absolute;
  inset: 0;
  min-height: 0;
}
.order-geo-map {
  width: 100%;
  height: 100%;
}
.geo-reset-btn {
  position: absolute;
  left: 10px;
  top: 10px;
  z-index: 4;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 10px;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 8px;
  background: rgba(255, 255, 255, 0.94);
  color: #1d1d1f;
  font-size: 11px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 2px 10px rgba(15, 23, 42, 0.08);
  backdrop-filter: blur(6px);
  transition: background 0.15s ease;
}
.geo-reset-btn:hover {
  background: #fff;
}
</style>
