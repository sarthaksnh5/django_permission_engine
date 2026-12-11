"""
Report (and optionally remove) direct permissions that duplicate a grant the
user already gets from one of their active groups.

Before 0.2.0, UPRHelper.add_groups() copied group permissions into direct
UserPermission rows. Those copies keep working after a permission is removed
from the group. A copy cannot be told apart from a deliberate direct grant, so
review the report before using --delete.
"""
import json
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction

from django_permission_engine.caching import invalidate_users
from django_permission_engine.models import (
    GroupPermission,
    UserGroupMembership,
    UserPermission,
)


class Command(BaseCommand):
    help = "Find direct permissions that duplicate a group grant (copies made by add_groups before 0.2.0)"

    def add_arguments(self, parser):
        parser.add_argument('--format', choices=['table', 'json'], default='table')
        parser.add_argument('--user', action='append', help='Limit to these user pks (repeatable)')
        parser.add_argument(
            '--delete', action='store_true',
            help='Delete the duplicate direct rows (users keep the access through their groups)',
        )

    def handle(self, *args, **options):
        memberships = UserGroupMembership.objects.filter(group__is_active=True)
        if options.get('user'):
            memberships = memberships.filter(user_id__in=options['user'])

        groups_by_user = defaultdict(set)
        for user_id, group_id in memberships.values_list('user_id', 'group_id'):
            groups_by_user[user_id].add(group_id)

        perms_by_group = defaultdict(set)
        all_groups = {g for gs in groups_by_user.values() for g in gs}
        for group_id, perm_id in GroupPermission.objects.filter(
            group_id__in=all_groups, permission__is_active=True
        ).values_list('group_id', 'permission_id'):
            perms_by_group[group_id].add(perm_id)

        duplicates = []  # (row id, user id, key)
        rows = UserPermission.objects.filter(user_id__in=list(groups_by_user)).values_list(
            'id', 'user_id', 'permission_id', 'permission__key'
        )
        for row_id, user_id, perm_id, key in rows:
            via_groups = set().union(*(perms_by_group[g] for g in groups_by_user[user_id]))
            if perm_id in via_groups:
                duplicates.append((row_id, user_id, key))

        if options['format'] == 'json':
            self.stdout.write(json.dumps(
                [{'user_id': u, 'permission_key': k} for _, u, k in duplicates], indent=2, default=str
            ))
        else:
            for _, user_id, key in duplicates:
                self.stdout.write(f'user {user_id}: {key}')
            users = {u for _, u, _ in duplicates}
            self.stdout.write(f'\n{len(duplicates)} duplicate direct grant(s) across {len(users)} user(s)')

        if options['delete'] and duplicates:
            with transaction.atomic():
                UserPermission.objects.filter(id__in=[r for r, _, _ in duplicates]).delete()
                invalidate_users({u for _, u, _ in duplicates})
            self.stdout.write(self.style.SUCCESS(f'Deleted {len(duplicates)} row(s).'))
