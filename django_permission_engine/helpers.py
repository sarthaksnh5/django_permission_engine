"""
Helper for querying user permissions and groups.

Use UPRHelper(user) to get direct permissions, group memberships,
and effective permission keys (direct + from groups).
"""
from typing import List, Set


def _display_user(user):
    from .models import _display_user as display
    return display(user)


class UPRHelper:
    """
    Helper for a given user: direct permissions, groups, and effective permissions.

    - get_user_permissions(): direct UserPermission assignments (queryset)
    - get_user_groups(): groups the user belongs to (queryset of group model)
    - get_direct_permission_keys(): set of permission keys from direct assignments only
    - get_permission_keys_from_groups(): set of permission keys from groups only
    - get_effective_permission_keys(): set of all permission keys (direct + groups), cached
    - add_permission(permission_keys): replace user's direct permissions with the given list
    - add_groups(group_ids=..., group_slugs=..., granted_by=...): replace user's groups
      (group permissions apply through membership; they are not copied)
    """

    def __init__(self, user):
        self.user = user

    def get_user_permissions(self):
        """Direct permission assignments only (UserPermission). Returns queryset."""
        return self.user.upr_permissions.select_related('permission').all()

    def get_user_groups(self):
        """
        Groups the user belongs to (active groups only).
        Returns queryset of the configured group model.
        """
        from .models import UserGroupMembership
        return UserGroupMembership.objects.filter(
            user=self.user, group__is_active=True
        ).select_related('group').order_by('group__name')

    def get_direct_permission_keys(self) -> Set[str]:
        """Set of permission keys from direct UserPermission assignments only."""
        return set(
            self.get_user_permissions()
            .filter(permission__is_active=True)
            .values_list('permission__key', flat=True)
        )

    def get_permission_keys_from_groups(self) -> Set[str]:
        """Set of permission keys the user has via their groups only (no direct)."""
        from .models import UserGroupMembership, GroupPermission
        group_ids = UserGroupMembership.objects.filter(
            user=self.user, group__is_active=True
        ).values_list('group_id', flat=True)
        if not group_ids:
            return set()
        return set(
            GroupPermission.objects.filter(
                group_id__in=group_ids,
                permission__is_active=True
            ).values_list('permission__key', flat=True)
        )

    def get_effective_permission_keys(self) -> Set[str]:
        """
        Set of all permission keys for this user (direct + from groups).
        Uses same cached resolution as PermissionResolver (check_permission).
        """
        from .permissions import PermissionResolver
        resolver = PermissionResolver()
        return resolver.get_user_permissions(self.user)

    def serialize_user_permissions(self):
        """Serialize direct permission assignments (no group-sourced)."""
        user_permissions = self.get_user_permissions()
        return [
            {
                'key': up.permission.key,
                'module': up.permission.module,
                'capability': up.permission.capability,
                'label': up.permission.label,
                'granted_at': up.granted_at,
                'granted_by': _display_user(up.granted_by),
                'source': 'direct',
            }
            for up in user_permissions
        ]

    def serialize_user_groups(self) -> List[dict]:
        """Serialize user's groups (id, name, slug, description)."""
        memberships = self.get_user_groups()
        return [
            {
                'id': m.group.id,
                'name': m.group.name,
                'slug': m.group.slug,
                'description': m.group.description or '',
                'joined_at': m.joined_at,
                'granted_by': _display_user(m.granted_by),
            }
            for m in memberships
        ]

    def serialize_effective_permissions(self, include_source: bool = True) -> List[dict]:
        """
        Serialize effective permissions (direct + from groups) with optional source.

        Each item: key, module, capability, label, source.
        source is 'direct' or 'group:<slug>' (or 'group' if slug missing).
        """
        from .models import Permission, GroupPermission
        effective = self.get_effective_permission_keys()
        if not effective:
            return []
        perms = Permission.objects.filter(key__in=effective, is_active=True)
        key_to_direct = self.get_direct_permission_keys()
        # key -> source from groups (one query)
        key_to_group_slug = {}
        group_slug_keys = GroupPermission.objects.filter(
            group__members__user=self.user,
            group__is_active=True,
            permission__is_active=True
        ).values_list('group__slug', 'group__id', 'permission__key')
        for slug, gid, key in group_slug_keys:
            key_to_group_slug[key] = f'group:{slug or gid}'
        result = []
        for p in perms:
            item = {
                'key': p.key,
                'module': p.module,
                'capability': p.capability,
                'label': p.label,
            }
            if include_source:
                if p.key in key_to_direct:
                    item['source'] = 'direct'
                else:
                    item['source'] = key_to_group_slug.get(p.key, 'group')
            result.append(item)
        return result

    def add_permission(self, permission_keys=None, granted_by=None):
        """
        Replace user's direct permissions with the given list of permission keys.
        Does not change group memberships or group permissions. Unknown or
        inactive keys are skipped. Atomic and cache-safe.
        """
        from . import api
        api.set_user_permissions(self.user, permission_keys or [], granted_by=granted_by)
        return True

    def add_groups(self, group_ids=None, group_slugs=None, granted_by=None):
        """
        Replace the user's group memberships (active groups only).

        Changed in 0.2.0: group permissions are no longer copied into the
        user's direct permissions. They apply through the membership, so
        removing a permission from a group (or the user from the group) takes
        effect for the user. Direct permissions are left untouched. To find
        copies made by earlier versions, run `manage.py upr_group_copies`.

        Returns:
            int: Number of groups assigned.
        """
        from . import api
        return api.set_user_groups(
            self.user, group_ids=group_ids, group_slugs=group_slugs, granted_by=granted_by
        )
