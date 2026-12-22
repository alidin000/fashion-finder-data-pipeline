"""The admin site: Django's model pages plus Pipelines and Shop health.

Both extra pages go through ``AdminSite.admin_view``: only active staff users see them
(others are sent to the login page), they are never cached, and their POST forms are
CSRF-protected like every admin form.
"""

from django.contrib import admin
from django.urls import path


class FashionFinderAdminSite(admin.AdminSite):
    site_header = "Fashion Finder admin"
    site_title = "Fashion Finder admin"
    index_title = "Catalogue and crawl pipelines"
    index_template = "catalogue/admin/index.html"

    def get_urls(self):
        return [
            path("pipelines/", self.admin_view(self.pipelines_view), name="pipelines"),
            path(
                "pipelines/start/",
                self.admin_view(self.start_pipeline_view),
                name="pipelines-start",
            ),
            path("shop-health/", self.admin_view(self.shop_health_view), name="shop-health"),
            *super().get_urls(),
        ]

    def pipelines_view(self, request):
        from .admin_views import pipelines

        return pipelines(self, request)

    def start_pipeline_view(self, request):
        from .admin_views import start_pipeline

        return start_pipeline(self, request)

    def shop_health_view(self, request):
        from .admin_views import shop_health

        return shop_health(self, request)
