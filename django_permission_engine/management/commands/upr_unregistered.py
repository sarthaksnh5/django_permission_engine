"""
List API actions that use PermissionRequired with a module but have no
registered permission (so any authenticated user can call them).
"""
import json

from django.core.management.base import BaseCommand

from django_permission_engine.introspection import find_unregistered_actions


class Command(BaseCommand):
    help = "List viewset actions whose permission key is not registered (opt-in gaps)"

    def add_arguments(self, parser):
        parser.add_argument('--format', choices=['table', 'json'], default='table')
        parser.add_argument('--module', help='Only this module')

    def handle(self, *args, **options):
        items = find_unregistered_actions()
        if options.get('module'):
            items = [i for i in items if i.module == options['module']]

        if options['format'] == 'json':
            self.stdout.write(json.dumps([i.__dict__ for i in items], indent=2))
            return

        if not items:
            self.stdout.write(self.style.SUCCESS('No unregistered actions found.'))
            return
        for i in items:
            note = '' if i.module_registered else '  (module not registered)'
            self.stdout.write(f'{i.permission_key:<50} {i.view}{note}')
        self.stdout.write(f'\nTotal: {len(items)} unregistered action(s)')
