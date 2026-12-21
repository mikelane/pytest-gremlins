"""URL routes of the shop pages."""

from django.urls import path
from myapp import views

urlpatterns = [
    path('products/', views.product_list, name='product-list'),
    path('products/<int:pk>/', views.product_detail, name='product-detail'),
    path('checkout/', views.checkout, name='checkout'),
]
