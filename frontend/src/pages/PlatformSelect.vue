<script setup lang="ts">
import { useRouter } from 'vue-router'
import { useAuth } from '../stores/auth'
import { usePlatform, type PlatformId } from '../stores/platform'
import { useTabs } from '../stores/tabs'
import { tiktokEntryPath } from '../utils/financeAccess'

const router = useRouter()
const { isPlatformAdmin, isFinance } = useAuth()
const { setPlatform } = usePlatform()
const { resetToPlatform } = useTabs()

const platforms: {
  id: PlatformId
  name: string
  blurb: string
  available: boolean
}[] = [
  {
    id: 'tiktok',
    name: 'TikTok',
    blurb: '防超卖、库存节奏与订单洞察',
    available: true,
  },
  {
    id: 'shein',
    name: 'Shein',
    blurb: '模块建设中，可先进入查看',
    available: true,
  },
  {
    id: 'temu',
    name: 'Temu',
    blurb: '模块建设中，可先进入查看',
    available: true,
  },
]

function platformEntryPath(id: PlatformId) {
  if (id === 'tiktok') {
    return tiktokEntryPath(isPlatformAdmin.value, isFinance.value)
  }
  return `/app/${id}/home`
}

function enter(id: PlatformId) {
  setPlatform(id)
  const home = platformEntryPath(id)
  const title =
    id === 'tiktok' && !isPlatformAdmin.value && !isFinance.value
      ? '今日榜单'
      : '首页'
  resetToPlatform(id, { key: home, title, path: home, platform: id })
  void router.push(home)
}
</script>

<template>
  <main class="home page">
    <section class="home-hero fade-up">
      <p class="eyebrow">Multi-platform operations</p>
      <h1 class="home-brand">Alfonso</h1>
      <p class="home-tagline muted">
        选择一个平台进入工作台。各平台功能相互隔离，互不干扰。
      </p>
    </section>

    <section class="home-platforms fade-up" aria-label="平台">
      <button
        v-for="p in platforms"
        :key="p.id"
        type="button"
        class="platform-link"
        @click="enter(p.id)"
      >
        <span class="platform-name">{{ p.name }}</span>
        <span class="platform-blurb muted">{{ p.blurb }}</span>
        <span class="platform-cta">进入</span>
      </button>
    </section>
  </main>
</template>

<style src="./Home.css"></style>

<style scoped>
.page {
  width: min(1120px, calc(100% - 48px));
  margin: 0 auto;
}

button.platform-link {
  font: inherit;
  text-align: left;
  cursor: pointer;
  border: none;
  width: 100%;
}
</style>
