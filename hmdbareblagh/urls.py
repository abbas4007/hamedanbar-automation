"""
URL configuration for hmdbareblagh project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from apps.secretariat import pwa_views

urlpatterns = [
    path("audit/", include("apps.auditlog.urls")),

    path('admin/', admin.site.urls),
    path('accounts/', include('apps.accounts.urls', namespace = 'accounts')),
    path("secretariat/",include("apps.secretariat.urls", namespace = "secretariat")),
    # HMB_PWA_URLS_V1
    path("", pwa_views.app_entry, name="pwa_app_entry"),
    path("service-worker.js", pwa_views.service_worker, name="pwa_service_worker"),
    path("pwa/manifest.webmanifest", pwa_views.manifest, name="pwa_manifest"),
    path("pwa/config/", pwa_views.config, name="pwa_config"),
    path("pwa/subscriptions/", pwa_views.subscribe, name="pwa_subscribe"),
    path("pwa/subscriptions/delete/", pwa_views.unsubscribe, name="pwa_unsubscribe"),

]

# Branded error pages for production (DEBUG=False).
handler403 = "hmdbareblagh.error_views.permission_denied"
handler404 = "hmdbareblagh.error_views.page_not_found"
handler500 = "hmdbareblagh.error_views.server_error"
