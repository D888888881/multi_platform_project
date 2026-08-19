<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { mexicoClockParts, type MexicoClockParts } from '../time'

const props = withDefaults(
  defineProps<{
    /** compact：更矮，适合工具栏旁 */
    size?: 'md' | 'compact'
  }>(),
  { size: 'md' },
)

const parts = ref<MexicoClockParts>(mexicoClockParts())
let timer: ReturnType<typeof setInterval> | null = null

function tick() {
  parts.value = mexicoClockParts()
}

onMounted(() => {
  tick()
  timer = setInterval(tick, 1000)
})

onUnmounted(() => {
  if (timer) clearInterval(timer)
})
</script>

<template>
  <div
    class="mx-clock"
    :class="props.size"
    :title="`墨西哥城时间 America/Mexico_City · ${parts.date} ${parts.time}`"
    role="timer"
    aria-live="polite"
    aria-label="墨西哥实时时间"
  >
    <div class="mx-clock-top">
      <span class="live-dot" aria-hidden="true" />
      <span class="mx-label">México</span>
      <span class="mx-tz">CDMX</span>
    </div>
    <div class="mx-time" aria-hidden="true">
      <span class="hms">{{ parts.hour }}</span>
      <span class="colon">:</span>
      <span class="hms">{{ parts.minute }}</span>
      <span class="colon blink">:</span>
      <span class="hms sec">{{ parts.second }}</span>
    </div>
    <div class="mx-date">
      <span>{{ parts.weekday }}</span>
      <span class="sep">·</span>
      <span class="mono">{{ parts.date }}</span>
    </div>
  </div>
</template>

<style scoped>
.mx-clock {
  --mx-ink: #1d1d1f;
  --mx-soft: #6e6e73;
  --mx-line: rgba(0, 0, 0, 0.08);
  position: relative;
  flex-shrink: 0;
  min-width: 148px;
  padding: 10px 14px 9px;
  border-radius: 14px;
  background:
    radial-gradient(ellipse 90% 120% at 100% 0%, rgba(0, 113, 227, 0.12), transparent 55%),
    linear-gradient(160deg, rgba(255, 255, 255, 0.95), rgba(240, 244, 250, 0.92));
  border: 1px solid var(--mx-line);
  box-shadow: 0 1px 0 rgba(255, 255, 255, 0.85) inset, 0 4px 14px rgba(0, 0, 0, 0.04);
  user-select: none;
}

.mx-clock.compact {
  min-width: 132px;
  padding: 8px 12px 7px;
  border-radius: 12px;
}

.mx-clock-top {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-bottom: 4px;
}

.live-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #34c759;
  box-shadow: 0 0 0 0 rgba(52, 199, 89, 0.45);
  animation: livePulse 1.8s ease-out infinite;
}

@keyframes livePulse {
  70% {
    box-shadow: 0 0 0 7px rgba(52, 199, 89, 0);
  }
  100% {
    box-shadow: 0 0 0 0 rgba(52, 199, 89, 0);
  }
}

.mx-label {
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: #0071e3;
}

.mx-tz {
  margin-left: auto;
  font-size: 10px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--mx-soft);
  padding: 1px 6px;
  border-radius: 980px;
  background: rgba(0, 113, 227, 0.08);
}

.mx-time {
  display: flex;
  align-items: baseline;
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-weight: 650;
  letter-spacing: -0.02em;
  color: var(--mx-ink);
  line-height: 1.1;
}

.mx-clock.md .mx-time {
  font-size: 22px;
}

.mx-clock.compact .mx-time {
  font-size: 18px;
}

.colon {
  opacity: 0.35;
  margin: 0 1px;
}

.colon.blink {
  animation: colonBlink 1s steps(1) infinite;
}

@keyframes colonBlink {
  0%,
  49% {
    opacity: 0.45;
  }
  50%,
  100% {
    opacity: 0.12;
  }
}

.sec {
  color: #0071e3;
  opacity: 0.92;
}

.mx-date {
  margin-top: 3px;
  display: flex;
  align-items: center;
  gap: 5px;
  font-size: 11px;
  color: var(--mx-soft);
  font-weight: 500;
}

.sep {
  opacity: 0.45;
}

.mono {
  font-variant-numeric: tabular-nums;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
}
</style>
