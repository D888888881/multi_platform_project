<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import {
  clampBeijingDateRange,
  clampMexicoDateRange,
  mexicoDateAddDays,
} from '../time'

const props = withDefaults(
  defineProps<{
    start: string
    end: string
    max?: string
    min?: string
    disabled?: boolean
    placeholder?: string
    label?: string
    compact?: boolean
    clearable?: boolean
    /** 限制 start/end 必须在同一自然月 */
    sameMonthOnly?: boolean
    /** 日历「今日」与钳制口径：墨西哥（店铺业务日）或北京（消息/计算时间等） */
    calendarTz?: 'mexico' | 'beijing'
  }>(),
  {
    max: '',
    min: '',
    placeholder: '选择日期范围',
    label: '',
    compact: false,
    clearable: false,
    sameMonthOnly: false,
    calendarTz: 'mexico',
  },
)

const emit = defineEmits<{
  'update:start': [string]
  'update:end': [string]
  change: [{ start: string; end: string }]
}>()

const open = ref(false)
const rootEl = ref<HTMLElement | null>(null)
const triggerEl = ref<HTMLElement | null>(null)
const panelEl = ref<HTMLElement | null>(null)
const panelStyle = ref<Record<string, string>>({})
const draftStart = ref('')
const draftEnd = ref('')
const pickingEnd = ref(false)
const hoverDate = ref('')

const maxDate = computed(() => props.max || '')
const minDate = computed(() => props.min || '')

const WEEK_LABELS = ['日', '一', '二', '三', '四', '五', '六']

type Preset = { key: string; label: string; start: string; end: string }

function clampRange(start: string, end: string) {
  const anchor = maxDate.value || start || end
  const clampFn =
    props.calendarTz === 'beijing' ? clampBeijingDateRange : clampMexicoDateRange
  let { start: s, end: e } = clampFn(start || anchor, end || anchor)
  if (maxDate.value && e > maxDate.value) e = maxDate.value
  if (maxDate.value && s > maxDate.value) s = maxDate.value
  if (minDate.value && s < minDate.value) s = minDate.value
  if (minDate.value && e < minDate.value) e = minDate.value
  if (s > e) [s, e] = [e, s]
  return { start: s, end: e }
}

function monthFirst(anchor: string) {
  return `${anchor.slice(0, 7)}-01`
}

function monthLast(anchor: string) {
  const [y, m] = anchor.split('-').map(Number)
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate()
  return `${y}-${String(m).padStart(2, '0')}-${String(last).padStart(2, '0')}`
}

function prevMonthAnchor(anchor: string) {
  const [y, m] = anchor.split('-').map(Number)
  const d = new Date(Date.UTC(y, m - 2, 1))
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}-01`
}

const presets = computed((): Preset[] => {
  const today = maxDate.value || props.end || props.start
  if (!today) return []
  const yesterday = mexicoDateAddDays(-1, today)
  const lastMonthEnd = monthLast(prevMonthAnchor(today))
  const lastMonthStart = monthFirst(lastMonthEnd)
  const all: Preset[] = [
    { key: 'today', label: '今日', start: today, end: today },
    { key: 'yesterday', label: '昨日', start: yesterday, end: yesterday },
    { key: 'd7', label: '近7天', start: mexicoDateAddDays(-6, today), end: today },
    { key: 'd30', label: '近30天', start: mexicoDateAddDays(-29, today), end: today },
    { key: 'month', label: '本月', start: monthFirst(today), end: today },
    { key: 'last_month', label: '上月', start: lastMonthStart, end: lastMonthEnd },
    { key: 'year', label: '今年', start: `${today.slice(0, 4)}-01-01`, end: today },
  ]
  if (props.sameMonthOnly) {
    return all.filter((p) => p.start.slice(0, 7) === p.end.slice(0, 7))
  }
  return all
})

/** sameMonthOnly：已选起始日后，仅允许在同一自然月内选结束日 */
function lockedMonthYm(): string {
  if (!props.sameMonthOnly) return ''
  if (pickingEnd.value && draftStart.value) return draftStart.value.slice(0, 7)
  return ''
}

const monthNavLocked = computed(
  () => props.sameMonthOnly && pickingEnd.value && !!draftStart.value,
)

const displayText = computed(() => {
  if (props.start && props.end) {
    if (props.start === props.end) return props.start
    return `${props.start} ~ ${props.end}`
  }
  return ''
})

const leftMonth = ref('')
const rightMonth = ref('')

function monthAdd(ym: string, delta: number) {
  const [y, m] = ym.split('-').map(Number)
  const d = new Date(Date.UTC(y, m - 1 + delta, 1))
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, '0')}`
}

