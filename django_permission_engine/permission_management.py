"""
Permission Management API for assigning/revoking user permissions
"""
from typing import TYPE_CHECKING
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response

from . import api


def _display_user(user):
    from .models import _display_user as display
    return display(user)


def _forbidden(keys):
    return Response(
        {'error': 'You are not allowed to grant these permissions', 'permission_keys': keys},
        status=status.HTTP_403_FORBIDDEN,
    )

if TYPE_CHECKING:
    from rest_framework.permissions import BasePermission
    from rest_framework.request import Request


def _get_base_permission_class():
    """Lazy import to avoid AppRegistryNotReady"""
    try:
        from rest_framework.permissions import BasePermission
        return BasePermission
    except Exception:
        return object


class ConfigurablePermissionManagementPermission(_get_base_permission_class()):
    """
    Configurable permission class for permission management API.
    
    Checks UPR_CONFIG['can_manage_permissions'] function if provided,
    otherwise defaults to superuser check.
    """
    
    def has_permission(self, request, view) -> bool:
        """
        Check if user can manage permissions.
        
        Priority:
        1. If UPR_CONFIG['can_manage_permissions'] function is provided, use it
        2. Otherwise, check if user is superuser
        """
        from django.conf import settings
        
        if not request.user or not request.user.is_authenticated:
            return False
        
        # Get config
        upr_config = getattr(settings, "UPR_CONFIG", {})
        can_manage_permissions_func = upr_config.get("can_manage_permissions", None)
        
        # If custom function is provided, use it
        if can_manage_permissions_func:
            try:
                # Call the function with request
                if callable(can_manage_permissions_func):
                    return bool(can_manage_permissions_func(request))
                else:
                    # If it's a string path, import and call it
                    from django.utils.module_loading import import_string
                    func = import_string(can_manage_permissions_func)
                    return bool(func(request))
            except Exception:
                # If function fails, fall back to superuser check
                import logging
                logging.getLogger(__name__).exception(
                    "UPR_CONFIG['can_manage_permissions'] raised; falling back to is_superuser"
                )
                return request.user.is_superuser
        
        # Default: superuser only
        return request.user.is_superuser


