# 项目交接表：`multi_platform_project`（TikTok MX 卖家运营自动化平台）

> 交接日期：2026-12-18

---

## 1. 基本信息

| 项目 | 说明 |
|---|---|
| **项目名称** | `multi_platform_project`（TikTok MX 卖家运营门户） |
| **本地工作区** | `e:\py_projiect\multi_platform_project` |
| **主仓库（总仓）** | `https://github.com/afs3310-dev-org/all-projects.git`（子目录 `multi_platform_project/`，分支 `main`，最新提交 `86851406`） |
| **技术栈** | 后端：Python 3.12 + Django + MySQL + Celery + Redis + `django-celery-beat`；前端：Vue 3 + TypeScript + Vite |
| **核心业务** | TikTok MX 多店铺订单同步、毛利核算、三方海外仓真库存与出库匹配、防超卖监控、限价管理、价格调整、多产品映射 |

---

## 2. 目录结构速览

| 目录 / 文件 | 职责 |
|---|---|
| `multi_platform_project/` | Django 项目配置（`settings.py`、`urls.py`、`celery_queues.py`） |
| `oversell_app/` | 核心数据模型（`models.py`）、数据库迁移（至 `0065_cost_image_source`）、Celery 任务（`tasks.py`） |
| `portal_api/` | 门户 REST API 视图（`views.py`、`tianyan_views.py`、`order_views.py`、`selling_price_views.py`、`price_adjust_views.py`、`account_views.py`） |
| `accounts/` | 用户体系、角色权限（超管 / 财务 / 团队管理员 / 运营）、店铺绑定 |
| `script/tiktok/` | 外部 API 客户端与业务引擎：TikTok Open API、蓝舸 Open API、领星 Open API、芯宏 Open API |
| `script/tiktok/oversell/` | 防超卖引擎、链接落库、多产品映射飞书同步（`sku_alias_sync.py`）、限价管理（`selling_price/`）、订单门户（`order_portal/`）、产品图刷新（`sku_image_sync.py`） |
| `script/tiktok/profit/` | 毛利核算、出库归属、成本/产品信息导入、仓库商品主档同步（`product_catalog.py`） |
| `script/tiktok/pricing/` | 价格调整执行器、规则配置、手动调价 |
| `frontend/` | Vue 3 前端门户（`src/pages/tiktok/` 为各业务页面，`src/api/client.ts` 为接口封装） |
| `scripts/` | Celery 启动与队列校验脚本（`start_celery.ps1`、`start_celery_linux.sh`） |
| `media/` | 产品图（`sku_info_images/`）与财务结算导出文件 |

---

## 3. 核心业务模块清单

| 模块 | 前端页面 | 后端入口 | 数据来源 / 核心规则 |
|---|---|---|---|
| **总览大盘** | `TikTokOverview.vue` | `portal_api/tianyan_views.py` | 供应链指标、链路风险、今日待办（红色跳动火苗 `FireBadge.vue`） |
| **防超卖看板** | `Oversell.vue` | `portal_api/views.py`（`oversell_*`） | 真库存只认海外仓，按多产品共同体汇总；加权日销 `V = 0.5*d3 + 0.3*d7 + 0.2*d14`；默认 `DRY_RUN=True` |
| **SKU 链接详情** | `SkuLinks.vue` | `script/tiktok/oversell/sku_links.py` | `ShopListingSku` 全量链接落库，支持查/改线上虚拟库存、断货调零 |
| **毛利明细 & 仓库归属** | `Profit.vue` | `script/tiktok/profit/sync.py`、`tk_profit_calc.py` | 蓝舸 / 领星（4账号：刘林、刘林二号仓、孙总、美妆2号仓）/ 芯宏（美妆3号仓）；按真实出库账号归类仓库与计费（刘林与刘林二号仓按 10 MXN×汇率，孙总 15 MXN×汇率，美妆2/3号仓按固定人民币阶梯） |
| **产品信息 / 成本配置** | `ProfitConfig.vue` | `script/tiktok/profit/sku_info_catalog.py` | 产品图支持点击放大；图片已通过商品链接刷新（1625 个 SKU），旧图备份在 `image_prev_file`，Excel 重导不会覆盖链接图/手工图 |
| **限价管理** | `SellingPrice.vue` | `portal_api/selling_price_views.py`、`oversell/selling_price/` | 飞书限价表 + 物流表每日 00:00 同步，支持手动「同步飞书」；含近 7 天限价更新提醒与近 14 天到货提醒 |
| **订单信息** | `OrderList.vue` | `portal_api/order_views.py`、`oversell/order_portal/` | 订单列表、SKU 对比、限价校验 |
| **价格调整** | `PriceAdjust.vue` | `portal_api/price_adjust_views.py`、`script/tiktok/pricing/` | 现价缓存（`ListingPriceCache`）、批量预览与调价执行 |
| **映射和规则** | `MappingRules.vue` | `script/tiktok/oversell/sku_alias_sync.py` | 以飞书表（多平台SKU / TK平台SKU / 新供应商SKU）为准每日 00:00 覆盖同步；保留 30 天变更记录；未读时展示跳动火苗与侧边栏红点，点击弹窗全局标已读 |

---

## 4. 外部接口与凭据管理（交接重点）

> 凭据均**不入库 git**，需通过安全渠道单独交接：

