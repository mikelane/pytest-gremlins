# Django Projects

Configure pytest-gremlins for Django projects with models, views, and Django-specific settings.

## Goal

Run mutation testing on Django applications, handling Django's unique patterns like ORM models,
class-based views, and settings configuration.

## Prerequisites

- Django project with pytest-django configured
- Existing test suite using pytest
- pytest-gremlins installed
- A `manage.py` next to `pyproject.toml`. pytest-django uses it to find your project, and the gremlin runs rely on that
  to import `myproject.settings_test`
- `djangorestframework`, only for the [Django REST Framework](#django-rest-framework) section

## Project Structure

This recipe assumes a typical Django structure:

```text
myproject/
├── myproject/
│   ├── __init__.py
│   ├── settings.py
│   ├── urls.py
│   └── wsgi.py
├── myapp/
│   ├── __init__.py
│   ├── admin.py
│   ├── apps.py
│   ├── models.py
│   ├── views.py
│   ├── urls.py
│   ├── forms.py
│   ├── services.py
│   └── migrations/
├── tests/
│   ├── conftest.py
│   ├── test_models.py
│   ├── test_views.py
│   └── test_services.py
├── manage.py
└── pyproject.toml
```

## Steps

1. Install dependencies
2. Configure pytest-django and pytest-gremlins
3. Set up Django test settings
4. Run mutation testing

## Configuration

### Install Dependencies

```bash
pip install pytest-gremlins pytest-django
```

Or with uv:

```bash
uv add pytest-gremlins pytest-django
```

### pyproject.toml

Create or update `pyproject.toml`:

<!-- recipe: django file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"
dependencies = [
    "django>=4.2",
]

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-django>=4.5.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "myproject.settings_test"
python_files = ["test_*.py"]
python_classes = ["Test*"]
python_functions = ["test_*"]
addopts = "-ra --strict-markers"

[tool.pytest-gremlins]
# Only mutate application code, not Django config
paths = [
    "myapp",
]

# Django-specific exclusions
exclude = [
    # Never mutate migrations
    "**/migrations/*",

    # Admin is often boilerplate
    "**/admin.py",

    # App config is boilerplate
    "**/apps.py",

    # URL routing is declarative
    "**/urls.py",

    # Cache and generated files
    "**/__pycache__/*",
]
```

### Django Test Settings

Create `myproject/settings_test.py`:

<!-- recipe: django file myproject/settings_test.py -->
```python
"""Django settings for testing with pytest-gremlins."""

from myproject.settings import *  # noqa: F401, F403

# Use in-memory SQLite for fast tests
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': ':memory:',
    }
}

# Disable password hashing for faster tests
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.MD5PasswordHasher',
]

# Use fast email backend
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'

# Disable caching
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.dummy.DummyCache',
    }
}

# Disable debug toolbar if installed
DEBUG_TOOLBAR_CONFIG = {
    'SHOW_TOOLBAR_CALLBACK': lambda request: False,
}
```

### pytest conftest.py

Create `tests/conftest.py`. Do not override pytest-django's `django_db_setup` fixture. It creates the test database
and runs your migrations, so an override with an empty body leaves every `django_db` test with "no such table".
The settings above already select in-memory SQLite, which is what pytest-django uses by default.

<!-- recipe: django file tests/conftest.py -->
```python
"""Pytest configuration for Django mutation testing."""

import logging

import pytest

# Silence logging during tests. Django's own LOGGING setting cannot do this: an empty
# dict leaves its default handlers in place.
logging.disable(logging.CRITICAL)


@pytest.fixture
def authenticated_client(django_user_model, client):
    """Create an authenticated test client."""
    user = django_user_model.objects.create_user(
        username='testuser',
        email='test@example.com',
        password='testpass123',
    )
    client.force_login(user)
    return client
```

### Example: Models

The model tests below run against these models. `Product.save` rejects negative prices, which is what
`test_negative_price_is_rejected` checks. This is `myapp/models.py`:

<!-- recipe: django file myapp/models.py -->
```python
"""Models for the cookbook example."""

from decimal import Decimal

from django.db import models


class Product(models.Model):
    """A product with a price."""

    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2)

    def save(self, *args, **kwargs):
        """Reject negative prices before saving."""
        if Decimal(self.price) < 0:
            raise ValueError('Price must not be negative')
        super().save(*args, **kwargs)

    def discounted_price(self, discount_percent):
        """Return the price after a percentage discount."""
        return self.price * (100 - discount_percent) / 100


class Order(models.Model):
    """An order made of line items."""

    def add_item(self, product_name, price, quantity):
        """Add a line item to the order."""
        return self.items.create(product_name=product_name, price=price, quantity=quantity)

    @property
    def total(self):
        """Return the sum of all line items."""
        return sum((item.price * item.quantity for item in self.items.all()), Decimal('0.00'))

    @property
    def is_empty(self):
        """Return True when the order has no items."""
        return not self.items.exists()


class OrderItem(models.Model):
    """One line of an order."""

    order = models.ForeignKey(Order, related_name='items', on_delete=models.CASCADE)
    product_name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=8, decimal_places=2)
    quantity = models.PositiveIntegerField()
