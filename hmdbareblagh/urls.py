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

urlpatterns = [
    path("audit/", include("apps.auditlog.urls")),

    path('admin/', admin.site.urls),
    path('accounts/', include('apps.accounts.urls', namespace = 'accounts')),
    path("secretariat/",include("apps.secretariat.urls", namespace = "secretariat")),
]

# Branded error pages for production (DEBUG=False).
handler403 = "hmdbareblagh.error_views.permission_denied"
handler404 = "hmdbareblagh.error_views.page_not_found"
handler500 = "hmdbareblagh.error_views.server_error"
