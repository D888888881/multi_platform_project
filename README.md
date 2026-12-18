# multi_platform_project

TikTok MX 卖家运营门户：订单同步、毛利核算、海外仓真库存与防超卖、限价管理、价格调整、多产品映射。

后端为 Django + MySQL + Celery（Redis 作为 broker），前端为 Vue 3 + TypeScript + Vite。

> 项目交接细节（定时任务清单、外部系统、已知问题）见 [PROJECT_HANDOVER.md](PROJECT_HANDOVER.md)。

---

## 目录结构

| 路径 | 说明 |
|---|---|
| `multi_platform_project/` | Django 配置：`settings.py`、`urls.py`、`celery_queues.py` |
| `oversell_app/` | 数据模型 `models.py`、迁移、Celery 任务 `tasks.py` |
| `portal_api/` | 门户 REST 接口（`views.py`、`selling_price_views.py`、`order_views.py`、`price_adjust_views.py` 等） |
| `accounts/` | 用户、角色（超管 / 财务 / 团队管理员 / 运营）、店铺绑定 |
| `script/tiktok/` | 外部 API 客户端与业务引擎（TikTok、蓝舸、领星、芯宏） |
| `script/tiktok/oversell/` | 防超卖、SKU 链接、多产品映射同步、限价管理、订单门户 |
| `script/tiktok/profit/` | 毛利核算、仓库归属、产品信息 |
| `script/tiktok/pricing/` | 价格调整执行 |
| `frontend/` | 前端门户，页面在 `src/pages/tiktok/`，接口封装在 `src/api/client.ts` |
| `scripts/` | Celery 启动与队列校验脚本 |
| `media/` | 运行时文件：产品图、财务导出（默认不入库，见下文） |

---

## 环境要求

- Python 3.12
- Node.js 18+（前端）
- MySQL 8.x
- Redis（Celery broker / result backend）。注意：若 Redis 版本 < 6.0，需保持 `redis>=4.5.2,<5`

---

## 后端安装与启动

```powershell
# 1. 创建虚拟环境并安装依赖
python -m venv .venv
.\.venv\Scripts\activate
pip install -r requirements-portal.txt

# 2. 配置环境变量（见下方"环境变量"），然后执行迁移
python manage.py migrate

# 3. 创建超级管理员（按需）
python manage.py bootstrap_superadmin

# 4. 启动开发服务器
python manage.py runserver
```

### Celery Worker 与 Beat

定时任务（飞书同步、商品链接同步、毛利、防超卖巡检等）由 `django-celery-beat` 从数据库读取，**Beat 与 Worker 都需要运行**。

```powershell
# Windows
.\scripts\start_celery.ps1

# Linux
./scripts/start_celery_linux.sh
```

修改定时任务或队列相关代码后，需要重启 Worker 和 Beat。可用下面的脚本检查队列与 Redis 路由：

```powershell
python scripts/verify_celery_queues.py
python scripts/verify_celery_redis_routing.py
```

---

## 前端安装与启动

```powershell
cd frontend
npm install

# 开发模式
npm run dev

# 构建（会先运行 vue-tsc 类型检查）
npm run build
```

> 当前 `npm run build` 的 TypeScript 检查有历史遗留报错（`TikTokOverview.vue`、`SellingPrice.vue`），需要清理后才能通过。

---

## 环境变量

以下变量在 `multi_platform_project/settings.py` 中读取，未设置时使用代码里的默认值。**敏感值请通过环境变量或本地配置提供，不要提交到仓库。**

| 变量 | 说明 |
|---|---|
| `DB_HOST` / `DB_PORT` / `DB_NAME` / `DB_USER` / `DB_PASSWORD` | MySQL 连接（也兼容 `MYSQL_DATABASE` / `MYSQL_USER` / `MYSQL_PASSWORD`） |
| `CELERY_BROKER_URL` | 默认 `redis://127.0.0.1:6379/0` |
| `CELERY_RESULT_BACKEND` | Celery 结果存储，默认使用 Redis 的 `/1` 库 |
| `ALLOWED_HOSTS_EXTRA` | 额外允许的 Host，逗号分隔 |
| `CORS_EXTRA_ORIGINS` | 额外允许的跨域来源，逗号分隔 |
| `EMAIL_HOST` / `EMAIL_PORT` / `EMAIL_HOST_USER` / `EMAIL_HOST_PASSWORD` | 邮件发送（验证码、通知） |
| `EMAIL_USE_SSL` / `EMAIL_USE_TLS` / `DEFAULT_FROM_EMAIL` | 邮件发送方式与发件人 |
| `SELLING_PRICE_ARRIVAL_ALERT_DAYS` | 到货提醒天数，默认 14 |
| `SELLING_PRICE_UPDATE_ALERT_DAYS` | 限价更新提醒天数，默认 7 |

