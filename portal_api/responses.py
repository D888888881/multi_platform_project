"""统一 JSON 响应形状。"""

from __future__ import annotations

from typing import Any

from django.http import JsonResponse


def ok(data: Any = None, *, status: int = 200) -> JsonResponse:
    return JsonResponse({"ok": True, "data": data}, status=status, json_dumps_params={"ensure_ascii": False})


def fail(message: str, *, status: int = 400, data: Any = None) -> JsonResponse:
    payload: dict[str, Any] = {"ok": False, "error": message}
    if data is not None:
        payload["data"] = data
    return JsonResponse(
        payload,
        status=status,
        json_dumps_params={"ensure_ascii": False},
    )


class ApiError(Exception):
    def __init__(self, message: str, status: int = 400):
        self.message = message
        self.status = status
        super().__init__(message)
