from django.contrib import admin

from . import models as m

# admin 未装入 INSTALLED_APPS 时此处仅作占位，后续可启用。
__all__ = ["m"]