---

## 外部系统与凭据

| 系统 | 接入方式 | 凭据位置 |
|---|---|---|
| TikTok Open API | 多店铺 token，HMAC 签名，自动刷新 | `Shop` 表与 `script/tiktok/tiktok_open_api_config.py` |
| 蓝舸海外仓 | Open API，`POST /api/login` 换取 `X-Token` | `script/tiktok/file/密钥.txt`（模板见 `密钥.example.txt`） |
| 领星海外仓 | Open API，4 个独立账号 | `script/tiktok/lingxing_open_api.py` 相关配置 |
| 芯宏海外仓 | Open API，Client Credentials 换 token | `script/tiktok/xinhong_open_api.py` 相关配置 |
| 飞书表格 | Tenant Access Token | `script/tiktok/oversell/selling_price/config.py` |

凭据文件不应新增到仓库。`.gitignore` 已忽略 `.env*` 和 `密钥.txt`，但**已经被跟踪的密钥文件需要单独处理**（见下方"注意事项"）。

---

## 定时任务概览

| 任务 | 时间（北京时间） | 说明 |
|---|---|---|
| `oversell-loop` | 每 8 分钟 | 防超卖巡检 |
| `warehouse-product-sync` | 每 4 小时 `:20` | 蓝舸 / 领星 / 芯宏商品主档 |
| `sku-alias-feishu-sync` | 每天 `00:00` | 飞书多产品映射覆盖同步 |
| `selling-price-feishu-sync` | 每天 `00:00` | 飞书限价表与物流表同步 |
| `product-catalog-incremental` | 每 6 小时 `:40` | TikTok 商品链接增量同步 |
| `product-catalog-full` | 每周日 `00:00` | TikTok 商品链接全量同步 |
| `profit-daily-exchange-rate` | 每天 `00:30`（墨西哥城） | 汇率 |
| `profit-daily-trend` | 每天 `01:10`（墨西哥城） | 每日毛利趋势 |

完整说明见 [PROJECT_HANDOVER.md](PROJECT_HANDOVER.md#5-celery-beat-定时任务清单)。

---

## 常用运维命令

```powershell
# 手动重算防超卖指标（约 6 分钟）
cd script/tiktok
python -m oversell.runner metrics

# 产品图回退（如发现错图，把链接图回退为旧图）
python script/tiktok/oversell/sku_image_sync.py rollback
```

---

## 仓库与数据约定

- 代码主仓库：`https://github.com/D888888881/multi_platform_project.git`
- 总项目仓库：`https://github.com/afs3310-dev-org/all-projects.git`（子目录 `multi_platform_project/`）
- **不入库的内容**：`__pycache__/`、`.venv/`、`node_modules/`、`logs/`、临时暂存图 `media/sku_image_staging/`、中间数据 `script/tiktok/oversell/data/` 下的候选与对比文件
- **默认不入库的媒体**：`media/sku_info_images/`（产品图）、`media/finance_settlement/`（财务导出）。部署时需单独拷贝这些目录

---

## 注意事项

1. **仓库中仍有已跟踪的密钥文件**：`script/tiktok/file/密钥.txt`、`script/tiktok/tiktok_open_api_config.py`、`script/tiktok/xinhong_test_credentials.py`。这些文件仍在仓库历史中，建议轮换对应密钥，并从仓库移除。
2. **`settings.py` 中的邮箱密码默认值**：`EMAIL_HOST_PASSWORD` 在代码里有默认值，应改为只从环境变量读取，并轮换该密码。
3. **防超卖默认 `DRY_RUN=True`**：默认只告警，不自动修改线上虚拟库存。切换为真执行前需确认白名单与告警链路。
4. **刘林二号仓仓库费**：目前按与刘林相同的 `10 MXN × 汇率` 计算，调整见 `script/tiktok/tk_profit_calc.py` 中的 `LIULIN_OP_FEE_MXN`。
5. **映射以飞书为准**：多产品映射每天 00:00 会被飞书表覆盖，页面上的手工修改会被覆盖。
