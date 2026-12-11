"""
Find API actions that have a UPR module but no registered permission.

Under the opt-in model such actions are allowed for any authenticated user.
That is intended for actions you chose not to protect, but it also hides
typos (a misspelled module or action name silently disables the check).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterator, List, Optional

from django.urls import URLPattern, URLResolver, get_resolver

from .permissions import PermissionRequired, PermissionResolver

# Routed actions that are never permission-checked by design.
IGNORED_ACTIONS = frozenset({"metadata"})

_METHOD_TO_APIVIEW_ACTION = {
    "get": "list",
    "post": "create",
    "put": "update",
    "patch": "partial_update",
    "delete": "destroy",
}


@dataclass(frozen=True)
class UnregisteredAction:
    view: str
    route: str
    module: str
    action: str
    permission_key: str
    module_registered: bool


def _walk(patterns, prefix="") -> Iterator[tuple]:
    for p in patterns:
        if isinstance(p, URLResolver):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
        elif isinstance(p, URLPattern):
            yield prefix + str(p.pattern), p.callback


def _uses_upr(view_cls) -> bool:
    for perm in getattr(view_cls, "permission_classes", None) or []:
        if isinstance(perm, type) and issubclass(perm, PermissionRequired):
            return True
    return False


def _static_module(view_cls) -> Optional[str]:
    value = getattr(view_cls, "module", None)
    return value if isinstance(value, str) and value else None


def find_unregistered_actions(urlconf=None) -> List[UnregisteredAction]:
    """
    Walk the URLconf and list (view, action) pairs whose view uses
    PermissionRequired (or a subclass) and sets a string ``module``, but whose
    permission key is not in the registry.

    Views that compute their module in get_module() are skipped (it needs an
    instance and a request).
    """
    from .registry import get_registry

    registry = get_registry()
    resolver = PermissionResolver()
    known_modules = set(registry.get_all_modules())
    results = {}

    for route, callback in _walk(get_resolver(urlconf).url_patterns):
        view_cls = getattr(callback, "cls", None)
        if view_cls is None or not _uses_upr(view_cls):
            continue
        module_name = _static_module(view_cls)
        if not module_name:
            continue

        actions = getattr(callback, "actions", None)  # ViewSet routes
        if actions:
            action_names = set(actions.values())
        else:  # plain APIView: infer like PermissionRequired.get_action()
            action_names = {
                _METHOD_TO_APIVIEW_ACTION[m]
                for m in _METHOD_TO_APIVIEW_ACTION
                if hasattr(view_cls, m)
            }

        for action_name in sorted(action_names - IGNORED_ACTIONS):
            capability = resolver.normalize_action(action_name, "")
            key = resolver.construct_permission_key(module_name, capability)
            if registry.has_permission_key(key):
                continue
            view_label = f"{view_cls.__module__}.{view_cls.__qualname__}"
            results.setdefault(
                (view_label, key),
                UnregisteredAction(
                    view=view_label,
                    route=route,
                    module=module_name,
                    action=action_name,
                    permission_key=key,
                    module_registered=module_name in known_modules,
                ),
            )

    return sorted(results.values(), key=lambda r: (r.view, r.permission_key))
