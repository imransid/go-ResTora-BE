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

    # Sync API — POST /api/sync/batch — terminals push their orders here
    path("api/sync/", include("sync.urls")),

    # Tenants — admin pages for issuing tokens + locking terminals,
    # plus GET /api/terminal/status/ for the POS boot-time lock check.
    path("", include("tenants.urls")),

    # ──── API docs ────
    # Raw OpenAPI schema (YAML by default, ?format=json for JSON). Source of
    # truth — the two UI views below just render this.
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    # Swagger UI — interactive "try it out".
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="schema"),
        name="swagger-ui",
    ),
    # ReDoc — prettier read-only view of the same schema.
    path(
        "api/redoc/",
        SpectacularRedocView.as_view(url_name="schema"),
        name="redoc",
    ),
]
