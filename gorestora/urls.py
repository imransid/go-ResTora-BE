# gorestora/urls.py
from django.contrib import admin
from django.urls import path, include
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularSwaggerView,
    SpectacularRedocView,
)

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/sync/", include("sync.urls")),

    # ──── API docs ────
    # Raw OpenAPI schema (YAML by default, ?format=json for JSON). This is
    # the source of truth — the two UI views below render this same data.
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    # Swagger UI — interactive "try it out" interface. Most developers will
    # land here first.
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    # ReDoc — read-focused, prettier for scanning. Same schema, different vibe.
    path(
        "api/redoc/",
        SpectacularRedocView.as_view(url_name="schema"),
        name="redoc",
    ),
]