function monthLabel(ym: string) {
  const [y, m] = ym.split('-').map(Number)
  return `${y} 年 ${m} 月`
}

function compareDate(a: string, b: string) {
  return a.localeCompare(b)
}

function isDisabledDate(date: string) {
  if (maxDate.value && date > maxDate.value) return true
  if (minDate.value && date < minDate.value) return true
  const lock = lockedMonthYm()
  if (lock && date.slice(0, 7) !== lock) return true
  return false
}

type DayCell = { date: string; inMonth: boolean; disabled: boolean }

function buildMonthDays(ym: string): DayCell[] {
  const [y, m] = ym.split('-').map(Number)
  const first = new Date(Date.UTC(y, m - 1, 1))
  const firstWeekday = first.getUTCDay()
  const daysInMonth = new Date(Date.UTC(y, m, 0)).getUTCDate()
  const cells: DayCell[] = []

  for (let i = 0; i < firstWeekday; i++) {
    const d = firstWeekday - i
    const prev = new Date(Date.UTC(y, m - 1, 1 - d))
    const date = `${prev.getUTCFullYear()}-${String(prev.getUTCMonth() + 1).padStart(2, '0')}-${String(prev.getUTCDate()).padStart(2, '0')}`
    cells.push({ date, inMonth: false, disabled: isDisabledDate(date) })
  }
  for (let day = 1; day <= daysInMonth; day++) {
    const date = `${y}-${String(m).padStart(2, '0')}-${String(day).padStart(2, '0')}`
    cells.push({ date, inMonth: true, disabled: isDisabledDate(date) })
  }
  while (cells.length % 7 !== 0) {
    const last = cells[cells.length - 1]
    const [ly, lm, ld] = last.date.split('-').map(Number)
    const next = new Date(Date.UTC(ly, lm - 1, ld + 1))
    const date = `${next.getUTCFullYear()}-${String(next.getUTCMonth() + 1).padStart(2, '0')}-${String(next.getUTCDate()).padStart(2, '0')}`
    cells.push({ date, inMonth: false, disabled: isDisabledDate(date) })
  }
  return cells
}

const leftDays = computed(() => buildMonthDays(leftMonth.value))
const rightDays = computed(() => buildMonthDays(rightMonth.value))

function rangeBounds() {
  const a = draftStart.value
  const b = pickingEnd.value ? hoverDate.value || draftEnd.value : draftEnd.value
  if (!a) return { from: '', to: '' }
  if (!b) return { from: a, to: a }
  return compareDate(a, b) <= 0 ? { from: a, to: b } : { from: b, to: a }
}

function dayClass(cell: DayCell) {
  const { from, to } = rangeBounds()
  const d = cell.date
  const classes = ['drp-day']
  if (!cell.inMonth) classes.push('other-month')
  if (cell.disabled) classes.push('disabled')
  if (d === draftStart.value || d === draftEnd.value) classes.push('selected')
  if (from && to && compareDate(d, from) >= 0 && compareDate(d, to) <= 0) classes.push('in-range')
  if (d === from) classes.push('range-start')
  if (d === to) classes.push('range-end')
  return classes
}

