from django.urls import path

from apps.shop import views

app_name = "shop"

urlpatterns = [
    path("gym/shop/", views.shop, name="home"),
    path("gym/shop/sell/", views.sell, name="sell"),
    path("gym/shop/products/", views.product_save, name="product_save"),
    path("gym/shop/products/<uuid:public_id>/photo.jpg", views.picture, name="picture"),
    path("gym/shop/products/<uuid:public_id>/stock/", views.stock, name="stock"),
    path("gym/shop/sales/<uuid:public_id>/reverse/", views.reverse, name="reverse"),
]
