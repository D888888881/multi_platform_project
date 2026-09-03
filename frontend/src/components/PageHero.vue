<script setup lang="ts">
withDefaults(
  defineProps<{
    eyebrow?: string
    title: string
    description?: string
    /** 渐变强调色：default | pink | blue | green | purple | amber | cyan */
    accent?: string
  }>(),
  { accent: 'default' },
)
</script>

<template>
  <header class="page-hero" :class="accent">
    <div class="page-hero-main">
      <p v-if="eyebrow" class="page-hero-eyebrow">{{ eyebrow }}</p>
      <h1>{{ title }}</h1>
      <p v-if="description" class="page-hero-desc">{{ description }}</p>
      <slot name="extra" />
    </div>
    <div v-if="$slots.actions" class="page-hero-side">
      <slot name="actions" />
    </div>
    <div class="page-hero-glow" aria-hidden="true" />
  </header>
</template>

<style scoped>
.page-hero {
  position: relative;
  z-index: 10;
  overflow: visible;
  border-radius: 14px;
  padding: 14px 18px;
  margin-bottom: 12px;
  background: linear-gradient(145deg, #1d1d1f 0%, #2c2c2e 48%, #1d1d1f 100%);
  color: #f5f5f7;
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 16px;
  flex-wrap: wrap;
}
.page-hero-glow {
  position: absolute;
  inset: -20% auto auto 40%;
  width: 320px;
  height: 320px;
  pointer-events: none;
  background: radial-gradient(circle, rgba(255, 255, 255, 0.12), transparent 65%);
}
.page-hero.default .page-hero-glow {
  background: radial-gradient(circle, rgba(255, 255, 255, 0.1), transparent 65%);
}
.page-hero.pink .page-hero-glow {
  background: radial-gradient(circle, rgba(254, 44, 85, 0.2), transparent 65%);
}
.page-hero.blue .page-hero-glow {
  background: radial-gradient(circle, rgba(0, 113, 227, 0.18), transparent 65%);
}
.page-hero.green .page-hero-glow {
  background: radial-gradient(circle, rgba(52, 199, 89, 0.16), transparent 65%);
}
.page-hero.purple .page-hero-glow {
  background: radial-gradient(circle, rgba(88, 86, 214, 0.2), transparent 65%);
}
.page-hero.amber .page-hero-glow {
  background: radial-gradient(circle, rgba(255, 159, 10, 0.18), transparent 65%);
}
.page-hero.cyan .page-hero-glow {
  background: radial-gradient(circle, rgba(50, 173, 230, 0.18), transparent 65%);
}
.page-hero-main,
.page-hero-side {
  position: relative;
  z-index: 1;
}
.page-hero-eyebrow {
  margin: 0 0 6px;
  font-size: 11px;
  letter-spacing: 0.14em;
  text-transform: uppercase;
  color: rgba(255, 255, 255, 0.55);
}
.page-hero h1 {
  margin: 0 0 4px;
  font-size: 22px;
  font-weight: 700;
  letter-spacing: -0.03em;
}
.page-hero-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: rgba(255, 255, 255, 0.65);
  max-width: 42em;
}
.page-hero-side {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  justify-content: flex-end;
}
.page-hero-side :deep(.btn-ghost) {
  background: rgba(255, 255, 255, 0.12);
  color: #f5f5f7;
  border: 1px solid rgba(255, 255, 255, 0.2);
}
.page-hero-side :deep(.btn-primary) {
  border: none;
}
@media (max-width: 640px) {
  .page-hero h1 { font-size: 20px; }
}
</style>
