"""Django's admin app with the Fashion Finder admin site (Pipelines and Shop health pages)."""

from django.contrib.admin.apps import AdminConfig


class FashionFinderAdminConfig(AdminConfig):
    default_site = "fashion_finder_data.catalogue.admin_site.FashionFinderAdminSite"
