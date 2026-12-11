# Setup Guide for Django Permission Engine

This guide explains how to set up and use Django Permission Engine in your Django project.

## Table of Contents

1. [Local Development Setup](#local-development-setup)
2. [Installation in Existing Project](#installation-in-existing-project)
3. [Basic Implementation Steps](#basic-implementation-steps)
4. [Complete Usage Guide](#complete-usage-guide)
5. [Managing User Permissions](#managing-user-permissions)
6. [User Groups and UPRHelper](#user-groups-and-uprhelper)
7. [Testing the Implementation](#testing-the-implementation)

---

## Local Development Setup

### Prerequisites

- Python 3.8 or higher
- Django 3.2 or higher
- Django REST Framework 3.12 or higher
- Virtual environment (recommended)

### Step 1: Clone/Setup the Project

```bash
# Navigate to your project directory
cd /media/sarthak/Projects/python_package/django_permission_engine

# Create virtual environment
python3 -m venv venv

# Activate virtual environment
# On Linux/Mac:
source venv/bin/activate
# On Windows:
# venv\Scripts\activate

# Install development dependencies
pip install -r requirements-dev.txt
```

### Step 2: Install Pre-commit Hooks (Optional but Recommended)

```bash
# Install pre-commit hooks
pre-commit install

# Test the hooks
pre-commit run --all-files
```

### Step 3: Run Tests

```bash
# Run all tests
pytest

# Run with coverage
pytest --cov=django_permission_engine --cov-report=html

# Run specific test file
pytest tests/test_models.py -v
```

### Step 4: Migrations

Nothing to do for library development: `tests/settings.py` sets
`MIGRATION_MODULES = {"django_permission_engine": None}`, so the test database
is built straight from the models.

---

## Installation in Existing Project

### Option 1: Install from Local Development (For Testing)

If you're developing the library and want to test it in your existing Django project:

```bash
# In your existing Django project directory
# Install the package in editable mode
pip install -e /path/to/django_permission_engine

# Or if you're in the library directory
pip install -e .
```

### Option 2: Install from PyPI (When Published)

```bash
pip install django-permission-engine
```

**Important:** This library uses flexible version requirements (minimum versions only) to prevent conflicts with your existing Django and DRF installations. It will work with any compatible version you already have installed and won't force upgrades.

### Step 1: Add to INSTALLED_APPS

In your Django project's `settings.py`:

```python
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    
    # Third party apps
    'rest_framework',
    
    # Your apps
    'django_permission_engine',  # Add this
]
```

### Step 2: Configure UPR Settings

Add UPR configuration to your `settings.py`:

```python
# UPR Configuration
UPR_CONFIG = {
    'validate_on_startup': True,  # Validate permissions on startup
    'strict_mode': True,           # Fail on inconsistencies (production)
    'auto_sync': False,            # Don't auto-sync (use management command)
    'orphan_action': 'delete',     # How to handle orphaned permissions: 'delete', 'warn', or 'error'
    # Optional: Custom function to control who can manage permissions
    # If not provided, defaults to superuser only
    'can_manage_permissions': None,  # See "Configuring Permission Management Access" below
    # Optional (0.2.0+):
    'grantable_permissions': None,   # callable(request) -> set of keys the caller may grant; None = default
    'autodiscover': True,            # import <app>.upr_config for every installed app
    'cache_timeout': 3600,           # seconds a user's effective permissions stay cached
    'report_unregistered_actions': False,  # list unprotected viewset actions in `manage.py check`
}
```

Unknown keys are ignored with a `manage.py check` warning (`upr.W001`).

#### Who may grant what (0.2.0+)

Every endpoint that hands out permissions (assign to user, bulk assign, assign
to group, put a user in a group) checks the caller's **grantable** keys:

- superusers may grant anything;
- everyone else may grant only keys they hold themselves (direct or via a group).

Requests outside that set get `403` with the offending `permission_keys`.
Change the rule with `UPR_CONFIG['grantable_permissions']` (a callable or
dotted path taking the request and returning a set of keys, or `None` for no
limit), or override `get_grantable_permission_keys(self, request)` on your
viewset subclass.

#### Configuring Permission Management Access

By default, only superusers can manage permissions via the API. You can customize this by providing a function in `UPR_CONFIG['can_manage_permissions']`.

**Option 1: Direct Function Reference**

```python
# In your settings.py or a separate permissions.py file
def can_manage_permissions(request):
    """
    Custom function to determine who can manage permissions.
    
    Args:
        request: DRF Request object
        
    Returns:
        bool: True if user can manage permissions, False otherwise
    """
    user = request.user
    # Example: Allow superusers and users with a specific permission
    if user.is_superuser:
        return True
    
    # Check if user has a specific permission
    # (You can use your own permission checking logic here)
    if hasattr(user, 'role') and user.role == 'permission_manager':
        return True
    
    return False

# In settings.py
UPR_CONFIG = {
    'can_manage_permissions': can_manage_permissions,  # Direct function reference
    # ... other config
}
```

**Option 2: String Path to Function**

```python
# In settings.py
UPR_CONFIG = {
    'can_manage_permissions': 'myapp.permissions.can_manage_permissions',  # String path
    # ... other config
}
```

**Option 3: Default Behavior (Superuser Only)**

```python
# In settings.py
UPR_CONFIG = {
    # Don't set 'can_manage_permissions' or set it to None
    # Defaults to superuser only
    # ... other config
}
```

**Important Notes:**
- If the function raises an exception, it falls back to superuser check
- The function receives the DRF `Request` object as the only parameter
- The function must return a boolean (`True` = can manage, `False` = cannot manage)

#### Optional: Custom group model (UPR_GROUP_MODEL)

By default, the engine uses the built-in **PermissionGroup** model for user groups. You can use a custom group model (e.g. `DepartmentUserGroup`) by setting **UPR_GROUP_MODEL** in your settings:

```python
# settings.py
UPR_GROUP_MODEL = 'myapp.DepartmentUserGroup'  # app_label.ModelName
```

- If **UPR_GROUP_MODEL** is not set or invalid, the engine falls back to **PermissionGroup**.
- Your custom model must provide the same “shape” as the default: at least `name`, `slug`, `description`, `is_active`, `created_at`, `updated_at`. The recommended approach is to subclass **AbstractPermissionGroup** from `django_permission_engine.models`.
- **GroupPermission** and **UserGroupMembership** reference the group via this setting, so all group CRUD and user–group APIs use your model when configured.
- If your custom group model uses a **UUID primary key** (instead of the default integer/BigAutoField), the engine’s tables currently have `group_id` as bigint. Do not use the auto-generated **AlterField** migration (PostgreSQL cannot cast bigint to uuid). Use a migration that **RemoveField** then **AddField** the group FK instead. See [Custom group model with UUID primary key](docs/user-groups.md#custom-group-model-with-uuid-primary-key) in `docs/user-groups.md`.

### Step 3: Run Migrations

The library ships **no migrations**: your project generates them (this lets the
group FK point at your own `UPR_GROUP_MODEL`). Store them in your project, not
inside the installed package, or they are lost on every reinstall or upgrade:

```python
# settings.py
MIGRATION_MODULES = {
    "django_permission_engine": "myapp.upr_migrations",  # a package in your repo
}
```

```bash
mkdir -p myapp/upr_migrations && touch myapp/upr_migrations/__init__.py
python manage.py makemigrations django_permission_engine
python manage.py migrate
git add myapp/upr_migrations
```

`manage.py check` warns (`upr.W004`) when the migrations would land in site-packages.

**Moving existing migrations** (projects that already ran `makemigrations` into
site-packages): copy the files from
`<venv>/site-packages/django_permission_engine/migrations/` into the new folder,
keeping their names, set `MIGRATION_MODULES`, and run
`python manage.py showmigrations django_permission_engine`. Nothing is
re-applied because the app label and migration names do not change.

### Step 4: Add URL Configuration (For Catalog API)

In your project's main `urls.py`:

```python
from django.urls import path, include

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('django_permission_engine.urls')),  # Add this
    # ... other URLs
]
```

---

## Basic Implementation Steps

### Step 1: Define Your Permissions

Create a file `upr_config.py` in your Django app (or project root):

```python
# myapp/upr_config.py
from django_permission_engine import module, action

# Register a module with CRUD permissions
@module('users', label='User Management')
class UsersModule:
    crud = ['view', 'create', 'update', 'delete']
    actions = ['reset_password', 'export_data']

# Register another module
@module('orders', label='Order Management')
class OrdersModule:
    crud = ['view', 'create', 'update', 'delete']
    actions = ['cancel', 'refund', 'ship']
```

**Since 0.2.0** every installed app's `upr_config` module (file or package) is
imported automatically when Django starts, like `admin.py`. Turn this off with
`UPR_CONFIG['autodiscover'] = False`, or point it at another module name with
`UPR_CONFIG['config_module']`. Keep these modules free of model imports: they
load before other apps' `ready()`.

Before 0.2.0 you had to import the file yourself, for example:

1. Import it in your app's `apps.py`:
```python
# myapp/apps.py
from django.apps import AppConfig

class MyAppConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'myapp'
    
    def ready(self):
        import myapp.upr_config  # Import to register modules
```

2. Or import it in your app's `__init__.py`:
```python
# myapp/__init__.py
default_app_config = 'myapp.apps.MyAppConfig'
```

### Step 2: Sync Permissions to Database

```bash
# Sync permissions from code to database
# By default, orphaned permissions (not in code) will be deleted
python manage.py upr_sync

# Or with verbose output
python manage.py upr_sync --verbose

# Dry run to see what would change (without making changes)
python manage.py upr_sync --dry-run

# Keep orphaned permissions (don't delete them)
python manage.py upr_sync --keep-orphans
```

**Important:** By default, `upr_sync` will **delete orphaned permissions** (permissions that exist in the database but are no longer defined in your code). This keeps your database clean and prevents drift. If you want to keep orphaned permissions, use the `--keep-orphans` flag.

### Step 3: Assign Permissions to Users

You have **two options** to assign permissions:

#### Option A: Using the Permission Management API (Recommended)

The library provides a complete REST API for managing user permissions. **All endpoints require admin authentication** (`is_staff=True`).

**1. Assign a single permission to a user:**
```bash
POST /api/permissions/users/{user_id}/assign/

# Request body:
{
    "permission_key": "users.view"
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{"permission_key": "users.view"}' \
  http://localhost:8000/api/permissions/users/1/assign/
```

**2. Bulk assign permissions to multiple users:**
```bash
POST /api/permissions/bulk-assign/

# Request body:
{
    "permission_keys": ["users.view", "users.create", "users.update"],
    "user_ids": [1, 2, 3, 4, 5]
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "permission_keys": ["users.view", "users.create"],
    "user_ids": [1, 2, 3]
  }' \
  http://localhost:8000/api/permissions/bulk-assign/
```

**3. Revoke a permission from a user:**
```bash
POST /api/permissions/users/{user_id}/revoke/

# Request body:
{
    "permission_key": "users.view"
}
```

**4. Get all permissions for a user:**
```bash
GET /api/permissions/users/{user_id}/
```

**5. Bulk revoke permissions:**
```bash
POST /api/permissions/bulk-revoke/

# Request body:
{
    "permission_keys": ["users.view", "users.create"],
    "user_ids": [1, 2, 3]
}
```

**Note:** All API endpoints require admin authentication. Make sure your admin user has `is_staff=True`.

**Full API Documentation:** See [Permission Management API](docs/permission-management-api.md) for complete details.

#### Option B: Programmatic Assignment (Python Code)

You can also assign permissions programmatically:

```python
from django_permission_engine.models import Permission, UserPermission
from django.contrib.auth import get_user_model

User = get_user_model()

# Get a user
user = User.objects.get(username='john')

# Get a permission
permission = Permission.objects.get(key='users.view')

# Assign permission
UserPermission.objects.get_or_create(
    user=user,
    permission=permission
)

# Or assign multiple permissions
permissions = Permission.objects.filter(module='users')
for perm in permissions:
    UserPermission.objects.get_or_create(user=user, permission=perm)
```

### Step 4: Use in ViewSets

```python
# myapp/views.py
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response
from django_permission_engine.permissions import PermissionRequired

class UserViewSet(viewsets.ModelViewSet):
    permission_classes = [PermissionRequired]
    module = 'users'  # Required: Declare module
    queryset = User.objects.all()
    serializer_class = UserSerializer
    
    @action(detail=True, methods=['post'])
    def reset_password(self, request, pk=None):
        """
        Reset user password.
        Automatically requires 'users.reset_password' permission.
        """
        user = self.get_object()
        # ... reset password logic ...
        return Response({'status': 'password reset'})
    
    @action(detail=False, methods=['get'])
    def export_data(self, request):
        """
        Export user data.
        Automatically requires 'users.export_data' permission.
        """
        # ... export logic ...
        return Response({'data': ...})
```

---

## Complete Usage Guide

### Defining Permissions

#### Simple Module with CRUD

```python
from django_permission_engine import module

@module('users')
class UsersModule:
    crud = ['view', 'create', 'update', 'delete']
```

This creates:
- `users.view`
- `users.create`
- `users.update`
- `users.delete`

#### Module with Custom Actions

```python
from django_permission_engine import module, action

@module('users')
class UsersModule:
    crud = ['view', 'create', 'update', 'delete']
    actions = ['reset_password', 'export_data']
    
    @action('bulk_delete', label='Bulk Delete Users')
    def bulk_delete(self):
        """Bulk delete action"""
        pass
```

This creates all CRUD permissions plus:
- `users.reset_password`
- `users.export_data`
- `users.bulk_delete`

#### Hierarchical Modules

```python
@module('breakdown')
class BreakdownModule:
    crud = ['view', 'create', 'update', 'delete']

@module('breakdown.visit')
class BreakdownVisitModule:
    crud = ['view', 'create', 'update']
    actions = ['assign_engineer', 'close', 'reopen']
```

This creates:
- `breakdown.view`, `breakdown.create`, etc.
- `breakdown.visit.view`, `breakdown.visit.create`, etc.
- `breakdown.visit.assign_engineer`, `breakdown.visit.close`, etc.

### Using Permissions in ViewSets

#### Basic ViewSet

```python
from rest_framework import viewsets
from django_permission_engine.permissions import PermissionRequired

class UserViewSet(viewsets.ModelViewSet):
    permission_classes = [PermissionRequired]
    module = 'users'  # Required!
    queryset = User.objects.all()
    serializer_class = UserSerializer
```

#### Understanding Opt-In Permissions

**Important**: Django Permission Engine uses an **opt-in permission model**:

- ✅ **Actions defined in UPR config** → Require permission check
- ✅ **Actions NOT defined in UPR config** → Allowed (no permission check)
- ✅ **ViewSet without module** → Allowed (skip permission checking)

**Example**:

```python
# UPR Config
@module('users', label='User Management')
class UsersModule:
    crud = ['view', 'create', 'update', 'delete']
    actions = ['reset_password']  # 'export_data' is NOT defined

# ViewSet
class UserViewSet(viewsets.ModelViewSet):
    permission_classes = [PermissionRequired]
    module = 'users'
    
    @action(detail=False, methods=['get'])
    def export_data(self, request):
        # This action is NOT in UPR config
        # Result: ALLOWED (no permission required)
        return Response({'data': ...})
    
    @action(detail=True, methods=['post'])
    def reset_password(self, request, pk=None):
        # This action IS in UPR config
        # Result: Requires 'users.reset_password' permission
        return Response({'status': 'password reset'})
```

This allows you to:
- Gradually adopt permission checking
- Have some actions that are always allowed
- Avoid defining permissions for every single action

**See [Opt-In Permissions Documentation](docs/opt-in-permissions.md) for complete details.**

**Automatic Permission Mapping:**
- `GET /api/users/` → requires `users.view`
- `GET /api/users/1/` → requires `users.view`
- `POST /api/users/` → requires `users.create`
- `PUT /api/users/1/` → requires `users.update`
- `PATCH /api/users/1/` → requires `users.update`
- `DELETE /api/users/1/` → requires `users.delete`

#### ViewSet with Custom Actions

```python
class UserViewSet(viewsets.ModelViewSet):
    permission_classes = [PermissionRequired]
    module = 'users'
    queryset = User.objects.all()
    serializer_class = UserSerializer
    
    @action(detail=True, methods=['post'])
    def reset_password(self, request, pk=None):
        # Automatically requires 'users.reset_password' permission
        user = self.get_object()
        # ... reset password logic ...
        return Response({'status': 'password reset'})
```

**Important**: The action name must match the permission capability name exactly.

#### Read-Only ViewSet

```python
from rest_framework import viewsets

class ReportViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [PermissionRequired]
    module = 'reports'
    queryset = Report.objects.all()
    serializer_class = ReportSerializer
```

Only requires `reports.view` permission.

---

## Managing User Permissions

This section explains how to assign, update, and revoke permissions for users. You have **two methods** available:

1. **Using the Permission Management API** (Recommended - Admin only)
2. **Programmatic Assignment** (Using Python code)

### Method 1: Using the Permission Management API (Recommended)

The library provides a complete REST API for managing user permissions. **By default, all endpoints require superuser authentication** (`is_superuser=True`). You can customize this behavior using `UPR_CONFIG['can_manage_permissions']` (see configuration section above).

#### API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| `GET` | `/api/permissions/users/{user_id}/` | Get all permissions for a user |
| `POST` | `/api/permissions/users/{user_id}/assign/` | Assign a permission to a user |
| `POST` | `/api/permissions/users/{user_id}/revoke/` | Revoke a permission from a user |
| `POST` | `/api/permissions/bulk-assign/` | Bulk assign permissions to multiple users |
| `POST` | `/api/permissions/bulk-revoke/` | Bulk revoke permissions from multiple users |

#### 1. Assign Permission to User

Assign a single permission to a user:

```bash
POST /api/permissions/users/{user_id}/assign/

# Request body:
{
    "permission_key": "users.view"
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{"permission_key": "users.view"}' \
  http://localhost:8000/api/permissions/users/1/assign/
```

**Response:**
```json
{
    "message": "Permission assigned successfully",
    "user_id": 1,
    "permission_key": "users.view",
    "created": true
}
```

#### 2. Bulk Assign Permissions

Assign multiple permissions to multiple users at once:

```bash
POST /api/permissions/bulk-assign/

# Request body:
{
    "permission_keys": ["users.view", "users.create", "users.update"],
    "user_ids": [1, 2, 3, 4, 5]
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "permission_keys": ["users.view", "users.create"],
    "user_ids": [1, 2, 3]
  }' \
  http://localhost:8000/api/permissions/bulk-assign/
```

**Response:**
```json
{
    "message": "Permissions assigned successfully",
    "assignments_created": 6,
    "assignments_updated": 0,
    "total_users": 3,
    "total_permissions": 2
}
```

#### 3. Revoke Permission from User

Remove a permission from a user:

```bash
POST /api/permissions/users/{user_id}/revoke/

# Request body:
{
    "permission_key": "users.view"
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{"permission_key": "users.view"}' \
  http://localhost:8000/api/permissions/users/1/revoke/
```

#### 4. Get User Permissions

View all permissions assigned to a user:

```bash
GET /api/permissions/users/{user_id}/
```

**Example:**
```bash
curl -X GET \
  -H "Authorization: Bearer <admin_token>" \
  http://localhost:8000/api/permissions/users/1/
```

**Response:**
```json
{
    "user_id": 1,
    "username": "john_doe",
    "permissions": [
        {
            "key": "users.view",
            "module": "users",
            "capability": "view",
            "label": "View Users",
            "granted_at": "2024-01-15T10:30:00Z",
            "granted_by": "admin"
        }
    ],
    "total": 1
}
```

#### 5. Bulk Revoke Permissions

Remove multiple permissions from multiple users:

```bash
POST /api/permissions/bulk-revoke/

# Request body:
{
    "permission_keys": ["users.view", "users.create"],
    "user_ids": [1, 2, 3]
}
```

**Example:**
```bash
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "permission_keys": ["users.view", "users.create"],
    "user_ids": [1, 2, 3]
  }' \
  http://localhost:8000/api/permissions/bulk-revoke/
```

#### Important Notes

- **Admin Only**: All endpoints require admin authentication (`is_staff=True`)
- **Permission Keys**: Must exist in database (synced via `python manage.py upr_sync`)
- **Active Permissions**: Only active permissions can be assigned
- **Audit Trail**: All assignments track `granted_by` (who assigned the permission)
- **Idempotent**: Assigning an already-assigned permission updates the `granted_by` field

**Full API Documentation:** See [Permission Management API](docs/permission-management-api.md) for complete details with all request/response examples.

### Method 2: Programmatic Assignment (Python Code)

You can also assign permissions programmatically using Python:

#### Single Permission Assignment

```python
from django_permission_engine.models import Permission, UserPermission
from django.contrib.auth import get_user_model

User = get_user_model()

# Get user and permission
user = User.objects.get(username='john')
permission = Permission.objects.get(key='users.view')

# Assign permission
UserPermission.objects.get_or_create(
    user=user,
    permission=permission,
    defaults={'granted_by': request.user}  # Optional: track who granted it
)
```

#### Multiple Permissions Assignment

```python
# Assign all permissions for a module
user = User.objects.get(username='john')
permissions = Permission.objects.filter(module='users')

for perm in permissions:
    UserPermission.objects.get_or_create(
        user=user,
        permission=perm
    )
```

#### Bulk Assignment

```python
# Bulk assign permissions to a user
user = User.objects.get(username='john')
permissions = Permission.objects.filter(
    key__in=['users.view', 'users.create', 'users.update']
)

UserPermission.objects.bulk_create([
    UserPermission(user=user, permission=perm)
    for perm in permissions
], ignore_conflicts=True)
```

#### Remove Permission

```python
# Remove a specific permission
user = User.objects.get(username='john')
permission = Permission.objects.get(key='users.view')

UserPermission.objects.filter(
    user=user,
    permission=permission
).delete()
```

#### Remove All Permissions from User

```python
# Remove all permissions from a user
user = User.objects.get(username='john')
UserPermission.objects.filter(user=user).delete()
```

### Common Use Cases

#### Assign Role-Based Permissions

**Citizen Users:**
```bash
POST /api/permissions/bulk-assign/
{
    "permission_keys": ["complaints.view", "complaints.create"],
    "user_ids": [1, 2, 3, 4, 5]  # Citizen user IDs
}
```

**Department Users:**
```bash
POST /api/permissions/bulk-assign/
{
    "permission_keys": [
        "complaints.view",
        "complaints.update",
        "complaints.assign_to_department"
    ],
    "user_ids": [10, 11, 12, 13]  # Department user IDs
}
```

**Government Users:**
```bash
POST /api/permissions/bulk-assign/
{
    "permission_keys": [
        "complaints.view",
        "complaints.create",
        "complaints.update",
        "complaints.delete",
        "complaints.escalate"
    ],
    "user_ids": [20, 21, 22]  # Government user IDs
}
```

### Assigning Permissions

#### Programmatic Assignment

```python
from django_permission_engine.models import Permission, UserPermission
from django.contrib.auth import get_user_model

User = get_user_model()

# Single permission
user = User.objects.get(username='john')
permission = Permission.objects.get(key='users.view')
UserPermission.objects.get_or_create(user=user, permission=permission)

# Multiple permissions
permissions = Permission.objects.filter(module='users')
for perm in permissions:
    UserPermission.objects.get_or_create(user=user, permission=perm)
```

#### Bulk Assignment

```python
# Assign all permissions for a module
user = User.objects.get(username='john')
permissions = Permission.objects.filter(module='users')
UserPermission.objects.bulk_create([
    UserPermission(user=user, permission=perm)
    for perm in permissions
], ignore_conflicts=True)
```

### Using Permission Catalog API

#### Get Full Catalog

```bash
GET /api/permissions/catalog/
```

Response:
```json
{
  "modules": [
    {
      "key": "users",
      "label": "User Management",
      "permissions": [
        {
          "key": "users.view",
          "label": "View Users",
          "type": "crud",
          "is_active": true
        }
      ]
    }
  ],
  "total_permissions": 52,
  "total_modules": 8
}
```

#### Get Module Catalog

```bash
GET /api/permissions/catalog/users/
```

#### Filter Catalog

```bash
# Filter by module
GET /api/permissions/catalog/?module=users

# Filter by type
GET /api/permissions/catalog/?type=crud

# Active only
GET /api/permissions/catalog/?active_only=true

# Search
GET /api/permissions/catalog/?search=password

# Only specific permission keys (e.g. for assignable subset)
GET /api/permissions/catalog/?allowed_keys=complaint.view,complaint.create,complaint.delegate
```

#### Restrict catalog by allowed keys (subclass)

When a manager should only see permissions they themselves have (e.g. to assign to their reports), subclass `PermissionCatalogViewSet` and override `get_allowed_permission_keys(request)`:

```python
from django_permission_engine.views import PermissionCatalogViewSet
from django_permission_engine.helpers import UPRHelper

class MyPermissionCatalogViewSet(PermissionCatalogViewSet):
    def get_allowed_permission_keys(self, request):
        # Example: department admin sees full catalog; others see only their assigned keys
        if getattr(request.user, 'department_user', None) and request.user.department_user.is_admin:
            return None  # no restriction
        # Only permissions assigned to this user
        keys = set(
            request.user.upr_permissions.values_list('permission__key', flat=True)
        )
        return keys if keys else None
```

- Return `None` for no restriction (full catalog).
- Return a `set` of permission keys to restrict the catalog to only those keys per module.
- Query param `allowed_keys` (comma-separated) overrides this when present.

## User Groups and UPRHelper

Permission groups let you assign a set of permissions to a **group**, then assign users to that group. Users get those permissions in addition to any **direct** permissions. See [User Groups](docs/user-groups.md) for full details.

### UPRHelper: groups and permission keys

Use `UPRHelper(user)` to get groups and permission keys separately:

```python
from django_permission_engine import UPRHelper

helper = UPRHelper(request.user)

# User's groups (queryset of memberships)
helper.get_user_groups()

# Serialized groups (id, name, slug, description, joined_at, granted_by)
helper.serialize_user_groups()

# Permission keys: direct only, from groups only, or effective (direct + groups)
helper.get_direct_permission_keys()       # set of str
helper.get_permission_keys_from_groups()  # set of str
helper.get_effective_permission_keys()    # set of str (cached)

# Serialize effective permissions with source ('direct' or 'group:<slug>')
helper.serialize_effective_permissions(include_source=True)
```

### Group and user-group APIs

- **GET/POST** `/api/permissions/groups/` – List, create groups
- **GET/PUT/PATCH/DELETE** `/api/permissions/groups/{id}/` – Group detail
- **GET** `/api/permissions/groups/{id}/permissions/` – Group's permissions
- **POST** `/api/permissions/groups/{id}/assign/` – Assign permission to group (body: `permission_key`)
- **POST** `/api/permissions/groups/{id}/revoke/` – Revoke permission from group
- **GET** `/api/permissions/users/{user_id}/groups/` – User's groups
- **POST** `/api/permissions/users/{user_id}/groups/assign/` – Assign group to user (body: `group_id` or `group_slug`)
- **POST** `/api/permissions/users/{user_id}/groups/revoke/` – Revoke group from user

### User permissions with effective source

- **GET** `/api/permissions/users/{user_id}/?effective=1` – Adds `effective_permissions` (each item has `source`: `direct` or `group:<slug>`) and `effective_total`.

### Management Commands

#### Sync Permissions

```bash
# Sync permissions from code to database
python manage.py upr_sync

# Dry run (see what would change)
python manage.py upr_sync --dry-run

# Keep orphaned permissions (default: they are deleted)
python manage.py upr_sync --keep-orphans

# Verbose output
python manage.py upr_sync --verbose
```

#### Validate Permissions

```bash
# Validate permission consistency
python manage.py upr_validate

# With verbose output
python manage.py upr_validate --verbose
```

#### List Permissions

```bash
# List all permissions
python manage.py upr_list

# Filter by module
python manage.py upr_list --module users

# Filter by type
python manage.py upr_list --type crud

# JSON format
python manage.py upr_list --format json

# Simple format (just keys)
python manage.py upr_list --format simple
```

---

## Testing the Implementation

### Quick Test

```bash
# 1. Define permissions in upr_config.py
# 2. Sync to database
python manage.py upr_sync

# 3. Verify permissions created
python manage.py upr_list

# 4. Assign permissions to a user
python manage.py shell
```

In Django shell:
```python
from django.contrib.auth import get_user_model
from django_permission_engine.models import Permission, UserPermission

User = get_user_model()
user = User.objects.get(username='your_username')
permission = Permission.objects.get(key='users.view')
UserPermission.objects.create(user=user, permission=permission)
```

### Test ViewSet Permissions

```python
# Test API endpoint
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model

User = get_user_model()
client = APIClient()

# Create user and assign permission
user = User.objects.create_user('testuser', 'test@example.com', 'password')
# ... assign permission ...

# Authenticate
client.force_authenticate(user=user)

# Test endpoint
response = client.get('/api/users/')
print(response.status_code)  # Should be 200 if permission granted
```

### Test Catalog API

```bash
# Start server
python manage.py runserver

# Test endpoint (requires authentication)
curl -H "Authorization: Bearer <token>" http://localhost:8000/api/permissions/catalog/
```

---

## Common Issues and Solutions

### Issue: Migration Errors

**Solution:** make sure `MIGRATION_MODULES['django_permission_engine']` points
at a folder in your project (see "Run Migrations" above) and that folder is
committed. Never delete an applied migration; if the folder was lost, restore
the files from version control or another environment with the same history.

### Issue: Import Errors

**Solution:**
- Make sure `django_permission_engine` is in `INSTALLED_APPS`
- Check that the package is installed: `pip list | grep django-permission-engine`
- Verify Python path includes the package

### Issue: Permission Not Found

**Solution:**
- Run `python manage.py upr_sync` to sync permissions
- Check that permissions are defined in `upr_config.py`
- Verify module is registered correctly
- Make sure `upr_config.py` is imported when Django starts

### Issue: ViewSet Permission Not Working

**Solution:**
- Check that `module` attribute is set on ViewSet
- Verify permission exists in database: `python manage.py upr_list`
- Check that user has permission assigned
- Verify action name matches permission capability name exactly

### Issue: Catalog API Returns 401

**Solution:**
- Catalog API requires authentication
- Make sure user is authenticated
- Or change permission class in `views.py` if needed

---

## Best Practices

### 1. Organize Permissions by Business Domain

```python
# ✅ Good: Business domain
@module('customer_orders')
class CustomerOrdersModule:
    crud = ['view', 'create']

# ❌ Bad: Technical structure
@module('api_v1_orders')
class APIOrdersModule:
    crud = ['view', 'create']
```

### 2. Use Consistent Naming

```python
# ✅ Good: Consistent
@module('users')
class UsersModule:
    actions = ['reset_password']

@action(detail=True, methods=['post'])
def reset_password(self, request, pk=None):
    # Action name matches permission
    ...

# ❌ Bad: Inconsistent
@module('users')
class UsersModule:
    actions = ['reset_password']

@action(detail=True, methods=['post'], name='reset-password')
def reset_password(self, request, pk=None):
    # Action name doesn't match permission!
    ...
```

### 3. Always Declare Module in ViewSets

```python
# ✅ Good
class UserViewSet(viewsets.ModelViewSet):
    module = 'users'

# ❌ Bad
class UserViewSet(viewsets.ModelViewSet):
    # No module = deny all requests
```

### 4. Sync Permissions Regularly

```bash
# After adding new permissions
python manage.py upr_sync

# Before deployment
python manage.py upr_validate
python manage.py upr_sync
```

### 5. Use Dry Run Before Sync

```bash
# Always check what will change
python manage.py upr_sync --dry-run

# Then sync
python manage.py upr_sync
```

---

## Next Steps

1. **Define Your Permissions** - Create `upr_config.py` with your modules
2. **Sync to Database** - Run `python manage.py upr_sync`
3. **Assign Permissions** - Create your permission assignment system
4. **Use in ViewSets** - Add `PermissionRequired` to your ViewSets
5. **Test** - Verify permissions work as expected

---

## Permission Management API

The library includes a complete API for managing user permissions (admin only).

### Quick Start

All endpoints are available at `/api/permissions/`:

- `GET /api/permissions/users/{user_id}/` - Get user permissions
- `POST /api/permissions/users/{user_id}/assign/` - Assign permission
- `POST /api/permissions/users/{user_id}/revoke/` - Revoke permission
- `POST /api/permissions/bulk-assign/` - Bulk assign permissions
- `POST /api/permissions/bulk-revoke/` - Bulk revoke permissions

**Full Documentation:** See [Permission Management API](docs/permission-management-api.md)

### Example: Assign Permissions to User

```bash
# Assign single permission
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{"permission_key": "complaints.view"}' \
  http://localhost:8000/api/permissions/users/1/assign/

# Bulk assign to multiple users
curl -X POST \
  -H "Authorization: Bearer <admin_token>" \
  -H "Content-Type: application/json" \
  -d '{
    "permission_keys": ["complaints.view", "complaints.create"],
    "user_ids": [1, 2, 3]
  }' \
  http://localhost:8000/api/permissions/bulk-assign/
```

**Note:** All endpoints require admin authentication (`is_staff=True`).

---

## Need Help?

- Check the [documentation](docs/README.md) for detailed concepts
- Review the [roadmap](roadmap/README.md) for implementation details
- Check examples in `docs_sphinx/examples.rst`
- See [Permission Management API](docs/permission-management-api.md) for permission assignment
