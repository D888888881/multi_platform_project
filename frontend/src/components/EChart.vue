<script setup lang="ts">
import { onActivated, onMounted, onUnmounted, ref, watch } from 'vue'
import * as echarts from 'echarts/core'
import { BarChart, LineChart } from 'echarts/charts'
import {
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  DataZoomComponent,
} from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import type { EChartsCoreOption } from 'echarts/core'

echarts.use([
  BarChart,
  LineChart,
  GridComponent,
  TooltipComponent,
  LegendComponent,
  TitleComponent,
  DataZoomComponent,
  CanvasRenderer,
])

const props = withDefaults(
  defineProps<{
    option: EChartsCoreOption
    height?: string
  }>(),
  { height: '360px' },
)

const el = ref<HTMLElement | null>(null)
let chart: echarts.ECharts | null = null

function render() {
  if (!el.value) return
  chart ??= echarts.init(el.value)
  chart.setOption(props.option, { notMerge: true })
}

function onResize() {
  chart?.resize()
}

/** KeepAlive 再次显示时容器尺寸从 0 恢复，需强制 resize，否则图空白一阵 */
function revive() {
  if (!el.value) return
  if (!chart) {
    render()
  } else {
    chart.setOption(props.option, { notMerge: true })
    chart.resize()
  }
  requestAnimationFrame(() => {
    chart?.resize()
  })
}

onMounted(() => {
  render()
  window.addEventListener('resize', onResize)
})

onActivated(() => {
  revive()
})

onUnmounted(() => {
  window.removeEventListener('resize', onResize)
  chart?.dispose()
  chart = null
})

watch(
  () => [props.option, props.height] as const,
  () => {
    render()
    requestAnimationFrame(() => chart?.resize())
  },
  { deep: true },
)
</script>

<template>
  <div ref="el" class="echart" :style="{ height }" />
</template>

<style scoped>
.echart {
  width: 100%;
  max-width: 100%;
  min-height: 240px;
  overflow: hidden;
}
</style>
