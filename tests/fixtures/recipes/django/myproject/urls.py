"""URL routes of the cookbook recipe project."""

from django.urls import (
    include,
    path,
)
from myapp.api import ProductViewSet
from rest_framework.routers import DefaultRouter

api = DefaultRouter()
api.register('products', ProductViewSet, basename='api-product')

urlpatterns = [
    path('', include('myapp.urls')),
    path('api/', include(api.urls)),
]
