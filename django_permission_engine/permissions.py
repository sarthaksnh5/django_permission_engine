"""
Runtime permission resolution and DRF integration
"""
from __future__ import annotations

import logging
import re
from typing import Optional, Set, TYPE_CHECKING

from django.core.cache import cache

from .caching import user_permissions_cache_key

logger = logging.getLogger(__name__)
_KEY_PART_RE = re.compile(r'^[a-z0-9_]+$')
DEFAULT_CACHE_TIMEOUT = 3600

if TYPE_CHECKING:
    from rest_framework.permissions import BasePermission
    from rest_framework.request import Request
    from rest_framework.views import APIView


def _get_base_permission_class():
    """Lazy import of BasePermission to avoid AppRegistryNotReady"""
    try:
        from rest_framework.permissions import BasePermission
        return BasePermission
    except Exception:
        # Fallback base class if DRF not available or apps not ready
        return object


class PermissionResolver:
    """
    Resolves permissions at runtime.

    Determines if a user has permission to perform an action.
    """

    CRUD_ACTION_MAP = {
        'list': 'view',
        'retrieve': 'view',
        'create': 'create',
        'update': 'update',
        'partial_update': 'update',
        'destroy': 'delete',
    }

    def __init__(self, cache_timeout: Optional[int] = None):
        # None: read UPR_CONFIG['cache_timeout'] (default 3600s) at use time
        self._cache_timeout = cache_timeout

    @property
    def cache_timeout(self) -> int:
        if self._cache_timeout is not None:
            return self._cache_timeout
        from django.conf import settings
        config = getattr(settings, 'UPR_CONFIG', {}) or {}
        return config.get('cache_timeout', DEFAULT_CACHE_TIMEOUT)

    @cache_timeout.setter
    def cache_timeout(self, value):
        self._cache_timeout = value

    def resolve(
        self,
        user,
        viewset,
        action: str,
        http_method: str,
    ) -> bool:
        """
        Resolve if user has permission for action.

        Args:
            user: Authenticated user
            viewset: DRF ViewSet instance
            action: DRF action name
            http_method: HTTP method (GET, POST, etc.)

        Returns:
            True if user has permission, False otherwise
        """
        # Deny if not authenticated
        if not user or not user.is_authenticated:
            return False

        # Get module from viewset
        module = self.get_module(viewset)
        if not module:
            return True  # Allow if no module (skip permission checking)

        # Normalize action to capability
        capability = self.normalize_action(action, http_method)

        # Construct permission key
        permission_key = self.construct_permission_key(module, capability)

        # Check if permission exists in registry (opt-in model)
        if not self.permission_exists_in_registry(permission_key):
            return True  # Not in registry = allow (opt-in model)

        # Check permission
        return self.check_permission(user, permission_key)

    def get_module(self, viewset) -> Optional[str]:
        """Extract module from viewset"""
        # Check for module attribute
        if hasattr(viewset, 'module'):
            return viewset.module

        # Check for get_module method
        if hasattr(viewset, 'get_module'):
            return viewset.get_module()

        return None

    def normalize_action(self, action: str, http_method: str) -> str:
        """
        Normalize DRF action to capability.

        Maps standard CRUD actions to capabilities,
        custom actions are used as-is.
        """
        # Check if standard CRUD action
        if action in self.CRUD_ACTION_MAP:
            return self.CRUD_ACTION_MAP[action]

        # Custom action - use as-is
        return action

    def construct_permission_key(self, module: str, capability: str) -> str:
        """Construct permission key from module and capability"""
        return f"{module}.{capability}"

    def permission_exists_in_registry(self, permission_key: str) -> bool:
        """
        Check if permission exists in UPR registry.
        
        This implements the opt-in permission model:
        - If permission is not in registry, it's allowed (no check needed)
        - If permission is in registry, it requires user to have that permission
        
        Args:
            permission_key: Permission key to check (e.g., 'users.view')
            
        Returns:
            True if permission exists in registry, False otherwise
        """
        try:
            from .registry import get_registry
            return get_registry().has_permission_key(permission_key)
        except Exception:
            # Opt-in model: an unavailable registry means "not registered".
            logger.exception("UPR registry lookup failed for %s; allowing (opt-in)", permission_key)
            return False

    def check_permission(self, user, permission_key: str) -> bool:
        """
        Check if user has permission.

        Args:
            user: User to check
            permission_key: Permission key to check

        Returns:
            True if user has permission, False otherwise
            
        Note:
            This method assumes the permission exists in the registry.
            Use permission_exists_in_registry() first to check if permission
            should be enforced (opt-in model).
        """
        # Validate permission key format
        if not self.is_valid_permission_key(permission_key):
            return False

        # Get user permissions (cached)
        user_permissions = self.get_user_permissions(user)

        # Check if permission exists
        return permission_key in user_permissions

    def is_valid_permission_key(self, key: str) -> bool:
        """Validate permission key format"""
        if not key or '.' not in key:
            return False

        # Check format: module.capability
        parts = key.split('.')
        if len(parts) < 2:
            return False

        return all(_KEY_PART_RE.match(part) for part in parts)

    def get_user_permissions(self, user) -> Set[str]:
        """
        Get all permission keys for user (cached).

        This method should be overridden by applications
        to provide their own permission assignment logic.
        """
        cache_key = user_permissions_cache_key(user.pk)
        permissions = cache.get(cache_key)

        if permissions is None:
            permissions = self._load_user_permissions(user)
            cache.set(cache_key, permissions, timeout=self.cache_timeout)

        return permissions

    def _load_user_permissions(self, user) -> Set[str]:
        """
        Load user permissions from database.

        Union of: direct UserPermission assignments and permissions from
        all active groups the user belongs to (UserGroupMembership -> GroupPermission).
        """
        from .models import GroupPermission, UserGroupMembership, UserPermission

        keys = set(
            UserPermission.objects.filter(
                user=user, permission__is_active=True
            ).values_list('permission__key', flat=True)
        )
        group_ids = UserGroupMembership.objects.filter(
            user=user, group__is_active=True
        ).values('group_id')
        keys.update(
            GroupPermission.objects.filter(
                group_id__in=group_ids, permission__is_active=True
            ).values_list('permission__key', flat=True)
        )
        return keys


