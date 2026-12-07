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
.page-hero-desc {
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