```

### Example: Model Tests

Create `tests/test_models.py`:

<!-- recipe: django file tests/test_models.py -->
```python
"""Tests for Django models - designed for mutation testing."""

import pytest
from decimal import Decimal
from myapp.models import Product, Order


@pytest.mark.django_db
class TestProductModel:
    """Tests for Product model."""

    def test_negative_price_is_rejected(self):
        """Product rejects negative prices."""
        with pytest.raises(ValueError, match='Price must not be negative'):
            Product.objects.create(name='Test', price=Decimal('-10.00'))

    def test_discounted_price_applies_percentage(self):
        """Discounted price calculates correctly."""
        product = Product(name='Test', price=Decimal('100.00'))

        result = product.discounted_price(discount_percent=20)

        assert result == Decimal('80.00')

    def test_discounted_price_zero_discount_returns_original(self):
        """Zero discount returns original price."""
        product = Product(name='Test', price=Decimal('100.00'))

        result = product.discounted_price(discount_percent=0)

        assert result == Decimal('100.00')

    def test_discounted_price_hundred_percent_returns_zero(self):
        """100% discount returns zero."""
        product = Product(name='Test', price=Decimal('100.00'))

        result = product.discounted_price(discount_percent=100)

        assert result == Decimal('0.00')


@pytest.mark.django_db
class TestOrderModel:
    """Tests for Order model."""

    def test_total_sums_line_items(self):
        """Order total equals sum of line items."""
        order = Order.objects.create()
        order.add_item(product_name='A', price=Decimal('10.00'), quantity=2)
        order.add_item(product_name='B', price=Decimal('5.00'), quantity=1)

        assert order.total == Decimal('25.00')

    def test_empty_order_total_is_zero(self):
        """Empty order has zero total."""
        order = Order.objects.create()

        assert order.total == Decimal('0.00')

    def test_is_empty_true_for_new_order(self):
        """New order is empty."""
        order = Order.objects.create()

        assert order.is_empty is True

    def test_is_empty_false_after_adding_item(self):
        """Order with items is not empty."""
        order = Order.objects.create()
        order.add_item(product_name='A', price=Decimal('10.00'), quantity=1)

        assert order.is_empty is False
```

### Example: View Tests

Create `tests/test_views.py`:

<!-- recipe: django file tests/test_views.py -->
```python
"""Tests for Django views - designed for mutation testing."""

import pytest
from django.urls import reverse


@pytest.mark.django_db
class TestProductListView:
    """Tests for product list view."""

    def test_returns_200_for_anonymous_user(self, client):
        """Product list is publicly accessible."""
        url = reverse('product-list')

        response = client.get(url)

        assert response.status_code == 200

    def test_context_contains_products(self, client):
        """Product list includes products in context."""
        # Create test data
        from myapp.models import Product
        Product.objects.create(name='Test Product', price='9.99')

        url = reverse('product-list')
        response = client.get(url)

        assert 'products' in response.context
        assert len(response.context['products']) == 1

    def test_empty_list_when_no_products(self, client):
        """Empty list returned when no products exist."""
        url = reverse('product-list')

        response = client.get(url)

        assert list(response.context['products']) == []


@pytest.mark.django_db
class TestProductDetailView:
    """Tests for product detail view."""

    def test_returns_404_for_nonexistent_product(self, client):
        """404 returned for missing product."""
        url = reverse('product-detail', kwargs={'pk': 99999})

        response = client.get(url)

        assert response.status_code == 404

    def test_returns_product_data(self, client):
        """Product detail includes product data."""
        from myapp.models import Product
        product = Product.objects.create(name='Test', price='19.99')

        url = reverse('product-detail', kwargs={'pk': product.pk})
        response = client.get(url)

        assert response.status_code == 200
        assert response.context['product'].name == 'Test'


@pytest.mark.django_db
class TestCheckoutView:
    """Tests for checkout view requiring authentication."""

    def test_redirects_anonymous_user(self, client):
        """Anonymous users redirected to login."""
        url = reverse('checkout')

        response = client.get(url)

        assert response.status_code == 302
        assert '/login/' in response.url

    def test_authenticated_user_can_access(self, authenticated_client):
        """Authenticated users can access checkout."""
        url = reverse('checkout')

        response = authenticated_client.get(url)

        assert response.status_code == 200
