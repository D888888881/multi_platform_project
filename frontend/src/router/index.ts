import { createRouter, createWebHistory } from 'vue-router'
import AppLayout from '../layouts/AppLayout.vue'
import PickerLayout from '../layouts/PickerLayout.vue'
import Login from '../pages/Login.vue'
import Register from '../pages/Register.vue'
import Profile from '../pages/Profile.vue'
import Dashboard from '../pages/platform/Dashboard.vue'
import TikTokOverview from '../pages/tiktok/TikTokOverview.vue'
import Oversell from '../pages/tiktok/Oversell.vue'
import SkuLinks from '../pages/tiktok/SkuLinks.vue'
import Profit from '../pages/tiktok/Profit.vue'
import ShopFinance from '../pages/tiktok/ShopFinance.vue'
import ShopFinanceUnsettledDetail from '../pages/tiktok/ShopFinanceUnsettledDetail.vue'
import ShopFinanceSettlementDetail from '../pages/tiktok/ShopFinanceSettlementDetail.vue'
import ProfitConfig from '../pages/tiktok/ProfitConfig.vue'
import {
  isFinanceBlockedTiktokPath,
  TIKTOK_OVERVIEW_HOME,
} from '../utils/financeAccess'
import OperatorPerformanceConfig from '../pages/tiktok/OperatorPerformanceConfig.vue'
import ZeroWhitelistConfig from '../pages/tiktok/ZeroWhitelistConfig.vue'
import MappingRules from '../pages/tiktok/MappingRules.vue'
import SellerSkuMaps from '../pages/tiktok/SellerSkuMaps.vue'
import SupplyDashboard from '../pages/tiktok/SupplyDashboard.vue'
import Outbound from '../pages/tiktok/Outbound.vue'
import Sku360 from '../pages/tiktok/Sku360.vue'
import Messages from '../pages/tiktok/Messages.vue'
import StockoutZeroList from '../pages/tiktok/StockoutZeroList.vue'
import StockoutLogs from '../pages/tiktok/StockoutLogs.vue'
import AdjustmentLogs from '../pages/tiktok/AdjustmentLogs.vue'
import ShopManage from '../pages/tiktok/ShopManage.vue'
import Leaderboard from '../pages/tiktok/Leaderboard.vue'
import SellingPrice from '../pages/tiktok/SellingPrice.vue'
import PriceAdjust from '../pages/tiktok/PriceAdjust.vue'
import OrderList from '../pages/tiktok/OrderList.vue'
import Approvals from '../pages/Approvals.vue'
import RegistrationApprovalsHistory from '../pages/RegistrationApprovalsHistory.vue'
import Users from '../pages/Users.vue'
import PlatformSelect from '../pages/PlatformSelect.vue'
import ModuleSoon from '../pages/ModuleSoon.vue'
import { useAuth } from '../stores/auth'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', name: 'login', component: Login, meta: { public: true } },
    { path: '/register', name: 'register', component: Register, meta: { public: true } },
    {
      path: '/app',
      component: PickerLayout,
      children: [
        {
          path: 'select',
          name: 'select',
          component: PlatformSelect,
          meta: { title: '平台选择' },
        },
        {
          path: 'profile',
          name: 'profile',
          component: Profile,
          meta: { title: '个人中心' },
        },
        {
          path: 'approvals',
          name: 'approvals',
          component: Approvals,
          meta: { title: '注册待审批', superAdmin: true },
        },
        {
          path: 'approvals/history',
          name: 'approvals-history',
          component: RegistrationApprovalsHistory,
          meta: { title: '注册审批记录', superAdmin: true },
        },
        {
          path: 'users',
          name: 'users',
          component: Users,
          meta: { title: '用户管理', superAdmin: true },
        },
      ],
    },
    {
      path: '/app/tiktok',
      component: AppLayout,
      meta: { platform: 'tiktok' },
      children: [
        {
          path: 'home',
          name: 'tiktok-home',
          component: TikTokOverview,
          meta: { title: '总览大盘', platform: 'tiktok' },
        },
        {
          path: 'shops',
          name: 'tiktok-shops',
          component: ShopManage,
          meta: { title: '店铺管理', platform: 'tiktok' },
        },
        {
          path: 'leaderboard',
          name: 'tiktok-leaderboard',
          component: Leaderboard,
          meta: { title: '今日榜单', platform: 'tiktok' },
        },
        {
          path: 'selling-price',
          name: 'tiktok-selling-price',
          component: SellingPrice,
          meta: { title: '限价管理', platform: 'tiktok' },
        },
        {
          path: 'price-adjust',
          name: 'tiktok-price-adjust',
          component: PriceAdjust,
          meta: { title: '价格调整', platform: 'tiktok' },
        },
        {
          path: 'orders',
          name: 'tiktok-orders',
          component: OrderList,
          meta: { title: '订单信息', platform: 'tiktok' },
        },
        {
          path: 'oversell',
          name: 'tiktok-oversell',
          component: Oversell,
          meta: { title: '防超卖', platform: 'tiktok' },
        },
        {
          path: 'oversell/skus',
          name: 'tiktok-oversell-skus',
          component: SkuLinks,
          meta: { title: 'SKU链接详情', platform: 'tiktok' },
        },
        {
          path: 'messages',
          name: 'tiktok-messages',
          component: Messages,
          meta: { title: '消息', platform: 'tiktok' },
        },
        {
          path: 'stock-zero',
          name: 'tiktok-stock-zero',
          component: StockoutZeroList,
          meta: { title: '断货清单', platform: 'tiktok' },
        },
        {
          path: 'stockout-logs',
          name: 'tiktok-stockout-logs',
          component: StockoutLogs,
          meta: { title: '断货记录', platform: 'tiktok' },
        },
        {
          path: 'adjustment-logs',
          name: 'tiktok-adjustment-logs',
          component: AdjustmentLogs,
          meta: { title: '库存调整日志', platform: 'tiktok' },
        },
        {
          path: 'profit',
          name: 'tiktok-profit',
          component: Profit,
          meta: { title: '毛利核算', platform: 'tiktok' },
        },
        {
          path: 'finance',
          name: 'tiktok-finance',
          component: ShopFinance,
          meta: { title: '店铺财务', platform: 'tiktok', superOrFinanceOnly: true },
        },
        {
          path: 'finance/unsettled/:shopId',
          name: 'tiktok-finance-unsettled-detail',
          component: ShopFinanceUnsettledDetail,
          meta: { title: '未结算详情', platform: 'tiktok', superOrFinanceOnly: true },
        },
        {
          path: 'finance/settlement/:jobId',
          name: 'tiktok-finance-settlement-detail',
          component: ShopFinanceSettlementDetail,
          meta: { title: '结算单导出详情', platform: 'tiktok', superOrFinanceOnly: true },
        },
        {
          path: 'profit/config',
          name: 'tiktok-profit-config',
          component: ProfitConfig,
          meta: {
            title: '毛利配置',
            platform: 'tiktok',
            financeOrSuper: true,
          },
        },
        {
          path: 'config/operator-performance',
          name: 'tiktok-operator-performance-config',
          component: OperatorPerformanceConfig,
          meta: {
            title: '运营业绩配置',
            platform: 'tiktok',
            financeOrSuper: true,
          },
        },
        {
          path: 'config/zero-whitelist',
          name: 'tiktok-zero-whitelist-config',
          component: ZeroWhitelistConfig,
          meta: {
            title: '库存调零白名单',
            platform: 'tiktok',
          },
        },
        {
          path: 'config/mapping',
          name: 'tiktok-mapping-rules',
          component: MappingRules,
          meta: {
            title: '映射和规则',
            platform: 'tiktok',
          },
        },
        {
          path: 'config/outbound',
          name: 'tiktok-outbound',
          component: Outbound,
          meta: { title: '出库匹配', platform: 'tiktok' },
        },
        {
          path: 'outbound',
          redirect: { name: 'tiktok-outbound' },
        },
        {
          path: 'config/seller-sku-maps',
          name: 'tiktok-seller-sku-maps',
          component: SellerSkuMaps,
          meta: {
            title: '卖家 SKU 映射',
            platform: 'tiktok',
          },
        },
        {
          path: 'supply',
          name: 'tiktok-supply',
          component: SupplyDashboard,
          meta: { title: '供应链仪表盘', platform: 'tiktok' },
        },
        {
          path: 'sku-360',
          name: 'tiktok-sku-360',
          component: Sku360,
          meta: { title: 'SKU 360', platform: 'tiktok' },
        },
      ],
    },
    {
      path: '/app/shein',
      component: AppLayout,
      meta: { platform: 'shein' },
      children: [
        {
          path: 'home',
          name: 'shein-home',
          component: Dashboard,
          props: { platformId: 'shein' },
          meta: { title: '首页', platform: 'shein' },
        },
        {
          path: 'orders',
          name: 'shein-orders',
          component: ModuleSoon,
          props: { title: '订单管理', platform: 'Shein' },
          meta: { title: '订单管理', platform: 'shein' },
        },
        {
          path: 'inventory',
          name: 'shein-inventory',
          component: ModuleSoon,
          props: { title: '库存', platform: 'Shein' },
          meta: { title: '库存', platform: 'shein' },
        },
      ],
    },
    {
      path: '/app/temu',
      component: AppLayout,
      meta: { platform: 'temu' },
      children: [
        {
          path: 'home',
          name: 'temu-home',
          component: Dashboard,
          props: { platformId: 'temu' },
          meta: { title: '首页', platform: 'temu' },
        },
        {
          path: 'orders',
          name: 'temu-orders',
          component: ModuleSoon,
          props: { title: '订单管理', platform: 'Temu' },
          meta: { title: '订单管理', platform: 'temu' },
        },
        {
          path: 'inventory',
          name: 'temu-inventory',
          component: ModuleSoon,
          props: { title: '库存', platform: 'Temu' },
          meta: { title: '库存', platform: 'temu' },
        },
      ],
    },
    { path: '/', redirect: '/app/select' },
    { path: '/:pathMatch(.*)*', redirect: '/app/select' },
  ],
  scrollBehavior() {
    return { top: 0 }
  },
})

