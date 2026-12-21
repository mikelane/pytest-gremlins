"""Product pages and checkout."""

from django.contrib.auth.decorators import login_required
from django.http import (
    HttpRequest,
    HttpResponse,
)
from django.shortcuts import (
    get_object_or_404,
    render,
)
from myapp.models import Product


def product_list(request: HttpRequest) -> HttpResponse:
    """List every product."""
    return render(request, 'myapp/product_list.html', {'products': Product.objects.order_by('id')})


def product_detail(request: HttpRequest, pk: int) -> HttpResponse:
    """Show one product, or 404."""
    return render(request, 'myapp/product_detail.html', {'product': get_object_or_404(Product, pk=pk)})


@login_required
def checkout(request: HttpRequest) -> HttpResponse:
    """The checkout page, for signed-in users only."""
    return render(request, 'myapp/checkout.html')
