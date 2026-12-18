<script setup lang="ts">
// 火苗数字徽标：样式与动效沿用「限价管理」的 sku-fire（整体一起跳动 + 光晕 + 渐变流动）
import { computed } from 'vue'

let seq = 0
const props = defineProps<{ count: number; label?: string }>()
const gid = `fireBadgeGrad${++seq}`
const text = computed(() => (props.count > 99 ? '99+' : String(props.count)))
</script>

<template>
  <span class="fire-badge" :aria-label="label || '未读提醒'" :title="label">
    <span class="fire-badge-glow" aria-hidden="true" />
    <svg class="fire-badge-icon" viewBox="0 0 24 24" aria-hidden="true">
      <defs>
        <linearGradient :id="gid" x1="0%" y1="100%" x2="100%" y2="0%">
          <stop offset="0%" stop-color="#fff7ed" />
          <stop offset="35%" stop-color="#fde68a" />
          <stop offset="70%" stop-color="#fb923c" />
          <stop offset="100%" stop-color="#ef4444" />
        </linearGradient>
      </defs>
      <path
        :fill="`url(#${gid})`"
        d="M12 2c1.4 3.2-.3 5.2-1.8 6.8C8.4 10.5 7 12.2 7 15a5 5 0 0 0 10 0c0-2.3-1-4.1-2.1-5.6-.7-1-1.4-1.9-1.4-3.2C13.5 4.5 12.8 3.1 12 2zm0 18a3 3 0 0 1-3-3c0-1.4.7-2.5 1.6-3.6.4-.5.8-1 1.1-1.6.3.6.7 1.1 1.1 1.6C13.7 14.5 14.4 15.6 14.4 17a3 3 0 0 1-2.4 3z"
      />
    </svg>
    <span class="fire-badge-text">{{ text }}</span>
  </span>
</template>

<style scoped>
.fire-badge {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 6px;
  padding: 3px 11px 3px 7px;
  border-radius: 999px;
  color: #fffaf5;
  font-size: 12px;
  font-weight: 800;
  line-height: 1.2;
  vertical-align: middle;
  isolation: isolate;
  overflow: hidden;
  background: linear-gradient(115deg, #fef08a 0%, #fdba74 22%, #f97316 48%, #ef4444 72%, #fbbf24 100%);
  background-size: 220% 220%;
  box-shadow:
    0 0 0 1px rgba(255, 247, 237, 0.35) inset,
    0 8px 18px -10px rgba(234, 88, 12, 0.85);
  transform-origin: center center;
  animation:
    fire-badge-beat 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite,
    fire-badge-gradient 2.4s linear infinite;
}
.fire-badge-glow {
  position: absolute;
  inset: -40%;
  z-index: -1;
  border-radius: inherit;
  background: radial-gradient(
    circle at 35% 40%,
    rgba(254, 243, 199, 0.75) 0%,
    rgba(249, 115, 22, 0.45) 38%,
    rgba(239, 68, 68, 0.2) 62%,
    transparent 72%
  );
  animation: fire-badge-glow 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite;
  pointer-events: none;
}
.fire-badge-icon {
  position: relative;
  z-index: 1;
  width: 20px;
  height: 20px;
  flex-shrink: 0;
  transform-origin: center bottom;
  filter: drop-shadow(0 0 3px rgba(254, 243, 199, 0.65));
  animation: fire-badge-flicker 1.25s cubic-bezier(0.45, 0.05, 0.55, 0.95) infinite;
}
.fire-badge-text {
  position: relative;
  z-index: 1;
  font-variant-numeric: tabular-nums;
  text-shadow: 0 1px 0 rgba(124, 45, 18, 0.25);
}
@keyframes fire-badge-beat {
  0%,
  100% {
    transform: scale(1);
    box-shadow: 0 0 0 1px rgba(255, 247, 237, 0.35) inset, 0 8px 18px -10px rgba(234, 88, 12, 0.75);
  }
  12% {
    transform: scale(1.12);
    box-shadow: 0 0 0 1px rgba(255, 251, 235, 0.55) inset, 0 0 14px rgba(251, 146, 60, 0.55),
      0 10px 22px -8px rgba(239, 68, 68, 0.65);
  }
  24% {
    transform: scale(0.97);
    box-shadow: 0 0 0 1px rgba(255, 247, 237, 0.3) inset, 0 6px 14px -10px rgba(234, 88, 12, 0.55);
  }
  36% {
    transform: scale(1.08);
    box-shadow: 0 0 0 1px rgba(254, 243, 199, 0.5) inset, 0 0 12px rgba(251, 191, 36, 0.45),
      0 10px 20px -8px rgba(249, 115, 22, 0.7);
  }
  50% {
    transform: scale(1);
  }
}
@keyframes fire-badge-gradient {
  0%,
  100% {
    background-position: 0% 50%;
  }
  50% {
    background-position: 100% 50%;
  }
}
@keyframes fire-badge-glow {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.92);
  }
  12% {
    opacity: 0.9;
    transform: scale(1.08);
  }
  24% {
    opacity: 0.4;
    transform: scale(0.95);
  }
  36% {
    opacity: 0.75;
    transform: scale(1.04);
  }
  50% {
    opacity: 0.35;
    transform: scale(0.92);
  }
}
@keyframes fire-badge-flicker {
  0%,
  100%,
  50% {
    transform: scale(1) translateY(0);
  }
  12% {
    transform: scale(1.22) translateY(-0.5px);
  }
  24% {
    transform: scale(0.94) translateY(0);
  }
  36% {
    transform: scale(1.14) translateY(-0.5px);
  }
}
@media (prefers-reduced-motion: reduce) {
  .fire-badge,
  .fire-badge-glow,
  .fire-badge-icon {
    animation: none;
  }
  .fire-badge {
    background: linear-gradient(90deg, #fb923c, #f97316 55%, #ef4444);
  }
}
</style>
