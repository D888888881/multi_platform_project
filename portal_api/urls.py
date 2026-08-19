from django.urls import path

from . import account_views, views

urlpatterns = [
    path("health/", views.health, name="api_health"),
    # auth
    path("auth/csrf/", account_views.auth_csrf, name="auth_csrf"),
    path("auth/captcha/", account_views.auth_captcha, name="auth_captcha"),
    path("auth/send_email_code/", account_views.auth_send_email_code, name="auth_send_email_code"),
    path("auth/register/", account_views.auth_register, name="auth_register"),
    path("auth/login/", account_views.auth_login, name="auth_login"),
    path("auth/logout/", account_views.auth_logout, name="auth_logout"),
    path("auth/me/", account_views.auth_me, name="auth_me"),
    path("auth/profile/", account_views.auth_profile_update, name="auth_profile_update"),
    path("auth/pending_counts/", account_views.auth_pending_counts, name="auth_pending_counts"),
    path(
        "auth/registrations/pending/",
        account_views.auth_pending_registrations,
        name="auth_pending_registrations",
    ),
    path(
        "auth/registrations/history/",
        account_views.auth_registration_history,
        name="auth_registration_history",
    ),
    path(
        "auth/registrations/<int:user_id>/review/",
        account_views.auth_review_registration,
        name="auth_review_registration",
    ),
    path("auth/users/", account_views.auth_users_list, name="auth_users_list"),
    path(
        "auth/users/<int:user_id>/set_active/",
        account_views.auth_user_set_active,
        name="auth_user_set_active",
    ),
    path(
        "auth/users/<int:user_id>/delete/",
        account_views.auth_user_delete,
        name="auth_user_delete",
    ),
    # shop manage / bind
    path("tiktok/shops/manage/", account_views.shops_manage_list, name="shops_manage_list"),
    path(
        "tiktok/shops/update_finance/",
        account_views.shops_update_finance,
        name="shops_update_finance",
    ),
    path("tiktok/shops/bind_request/", account_views.shops_bind_request, name="shops_bind_request"),
    path(
        "tiktok/shops/bind_requests/<int:request_id>/review/",
        account_views.shops_bind_review,
        name="shops_bind_review",
    ),
    path("tiktok/shops/admin_assign/", account_views.shops_admin_assign, name="shops_admin_assign"),
    path("tiktok/shops/admin_unbind/", account_views.shops_admin_unbind, name="shops_admin_unbind"),
    path("tiktok/shops/operators/", account_views.shops_operators_list, name="shops_operators_list"),
    path("tiktok/home/stats/", account_views.home_shop_stats, name="home_shop_stats"),
    path(
        "tiktok/home/profit_detail/",
        account_views.home_profit_detail,
        name="home_profit_detail",
    ),
    path("tiktok/leaderboard/today/", account_views.leaderboard_today, name="leaderboard_today"),
    path("tiktok/shops/", views.shops_list, name="tiktok_shops"),
    path("tiktok/oversell/summary/", views.oversell_summary, name="oversell_summary"),
    path("tiktok/oversell/metrics/", views.oversell_metrics, name="oversell_metrics"),
    path(
        "tiktok/oversell/metrics/clearance/",
        views.oversell_metrics_clearance,
        name="oversell_metrics_clearance",
    ),
    path(
        "tiktok/oversell/metrics/stockout/",
        views.oversell_metrics_stockout,
        name="oversell_metrics_stockout",
    ),
    path(
        "tiktok/oversell/stockout/logs/",
        views.oversell_stockout_logs,
        name="oversell_stockout_logs",
    ),
    path(
        "tiktok/oversell/adjustment/logs/",
        views.oversell_adjustment_logs,
        name="oversell_adjustment_logs",
    ),
    path("tiktok/oversell/actions/", views.oversell_actions, name="oversell_actions"),
    path("tiktok/oversell/status/", views.oversell_status, name="oversell_status"),
    path("tiktok/oversell/job/start/", views.oversell_job_start, name="oversell_job_start"),
    path("tiktok/oversell/job/stop/", views.oversell_job_stop, name="oversell_job_stop"),
    path(
        "tiktok/oversell/stock/sync/",
        views.oversell_stock_sync,
        name="oversell_stock_sync",
    ),
    path(
        "tiktok/oversell/stock/jobs/active/",
        views.oversell_stock_job_active,
        name="oversell_stock_job_active",
    ),
    path(
        "tiktok/oversell/stock/jobs/<int:job_id>/",
        views.oversell_stock_job_detail,
        name="oversell_stock_job_detail",
    ),
    path(
        "tiktok/oversell/stock/jobs/<int:job_id>/cancel/",
        views.oversell_stock_job_cancel,
        name="oversell_stock_job_cancel",
    ),
    path("tiktok/oversell/rules/", views.oversell_rules, name="oversell_rules"),
    path(
        "tiktok/oversell/rules/update/",
        views.oversell_rules_update,
        name="oversell_rules_update",
    ),
    path(
        "tiktok/oversell/feishu-directory/",
        views.oversell_feishu_directory,
        name="oversell_feishu_directory",
    ),
    path(
        "tiktok/oversell/feishu-directory/refresh/",
        views.oversell_feishu_directory_refresh,
        name="oversell_feishu_directory_refresh",
    ),
    path("tiktok/oversell/sku-links/", views.oversell_sku_links, name="oversell_sku_links"),
    path(
        "tiktok/oversell/sku-links/detail/",
        views.oversell_sku_links_detail,
        name="oversell_sku_links_detail",
    ),
    path(
        "tiktok/oversell/sku-links/by-product/",
        views.oversell_sku_links_by_product,
        name="oversell_sku_links_by_product",
    ),
    path(
        "tiktok/oversell/sku-links/plan-preview/",
        views.oversell_sku_links_plan_preview,
        name="oversell_sku_links_plan_preview",
    ),
    path(
        "tiktok/oversell/sku-links/inventory/fetch/",
        views.oversell_sku_links_fetch_inventory,
        name="oversell_sku_links_fetch_inventory",
    ),
    path(
        "tiktok/oversell/sku-links/inventory/update/",
        views.oversell_sku_links_update_inventory,
        name="oversell_sku_links_update_inventory",
    ),
    path(
        "tiktok/oversell/sku-links/inventory/bulk-set/",
        views.oversell_sku_links_bulk_set_inventory,
        name="oversell_sku_links_bulk_set_inventory",
    ),
    path(
        "tiktok/oversell/sku-links/zero-empty/",
        views.oversell_sku_links_zero_empty,
        name="oversell_sku_links_zero_empty",
    ),
    path(
        "tiktok/oversell/sku-links/zero-one/",
        views.oversell_sku_links_zero_one,
        name="oversell_sku_links_zero_one",
    ),
    path(
        "tiktok/oversell/sku-links/zero-jobs/active/",
        views.oversell_bulk_zero_job_active,
        name="oversell_bulk_zero_job_active",
    ),
    path(
        "tiktok/oversell/sku-links/zero-jobs/<int:job_id>/",
        views.oversell_bulk_zero_job_detail,
        name="oversell_bulk_zero_job_detail",
    ),
    path("tiktok/profit/summary/", views.profit_summary, name="profit_summary"),
    path("tiktok/profit/orders/", views.profit_orders, name="profit_orders"),
    path("tiktok/profit/recompute/", views.profit_recompute, name="profit_recompute"),
    path(
        "tiktok/profit/jobs/active/",
        views.profit_job_active,
        name="profit_job_active",
    ),
    path(
        "tiktok/profit/jobs/<int:job_id>/",
        views.profit_job_detail,
        name="profit_job_detail",
    ),
    path(
        "tiktok/profit/jobs/<int:job_id>/cancel/",
        views.profit_job_cancel,
        name="profit_job_cancel",
    ),
    path("tiktok/profit/formula/", views.profit_formula, name="profit_formula"),
    path(
        "tiktok/profit/formula/update/",
        views.profit_formula_update,
        name="profit_formula_update",
    ),
    path(
        "tiktok/profit/formula/refresh-exchange-rate/",
        views.profit_formula_refresh_exchange_rate,
        name="profit_formula_refresh_exchange_rate",
    ),
    path("tiktok/profit/costs/", views.profit_cost_list, name="profit_cost_list"),
    path(
        "tiktok/profit/costs/upsert/",
        views.profit_cost_upsert,
        name="profit_cost_upsert",
    ),
    path(
        "tiktok/profit/costs/import/",
        views.profit_cost_import,
        name="profit_cost_import",
    ),
    path(
        "tiktok/profit/sku-info/image/<int:item_id>/",
        views.profit_sku_info_image,
        name="profit_sku_info_image",
    ),
    path(
        "tiktok/profit/refund-rates/",
        views.profit_refund_rates,
        name="profit_refund_rates",
    ),
    path(
        "tiktok/profit/refund-rates/mutate/",
        views.profit_refund_rates_mutate,
        name="profit_refund_rates_mutate",
    ),
    path(
        "tiktok/profit/refund-rates/import/",
        views.profit_refund_rates_import,
        name="profit_refund_rates_import",
    ),
    path("tiktok/profit/products/", views.profit_product_list, name="profit_product_list"),
    path(
        "tiktok/profit/products/upsert/",
        views.profit_product_upsert,
        name="profit_product_upsert",
    ),
    path(
        "tiktok/profit/products/sync/",
        views.profit_product_sync,
        name="profit_product_sync",
    ),
    path("tiktok/profit/runs/", views.profit_runs, name="profit_runs"),
    path(
        "tiktok/profit/runs/export_batch/",
        views.profit_runs_export_batch,
        name="profit_runs_export_batch",
    ),
    path(
        "tiktok/profit/runs/export_merge/",
        views.profit_runs_export_merge,
        name="profit_runs_export_merge",
    ),
    path(
        "tiktok/profit/runs/<int:run_id>/",
        views.profit_run_detail,
        name="profit_run_detail",
    ),
    path(
        "tiktok/profit/runs/<int:run_id>/export/",
        views.profit_run_export,
        name="profit_run_export",
    ),
    path("tiktok/messages/", views.messages_list, name="messages_list"),
    path(
        "tiktok/messages/unread_count/",
        views.messages_unread_count,
        name="messages_unread_count",
    ),
    path(
        "tiktok/messages/<int:message_id>/read/",
        views.messages_mark_read,
        name="messages_mark_read",
    ),
    path(
        "tiktok/messages/<int:message_id>/execute/",
        views.messages_execute,
        name="messages_execute",
    ),
    path(
        "tiktok/messages/adjust-jobs/<int:job_id>/",
        views.inventory_adjust_job_detail,
        name="inventory_adjust_job_detail",
    ),
    path(
        "tiktok/messages/<int:message_id>/dismiss/",
        views.messages_dismiss,
        name="messages_dismiss",
    ),
    path(
        "tiktok/messages/<int:message_id>/refresh/",
        views.messages_refresh,
        name="messages_refresh",
    ),
    path("tiktok/sku-alias/groups/", views.sku_alias_groups, name="sku_alias_groups"),
    path(
        "tiktok/sku-alias/groups/upsert/",
        views.sku_alias_group_upsert,
        name="sku_alias_group_upsert",
    ),
    path(
        "tiktok/sku-alias/groups/delete/",
        views.sku_alias_group_delete,
        name="sku_alias_group_delete",
    ),
    path(
        "tiktok/sku-alias/import/",
        views.sku_alias_import,
        name="sku_alias_import",
    ),
    path(
        "tiktok/sku-alias/naming-rules/",
        views.sku_naming_rules,
        name="sku_naming_rules",
    ),
    path(
        "tiktok/sku-alias/naming-rules/upsert/",
        views.sku_naming_rule_upsert,
        name="sku_naming_rule_upsert",
    ),
    path(
        "tiktok/sku-alias/naming-parse/",
        views.sku_naming_parse,
        name="sku_naming_parse",
    ),
]
