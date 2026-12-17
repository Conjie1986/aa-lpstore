from django.utils.translation import gettext_lazy as _

from allianceauth import hooks
from allianceauth.services.hooks import MenuItemHook, UrlHook

from . import urls


class LpStoreMenuItem(MenuItemHook):
    def __init__(self):
        super().__init__(_("LP Stores"), "fas fa-store fa-fw", "lpstore:index", 1100, navactive=["lpstore:"])

    def render(self, request):
        if request.user.has_perm("lpstore.basic_access"):
            return super().render(request)
        return ""


@hooks.register("menu_item_hook")
def register_menu():
    return LpStoreMenuItem()


@hooks.register("url_hook")
def register_urls():
    return UrlHook(urls, "lpstore", r"^lpstore/")
