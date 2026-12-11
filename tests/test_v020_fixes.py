"""
Regression tests for the 0.2.0 correctness and security fixes.
"""
from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db.models.signals import post_save
from rest_framework.test import APIClient

from django_permission_engine import api, get_registry
from django_permission_engine.helpers import UPRHelper
from django_permission_engine.models import (
    GroupPermission,
    Permission,
    PermissionGroup,
    UserGroupMembership,
    UserPermission,
    get_group_model,
)
from django_permission_engine.permissions import PermissionResolver
from django_permission_engine.registry import PermissionRegistry, get_registry as _gr

User = get_user_model()


def perm(key, **kw):
    module, capability = key.rsplit(".", 1)
    return Permission.objects.create(key=key, module=module, capability=capability, label=key, **kw)


def keys(user):
    return PermissionResolver().get_user_permissions(user)


@pytest.fixture
def alice(db):
    return User.objects.create_user("alice", "a@example.com", "pw")


@pytest.fixture
def boss(db):
    return User.objects.create_superuser("boss", "b@example.com", "pw")


# --------------------------------------------------------------------------- #
# Cache invalidation
# --------------------------------------------------------------------------- #

@pytest.mark.django_db
class TestCacheInvalidation:
    def test_group_model_signal_is_alive(self):
        import gc
        gc.collect()
        assert post_save.has_listeners(get_group_model())

    def test_deactivating_group_revokes_cached_permission(self, alice):
        p = perm("reports.view")
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        GroupPermission.objects.create(group=group, permission=p)
        UserGroupMembership.objects.create(user=alice, group=group)
        assert "reports.view" in keys(alice)  # now cached

        group.is_active = False
        group.save()
        assert "reports.view" not in keys(alice)

    def test_bulk_grant_takes_effect_immediately(self, alice):
        perm("reports.view")
        assert keys(alice) == set()  # caches the empty set
        UPRHelper(alice).add_permission(["reports.view"])
        assert keys(alice) == {"reports.view"}

    def test_group_assign_endpoint_clears_member_cache(self, alice, boss):
        perm("reports.view")
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        UserGroupMembership.objects.create(user=alice, group=group)
        assert keys(alice) == set()

        client = APIClient()
        client.force_authenticate(boss)
        resp = client.post(
            f"/api/permissions/groups/{group.pk}/assign/",
            {"permission_keys": ["reports.view"]}, format="json",
        )
        assert resp.status_code == 200, resp.content
        assert keys(alice) == {"reports.view"}

    def test_deactivating_permission_clears_holders(self, alice):
        p = perm("reports.view")
        UserPermission.objects.create(user=alice, permission=p)
        assert keys(alice) == {"reports.view"}
        p.is_active = False
        p.save()
        assert keys(alice) == set()


# --------------------------------------------------------------------------- #
# Config and registry
# --------------------------------------------------------------------------- #

class TestConfigAndRegistry:
    def test_unknown_upr_config_keys_do_not_crash(self, settings):
        import django_permission_engine.registry as reg
        settings.UPR_CONFIG = {"strict_mode": False, "can_manage_permissions": "x.y", "typo": 1}
        saved = reg._default_registry
        reg._default_registry = None
        try:
            registry = _gr()
            assert registry.strict_mode is False
        finally:
            reg._default_registry = saved

    def test_invalid_names_rejected_at_registration(self):
        registry = PermissionRegistry()
        with pytest.raises(ValidationError):
            registry.register_module("Users")
        with pytest.raises(ValidationError):
            registry.register_module("users", actions=["resetPassword"])
        assert registry.get_all_permission_keys() == set()

    def test_action_decorator_metadata_is_used(self):
        from django_permission_engine import action, module

        @module("tickets")
        class Tickets:
            crud = ["view"]

            @action("escalate", label="Escalate ticket", description="Send up", deprecated=True)
            def escalate(self):
                pass

        definition = get_registry().get_permission("tickets.escalate")
        assert definition.label == "Escalate ticket"
        assert definition.description == "Send up"
        assert definition.deprecated is True

    @pytest.mark.django_db
    def test_sync_refuses_empty_registry(self):
        perm("reports.view")
        with pytest.raises(ValidationError):
            PermissionRegistry(orphan_action="delete").sync()
        assert Permission.objects.filter(key="reports.view").exists()

    @pytest.mark.django_db
    def test_upr_sync_command_refuses_empty_registry(self):
        perm("reports.view")
        from django.core.management.base import CommandError
        with pytest.raises(CommandError):
            call_command("upr_sync", stdout=StringIO())
        assert Permission.objects.filter(key="reports.view").exists()

    @pytest.mark.django_db
    def test_dotted_module_syncs(self):
        registry = PermissionRegistry()
        registry.register_module("breakdown.visit", crud=["view"])
        registry.sync()
        p = Permission.objects.get(key="breakdown.visit.view")
        assert (p.module, p.capability) == ("breakdown.visit", "view")