function syncViewMonths(anchor?: string) {
  const base = (anchor || props.end || props.start || maxDate.value || '').slice(0, 7)
  if (!base) return
  leftMonth.value = base
  rightMonth.value = monthAdd(base, 1)
}

function updatePanelPosition() {
  const trigger = triggerEl.value
  if (!trigger) return
  const rect = trigger.getBoundingClientRect()
  const gap = 6
  const viewportW = window.innerWidth
  const viewportH = window.innerHeight
  const panelW = panelEl.value?.offsetWidth || 620
  const panelH = panelEl.value?.offsetHeight || 360

  let left = rect.left
  let top = rect.bottom + gap

  if (top + panelH > viewportH - 8 && rect.top - gap - panelH > 8) {
    top = rect.top - gap - panelH
  }
  if (left + panelW > viewportW - 8) {
    left = Math.max(8, viewportW - panelW - 8)
  }
  if (left < 8) left = 8

  panelStyle.value = {
    position: 'fixed',
    top: `${Math.max(8, top)}px`,
    left: `${left}px`,
    zIndex: '12000',
  }
}

function openPanel() {
  if (props.disabled) return
  draftStart.value = props.start
  draftEnd.value = props.end
  pickingEnd.value = false
  hoverDate.value = ''
  syncViewMonths(props.start || props.end)
  open.value = true
  nextTick(() => {
    updatePanelPosition()
    nextTick(updatePanelPosition)
  })
}

function closePanel() {
  open.value = false
  pickingEnd.value = false
  hoverDate.value = ''
}

function applyRange(start: string, end: string) {
  let next = clampRange(start, end)
  if (props.sameMonthOnly && next.start.slice(0, 7) !== next.end.slice(0, 7)) {
    next = { start: next.start, end: next.start }
  }
  emit('update:start', next.start)
  emit('update:end', next.end)
  emit('change', next)
  closePanel()
}

function onDayClick(date: string) {
  if (isDisabledDate(date)) return
  if (!pickingEnd.value || !draftStart.value) {
    draftStart.value = date
    draftEnd.value = date
    pickingEnd.value = true
    hoverDate.value = date
    if (props.sameMonthOnly) {
      const ym = date.slice(0, 7)
      leftMonth.value = ym
      rightMonth.value = monthAdd(ym, 1)
    }
    return
  }
  draftEnd.value = date
  applyRange(draftStart.value, date)
}

function onDayHover(date: string) {
  if (!pickingEnd.value || isDisabledDate(date)) return
  hoverDate.value = date
}

function onPreset(p: Preset) {
  applyRange(p.start, p.end)
}

function clearRange() {
  emit('update:start', '')
  emit('update:end', '')
  emit('change', { start: '', end: '' })
  closePanel()
}

function shiftMonths(delta: number) {
  if (monthNavLocked.value) return
  leftMonth.value = monthAdd(leftMonth.value, delta)
  rightMonth.value = monthAdd(leftMonth.value, 1)
}

function onDocClick(e: MouseEvent) {
  if (!open.value) return
  const t = e.target as Node
  if (rootEl.value?.contains(t)) return
  if (panelEl.value?.contains(t)) return
  closePanel()
}

function onReposition() {
  if (open.value) updatePanelPosition()
}

watch(
  () => [props.start, props.end],
  () => {
    if (!open.value) syncViewMonths()
  },
)

watch(open, (v) => {
  if (v) nextTick(() => nextTick(updatePanelPosition))
})

onMounted(() => {
  syncViewMonths()
  document.addEventListener('mousedown', onDocClick)
  window.addEventListener('scroll', onReposition, true)
  window.addEventListener('resize', onReposition)
})

onUnmounted(() => {
  document.removeEventListener('mousedown', onDocClick)
  window.removeEventListener('scroll', onReposition, true)
  window.removeEventListener('resize', onReposition)
})
</script>

