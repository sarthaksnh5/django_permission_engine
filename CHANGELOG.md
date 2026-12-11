# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-11

Correctness and security release. Read "Upgrading" before deploying.

### Fixed
- Cache invalidation for the group model never ran: the signal receivers were
  lambdas held by weak reference and were garbage-collected. Deactivating or
  editing a group now clears its members' cached permissions.
- Grants made through `bulk_create` (`UPRHelper.add_permission`, `add_groups`,
  group `assign` endpoint, bulk assign) did not clear the cache, so they could
  take up to an hour to apply. All write paths now go through one set of
  invalidation helpers (`django_permission_engine.caching`) that clear right
  away and again after commit. The `user_permissions:<user_id>` key format is
  unchanged.
- Deactivating a `Permission` now clears the cache of everyone holding it.
- Any `UPR_CONFIG` key other than the four registry options (for example the
  documented `can_manage_permissions`) raised `TypeError` at startup.
- `validate_on_startup` ran before any `upr_config` was imported and checked an
  empty registry.
- Permissions of dotted modules (`breakdown.visit.view`) could not be saved:
  the key was split on the first dot instead of the last.
- `@action(label=..., description=..., deprecated=...)` metadata was ignored.
- The catalog listed dotted submodules twice and repeated deeper levels, and
  every subclass shared one cache key (a subclass's narrowed module list leaked
  into others). It now builds in one query and caches per viewset class.
- `GET .../catalog/<module>/` rejected dotted module names.
- `granted_by` / `username` in API responses broke for user models without a
  `username` field.

### Security
- Grant limit: every endpoint that hands out permissions (user assign, bulk
  assign, group assign, add user to group) now refuses keys the caller may not
  grant (`403`). Default: superusers unlimited, others only keys they hold.
  Configure with `UPR_CONFIG['grantable_permissions']` or override
  `get_grantable_permission_keys()`.
- The catalog's `?allowed_keys=` parameter can only narrow
  `get_allowed_permission_keys()`; it used to replace it.
- `upr_sync` refuses to run with an empty registry while the database holds
  permissions (that used to delete every permission and every assignment).
  Override with `--allow-empty`.

### Changed (breaking)
- `UPRHelper.add_groups()` no longer copies group permissions into direct
  `UserPermission` rows; group permissions apply through membership, so
  removing a permission from a group now takes effect for its members. Direct
  permissions are no longer touched by `add_groups()`.
- Group `assign` returns `400` for unknown or inactive keys instead of silently
  dropping them.
- `upr_config` modules of every installed app are imported automatically
  (`UPR_CONFIG['autodiscover']`, default `True`).
- Module and action names are validated when registered (lowercase letters,
  digits, underscores; dots between module levels).
- Misconfigured `UPR_GROUP_MODEL` raises `ImproperlyConfigured` instead of
  silently falling back to `PermissionGroup`.
- Registry validation failures at startup raise `ImproperlyConfigured`.
- `auto_sync` now runs after `migrate` instead of inside `AppConfig.ready()`.
- Errors loading a user's permissions are raised instead of being swallowed
  (which used to cache an empty permission set for an hour).

### Added
- Public API `django_permission_engine.api`: `has_perm`, `has_any_perm`,
  `has_all_perms`, `get_permission_keys`, `grant_permissions`,
  `revoke_permissions`, `set_user_permissions`, `set_user_groups`,
  `set_group_permissions`, `get_grantable_permission_keys`.
- `manage.py upr_unregistered`: lists viewset actions that use
  `PermissionRequired` with a module but have no registered permission (they
  are allowed under the opt-in model), including misspelled module names.
- `UPR_CONFIG['report_unregistered_actions']` (default `False`): show the same
  list as `manage.py check` warnings.
- `manage.py upr_group_copies [--delete]`: report (and optionally remove)
  direct grants that duplicate a group grant, left behind by `add_groups()`
  before 0.2.0.
- System checks: unknown config keys, registry errors, empty registry,
  per-process cache backend in production, migrations stored in site-packages.
- `UPR_CONFIG['cache_timeout']`, `PermissionRegistry.reset()`.

### Upgrading
1. Store generated migrations in your project with `MIGRATION_MODULES` (see
   SETUP.md). This release adds no model fields.
2. Run `manage.py upr_group_copies` to see direct grants that duplicate group
   grants. They keep working after the upgrade, but while they exist, removing
   a permission from a group does not take it away from those users. Review,
   then run with `--delete`.
3. Code that relied on `add_groups()` filling direct permissions (for example
   restricting the catalog to a user's direct permissions) should use effective
   permissions: `api.get_permission_keys(user)`.
4. Check that people who manage groups or permissions hold the keys they need
   to grant, or set `grantable_permissions`.

## [0.1.x]

### Added
- Initial release
- Permission registry engine
- Database models (Permission, Module, UserPermission)
- Declarative permission definitions with decorators
- DRF integration with PermissionRequired class
- Permission catalog API
- Management commands (upr_sync, upr_validate, upr_list)
- Comprehensive test suite
- Documentation

## [0.1.0] - 2024-01-15

### Added
- Core permission models
- Registry engine for permission synchronization
- Module and action decorators
- Runtime permission resolution
- DRF PermissionRequired class
- Permission catalog API endpoints
- Management commands for sync, validate, and list
- Test infrastructure and test suite
- Sphinx documentation setup

[Unreleased]: https://github.com/yourusername/django-permission-engine/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/yourusername/django-permission-engine/releases/tag/v0.1.0
