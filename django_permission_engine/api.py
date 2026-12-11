"""
Public Python API for checking and changing permissions.

Use these instead of querying UserPermission directly: they include group
grants, skip inactive permissions and groups, and keep the cache correct.

    from django_permission_engine import api as upr

    upr.has_perm(user, "complaints.close")
    upr.grant_permissions(user, ["complaints.view"], granted_by=request.user)
"""
from __future__ import annotations

from typing import Iterable, List, Optional, Set

from django.db import transaction

from .caching import invalidate_users


class UnknownPermissionError(ValueError):
    """Raised when a permission key does not exist or is inactive."""

    def __init__(self, keys):
        self.keys = sorted(keys)
        super().__init__(f"Unknown or inactive permission keys: {self.keys}")


class PermissionNotGrantableError(PermissionError):
    """Raised when the granting user may not hand out these keys."""

    def __init__(self, keys):
        self.keys = sorted(keys)
        super().__init__(f"Not allowed to grant: {self.keys}")


# --------------------------------------------------------------------------- #
# Checks
# --------------------------------------------------------------------------- #

def get_permission_keys(user) -> Set[str]:
    """Effective permission keys of a user: direct + active groups, active permissions only."""
    if user is None or not getattr(user, "is_authenticated", False):
        return set()
    from .permissions import PermissionResolver
    return set(PermissionResolver().get_user_permissions(user))


def has_perm(user, key: str) -> bool:
    """True if the user holds this key. Unlike the DRF class, an unregistered key is NOT allowed."""
    return key in get_permission_keys(user)


def has_any_perm(user, keys: Iterable[str]) -> bool:
    held = get_permission_keys(user)
    return any(k in held for k in keys)


def has_all_perms(user, keys: Iterable[str]) -> bool:
    held = get_permission_keys(user)
    return all(k in held for k in keys)


# --------------------------------------------------------------------------- #
# Writes (atomic, cache-safe)
# --------------------------------------------------------------------------- #

def _resolve_permissions(keys: Iterable[str]):
    from .models import Permission

    keys = set(keys or [])
    perms = list(Permission.objects.filter(key__in=keys, is_active=True))
    missing = keys - {p.key for p in perms}
    if missing:
        raise UnknownPermissionError(missing)
    return perms


def grant_permissions(user, keys: Iterable[str], granted_by=None) -> int:
    """Add direct grants. Returns how many were new. Raises UnknownPermissionError."""
    from .models import UserPermission

    perms = _resolve_permissions(keys)
    with transaction.atomic():
        existing = set(
            UserPermission.objects.filter(user=user, permission__in=perms)
            .values_list("permission_id", flat=True)
        )
        new = [
            UserPermission(user=user, permission=p, granted_by=granted_by)
            for p in perms if p.pk not in existing
        ]
        UserPermission.objects.bulk_create(new, ignore_conflicts=True)
        invalidate_users([user.pk])
    return len(new)


def revoke_permissions(user, keys: Iterable[str]) -> int:
    """Remove direct grants. Returns how many were removed."""
    from .models import UserPermission

    with transaction.atomic():
        deleted, _ = UserPermission.objects.filter(
            user=user, permission__key__in=list(keys or [])
        ).delete()
        invalidate_users([user.pk])
    return deleted


def set_user_permissions(user, keys: Iterable[str], granted_by=None, strict: bool = False) -> int:
    """
    Replace the user's direct grants with exactly these keys.
    Unknown keys are skipped, or raise UnknownPermissionError when strict=True.
    Group grants are not touched.
    """
    from .models import Permission, UserPermission

    keys = set(keys or [])
    if strict:
        perms = _resolve_permissions(keys)
    else:
        perms = list(Permission.objects.filter(key__in=keys, is_active=True))

    with transaction.atomic():
        UserPermission.objects.filter(user=user).exclude(permission__in=perms).delete()
        existing = set(
            UserPermission.objects.filter(user=user).values_list("permission_id", flat=True)
        )
        UserPermission.objects.bulk_create(
            [UserPermission(user=user, permission=p, granted_by=granted_by)
             for p in perms if p.pk not in existing],
            ignore_conflicts=True,
        )
        invalidate_users([user.pk])
    return len(perms)


def set_user_groups(user, group_ids=None, group_slugs=None, granted_by=None) -> int:
    """
    Replace the user's group memberships. Only active groups are assigned.
    Group permissions are NOT copied into direct grants: they apply through
    the membership and stop applying when it (or the group grant) is removed.
    Returns the number of groups assigned.
    """
    from .models import UserGroupMembership, get_group_model

    group_model = get_group_model()
    if group_ids:
        groups = list(group_model.objects.filter(pk__in=group_ids, is_active=True))
    elif group_slugs:
        groups = list(group_model.objects.filter(slug__in=group_slugs, is_active=True))
    else:
        groups = []

    with transaction.atomic():
        UserGroupMembership.objects.filter(user=user).exclude(
            group__in=groups
        ).delete()
        existing = set(
            UserGroupMembership.objects.filter(user=user).values_list("group_id", flat=True)
        )
        UserGroupMembership.objects.bulk_create(
            [UserGroupMembership(user=user, group=g, granted_by=granted_by)
             for g in groups if g.pk not in existing],
            ignore_conflicts=True,
        )
        invalidate_users([user.pk])
    return len(groups)


def set_group_permissions(group, keys: Iterable[str], granted_by=None, strict: bool = True) -> int:
    """Replace a group's permissions with exactly these keys."""
    from .caching import invalidate_group_members
    from .models import GroupPermission, Permission

    keys = set(keys or [])
    if strict:
        perms = _resolve_permissions(keys)
    else:
        perms = list(Permission.objects.filter(key__in=keys, is_active=True))

    with transaction.atomic():
        GroupPermission.objects.filter(group=group).exclude(permission__in=perms).delete()
        existing = set(
            GroupPermission.objects.filter(group=group).values_list("permission_id", flat=True)
        )
        GroupPermission.objects.bulk_create(
            [GroupPermission(group=group, permission=p, granted_by=granted_by)
             for p in perms if p.pk not in existing],
            ignore_conflicts=True,
        )
        invalidate_group_members([group.pk])
    return len(perms)


# --------------------------------------------------------------------------- #
# Who may grant what
# --------------------------------------------------------------------------- #

def get_grantable_permission_keys(request) -> Optional[Set[str]]:
    """
    Keys the requesting user may grant to users or groups.

    None means "no limit". Configure with UPR_CONFIG['grantable_permissions']
    (a callable or dotted path taking the request). The default: superusers
    have no limit, everyone else may grant only keys they hold themselves.
    """
    from django.conf import settings

    config = getattr(settings, "UPR_CONFIG", {}) or {}
    hook = config.get("grantable_permissions")
    if hook:
        if isinstance(hook, str):
            from django.utils.module_loading import import_string
            hook = import_string(hook)
        result = hook(request)
        return None if result is None else set(result)

    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_superuser", False):
        return None
    return get_permission_keys(user)


def disallowed_keys(grantable: Optional[Set[str]], keys: Iterable[str]) -> List[str]:
    """Keys in `keys` outside the grantable set (empty when grantable is None)."""
    if grantable is None:
        return []
    return sorted(set(keys) - grantable)