<template>
  <div ref="rootEl" class="drp" :class="{ compact, open }">
    <label v-if="label" class="drp-label">{{ label }}</label>
    <div ref="triggerEl" class="drp-trigger-row">
      <button
        type="button"
        class="drp-trigger"
        :class="{ placeholder: !displayText }"
        :disabled="disabled"
        @click="openPanel"
      >
        <span class="drp-trigger-text">{{ displayText || placeholder }}</span>
        <span class="drp-trigger-icon" aria-hidden="true">📅</span>
      </button>
      <button
        v-if="clearable && displayText"
        type="button"
        class="drp-clear"
        title="清空"
        @click.stop="clearRange"
      >
        ×
      </button>
    </div>

    <Teleport to="body">
      <div
        v-if="open"
        ref="panelEl"
        class="drp-panel drp-panel-floating"
        :style="panelStyle"
        role="dialog"
        aria-label="选择日期范围"
        @mousedown.stop
      >
        <aside v-if="presets.length" class="drp-presets">
          <button
            v-for="p in presets"
            :key="p.key"
            type="button"
            class="drp-preset"
            :class="{ active: start === p.start && end === p.end }"
            @click="onPreset(p)"
          >
            {{ p.label }}
          </button>
        </aside>

        <div class="drp-calendars">
          <div class="drp-cal">
            <div class="drp-cal-head">
              <button
                type="button"
                class="drp-nav"
                title="上一年"
                :disabled="monthNavLocked"
                @click="shiftMonths(-12)"
              >
                «
              </button>
              <button
                type="button"
                class="drp-nav"
                title="上一月"
                :disabled="monthNavLocked"
                @click="shiftMonths(-1)"
              >
                ‹
              </button>
              <span class="drp-cal-title">{{ monthLabel(leftMonth) }}</span>
              <span class="drp-cal-spacer" />
            </div>
            <div class="drp-weekdays">
              <span v-for="w in WEEK_LABELS" :key="`l-${w}`">{{ w }}</span>
            </div>
            <div class="drp-days">
              <button
                v-for="(cell, idx) in leftDays"
                :key="`l-${idx}-${cell.date}`"
                type="button"
                :class="dayClass(cell)"
                :disabled="cell.disabled"
                @click="onDayClick(cell.date)"
                @mouseenter="onDayHover(cell.date)"
              >
                {{ cell.date.slice(8, 10).replace(/^0/, '') }}
              </button>
            </div>
          </div>

          <div class="drp-cal">
            <div class="drp-cal-head">
              <span class="drp-cal-spacer" />
              <span class="drp-cal-title">{{ monthLabel(rightMonth) }}</span>
              <button
                type="button"
                class="drp-nav"
                title="下一月"
                :disabled="monthNavLocked"
                @click="shiftMonths(1)"
              >
                ›
              </button>
              <button
                type="button"
                class="drp-nav"
                title="下一年"
                :disabled="monthNavLocked"
                @click="shiftMonths(12)"
              >
                »
              </button>
            </div>
            <div class="drp-weekdays">
              <span v-for="w in WEEK_LABELS" :key="`r-${w}`">{{ w }}</span>
            </div>
            <div class="drp-days">
              <button
                v-for="(cell, idx) in rightDays"
                :key="`r-${idx}-${cell.date}`"
                type="button"
                :class="dayClass(cell)"
                :disabled="cell.disabled"
                @click="onDayClick(cell.date)"
                @mouseenter="onDayHover(cell.date)"
              >
                {{ cell.date.slice(8, 10).replace(/^0/, '') }}
              </button>
            </div>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.drp {
  position: relative;
  display: inline-flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  max-width: 100%;
}

.drp-label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #86868b;
}

.drp-trigger-row {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: 100%;
}