# --------------------------------------------------------------------------- #
# Groups no longer copied into direct permissions
# --------------------------------------------------------------------------- #

@pytest.mark.django_db
class TestGroupsNotCopied:
    def test_add_groups_does_not_copy_and_removal_revokes(self, alice):
        p = perm("reports.view")
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        GroupPermission.objects.create(group=group, permission=p)

        UPRHelper(alice).add_groups(group_ids=[group.pk])
        assert not UserPermission.objects.filter(user=alice).exists()
        assert keys(alice) == {"reports.view"}

        GroupPermission.objects.filter(group=group, permission=p).delete()
        assert keys(alice) == set()

    def test_add_groups_keeps_manual_direct_grant(self, alice):
        p = perm("reports.view")
        UserPermission.objects.create(user=alice, permission=p)
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        GroupPermission.objects.create(group=group, permission=p)
        UserGroupMembership.objects.create(user=alice, group=group)

        UPRHelper(alice).add_groups(group_ids=[])
        assert UserPermission.objects.filter(user=alice, permission=p).exists()

    def test_group_copies_command_reports_and_deletes(self, alice):
        p = perm("reports.view")
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        GroupPermission.objects.create(group=group, permission=p)
        UserGroupMembership.objects.create(user=alice, group=group)
        UserPermission.objects.create(user=alice, permission=p)  # old-style copy

        out = StringIO()
        call_command("upr_group_copies", stdout=out)
        assert "reports.view" in out.getvalue()
        assert UserPermission.objects.filter(user=alice).exists()  # report only

        call_command("upr_group_copies", "--delete", stdout=StringIO())
        assert not UserPermission.objects.filter(user=alice).exists()
        assert keys(alice) == {"reports.view"}  # still granted via the group


# --------------------------------------------------------------------------- #
# Grant limit
# --------------------------------------------------------------------------- #

@pytest.mark.django_db
class TestGrantLimit:
    @pytest.fixture
    def manager(self, settings, db):
        settings.UPR_CONFIG = {"can_manage_permissions": lambda request: True}
        user = User.objects.create_user("manager", "m@example.com", "pw")
        UserPermission.objects.create(user=user, permission=perm("reports.view"))
        perm("admin.delete_everything")
        return user

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_manager_cannot_grant_key_they_lack(self, manager, alice):
        resp = self.client_for(manager).post(
            f"/api/permissions/users/{alice.pk}/assign/",
            {"permission_key": "admin.delete_everything"}, format="json",
        )
        assert resp.status_code == 403
        assert not UserPermission.objects.filter(user=alice).exists()

    def test_manager_can_grant_key_they_hold(self, manager, alice):
        resp = self.client_for(manager).post(
            f"/api/permissions/users/{alice.pk}/assign/",
            {"permission_key": "reports.view"}, format="json",
        )
        assert resp.status_code == 201

    def test_group_assign_blocks_escalation(self, manager):
        group = PermissionGroup.objects.create(name="Mine", slug="mine")
        resp = self.client_for(manager).post(
            f"/api/permissions/groups/{group.pk}/assign/",
            {"permission_keys": ["reports.view", "admin.delete_everything"]}, format="json",
        )
        assert resp.status_code == 403
        assert resp.json()["permission_keys"] == ["admin.delete_everything"]
        assert not GroupPermission.objects.filter(group=group).exists()

    def test_group_assign_unknown_key_is_400(self, boss):
        group = PermissionGroup.objects.create(name="Mine", slug="mine")
        client = APIClient()
        client.force_authenticate(boss)
        resp = client.post(
            f"/api/permissions/groups/{group.pk}/assign/",
            {"permission_keys": ["nope.nothing"]}, format="json",
        )
        assert resp.status_code == 400

    def test_bulk_assign_blocks_escalation(self, manager, alice):
        resp = self.client_for(manager).post(
            "/api/permissions/bulk-assign/",
            {"permission_keys": ["admin.delete_everything"], "user_ids": [alice.pk]},
            format="json",
        )
        assert resp.status_code == 403

    def test_assigning_user_to_group_with_ungrantable_keys_blocked(self, manager, alice):
        group = PermissionGroup.objects.create(name="Admins", slug="admins")
        GroupPermission.objects.create(
            group=group, permission=Permission.objects.get(key="admin.delete_everything")
        )
        resp = self.client_for(manager).post(
            f"/api/permissions/users/{alice.pk}/groups/assign/",
            {"group_id": group.pk}, format="json",
        )
        assert resp.status_code == 403
        assert not UserGroupMembership.objects.filter(user=alice).exists()

    def test_superuser_unlimited(self, boss, alice):
        perm("admin.delete_everything")
        client = APIClient()
        client.force_authenticate(boss)
        resp = client.post(
            f"/api/permissions/users/{alice.pk}/assign/",
            {"permission_key": "admin.delete_everything"}, format="json",
        )
        assert resp.status_code == 201


