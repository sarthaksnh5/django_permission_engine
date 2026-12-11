"""
Cache keys and invalidation for UPR.

Every write that can change a user's effective permissions must end in one of
the ``invalidate_*`` helpers below. They clear the keys right away and again
after the surrounding transaction commits, so a request that lands mid-write
cannot keep a half-finished permission set cached (and code running inside a
transaction that never commits, such as TestCase, still sees fresh data).

The per-user key format ``user_permissions:<user_id>`` is kept stable on
purpose: projects may read or clear it directly.
"""
from __future__ import annotations

import time
from typing import Iterable

from django.core.cache import cache
from django.db import transaction

USER_PERMISSIONS_KEY = "user_permissions:{}"
CATALOG_VERSION_KEY = "upr:catalog_version"


def user_permissions_cache_key(user_id) -> str:
    """Cache key holding the effective permission keys of one user."""
    return USER_PERMISSIONS_KEY.format(user_id)


def _delete_keys_on_commit(keys):
    keys = list(keys)
    if not keys:
        return
    cache.delete_many(keys)
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(lambda: cache.delete_many(keys))


def invalidate_users(user_ids: Iterable) -> None:
    """Clear the cached permissions of these users now and after the transaction commits."""
    _delete_keys_on_commit(
        {user_permissions_cache_key(uid) for uid in user_ids if uid is not None}
    )


def invalidate_group_members(group_ids: Iterable) -> None:
    """Clear the cached permissions of every member of these groups."""
    from .models import UserGroupMembership

    group_ids = [gid for gid in group_ids if gid is not None]
    if not group_ids:
        return
    invalidate_users(
        UserGroupMembership.objects.filter(group_id__in=group_ids)
        .values_list("user_id", flat=True)
        .distinct()
    )


def invalidate_permission_holders(permission_ids: Iterable) -> None:
    """Clear the cache of every user holding these permissions, directly or via a group."""
    from .models import GroupPermission, UserPermission

    permission_ids = [pid for pid in permission_ids if pid is not None]
    if not permission_ids:
        return
    invalidate_users(
        UserPermission.objects.filter(permission_id__in=permission_ids)
        .values_list("user_id", flat=True)
        .distinct()
    )
    invalidate_group_members(
        GroupPermission.objects.filter(permission_id__in=permission_ids)
        .values_list("group_id", flat=True)
        .distinct()
    )


def get_catalog_version() -> int:
    """Current catalog version; part of every catalog cache key."""
    version = cache.get(CATALOG_VERSION_KEY)
    if version is None:
        # Seed from the clock so an evicted counter never reuses an old version.
        cache.add(CATALOG_VERSION_KEY, int(time.time()), timeout=None)
        version = cache.get(CATALOG_VERSION_KEY, int(time.time()))
    return version


def invalidate_catalog() -> None:
    """Make every cached catalog (all subclasses, all filters) stale."""

    def _bump():
        try:
            cache.incr(CATALOG_VERSION_KEY)
        except ValueError:
            cache.set(CATALOG_VERSION_KEY, int(time.time()), timeout=None)

    _bump()
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(_bump)