.drp-trigger {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 220px;
  max-width: 100%;
  padding: 7px 10px;
  border: 1px solid rgba(0, 0, 0, 0.12);
  border-radius: 8px;
  background: #fff;
  color: #1d1d1f;
  font-size: 13px;
  cursor: pointer;
  text-align: left;
}

.drp.compact .drp-trigger {
  min-width: 180px;
  padding: 4px 8px;
  font-size: 12px;
}

.drp-trigger.placeholder .drp-trigger-text {
  color: #86868b;
}

.drp-trigger:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

.drp-trigger-icon {
  margin-left: auto;
  font-size: 14px;
  opacity: 0.55;
}

.drp-clear {
  border: none;
  background: none;
  color: #86868b;
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
  padding: 0 2px;
}

.drp-panel {
  display: flex;
  background: #fff;
  border: 1px solid rgba(0, 0, 0, 0.08);
  border-radius: 8px;
  box-shadow: 0 8px 28px rgba(0, 0, 0, 0.12);
  overflow: hidden;
}

.drp-panel-floating {
  position: fixed;
  z-index: 12000;
}

.drp-presets {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px 0;
  min-width: 92px;
  border-right: 1px solid rgba(0, 0, 0, 0.06);
  background: #fafafa;
}

.drp-preset {
  border: none;
  background: none;
  text-align: left;
  padding: 7px 14px;
  font-size: 13px;
  color: #1d1d1f;
  cursor: pointer;
}

.drp-preset:hover,
.drp-preset.active {
  background: #ecf5ff;
  color: #409eff;
}

.drp-calendars {
  display: flex;
  gap: 8px;
  padding: 10px 12px 12px;
}

.drp-cal {
  width: 252px;
}

.drp-cal-head {
  display: grid;
  grid-template-columns: 28px 28px 1fr 28px 28px;
  align-items: center;
  margin-bottom: 8px;
}

.drp-cal-head .drp-cal-title {
  grid-column: 3;
  text-align: center;
  font-size: 14px;
  font-weight: 600;
  color: #1d1d1f;
}

.drp-cal-head .drp-cal-spacer {
  grid-column: 3;
}

.drp-cal-head .drp-nav {
  border: none;
  background: none;
  color: #606266;
  font-size: 14px;
  cursor: pointer;
  width: 28px;
  height: 28px;
  border-radius: 4px;
}

.drp-cal-head .drp-nav:hover:not(:disabled) {
  color: #409eff;
  background: #f2f6fc;
}

.drp-cal-head .drp-nav:disabled {
  opacity: 0.35;
  cursor: not-allowed;
}

.drp-weekdays,
.drp-days {
  display: grid;
  grid-template-columns: repeat(7, 1fr);
  gap: 2px;
}

.drp-weekdays span {
  text-align: center;
  font-size: 12px;
  color: #606266;
  padding: 4px 0;
}

.drp-day {
  position: relative;
  border: none;
  background: none;
  height: 32px;
  font-size: 13px;
  color: #1d1d1f;
  cursor: pointer;
  border-radius: 0;
}

.drp-day.other-month {
  color: #c0c4cc;
}

.drp-day.disabled {
  color: #c0c4cc;
  cursor: not-allowed;
}

.drp-day.in-range {
  background: #ecf5ff;
}

.drp-day.range-start,
.drp-day.range-end,
.drp-day.selected {
  color: #fff;
  background: #409eff;
  border-radius: 50%;
  z-index: 1;
}

.drp-day.in-range:not(.range-start):not(.range-end):not(.selected) {
  border-radius: 0;
}

@media (max-width: 720px) {
  .drp-panel {
    flex-direction: column;
    max-width: calc(100vw - 24px);
  }
  .drp-presets {
    flex-direction: row;
    flex-wrap: wrap;
    border-right: none;
    border-bottom: 1px solid rgba(0, 0, 0, 0.06);
  }
  .drp-calendars {
    flex-direction: column;
  }
}
</style>