class PermissionRequired(_get_base_permission_class()):
    """
    DRF permission class that uses UPR for permission checking.

    Usage:
        class UserViewSet(viewsets.ModelViewSet):
            permission_classes = [PermissionRequired]
            module = 'users'
    """

    resolver = PermissionResolver()

    def has_permission(self, request, view) -> bool:
        """
        Check if user has permission for this view/action.
        
        If no module is assigned to the viewset, permission checking is skipped (allows access).
        """
        # Deny if not authenticated
        if not request.user or not request.user.is_authenticated:
            return False

        # Check if module is assigned
        module = self.resolver.get_module(view)
        if not module:
            # No module assigned - skip permission checking (allow access)
            return True

        # Get action
        action = self.get_action(view, request)

        # Resolve permission
        return self.resolver.resolve(
            user=request.user,
            viewset=view,
            action=action,
            http_method=request.method,
        )

    def get_action(self, view, request) -> str:
        """
        Get DRF action name from view.
        """
        # ViewSets set .action (None for unrouted methods; kept as-is)
        if hasattr(view, 'action'):
            return view.action

        # Infer from HTTP method and URL (plain APIView)
        method = request.method
        lookup = getattr(view, 'lookup_url_kwarg', None) or getattr(view, 'lookup_field', 'pk')
        view_kwargs = getattr(view, 'kwargs', None) or {}
        has_pk = 'pk' in view_kwargs or lookup in view_kwargs

        if method == 'GET':
            return 'retrieve' if has_pk else 'list'
        elif method == 'POST':
            return 'create'
        elif method in ['PUT', 'PATCH']:
            return 'update'
        elif method == 'DELETE':
            return 'destroy'

        return 'list'

    def has_object_permission(
        self,
        request,
        view,
        obj,
    ) -> bool:
        """
        Optional: Override for object-level permissions.

        By default, delegates to has_permission.
        """
        return self.has_permission(request, view)
