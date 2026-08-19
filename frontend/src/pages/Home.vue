<script setup lang="ts">
import { RouterLink } from 'vue-router'

const platforms = [
  {
    name: 'TikTok',
    blurb: '防超卖、库存节奏与订单洞察',
    to: '/tiktok',
    available: true,
  },
  {
    name: 'Shein',
    blurb: '即将推出',
    to: '/shein',
    available: false,
  },
  {
    name: 'Temu',
    blurb: '即将推出',
    to: '/temu',
    available: false,
  },
] as const
</script>

<template>
  <main class="home page">
    <section class="home-hero fade-up">
      <p class="eyebrow">Multi-platform operations</p>
      <h1 class="home-brand">Alfonso</h1>
      <p class="home-tagline muted">
        多平台库存与运营自动化。从一个清晰的视图，看清可卖天数与风险。
      </p>
    </section>

    <section class="home-platforms fade-up fade-up-delay-1" aria-label="平台">
      <template v-for="p in platforms" :key="p.name">
        <RouterLink v-if="p.available" :to="p.to" class="platform-link">
          <span class="platform-name">{{ p.name }}</span>
          <span class="platform-blurb muted">{{ p.blurb }}</span>
          <span class="platform-cta">进入</span>
        </RouterLink>
        <div v-else class="platform-link is-soon">
          <span class="platform-name">{{ p.name }}</span>
          <span class="platform-blurb muted">{{ p.blurb }}</span>
          <span class="platform-cta muted">Coming soon</span>
        </div>
      </template>
    </section>
  </main>
</template>

<style src="./Home.css"></style>
