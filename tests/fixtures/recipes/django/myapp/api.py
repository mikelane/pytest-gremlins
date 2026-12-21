"""The /api/products/ endpoint."""

from myapp.models import Product
from rest_framework import (
    permissions,
    serializers,
    viewsets,
)


class ProductSerializer(serializers.ModelSerializer):
    """Reads and writes products."""

    class Meta:
        model = Product
        fields = ('id', 'name', 'price')


class ProductViewSet(viewsets.ModelViewSet):
    """Anyone may read products; only signed-in users may change them."""

    queryset = Product.objects.order_by('id')
    serializer_class = ProductSerializer
    permission_classes = (permissions.IsAuthenticatedOrReadOnly,)
