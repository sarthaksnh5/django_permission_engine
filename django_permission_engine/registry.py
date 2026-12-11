"""
Permission Registry Engine

Handles registration and synchronization of permissions.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, Iterable, List, Optional, Set

from django.core.exceptions import ValidationError
from django.db import transaction

logger = logging.getLogger(__name__)

MODULE_NAME_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)*$")
CAPABILITY_NAME_RE = re.compile(r"^[a-z0-9_]+$")

# UPR_CONFIG keys consumed by PermissionRegistry. Other UPR_CONFIG keys
# (can_manage_permissions, grantable_permissions, autodiscover, ...) are read
# by the parts of the library that use them.
REGISTRY_SETTINGS = ("validate_on_startup", "strict_mode", "auto_sync", "orphan_action")
ORPHAN_ACTIONS = ("warn", "error", "delete")


class PermissionDefinition:
    """Represents a permission definition"""

    def __init__(
        self,
        key: str,
        module: str,
        capability: str,
        label: str,
        description: str = "",
        type: str = "action",  # "crud" or "action"
        deprecated: bool = False,
    ):
        self.key = key
        self.module = module
        self.capability = capability
        self.label = label
        self.description = description
        self.type = type
        self.deprecated = deprecated

    def to_dict(self) -> Dict:
        """Convert to dictionary"""
        return {
            "key": self.key,
            "module": self.module,
            "capability": self.capability,
            "label": self.label,
            "description": self.description,
            "type": self.type,
            "deprecated": self.deprecated,
        }


class ModuleDefinition:
    """Represents a module definition"""

    def __init__(
        self,
        name: str,
        crud: List[str],
        actions: List[str],
        label: Optional[str] = None,
        description: Optional[str] = None,
        action_meta: Optional[Dict[str, Dict]] = None,
    ):
        self.name = name
        self.crud = crud
        self.actions = actions
        self.label = label or name.title()
        self.description = description or ""
        self.action_meta = action_meta or {}


def _unique(items: Iterable[str]) -> List[str]:
    """De-duplicate while keeping declaration order."""
    seen = set()
    result = []
    for item in items:
        if item not in seen:
            seen.add(item)
            result.append(item)
    return result


class PermissionRegistry:
    """
    Permission Registry

    Manages permission definitions and synchronizes with database.
    """

    STANDARD_CRUD = ["view", "create", "update", "delete"]

    def __init__(
        self,
        validate_on_startup: bool = True,
        strict_mode: bool = True,
        auto_sync: bool = False,
        orphan_action: str = "warn",  # "warn", "error", or "delete"
    ):
        if orphan_action not in ORPHAN_ACTIONS:
            raise ValueError(
                f"orphan_action must be one of {ORPHAN_ACTIONS}, got {orphan_action!r}"
            )
        self.validate_on_startup = validate_on_startup
        self.strict_mode = strict_mode
        self.auto_sync = auto_sync
        self.orphan_action = orphan_action

        self._modules: Dict[str, ModuleDefinition] = {}
        self._permissions: Dict[str, PermissionDefinition] = {}
        self._registered_viewsets: List = []

    # ------------------------------------------------------------------ #
    # Registration
    # ------------------------------------------------------------------ #

    def reset(self):
        """Forget every registered module and permission (mainly for tests)."""
        self._modules.clear()
        self._permissions.clear()
        self._registered_viewsets.clear()

    def register_module(
        self,
        module_name: str,
        crud: Optional[List[str]] = None,
        actions: Optional[List[str]] = None,
        label: Optional[str] = None,
        description: Optional[str] = None,
        action_meta: Optional[Dict[str, Dict]] = None,
    ):
        """
        Register a module with its permissions.

        action_meta optionally maps an action name to
        {"label": ..., "description": ..., "deprecated": bool}.
        """
        if module_name in self._modules:
            raise ValueError(f"Module '{module_name}' is already registered")

        if not module_name or not MODULE_NAME_RE.match(module_name):
            raise ValidationError(
                f"Invalid module name {module_name!r}: use lowercase letters, "
                "digits and underscores, with dots between levels (e.g. 'users' "
                "or 'breakdown.visit')"
            )

        crud = _unique(crud or [])
        actions = _unique(actions or [])
        for name in crud + actions:
            if not isinstance(name, str) or not CAPABILITY_NAME_RE.match(name):
                raise ValidationError(
                    f"Invalid capability {name!r} in module {module_name!r}: use "
                    "lowercase letters, digits and underscores only"
                )

        module_def = ModuleDefinition(
            name=module_name,
            crud=crud,
            actions=actions,
            label=label,
            description=description,
            action_meta=action_meta,
        )

        # Validate everything before mutating the registry
        permissions = self._generate_module_permissions(module_def)
        clashes = [p.key for p in permissions if p.key in self._permissions]
        if clashes:
            raise ValueError(f"Permission keys already registered: {clashes}")

        self._modules[module_name] = module_def
        for perm_def in permissions:
            self._permissions[perm_def.key] = perm_def

    def _generate_module_permissions(self, module_def: ModuleDefinition) -> List[PermissionDefinition]:
        """Build the permission definitions of a module."""
        permissions = []
        for capability in module_def.crud:
            if capability not in self.STANDARD_CRUD:
                raise ValidationError(
                    f"Invalid CRUD capability: {capability}. "
                    f"Valid options: {self.STANDARD_CRUD}"
                )
            permissions.append(
                PermissionDefinition(
                    key=f"{module_def.name}.{capability}",
                    module=module_def.name,
                    capability=capability,
                    label=self._generate_crud_label(capability, module_def),
                    type="crud",
                )
            )

        for action_name in module_def.actions:
            meta = module_def.action_meta.get(action_name, {})
            permissions.append(
                PermissionDefinition(
                    key=f"{module_def.name}.{action_name}",
                    module=module_def.name,
                    capability=action_name,
                    label=meta.get("label") or self._generate_action_label(action_name, module_def),
                    description=meta.get("description") or "",
                    type="action",
                    deprecated=bool(meta.get("deprecated", False)),
                )
            )
        return permissions

    # Labels keep the 0.1.x format so an upgrade does not rewrite every
    # stored label on the next sync.
    def _generate_crud_label(self, capability: str, module) -> str:
        """Generate label for CRUD permission"""
        name = module.name if isinstance(module, ModuleDefinition) else str(module)
        return f"{capability.title()} {name.title()}"

    def _generate_action_label(self, action: str, module) -> str:
        """Generate label for action permission"""
        name = module.name if isinstance(module, ModuleDefinition) else str(module)
        label = action.replace("_", " ").title()
        return f"{label} {name.title()}"

    # ------------------------------------------------------------------ #
    # Queries
    # ------------------------------------------------------------------ #

    def get_all_permissions(self) -> Dict[str, PermissionDefinition]:
        """Get all registered permissions"""
        return self._permissions.copy()

    def get_all_permission_keys(self) -> Set[str]:
        """Get all permission keys"""
        return set(self._permissions.keys())

    def has_permission_key(self, key: str) -> bool:
        """True if this key is defined in code."""
        return key in self._permissions

    def get_permission(self, key: str) -> Optional[PermissionDefinition]:
        return self._permissions.get(key)

    def get_module(self, name: str) -> Optional[ModuleDefinition]:
        return self._modules.get(name)

    def get_all_modules(self) -> Dict[str, ModuleDefinition]:
        return self._modules.copy()

    def get_module_permissions(self, module: str) -> List[PermissionDefinition]:
        """Get permissions for a module"""
        return [perm for perm in self._permissions.values() if perm.module == module]

    def validate(self) -> List[str]:
        """Validate registry consistency"""
        errors = []
        for key, perm_def in self._permissions.items():
            if "." not in key:
                errors.append(f"Invalid permission key format: {key}")
            if key != f"{perm_def.module}.{perm_def.capability}":
                errors.append(
                    f"Permission key '{key}' does not match "
                    f"module.capability '{perm_def.module}.{perm_def.capability}'"
                )
            if not CAPABILITY_NAME_RE.match(perm_def.capability):
                errors.append(f"Invalid capability in key: {key}")
        return errors

    # ------------------------------------------------------------------ #
    # Database sync
    # ------------------------------------------------------------------ #

    @transaction.atomic
    def sync(self, dry_run: bool = False, allow_empty: bool = False) -> Dict:
        """
        Synchronize permissions with database.

        Refuses to run with an empty registry while the database holds
        permissions (that usually means no upr_config module was imported and
        every permission would be treated as orphaned). Pass allow_empty=True
        to override.
        """
        from .models import Permission

        definitions = self.get_all_permissions()
        db_permissions = {p.key: p for p in Permission.objects.all()}

        if not definitions and db_permissions and not allow_empty:
            raise ValidationError(
                "The permission registry is empty but the database has "
                f"{len(db_permissions)} permissions. No upr_config module seems to "
                "have been imported; refusing to sync. Use allow_empty=True "
                "(upr_sync --allow-empty) if this is really intended."
            )

        plan = self._plan_sync(definitions, db_permissions)
        if dry_run:
            return plan

        result = self._execute_sync(plan)

        from .caching import invalidate_catalog
        invalidate_catalog()
        return result

    def _plan_sync(self, definitions: Dict[str, PermissionDefinition], db_permissions: Dict) -> Dict:
        """Plan synchronization changes"""
        plan = {"create": [], "update": [], "orphaned": []}

        for key, definition in definitions.items():
            if key not in db_permissions:
                plan["create"].append(definition)
            elif self._metadata_changed(db_permissions[key], definition):
                plan["update"].append(definition)

        for key, permission in db_permissions.items():
            if key not in definitions:
                plan["orphaned"].append(permission)

        return plan

    def _metadata_changed(self, existing, definition: PermissionDefinition) -> bool:
        """Check if permission metadata changed"""
        return (
            existing.label != definition.label
            or existing.description != definition.description
            or existing.is_active is False
            or existing.is_deprecated != definition.deprecated
        )

    def _execute_sync(self, plan: Dict) -> Dict:
        """Execute synchronization plan"""
        from .caching import invalidate_permission_holders
        from .models import Permission

        created, updated, orphaned = [], [], []

        if plan["orphaned"] and self.orphan_action == "error":
            raise ValidationError(
                "Orphaned permissions found: "
                + ", ".join(sorted(p.key for p in plan["orphaned"]))
            )

        for definition in plan["create"]:
            permission = Permission.objects.create(
                key=definition.key,
                module=definition.module,
                capability=definition.capability,
                label=definition.label,
                description=definition.description,
                is_active=True,
                is_deprecated=definition.deprecated,
            )
            created.append(permission.key)

        update_keys = [d.key for d in plan["update"]]
        for definition in plan["update"]:
            Permission.objects.filter(key=definition.key).update(
                label=definition.label,
                description=definition.description,
                is_active=True,
                is_deprecated=definition.deprecated,
            )
            updated.append(definition.key)
        if update_keys:
            # queryset.update() sends no signals; a reactivated permission must
            # reach its holders' caches.
            invalidate_permission_holders(
                Permission.objects.filter(key__in=update_keys).values_list("pk", flat=True)
            )

        for permission in plan["orphaned"]:
            if self.orphan_action == "delete":
                permission.delete()  # cascades; per-row signals clear caches
            orphaned.append(permission.key)

        return {"created": created, "updated": updated, "orphaned": orphaned}


# Global registry instance
_default_registry = None


def _registry_kwargs(config) -> Dict:
    return {k: config[k] for k in REGISTRY_SETTINGS if k in config}


def get_registry() -> PermissionRegistry:
    """Get or create default registry instance"""
    global _default_registry

    if _default_registry is None:
        from django.conf import settings
        config = getattr(settings, "UPR_CONFIG", {}) or {}
        _default_registry = PermissionRegistry(**_registry_kwargs(config))

    return _default_registry


# Create default registry instance
registry = get_registry()


# Decorator functions for declarative permission definitions

def module(
    name: str,
    label: Optional[str] = None,
    description: Optional[str] = None,
):
    """
    Decorator to register a module class as a permission module.

    Usage:
        @module('users')
        class UsersModule:
            crud = ['view', 'create', 'update', 'delete']
            actions = ['reset_password']
    """
    def decorator(cls):
        registry = get_registry()

        crud = list(getattr(cls, "crud", []) or [])
        actions = list(getattr(cls, "actions", []) or [])
        action_meta: Dict[str, Dict] = {}

        # Collect actions from methods decorated with @action
        for attr_name in sorted(vars(cls)):
            attr = getattr(cls, attr_name)
            if hasattr(attr, "_upr_action_name"):
                action_name = attr._upr_action_name
                actions.append(action_name)
                action_meta[action_name] = {
                    "label": attr._upr_action_label,
                    "description": attr._upr_action_description,
                    "deprecated": attr._upr_action_deprecated,
                }

        registry.register_module(
            module_name=name,
            crud=crud,
            actions=_unique(actions),
            label=label or getattr(cls, "label", None),
            description=description or getattr(cls, "description", None),
            action_meta=action_meta,
        )

        cls._upr_module_name = name
        cls._upr_registry = registry
        return cls

    return decorator


def action(
    name: str,
    label: Optional[str] = None,
    description: Optional[str] = None,
    deprecated: bool = False,
):
    """
    Decorator to register a custom action permission.

    Usage:
        @module('users')
        class UsersModule:
            crud = ['view']

            @action('reset_password', label='Reset Password')
            def reset_password(self):
                pass
    """
    def decorator(func):
        func._upr_action_name = name
        func._upr_action_label = label
        func._upr_action_description = description
        func._upr_action_deprecated = deprecated
        return func

    return decorator
