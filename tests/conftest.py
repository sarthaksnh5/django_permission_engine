"""
Pytest configuration and fixtures
"""
import pytest
from django.contrib.auth import get_user_model
from django_permission_engine.models import Permission, UserPermission

User = get_user_model()


@pytest.fixture
def user():
    """Create a test user"""
    return User.objects.create_user(
        username='testuser',
        email='test@example.com',
        password='testpass123'
    )


@pytest.fixture
def admin_user():
    """Create an admin user"""
    return User.objects.create_superuser(
        username='admin',
        email='admin@example.com',
        password='adminpass123'
    )


@pytest.fixture
def permission():
    """Create a test permission"""
    return Permission.objects.create(
        key='users.view',
        module='users',
        capability='view',
        label='View Users',
    )


@pytest.fixture
def user_with_permission(user, permission):
    """Create user with permission"""
    UserPermission.objects.create(user=user, permission=permission)
    return user


@pytest.fixture(autouse=True)
def _clean_registry_and_cache():
    """Every test starts with an empty registry and an empty cache."""
    from django.core.cache import cache
    from django_permission_engine import get_registry
    get_registry().reset()
    cache.clear()
    yield
    get_registry().reset()
    cache.clear()


@pytest.fixture
def registry():
    """The global registry (emptied before each test)"""
    from django_permission_engine import get_registry
    return get_registry()
