from django.contrib import admin
from django.urls import path

from fashion_finder_data.api import ingest, views
from fashion_finder_data.catalogue import admin_api
from fashion_finder_data.practice.web import practice_image

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/health", views.health),
    path("api/v1/events", views.event),
    path("api/v1/search", views.search),
    path("api/v1/shops", views.shops),
    path("api/v1/all-deals", views.all_deals_view),
    path("api/v1/offers/<int:offer_id>", views.offer),
    path("api/v1/offers/<int:offer_id>/recheck", views.recheck_offer),
    path("api/v1/search/image", views.search_image),
    path("api/v1/search/look", views.search_look),
    path("api/v1/demo/images/<str:sku>", views.demo_image),
    # Token-authenticated ingest for refresh runners; 503 unless the token is configured.
    path("api/v1/ingest/due", ingest.due),
    path("api/v1/ingest/known", ingest.known),
    path("api/v1/ingest/offers", ingest.offers),
    path("api/v1/ingest/photos", ingest.photos),
    path("api/v1/ingest/image-index", ingest.image_index),
    path("api/v1/ingest/shop-checks", ingest.shop_checks),
    path("api/v1/ingest/snapshot", ingest.snapshot),
    path("api/v1/practice/images/<path:name>", practice_image),
    # The web app's admin (/admin on the web origin): staff session, CSRF on every POST.
    path("api/v1/admin/session", admin_api.session),
    path("api/v1/admin/login", admin_api.login_view),
    path("api/v1/admin/logout", admin_api.logout_view),
    path("api/v1/admin/overview", admin_api.overview),
    path("api/v1/admin/shops", admin_api.shops),
    path("api/v1/admin/pipelines/<str:pipeline>/start", admin_api.start),
]