class UserPermissionManagementViewSet(viewsets.ViewSet):
    """
    API for managing user permissions.
    
    Access control is configurable via UPR_CONFIG['can_manage_permissions'].
    Defaults to superuser only if not configured.
    
    Endpoints:
    - GET /api/permissions/users/{user_id}/ - Get all permissions for a user
    - POST /api/permissions/users/{user_id}/assign/ - Assign permission to user
    - POST /api/permissions/users/{user_id}/revoke/ - Revoke permission from user
    - POST /api/permissions/bulk-assign/ - Bulk assign permissions
    - POST /api/permissions/bulk-revoke/ - Bulk revoke permissions
    """
    permission_classes = [ConfigurablePermissionManagementPermission]

    def get_grantable_permission_keys(self, request):
        """
        Keys this request may grant (to a user, or to a user via a group).
        None = no limit. Default: superusers unlimited, others only keys they
        hold (see UPR_CONFIG['grantable_permissions']). Override per viewset.
        """
        return api.get_grantable_permission_keys(request)

    @action(detail=False, methods=['get'], url_path='users/(?P<user_id>[^/.]+)')
    def user_permissions(self, request, user_id=None, *args, **kwargs):
        """
        Get all permissions for a specific user.
        
        GET /api/permissions/users/{user_id}/
        Supports both integer IDs and UUIDs.
        """
        from django.contrib.auth import get_user_model
        from .models import Permission, UserPermission
        
        User = get_user_model()
        
        try:
            # Try to get user by primary key (supports both int and UUID)
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        user_permissions = UserPermission.objects.filter(
            user=user,
            permission__is_active=True
        ).select_related('permission')

        permissions_data = [
            {
                'key': up.permission.key,
                'module': up.permission.module,
                'capability': up.permission.capability,
                'label': up.permission.label,
                'granted_at': up.granted_at,
                'granted_by': _display_user(up.granted_by),
            }
            for up in user_permissions
        ]

        response_data = {
            'user_id': user.id,
            'username': _display_user(user),
            'permissions': permissions_data,
            'total': len(permissions_data),
        }
        # Optional: include effective permissions (direct + from groups) with source
        if request.query_params.get('effective', '0') == '1':
            from .helpers import UPRHelper
            response_data['effective_permissions'] = UPRHelper(user).serialize_effective_permissions(include_source=True)
            response_data['effective_total'] = len(response_data['effective_permissions'])
        return Response(response_data)

    @action(detail=False, methods=['get'], url_path='users/(?P<user_id>[^/.]+)/groups')
    def user_groups(self, request, user_id=None, *args, **kwargs):
        """
        Get groups assigned to a user.
        GET /api/permissions/users/{user_id}/groups/
        """
        from django.contrib.auth import get_user_model
        from .helpers import UPRHelper
        User = get_user_model()
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except (ValueError, TypeError):
            return Response(
                {'error': f'Invalid user ID format: {user_id}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        groups_data = UPRHelper(user).serialize_user_groups()
        return Response({
            'user_id': user.id,
            'username': _display_user(user),
            'groups': groups_data,
            'total': len(groups_data),
        })

    @action(detail=False, methods=['post'], url_path='users/(?P<user_id>[^/.]+)/groups/assign')
    def assign_group(self, request, user_id=None, *args, **kwargs):
        """
        Assign a group to a user. Body: {"group_id": 1} or {"group_slug": "editors"}
        POST /api/permissions/users/{user_id}/groups/assign/
        """
        from django.contrib.auth import get_user_model
        from .models import get_group_model, UserGroupMembership
        User = get_user_model()
        GroupModel = get_group_model()
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except (ValueError, TypeError):
            return Response(
                {'error': f'Invalid user ID format: {user_id}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        group_id = request.data.get('group_id')
        group_slug = request.data.get('group_slug')
        if group_id is None and not group_slug:
            return Response(
                {'error': 'group_id or group_slug is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            if group_id is not None:
                group = GroupModel.objects.get(pk=group_id, is_active=True)
            else:
                group = GroupModel.objects.get(slug=group_slug, is_active=True)
        except GroupModel.DoesNotExist:
            return Response(
                {'error': 'Group not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        from .models import GroupPermission
        group_keys = GroupPermission.objects.filter(
            group=group, permission__is_active=True
        ).values_list('permission__key', flat=True)
        blocked = api.disallowed_keys(self.get_grantable_permission_keys(request), group_keys)
        if blocked:
            return _forbidden(blocked)
        membership, created = UserGroupMembership.objects.get_or_create(
            user=user,
            group=group,
            defaults={'granted_by': request.user}
        )
        if not created and membership.granted_by != request.user:
            membership.granted_by = request.user
            membership.save(update_fields=['granted_by'])
        return Response({
            'message': 'Group assigned to user successfully',
            'user_id': user.id,
            'group_id': group.id,
            'group_slug': group.slug,
            'created': created,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='users/(?P<user_id>[^/.]+)/groups/revoke')
    def revoke_group(self, request, user_id=None, *args, **kwargs):
        """
        Revoke a group from a user. Body: {"group_id": 1} or {"group_slug": "editors"}
        POST /api/permissions/users/{user_id}/groups/revoke/
        """
        from django.contrib.auth import get_user_model
        from .models import get_group_model, UserGroupMembership
        User = get_user_model()
        GroupModel = get_group_model()
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        group_id = request.data.get('group_id')
        group_slug = request.data.get('group_slug')
        if group_id is None and not group_slug:
            return Response(
                {'error': 'group_id or group_slug is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        try:
            if group_id is not None:
                group = GroupModel.objects.get(pk=group_id)
            else:
                group = GroupModel.objects.get(slug=group_slug)
        except GroupModel.DoesNotExist:
            return Response(
                {'error': 'Group not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        deleted, _ = UserGroupMembership.objects.filter(user=user, group=group).delete()
        if not deleted:
            return Response(
                {'error': 'User is not in this group'},
                status=status.HTTP_404_NOT_FOUND
            )
        return Response({
            'message': 'Group revoked from user successfully',
            'user_id': user.id,
            'group_id': group.id,
        })

    @action(detail=False, methods=['post'], url_path='users/(?P<user_id>[^/.]+)/assign')
    def assign_permission(self, request, user_id=None, *args, **kwargs):
        """
        Assign a permission to a user.
        
        POST /api/permissions/users/{user_id}/assign/
        
        Supports both integer IDs and UUIDs for user_id.
        
        Body:
        {
            "permission_key": "complaints.view"
        }
        """
        from django.contrib.auth import get_user_model
        from .models import Permission, UserPermission
        
        User = get_user_model()
        
        try:
            # Try to get user by primary key (supports both int and UUID)
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )
        except (ValueError, TypeError):
            return Response(
                {'error': f'Invalid user ID format: {user_id}'},
                status=status.HTTP_400_BAD_REQUEST
            )

        permission_key = request.data.get('permission_key')
        if not permission_key:
            return Response(
                {'error': 'permission_key is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            permission = Permission.objects.get(key=permission_key, is_active=True)
        except Permission.DoesNotExist:
            return Response(
                {'error': f'Permission with key {permission_key} not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        blocked = api.disallowed_keys(self.get_grantable_permission_keys(request), [permission.key])
        if blocked:
            return _forbidden(blocked)

        # Create or get existing assignment
        user_permission, created = UserPermission.objects.get_or_create(
            user=user,
            permission=permission,
            defaults={'granted_by': request.user}
        )

        if not created:
            # Update granted_by if already exists
            user_permission.granted_by = request.user
            user_permission.save(update_fields=['granted_by'])

        return Response({
            'message': 'Permission assigned successfully',
            'user_id': user.id,
            'permission_key': permission.key,
            'created': created,
        }, status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @action(detail=False, methods=['post'], url_path='users/(?P<user_id>[^/.]+)/revoke')
    def revoke_permission(self, request, user_id=None, *args, **kwargs):
        """
        Revoke a permission from a user.
        
        POST /api/permissions/users/{user_id}/revoke/
        
        Body:
        {
            "permission_key": "complaints.view"
        }
        """
        from django.contrib.auth import get_user_model
        from .models import Permission, UserPermission
        
        User = get_user_model()
        
        try:
            user = User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return Response(
                {'error': f'User with id {user_id} not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        permission_key = request.data.get('permission_key')
        if not permission_key:
            return Response(
                {'error': 'permission_key is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        try:
            permission = Permission.objects.get(key=permission_key)
        except Permission.DoesNotExist:
            return Response(
                {'error': f'Permission with key {permission_key} not found'},
                status=status.HTTP_404_NOT_FOUND
            )

        try:
            user_permission = UserPermission.objects.get(
                user=user,
                permission=permission
            )
            user_permission.delete()
            return Response({
                'message': 'Permission revoked successfully',
                'user_id': user.id,
                'permission_key': permission.key,
            })
        except UserPermission.DoesNotExist:
            return Response(
                {'error': 'Permission not assigned to this user'},
                status=status.HTTP_404_NOT_FOUND
            )

    @action(detail=False, methods=['post'], url_path='bulk-assign')
    def bulk_assign(self, request, *args, **kwargs):
        """
        Bulk assign permissions to one or more users.
        
        POST /api/permissions/bulk-assign/
        
        Body:
        {
            "permission_keys": ["complaints.view", "complaints.create"],
            "user_ids": [1, 2, 3]
        }
        """
        from django.contrib.auth import get_user_model
        from .models import Permission, UserPermission
        
        User = get_user_model()
        
        permission_keys = request.data.get('permission_keys', [])
        user_ids = request.data.get('user_ids', [])

        if not permission_keys:
            return Response(
                {'error': 'permission_keys is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not user_ids:
            return Response(
                {'error': 'user_ids is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Ensure user_ids is a list (supports both single value and list)
        if not isinstance(user_ids, list):
            user_ids = [user_ids]

        # Validate permissions exist
        permissions = Permission.objects.filter(
            key__in=permission_keys,
            is_active=True
        )
        found_keys = set(permissions.values_list('key', flat=True))
        missing_keys = set(permission_keys) - found_keys

        if missing_keys:
            return Response(
                {'error': f'Permissions not found: {list(missing_keys)}'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Validate users exist (supports both int IDs and UUIDs)
        users = User.objects.filter(pk__in=user_ids)
        found_count = users.count()
        requested_count = len(user_ids)

        if found_count != requested_count:
            # Find which users are missing by comparing as strings
            found_user_pks = set(str(uid) for uid in users.values_list('pk', flat=True))
            requested_user_pks = set(str(uid) for uid in user_ids)
            missing_user_ids = requested_user_pks - found_user_pks
            
            return Response(
                {'error': f'Users not found: {list(missing_user_ids)}'},
                status=status.HTTP_404_NOT_FOUND
            )

        blocked = api.disallowed_keys(self.get_grantable_permission_keys(request), found_keys)
        if blocked:
            return _forbidden(blocked)

        # Bulk assign (atomic; one insert; caches cleared after commit)
        from django.db import transaction
        from .caching import invalidate_users
        users = list(users)
        permissions = list(permissions)
        with transaction.atomic():
            existing = set(
                UserPermission.objects.filter(user__in=users, permission__in=permissions)
                .values_list('user_id', 'permission_id')
            )
            UserPermission.objects.filter(
                user__in=users, permission__in=permissions
            ).update(granted_by=request.user)
            new_rows = [
                UserPermission(user=u, permission=p, granted_by=request.user)
                for u in users for p in permissions
                if (u.pk, p.pk) not in existing
            ]
            UserPermission.objects.bulk_create(new_rows, ignore_conflicts=True)
            invalidate_users([u.pk for u in users])
        assignments_created = len(new_rows)
        assignments_updated = len(existing)

        return Response({
            'message': 'Permissions assigned successfully',
            'assignments_created': assignments_created,
            'assignments_updated': assignments_updated,
            'total_users': len(users),
            'total_permissions': len(permissions),
        }, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['post'], url_path='bulk-revoke')
    def bulk_revoke(self, request, *args, **kwargs):
        """
        Bulk revoke permissions from one or more users.
        
        POST /api/permissions/bulk-revoke/
        
        Body:
        {
            "permission_keys": ["complaints.view", "complaints.create"],
            "user_ids": [1, 2, 3]
        }
        """
        from django.contrib.auth import get_user_model
        from .models import Permission, UserPermission
        
        User = get_user_model()
        
        permission_keys = request.data.get('permission_keys', [])
        user_ids = request.data.get('user_ids', [])

        if not permission_keys:
            return Response(
                {'error': 'permission_keys is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        if not user_ids:
            return Response(
                {'error': 'user_ids is required'},
                status=status.HTTP_400_BAD_REQUEST
            )

        # Get permissions
        permissions = Permission.objects.filter(key__in=permission_keys)
        found_keys = set(permissions.values_list('key', flat=True))
        missing_keys = set(permission_keys) - found_keys

        if missing_keys:
            return Response(
                {'error': f'Permissions not found: {list(missing_keys)}'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Ensure user_ids is a list (supports both single value and list)
        if not isinstance(user_ids, list):
            user_ids = [user_ids]

        # Get users (supports both int IDs and UUIDs)
        users = User.objects.filter(pk__in=user_ids)
        found_count = users.count()
        requested_count = len(user_ids)

        if found_count != requested_count:
            # Find which users are missing by comparing as strings
            found_user_pks = set(str(uid) for uid in users.values_list('pk', flat=True))
            requested_user_pks = set(str(uid) for uid in user_ids)
            missing_user_ids = requested_user_pks - found_user_pks
            
            return Response(
                {'error': f'Users not found: {list(missing_user_ids)}'},
                status=status.HTTP_404_NOT_FOUND
            )

        # Bulk revoke
        deleted_count, _ = UserPermission.objects.filter(
            user__in=users,
            permission__in=permissions
        ).delete()

        return Response({
            'message': 'Permissions revoked successfully',
            'revoked_count': deleted_count,
            'total_users': len(users),
            'total_permissions': len(permissions),
        })
