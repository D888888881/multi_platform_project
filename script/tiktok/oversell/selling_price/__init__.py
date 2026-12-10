"""限价管理：飞书定价/物流同步 + 订单成交价对比。"""

__all__ = [
    "get_price_links",
    "list_board",
    "list_alerts",
    "sync_status_payload",
]


def __getattr__(name: str):
    if name in __all__:
        from . import service

        return getattr(service, name)
    raise AttributeError(name)
