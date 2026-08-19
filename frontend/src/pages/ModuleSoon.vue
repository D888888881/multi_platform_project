<script setup lang="ts">
defineProps<{ title: string; platform?: string }>()
</script>

<template>
  <div class="soon-box">
    <h1>{{ title }}</h1>
    <p class="muted">
      <template v-if="platform">{{ platform }} · </template>
      该功能模块尚未开通，开通后会在左侧菜单与此处同步上线。
    </p>
  </div>
</template>

<style scoped>
.soon-box {
  background: var(--bg-elevated);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 48px 32px;
  max-width: 560px;
}

.soon-box h1 {
  margin: 0 0 10px;
  font-size: 22px;
}

.soon-box p {
  margin: 0;
  font-size: 14px;
  line-height: 1.6;
}
</style>
