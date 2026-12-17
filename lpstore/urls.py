from django.urls import path

from . import views

app_name = "lpstore"

urlpatterns = [
    path("", views.index, name="index"),
    path("stores/", views.stores, name="stores"),
    path("offer/<int:offer_pk>/", views.offer_detail, name="offer"),
]
