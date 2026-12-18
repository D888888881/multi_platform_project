<script setup lang="ts">
import { computed, watch, onMounted, onUnmounted } from 'vue'
import { useRoute } from 'vue-router'
import SideMenu from '../components/SideMenu.vue'
import TopBar from '../components/TopBar.vue'
import { useMessages } from '../stores/messages'
import { useNotifications } from '../stores/notifications'
import { useSkuAliasChanges } from '../stores/skuAlias'
import { usePlatform } from '../stores/platform'
import { useTabs } from '../stores/tabs'

const route = useRoute()
const { platform, platformFromPath, setPlatform } = usePlatform()
const { openTab, viewKey } = useTabs()
const { startPolling: startMessages, stopPolling: stopMessages } = useMessages()
const { startPolling: startNotifications, stopPolling: stopNotifications } =
  useNotifications()

const { startPolling: startAlias, stopPolling: stopAlias } = useSkuAliasChanges()

const pageKey = computed(() => viewKey(route.path))

watch(
  () => route.fullPath,
  () => {
    const p = platformFromPath(route.path)
    if (!p) return
    if (p !== platform.value) setPlatform(p)

    const title = (route.meta.title as string) || '页面'
    openTab({
      key: route.path,
      title,
      path: route.path,
      platform: p,
    })
  },
  { immediate: true },
)

onMounted(() => {
  startMessages(15_000)
  startNotifications(15_000)
  startAlias(60_000)
})

onUnmounted(() => {
  stopMessages()
  stopNotifications()
  stopAlias()
})
</script>

<template>
  <div class="layout">
    <SideMenu />
    <div class="main-col">
      <TopBar />
      <div class="content">
        <RouterView v-slot="{ Component }">
          <KeepAlive :max="20">
            <component :is="Component" :key="pageKey" />
          </KeepAlive>
        </RouterView>
      </div>
    </div>
  </div>
</template>

<style scoped>
.layout {
  display: flex;
  height: 100vh;
  overflow: hidden;
  background: var(--bg);
}

.main-col {
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.content {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow: auto;
  overflow-x: clip;
  padding: 20px 24px 32px;
  display: flex;
  flex-direction: column;
  align-items: stretch;
}

.content :deep(> *) {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  box-sizing: border-box;
}
</style>
