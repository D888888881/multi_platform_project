import { computed, ref } from 'vue'
import { api, type ShopItem } from '../api/client'

const STORAGE_KEY = 'alfonso_tiktok_shop_id'

const shops = ref<ShopItem[]>([])
const currentShopId = ref<string>(localStorage.getItem(STORAGE_KEY) || 'tk-13')
const loaded = ref(false)
const loading = ref(false)
const error = ref<string | null>(null)

export function useShop() {
  const shopList = computed(() => shops.value)
  const currentShop = computed(
    () => shops.value.find((s) => s.shop_id === currentShopId.value) || null,
  )
  const shopLabel = computed(
    () => currentShop.value?.name || currentShopId.value || 'default',
  )

  function setShop(shopId: string) {
    currentShopId.value = shopId
    localStorage.setItem(STORAGE_KEY, shopId)
  }

  async function loadShops(force = false) {
    if (loaded.value && !force) return shops.value
    loading.value = true
    error.value = null
    try {
      const data = await api.shops('tiktok')
      shops.value = data.items
      loaded.value = true
  if (
    shops.value.length > 0 &&
    !shops.value.some((s) => s.shop_id === currentShopId.value)
  ) {
    setShop(shops.value[0].shop_id)
  }
  if (currentShopId.value === 'default' && shops.value.some((s) => s.shop_id === 'tk-13')) {
    setShop('tk-13')
  }
      return shops.value
    } catch (e) {
      error.value = e instanceof Error ? e.message : '加载店铺失败'
      throw e
    } finally {
      loading.value = false
    }
  }

  return {
    shops: shopList,
    currentShopId,
    currentShop,
    shopLabel,
    loaded,
    loading,
    error,
    setShop,
    loadShops,
  }
}
