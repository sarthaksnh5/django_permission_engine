"""
Permission Catalog API views
"""
import copy
from typing import Dict, List, Optional, Set

from django.core.cache import cache
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated


class PermissionCatalogViewSet(viewsets.ViewSet):
    """
    Permission Catalog API

    Provides hierarchical permission catalog for frontend consumption.

    Endpoints:
    - GET /api/permissions/catalog/ - Full catalog
    - GET /api/permissions/catalog/{module}/ - Module-specific catalog

    Query Parameters:
    - module: Filter by module name
    - type: Filter by type ('crud' or 'action')
    - active_only: Return only active permissions (true/false)
    - search: Search in keys, labels, descriptions
    - allowed_keys: Comma-separated permission keys; narrows the catalog further.
      It is intersected with get_allowed_permission_keys(), never a replacement.
    """
    permission_classes = [IsAuthenticated]  # Or IsAdminUser for stricter access

    def get_allowed_permission_keys(self, request) -> Optional[Set[str]]:
        """
        Return the set of permission keys the current user is allowed to see in the catalog.

        Override this in a subclass to restrict the catalog (e.g. to permissions
        assigned to the current user, so they can only assign those to their reports).
        Base implementation returns None (no restriction; full catalog).

        Returns:
            None: No filter; catalog shows all permissions.
            set of str: Only these permission keys are included (per module).
                An empty set means "show nothing" (it is not the same as None).
        """
        return None

    def _resolve_allowed_keys(self, request) -> Optional[Set[str]]:
        """
        Combine the server-side restriction with the optional ?allowed_keys=
        query parameter. The parameter can only narrow the server-side set,
        never widen it.
        """
        server_keys = self.get_allowed_permission_keys(request)
        if server_keys is not None:
            server_keys = set(server_keys)
        raw = request.query_params.get('allowed_keys')
        if raw is None:
            return server_keys
        client_keys = {k.strip() for k in raw.split(',') if k.strip()}
        if server_keys is None:
            return client_keys
        return server_keys & client_keys

    @staticmethod
    def _filter_tree(module_dict: Dict, predicate) -> bool:
        """Filter permissions in a module subtree in place; return True if anything is left."""
        module_dict['permissions'] = [
            p for p in module_dict.get('permissions', []) if predicate(p)
        ]
        module_dict['submodules'] = [
            sm for sm in module_dict.get('submodules', [])
            if PermissionCatalogViewSet._filter_tree(sm, predicate)
        ]
        return bool(module_dict['permissions'] or module_dict['submodules'])

    def _filter_catalog(self, catalog: Dict, predicate) -> None:
        catalog['modules'] = [
            m for m in catalog.get('modules', []) if self._filter_tree(m, predicate)
        ]

    def _apply_allowed_keys_to_module(self, module_dict: Dict, allowed_keys: Set[str]) -> None:
        """Filter a module (and its submodules) to only permissions in allowed_keys."""
        self._filter_tree(module_dict, lambda p: p.get('key') in allowed_keys)

    def _apply_allowed_keys_to_catalog(self, catalog: Dict, allowed_keys: Set[str]) -> None:
        """Filter catalog so each module only contains permissions in allowed_keys."""
        self._filter_catalog(catalog, lambda p: p.get('key') in allowed_keys)

    @staticmethod
    def _find_module(modules: List[Dict], key: str) -> Optional[Dict]:
        for m in modules:
            if m['key'] == key:
                return m
            found = PermissionCatalogViewSet._find_module(m.get('submodules', []), key)
            if found:
                return found
        return None

    @action(detail=False, methods=['get'])
    def catalog(self, request, *args, **kwargs):
        """
        Get full permission catalog.

        Returns hierarchical structure organized by modules.
        """
        module_filter = request.query_params.get('module')
        type_filter = request.query_params.get('type')  # 'crud' or 'action'
        active_only = request.query_params.get('active_only', 'false').lower() == 'true'
        search = request.query_params.get('search')
        allowed_keys = self._resolve_allowed_keys(request)

        # Copy so filters never mutate the cached catalog
        catalog = copy.deepcopy(self._build_catalog())

        if module_filter:
            found = self._find_module(catalog['modules'], module_filter)
            catalog['modules'] = [found] if found else []

        if type_filter:
            self._filter_catalog(catalog, lambda p: p['type'] == type_filter)

        if active_only:
            self._filter_catalog(catalog, lambda p: p['is_active'] and not p['is_deprecated'])

        if search:
            needle = search.lower()
            self._filter_catalog(catalog, lambda p: (
                needle in p['key'].lower()
                or needle in p['label'].lower()
                or needle in (p.get('description') or '').lower()
            ))

        if allowed_keys is not None:
            self._apply_allowed_keys_to_catalog(catalog, allowed_keys)

        return Response(catalog)

    @action(detail=False, methods=['get'], url_path=r'catalog/(?P<module>[^/]+)')
    def module_catalog(self, request, module=None, *args, **kwargs):
        """
        Get catalog for specific module.

        Args:
            module: Module name (e.g., 'users', 'breakdown.visit')
        """
        module_data = self._get_module_data(module)
        if not module_data:
            return Response({'error': f'Module not found: {module}'}, status=404)
        allowed_keys = self._resolve_allowed_keys(request)
        if allowed_keys is not None:
            module_data = copy.deepcopy(module_data)
            self._apply_allowed_keys_to_module(module_data, allowed_keys)
            if not module_data.get('permissions') and not module_data.get('submodules'):
                return Response({'error': f'Module not found: {module}'}, status=404)
        return Response(module_data)

    # ------------------------------------------------------------------ #
    # Catalog building
    # ------------------------------------------------------------------ #

    def get_catalog_cache_key(self) -> Optional[str]:
        """
        Cache key for this viewset's catalog. Each subclass gets its own key,
        so a subclass that narrows _get_modules() never leaks into another.
        Return None to disable caching (e.g. when _get_modules() depends on the request).
        """
        from .caching import get_catalog_version
        cls = type(self)
        return f'permission_catalog:{cls.__module__}.{cls.__qualname__}:v{get_catalog_version()}'

    def _build_catalog(self) -> Dict:
        """Build full permission catalog"""
        from .models import Permission

        cache_key = self.get_catalog_cache_key()
        catalog = cache.get(cache_key) if cache_key else None

        if catalog is None:
            modules = list(self._get_modules())
            self._prefetch_permissions(modules)
            try:
                module_set = set(modules)
                top_level = [m for m in modules if self._nearest_parent(m, module_set) is None]
                catalog = {
                    'modules': [self._serialize_module(m) for m in top_level],
                    'total_permissions': Permission.objects.count(),
                    'total_modules': len(modules),
                }
            finally:
                self._prefetched = None
            if cache_key:
                cache.set(cache_key, catalog, timeout=3600)

        return catalog

    def _prefetch_permissions(self, modules: List[str]) -> None:
        """Load every permission of these modules in one query."""
        from .models import Permission
        grouped: Dict[str, List] = {m: [] for m in modules}
        for perm in Permission.objects.filter(module__in=modules).order_by('module', 'capability'):
            grouped.setdefault(perm.module, []).append(perm)
        self._prefetched = grouped

    def _permissions_for(self, module_key: str):
        from .models import Permission
        prefetched = getattr(self, '_prefetched', None)
        if prefetched is not None and module_key in prefetched:
            return prefetched[module_key]
        return Permission.objects.filter(module=module_key).order_by('capability')

    @staticmethod
    def _nearest_parent(module_key: str, module_set: Set[str]) -> Optional[str]:
        """Closest dotted ancestor of module_key that is itself a module."""
        parts = module_key.split('.')
        for i in range(len(parts) - 1, 0, -1):
            candidate = '.'.join(parts[:i])
            if candidate in module_set:
                return candidate
        return None

    def _get_modules(self) -> List[str]:
        """Get list of all modules"""
        from .models import Permission
        return list(
            Permission.objects
            .values_list('module', flat=True)
            .distinct()
            .order_by('module')
        )

    def _serialize_module(self, module_key: str) -> Dict:
        """Serialize module with its permissions"""
        permissions = self._permissions_for(module_key)
        submodules = self._get_submodules(module_key)

        return {
            'key': module_key,
            'label': self._get_module_label(module_key),
            'description': self._get_module_description(module_key),
            'permissions': [self._serialize_permission(p) for p in permissions],
            'submodules': [self._serialize_module(sm) for sm in submodules],
        }

    def _get_submodules(self, parent_module: str) -> List[str]:
        """Direct child modules of a parent module (nearest dotted ancestor is the parent)."""
        prefetched = getattr(self, '_prefetched', None)
        if prefetched is not None:
            candidates = list(prefetched)
        else:
            from .models import Permission
            candidates = list(
                Permission.objects
                .filter(module__startswith=f"{parent_module}.")
                .values_list('module', flat=True)
                .distinct()
            )
        candidate_set = set(candidates) | {parent_module}
        return sorted(
            m for m in set(candidates)
            if m.startswith(f"{parent_module}.")
            and self._nearest_parent(m, candidate_set) == parent_module
        )

    def _serialize_permission(self, permission) -> Dict:
        """Serialize permission object"""
        return {
            'key': permission.key,
            'module': permission.module,
            'capability': permission.capability,
            'label': permission.label,
            'description': permission.description,
            'type': self._get_permission_type(permission.capability, permission.key),
            'is_active': permission.is_active,
            'is_deprecated': permission.is_deprecated,
        }

    def _get_permission_type(self, capability: str, key: Optional[str] = None) -> str:
        """Permission type from the registry, falling back to the capability name."""
        if key:
            try:
                from .registry import get_registry
                definition = get_registry().get_permission(key)
                if definition is not None:
                    return definition.type
            except Exception:
                pass
        crud_capabilities = ['view', 'create', 'update', 'delete']
        return 'crud' if capability in crud_capabilities else 'action'

    def _get_module_label(self, module_key: str) -> str:
        """Get module label (from registry or generate)"""
        try:
            from .registry import get_registry
            module_def = get_registry().get_module(module_key)
            if module_def is not None:
                return module_def.label
        except Exception:
            pass
        return module_key.replace('_', ' ').title()

    def _get_module_description(self, module_key: str) -> str:
        """Get module description (from registry)"""
        try:
            from .registry import get_registry
            module_def = get_registry().get_module(module_key)
            if module_def is not None:
                return module_def.description
        except Exception:
            pass
        return ''

    def _get_module_data(self, module_key: str) -> Optional[Dict]:
        """Get data for specific module"""
        from .models import Permission
        if not Permission.objects.filter(module=module_key).exists():
            return None
        return self._serialize_module(module_key)


# Re-export all ViewSets so: from django_permission_engine.views import *
from .permission_management import UserPermissionManagementViewSet
from .group_management import GroupManagementViewSet

__all__ = [
    'PermissionCatalogViewSet',
    'UserPermissionManagementViewSet',
    'GroupManagementViewSet',
]
