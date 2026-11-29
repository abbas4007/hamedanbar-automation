from django.urls import include, path

urlpatterns = [
    path("secretariat/", include("apps.secretariat.urls")),
]
