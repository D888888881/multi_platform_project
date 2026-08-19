<script setup lang="ts">
import { RouterLink } from 'vue-router'

defineProps<{ platform: string }>()
</script>

<template>
  <main class="page page-narrow coming-soon">
    <div class="coming-inner fade-up">
      <p class="eyebrow">{{ platform }}</p>
      <h1 class="section-title">即将推出</h1>
      <p class="section-desc">
        {{ platform }} 模块会沿用与 TikTok 相同的体验与数据架构。功能确定后，会第一时间开放在这里。
      </p>
      <RouterLink to="/" class="btn btn-primary">返回首页</RouterLink>
    </div>
  </main>
</template>

<style src="./ComingSoon.css"></style>