# --------------------------------------------------------------------------- #
# Catalog
# --------------------------------------------------------------------------- #

@pytest.mark.django_db
class TestCatalog:
    def test_query_param_cannot_widen_server_restriction(self, alice):
        from django_permission_engine.views import PermissionCatalogViewSet

        perm("reports.view")
        perm("admin.delete_everything")

        class Restricted(PermissionCatalogViewSet):
            def get_allowed_permission_keys(self, request):
                return {"reports.view"}

        view = Restricted()
        request = type("R", (), {"query_params": {"allowed_keys": "admin.delete_everything"}})()
        assert view._resolve_allowed_keys(request) == set()

    def test_dotted_submodules_not_duplicated(self, alice):
        perm("breakdown.view")
        perm("breakdown.visit.view")
        perm("breakdown.visit.photo.view")
        client = APIClient()
        client.force_authenticate(alice)
        data = client.get("/api/permissions/catalog/").json()
        assert [m["key"] for m in data["modules"]] == ["breakdown"]
        visit = data["modules"][0]["submodules"]
        assert [m["key"] for m in visit] == ["breakdown.visit"]
        assert [m["key"] for m in visit[0]["submodules"]] == ["breakdown.visit.photo"]

        resp = client.get("/api/permissions/catalog/breakdown.visit/")
        assert resp.status_code == 200 and resp.json()["key"] == "breakdown.visit"

    def test_catalog_cache_is_per_class_and_invalidated(self, alice):
        from django_permission_engine.views import PermissionCatalogViewSet

        class OnlyReports(PermissionCatalogViewSet):
            def _get_modules(self):
                return ["reports"]

        perm("reports.view")
        perm("admin.view")
        assert [m["key"] for m in OnlyReports()._build_catalog()["modules"]] == ["reports"]
        assert {m["key"] for m in PermissionCatalogViewSet()._build_catalog()["modules"]} == {
            "reports", "admin"
        }
        perm("reports.export")
        cat = OnlyReports()._build_catalog()
        assert {p["key"] for p in cat["modules"][0]["permissions"]} == {
            "reports.view", "reports.export"
        }


# --------------------------------------------------------------------------- #
# Public API and unregistered actions
# --------------------------------------------------------------------------- #

@pytest.mark.django_db
class TestPublicApi:
    def test_has_perm_includes_groups_and_is_strict(self, alice):
        p = perm("reports.view")
        group = PermissionGroup.objects.create(name="Readers", slug="readers")
        GroupPermission.objects.create(group=group, permission=p)
        UserGroupMembership.objects.create(user=alice, group=group)
        assert api.has_perm(alice, "reports.view")
        assert not api.has_perm(alice, "unregistered.anything")

    def test_grant_and_revoke(self, alice):
        perm("reports.view")
        assert api.grant_permissions(alice, ["reports.view"]) == 1
        assert api.has_perm(alice, "reports.view")
        with pytest.raises(api.UnknownPermissionError):
            api.grant_permissions(alice, ["nope.nothing"])
        assert api.revoke_permissions(alice, ["reports.view"]) == 1
        assert not api.has_perm(alice, "reports.view")


class TestUnregisteredActions:
    def test_finds_unregistered_and_unknown_module(self, settings):
        from django.urls import include, path
        from rest_framework import routers, viewsets
        from rest_framework.response import Response

        from django_permission_engine.introspection import find_unregistered_actions
        from django_permission_engine.permissions import PermissionRequired

        get_registry().register_module("things", crud=["view"])

        class ThingViewSet(viewsets.ViewSet):
            permission_classes = [PermissionRequired]
            module = "things"

            def list(self, request):
                return Response([])

            def create(self, request):
                return Response({})

        class TypoViewSet(viewsets.ViewSet):
            permission_classes = [PermissionRequired]
            module = "thngs"

            def list(self, request):
                return Response([])

        router = routers.SimpleRouter()
        router.register("things", ThingViewSet, basename="thing")
        router.register("typo", TypoViewSet, basename="typo")

        import types
        urlconf = types.ModuleType("tmp_urls")
        urlconf.urlpatterns = [path("", include(router.urls))]

        found = {(i.permission_key, i.module_registered) for i in find_unregistered_actions(urlconf)}
        assert ("things.create", True) in found
        assert ("things.view", True) not in found
        assert ("thngs.view", False) in found

    def test_check_is_off_by_default(self, settings):
        from django_permission_engine.checks import check_unregistered_actions
        settings.UPR_CONFIG = {}
        assert check_unregistered_actions(None) == []
