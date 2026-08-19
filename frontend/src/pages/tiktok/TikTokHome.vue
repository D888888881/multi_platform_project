<script setup lang="ts">
import { RouterLink } from 'vue-router'

const features = [
  {
    title: '防超卖',
    desc: '蓝舸真库存 + 加权日销，映射预占与可卖天数建议。',
    to: '/tiktok/oversell',
    ready: true,
  },
  {
    title: '订单与利润',
    desc: 'Open API 拉单与利润视图。',
    ready: false,
  },
  {
    title: '出库匹配',
    desc: 'Tracking 与本地 SKU 对齐。',
    ready: false,
  },
]
</script>

<template>
  <main class="page page-narrow tiktok-home">
    <header class="fade-up">
      <p class="eyebrow">TikTok</p>
      <h1 class="section-title">为墨西哥站卖家准备的运营模块</h1>
      <p class="section-desc">
        从真库存出发，先管住超卖风险。更多能力会在同一套界面里陆续展开。
      </p>
    </header>

    <ul class="feature-list fade-up fade-up-delay-1">
      <li v-for="f in features" :key="f.title" :class="{ 'is-soon': !f.ready }">
        <RouterLink v-if="f.ready && f.to" :to="f.to" class="feature-row">
          <div>
            <h2>{{ f.title }}</h2>
            <p class="muted">{{ f.desc }}</p>
          </div>
          <span class="feature-go">打开</span>
        </RouterLink>
        <div v-else class="feature-row">
          <div>
            <h2>{{ f.title }}</h2>
            <p class="muted">{{ f.desc }}</p>
          </div>
          <span class="feature-go muted">即将推出</span>
        </div>
      </li>
    </ul>
  </main>
</template>

<style src="./TikTokHome.css"></style>