| 外部系统 | 接入方式 | 凭据存放位置 / 注意事项 |
|---|---|---|
| **TikTok Open API** | 多店铺 token（HMAC 签名、自动刷新） | 数据库 `Shop` 表 + `script/tiktok/tiktok_open_api_config.py` |
| **蓝舸海外仓 Open API** | `POST /api/login` 获取 `X-Token` | 密钥文件 `script/tiktok/file/密钥.txt`（已弃用网页 Cookie） |
| **领星海外仓 Open API** | 4 个独立账号（刘林 / 刘林二号仓 / 孙总 / 美妆2号仓） | `script/tiktok/lingxing_open_api.py` 对应配置 |
| **芯宏海外仓 Open API** | Client Credentials 自动换 token（库存、出库、商品主档均已走 Open API） | `script/tiktok/xinhong_open_api.py` 对应配置（已弃用网页 OMS JWT） |
| **飞书表格 / 通知** | Tenant Access Token | `script/tiktok/oversell/selling_price/config.py`、飞书通知配置 |
| **MySQL / Redis** | Django `DATABASES` & Celery Broker | `multi_platform_project/settings.py` / 环境变量（注意：若 Redis < 6.0，需保持 `redis>=4.5.2,<5`） |

---

## 5. Celery Beat 定时任务清单

| 任务名 | 状态 | Celery Task | 队列 | 调度周期（时区） | 用途 |
|---|---|---|---|---|---|
| `oversell-loop` | 启用 | `oversell.run_once` | `oversell.loop` | 每 8 分钟 | 防超卖巡检主循环 |
| `warehouse-product-sync` | 启用 | `oversell.sync_warehouse_products` | `oversell.heavy` | 每 4 小时 `:20`（北京时间） | 同步蓝舸 / 领星 / 芯宏商品主档 |
| `sku-alias-feishu-sync` | 启用 | `oversell.sync_sku_alias_feishu` | `oversell.heavy` | 每天 `00:00`（北京时间） | 飞书表覆盖多产品映射 + 写变更日志 |
| `selling-price-feishu-sync` | 启用 | `oversell.selling_price_sync` | `oversell.heavy` | 每天 `00:00`（北京时间） | 飞书限价表 + 物流表同步 |
| `product-catalog-incremental` | 启用 | `oversell.sync_product_catalog_incremental` | `oversell.heavy` | 每 6 小时 `:40`（北京时间） | TikTok 商品链接增量同步 |
| `product-catalog-full` | 启用 | `oversell.sync_product_catalog_full` | `oversell.heavy` | 每周日 `00:00`（北京时间） | TikTok 商品链接全量同步 |
| `profit-daily-exchange-rate` | 启用 | `profit.refresh_exchange_rate` | `oversell.profit` | 每天 `00:30`（墨西哥城） | 刷新汇率 |
| `profit-daily-trend` | 启用 | `profit.run_daily_trend` | `oversell.profit` | 每天 `01:10`（墨西哥城） | 每日毛利趋势汇总 |
| `profit-loop` | 停用 | `profit.run_recent` | `oversell.profit` | 每 30 分钟 | 近期毛利循环（按需开启） |

---

## 6. 日常运维与部署命令

| 操作 | 命令 |
|---|---|
| **数据库迁移** | `.\.venv\Scripts\python.exe manage.py migrate` |
| **启动后端（开发）** | `.\.venv\Scripts\python.exe manage.py runserver` |
| **启动 Celery Worker & Beat** | Windows：`.\scripts\start_celery.ps1`；Linux：`./scripts/start_celery_linux.sh` |
| **前端构建** | `cd frontend && npm run build`（或开发模式 `npm run dev`） |
| **手动重算防超卖指标** | `cd script/tiktok && python -m oversell.runner metrics` |
| **产品图回退（如发现错图）** | `python script/tiktok/oversell/sku_image_sync.py rollback` |

---

## 7. 已知问题与待跟进事项

1. **前端 `npm run build` 历史 TS 报错**：`TikTokOverview.vue`（4 处）和 `SellingPrice.vue`（第 306 行 `valueFormatter` 参数隐式 `any`）存在原有 TypeScript 类型报错，需清理后再走严格 `vue-tsc -b` 构建。
2. **产品图定时刷新**：目前 `sku_image_sync.py` 是一次性脚本；有 759 个无在售链接的 SKU 仍保留旧图（其中 18 个近 90 天有出单），后续可按需接入定时任务或人工补图。
3. **刘林二号仓仓库费**：当前暂按与刘林相同的 `10 MXN × 汇率` 计算，若后续账单价格有变动，在 `script/tiktok/tk_profit_calc.py` 调整 `LIULIN_OP_FEE_MXN` 即可。
4. **防超卖自动调零**：线上目前默认 `DRY_RUN=True`（仅告警不自动改虚拟库存），切换真执行前需先确认白名单与企微/飞书告警链路。

---

## 8. 交接确认栏

| 交接项 | 移交人 | 接收人 | 状态 | 备注 |
|---|---|---|---|---|
| 代码仓库权限（GitHub `all-projects`） | | | ☐ 待确认 | |
| 服务器 / 数据库 / Redis 访问权限 | | | ☐ 待确认 | |
| 外部 API 密钥（TikTok / 蓝舸 / 领星 / 芯宏 / 飞书） | | | ☐ 待确认 | |
| 线上服务重启与日志排查演示 | | | ☐ 待确认 | |