router.beforeEach(async (to) => {
  const { isLoggedIn, isSuperAdmin, isTeamAdmin, isFinance, refreshMe } = useAuth()

  // 登录/注册：localStorage 有缓存时先验 Session，避免 /login ↔ /app/select 死循环
  if (to.path === '/login' || to.path === '/register') {
    if (isLoggedIn.value) {
      await refreshMe()
    }
    if (isLoggedIn.value) {
      const redirect =
        typeof to.query.redirect === 'string' && to.query.redirect.startsWith('/app')
          ? to.query.redirect
          : '/app/select'
      return redirect
    }
    return true
  }

  if (!to.meta.public) {
    if (!isLoggedIn.value) {
      await refreshMe()
    }
    if (!isLoggedIn.value) {
      return { path: '/login', query: { redirect: to.fullPath } }
    }
    if (to.meta.superAdmin && !isSuperAdmin.value) {
      return '/app/tiktok/leaderboard'
    }
    if (
      to.name === 'tiktok-home' &&
      !isSuperAdmin.value &&
      !isTeamAdmin.value &&
      !isFinance.value
    ) {
      return '/app/tiktok/leaderboard'
    }
    if (
      to.meta.financeOrSuper &&
      !isSuperAdmin.value &&
      !isTeamAdmin.value &&
      !isFinance.value
    ) {
      return '/app/tiktok/profit'
    }
    if (
      to.meta.superOrFinanceOnly &&
      !isSuperAdmin.value &&
      !isFinance.value
    ) {
      return '/app/tiktok/leaderboard'
    }
    // 财务：不可访问 SKU 链接 / 消息 / 运营业绩配置
    if (isFinance.value && !isSuperAdmin.value && to.path.startsWith('/app/tiktok')) {
      if (isFinanceBlockedTiktokPath(to.path)) {
        return TIKTOK_OVERVIEW_HOME
      }
    }
  }
  return true
})