```

## Verification

1. Verify pytest-django works:

   <!-- recipe: django run -->
   ```bash
   pytest tests/ -v
   ```

2. Run mutation testing:

   <!-- recipe: django run -->
   ```bash
   pytest --gremlins
   ```

   On the models and tests above (the project also has the views and API from this page), the run ends like this:

   <!-- recipe: django output -->
   ```text
   Zapped: 13 gremlins (81%)
   Survived: 3 gremlins (19%)

   Mutation score: 81.2%

   Top surviving gremlins:
     /path/to/myproject/myapp/models.py:16 < to <=              (comparison)
     /path/to/myproject/myapp/models.py:16 boundary shift +/-1  (boundary)
     /path/to/myproject/myapp/models.py:16 boundary shift +/-1  (boundary)
   ```

   Line 16 is `if Decimal(self.price) < 0` in `Product.save`. The only negative price tested is `-10.00`, and zero
   is never tested, so shifting the boundary goes unnoticed. Add two tests to `TestProductModel`:

   <!-- recipe: django append tests/test_models.py -->
   ```python
       def test_zero_price_is_allowed(self):
           """A price of zero saves."""
           product = Product.objects.create(name='Free', price=Decimal('0.00'))

           assert Product.objects.get(pk=product.pk).price == Decimal('0.00')

       def test_smallest_negative_price_is_rejected(self):
           """A price just below zero is rejected."""
           with pytest.raises(ValueError, match='Price must not be negative'):
               Product.objects.create(name='Test', price=Decimal('-0.01'))
   ```

   With them, the same run reports:

   <!-- recipe: django output rerun -->
   ```text
   Zapped: 16 gremlins (100%)
   ```

3. Generate HTML report:

   <!-- recipe: django run -->
   ```bash
   pytest --gremlins --gremlin-report=html
   ```

4. Check surviving gremlins for test gaps. The console report lists the top survivors, and the HTML report
   lands in `coverage/gremlins/`. See [Reports](../guide/reports.md) for how to read both.

## Troubleshooting

### No module named 'myproject.settings' error

Ensure the Django settings module is correctly configured:

```toml
# pyproject.toml
[tool.pytest.ini_options]
DJANGO_SETTINGS_MODULE = "myproject.settings_test"
```

And verify the settings file exists and is importable:

<!-- recipe: django run -->
```bash
python -c "import myproject.settings_test"
```

### Database errors during mutation testing

Mutation testing runs your tests many times. pytest-django rolls back each test's changes, so tests that use
`@pytest.mark.django_db` start from a clean database every time. If a test fails only under `--gremlins`, check
whether it commits outside the test transaction (for example with `transaction.on_commit` hooks or code that
opens its own connection). Mark such a test as transactional, and pytest-django flushes the tables afterwards:

```python
@pytest.mark.django_db(transaction=True)
def test_something():
    ...
```

### Mutations in migrations causing failures

Ensure migrations are excluded:

```toml
[tool.pytest-gremlins]
exclude = [
    "**/migrations/*",
    "**/migrations/**",
]
```

### Slow mutation testing

Django tests with database access are slow. Speed up with:

1. Use in-memory SQLite (shown in settings_test.py above)

2. Skip migrations when creating the test database. pytest-django builds the tables straight from your models:

   <!-- recipe: django run -->
   ```bash
   pytest --gremlins --nomigrations
   ```

3. Run subset of operators first:

   <!-- recipe: django run -->
   ```bash
   pytest --gremlins --gremlin-operators=comparison,boolean
   ```

## Django REST Framework

For DRF projects, install `djangorestframework` and add two fixtures to `tests/conftest.py`:

<!-- recipe: django append tests/conftest.py -->
```python
# tests/conftest.py (additions)
@pytest.fixture
def api_client():
    """Create a Django REST framework API client."""
    from rest_framework.test import APIClient

    return APIClient()


@pytest.fixture
def authenticated_api_client(api_client, django_user_model):
    """Create an API client signed in as a test user."""
    user = django_user_model.objects.create_user(username='apiuser', password='testpass123')
    api_client.force_authenticate(user=user)
    return api_client
```

The 401 in the second test needs `BasicAuthentication` or `TokenAuthentication` first in
`DEFAULT_AUTHENTICATION_CLASSES`. With only `SessionAuthentication`, DRF answers 403 instead. The tests below use them
against a `ModelViewSet` for `Product` that allows reads for everyone and writes only for
signed-in users (`IsAuthenticatedOrReadOnly`), mounted at `/api/products/`:

<!-- recipe: django file tests/test_api.py -->
```python
# tests/test_api.py
"""Tests for DRF API endpoints."""

import pytest
from rest_framework import status


@pytest.mark.django_db
class TestProductAPI:
    """Tests for Product API."""

    def test_list_returns_all_products(self, api_client):
        """GET /api/products/ returns all products."""
        from myapp.models import Product
        Product.objects.create(name='A', price='10.00')
        Product.objects.create(name='B', price='20.00')

        response = api_client.get('/api/products/')

        assert response.status_code == status.HTTP_200_OK
        assert len(response.data) == 2

    def test_create_requires_authentication(self, api_client):
        """POST /api/products/ requires auth."""
        response = api_client.post('/api/products/', {'name': 'New', 'price': '5.00'})

        assert response.status_code == status.HTTP_401_UNAUTHORIZED

    def test_create_with_invalid_price_returns_400(self, authenticated_api_client):
        """Invalid price returns 400."""
        response = authenticated_api_client.post(
            '/api/products/',
            {'name': 'Test', 'price': 'invalid'}
        )

        assert response.status_code == status.HTTP_400_BAD_REQUEST
        assert 'price' in response.data
```

Run them:

<!-- recipe: django run -->
```bash
pytest tests/test_api.py
```

<!-- cspell:ignore nomigrations apiuser -->
