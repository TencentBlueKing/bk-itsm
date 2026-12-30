# -*- coding: utf-8 -*-
"""用户组编辑不能改变角色身份，同时保留正常的成员维护能力。"""

from types import SimpleNamespace
from unittest import mock

from django.conf import settings
from django.test import TestCase, override_settings
from rest_framework import serializers
from rest_framework.test import APIRequestFactory, force_authenticate

from itsm.component.constants import (
    ADMIN_STATICS_MANAGER_KEY,
    ADMIN_SUPERUSER_KEY,
    WIKI_ADMIN_SUPERUSER_KEY,
    WORKFLOW_SUPERUSER_KEY,
)
from itsm.role.models import RoleType, UserRole
from itsm.role.permissions import UserGroupPermission
from itsm.role.serializers import UserRoleSerializer
from itsm.role.validators import delete_user_role_validate
from itsm.role.views import UserRoleModelViewSet


SPECIAL_ROLE_KEYS = (
    ADMIN_STATICS_MANAGER_KEY,
    ADMIN_SUPERUSER_KEY,
    WIKI_ADMIN_SUPERUSER_KEY,
    WORKFLOW_SUPERUSER_KEY,
)


class UserRoleSecurityTest(TestCase):
    def setUp(self):
        for role_type in ("GENERAL", "ADMIN"):
            RoleType.objects.get_or_create(
                type=role_type, defaults={"name": role_type}
            )
        self.role = UserRole.objects.create(
            role_type="GENERAL",
            role_key="GENERAL_SECURITY_TEST",
            name="security-test-group",
            members=",role_security_member,",
            owners=",role_security_owner,",
            access="",
            project_key="security-project",
            creator="role_security_editor",
        )
        self.factory = APIRequestFactory()
        self.user = SimpleNamespace(
            username="role_security_editor", is_authenticated=True, is_active=True
        )
        self.users = self.enterContext(
            mock.patch(
                "itsm.role.validators.get_bk_users",
                return_value=["role_security_member", "role_security_new_member"],
            )
        )
        self.enterContext(
            mock.patch.object(UserRoleSerializer, "get_resource_permission", return_value={})
        )

    def payload(self, **changes):
        data = {
            "id": self.role.pk,
            "role_type": self.role.role_type,
            "role_key": self.role.role_key,
            "name": self.role.name,
            "members": "role_security_member",
            "access": self.role.access,
            "project_key": self.role.project_key,
        }
        data.update(changes)
        return data

    def update_role(self, method, data, allowed=True):
        action = "update" if method == "put" else "partial_update"
        request = getattr(self.factory, method)("/api/role/users/", data, format="json")
        force_authenticate(request, user=self.user)
        with mock.patch.object(UserGroupPermission, "iam_auth", return_value=allowed) as auth:
            response = UserRoleModelViewSet.as_view({method: action})(request, pk=self.role.pk)
        auth.assert_called_once()
        self.assertEqual(auth.call_args.args[1], ["user_group_edit"])
        self.assertEqual(auth.call_args.args[2].pk, self.role.pk)
        return response

    def test_put_and_patch_reject_special_role_keys_without_writing(self):
        for method in ("put", "patch"):
            for role_key in SPECIAL_ROLE_KEYS:
                with self.subTest(method=method, role_key=role_key):
                    self.users.reset_mock()
                    data = self.payload(role_key=role_key, members="role_security_new_member")
                    response = self.update_role(method, data)
                    self.assertEqual(response.status_code, 400)
                    self.role.refresh_from_db()
                    self.assertEqual(self.role.role_key, "GENERAL_SECURITY_TEST")
                    self.assertEqual(self.role.members, ",role_security_member,")
                    self.users.assert_not_called()
        self.assertFalse(UserRole.is_statics_manager("role_security_member"))
        self.assertFalse(UserRole.is_workflow_manager("role_security_member"))

    @override_settings(REST_FRAMEWORK={
        **settings.REST_FRAMEWORK,
        "EXCEPTION_HANDLER": "itsm.component.generics.exception_handler",
    })
    def test_identity_changes_return_400_with_project_exception_handler(self):
        for method in ("put", "patch"):
            for field, value in (("role_key", ADMIN_STATICS_MANAGER_KEY), ("role_type", "ADMIN")):
                with self.subTest(method=method, field=field):
                    response = self.update_role(method, self.payload(**{field: value}))
                    self.assertEqual(response.status_code, 400)
                    self.assertFalse(response.data["result"])
                    self.assertIn(field, response.data["messages"])
                    self.role.refresh_from_db()
                    self.assertEqual(self.role.role_key, "GENERAL_SECURITY_TEST")
                    self.assertEqual(self.role.role_type, "GENERAL")
        self.assertFalse(UserRole.is_statics_manager("role_security_member"))

    @override_settings(REST_FRAMEWORK={
        **settings.REST_FRAMEWORK,
        "EXCEPTION_HANDLER": "itsm.component.generics.exception_handler",
    })
    def test_non_update_validation_errors_keep_project_response(self):
        for action in ("create", "destroy", None):
            with self.subTest(action=action):
                view = UserRoleModelViewSet()
                view.request = self.factory.post("/api/role/users/", {}, format="json")
                view.action = action
                response = view.handle_exception(serializers.ValidationError({"name": ["invalid"]}))
                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.data["result"])
                self.assertIn("name", response.data["messages"])

    def test_update_rejects_any_identity_change(self):
        for changes in (
            {"role_type": "ADMIN"},
            {"role_key": "GENERAL_OTHER"},
            {"role_key": ""},
            {"role_key": None},
        ):
            with self.subTest(changes=changes):
                response = self.update_role("put", self.payload(**changes))
                self.assertEqual(response.status_code, 400)
                self.role.refresh_from_db()
                self.assertEqual(self.role.role_type, "GENERAL")
                self.assertEqual(self.role.role_key, "GENERAL_SECURITY_TEST")

    def test_put_accepts_original_identity_and_updates_editable_fields(self):
        response = self.update_role(
            "put",
            self.payload(
                role_type="general",
                name="security-test-renamed",
                members="role_security_new_member",
                owners="role_security_new_owner",
                desc="updated description",
            ),
        )
        self.assertEqual(response.status_code, 200)
        self.role.refresh_from_db()
        self.assertEqual(self.role.name, "security-test-renamed")
        self.assertEqual(self.role.members, ",role_security_new_member,")
        self.assertEqual(self.role.owners, ",role_security_new_owner,")
        self.assertEqual(self.role.desc, "updated description")
        self.assertEqual(self.role.role_type, "GENERAL")
        self.assertEqual(self.role.role_key, "GENERAL_SECURITY_TEST")

    def test_patch_omitted_fields_keep_original_values(self):
        response = self.update_role("patch", {"desc": "description only"})
        self.assertEqual(response.status_code, 200)
        self.role.refresh_from_db()
        self.assertEqual(self.role.desc, "description only")
        self.assertEqual(self.role.role_type, "GENERAL")
        self.assertEqual(self.role.members, ",role_security_member,")

    def test_partial_members_update_preserves_identity(self):
        response = self.update_role("patch", {"members": "role_security_new_member"})
        self.assertEqual(response.status_code, 200)
        self.role.refresh_from_db()
        self.assertEqual(self.role.members, ",role_security_new_member,")
        self.assertEqual(self.role.role_key, "GENERAL_SECURITY_TEST")

    def test_missing_edit_permission_rejects_put_and_patch(self):
        for method in ("put", "patch"):
            with self.subTest(method=method):
                response = self.update_role(method, self.payload(name="denied"), allowed=False)
                self.assertEqual(response.status_code, 403)
                self.role.refresh_from_db()
                self.assertEqual(self.role.name, "security-test-group")

    def test_mismatched_id_is_rejected(self):
        response = self.update_role("patch", {"id": self.role.pk + 1})
        self.assertEqual(response.status_code, 400)

    def test_duplicate_name_is_checked_in_original_project(self):
        UserRole.objects.create(
            role_type="GENERAL", role_key="GENERAL_DUPLICATE",
            name="security-test-duplicate", members=",role_security_member,",
            access="", project_key=self.role.project_key,
        )
        response = self.update_role(
            "put", self.payload(name="security-test-duplicate", project_key="other-project")
        )
        self.assertEqual(response.status_code, 400)
        self.role.refresh_from_db()
        self.assertEqual(self.role.name, "security-test-group")
        self.assertEqual(self.role.project_key, "security-project")

    def test_unknown_member_is_rejected(self):
        response = self.update_role("patch", {"members": "role_security_unknown"})
        self.assertEqual(response.status_code, 400)
        self.role.refresh_from_db()
        self.assertEqual(self.role.members, ",role_security_member,")

    def test_special_groups_protect_name_and_access_using_original_role(self):
        for role_key in SPECIAL_ROLE_KEYS:
            UserRole.objects.filter(pk=self.role.pk).update(role_key=role_key, role_type="ADMIN")
            self.role.refresh_from_db()
            for method in ("put", "patch"):
                for changes in ({"name": "renamed admin"}, {"access": "changed-access"}):
                    with self.subTest(role_key=role_key, method=method, changes=changes):
                        data = self.payload(**changes) if method == "put" else changes
                        data.pop("role_key", None)
                        response = self.update_role(method, data)
                        self.assertEqual(response.status_code, 400)
                        self.role.refresh_from_db()
                        self.assertEqual(self.role.name, "security-test-group")
                        self.assertEqual(self.role.access, "")

    def test_special_groups_cannot_change_identity_or_be_deleted(self):
        for role_key in SPECIAL_ROLE_KEYS:
            UserRole.objects.filter(pk=self.role.pk).update(role_key=role_key, role_type="ADMIN")
            for changes in ({"role_key": "GENERAL_OTHER"}, {"role_type": "GENERAL"}):
                with self.subTest(role_key=role_key, changes=changes):
                    response = self.update_role("patch", changes)
                    self.assertEqual(response.status_code, 400)
            self.role.refresh_from_db()
            with self.assertRaises(serializers.ValidationError):
                delete_user_role_validate(self.role)

    def test_special_groups_allow_member_maintenance(self):
        for role_key in SPECIAL_ROLE_KEYS:
            UserRole.objects.filter(pk=self.role.pk).update(role_key=role_key, role_type="ADMIN")
            self.role.refresh_from_db()
            for method in ("put", "patch"):
                with self.subTest(role_key=role_key, method=method):
                    changes = {"members": "role_security_new_member"}
                    data = self.payload(**changes) if method == "put" else changes
                    with mock.patch("itsm.role.serializers.BKUser"):
                        response = self.update_role(method, data)
                    self.assertEqual(response.status_code, 200)
                    self.role.refresh_from_db()
                    self.assertEqual(self.role.role_key, role_key)
                    self.assertEqual(self.role.members, ",role_security_new_member,")

    def test_wiki_member_update_keeps_permission_synchronization(self):
        UserRole.objects.filter(pk=self.role.pk).update(role_key=WIKI_ADMIN_SUPERUSER_KEY, role_type="ADMIN")
        old_user, new_user = mock.Mock(), mock.Mock()

        def find_users(**kwargs):
            if "username__in" in kwargs:
                return [old_user]
            return mock.Mock(first=mock.Mock(return_value=new_user))

        with mock.patch("itsm.role.serializers.BKUser") as users:
            users.objects.filter.side_effect = find_users
            response = self.update_role("patch", {"members": "role_security_new_member"})
        self.assertEqual(response.status_code, 200)
        old_user.set_property.assert_called_once_with("is_wiki_superuser", 0)
        new_user.set_property.assert_any_call("is_wiki_superuser", 1)

    def test_create_still_accepts_custom_roles(self):
        serializer = UserRoleSerializer(data={
            "role_type": "general", "name": "security-test-created",
            "members": "role_security_member", "project_key": "security-project",
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        role = serializer.save(role_key="GENERAL_CREATED_BY_SERVER")
        self.assertEqual(role.role_type, "GENERAL")
        self.assertEqual(role.members, ",role_security_member,")

    def test_create_keeps_existing_role_type_compatibility(self):
        serializer = UserRoleSerializer(data={
            "role_type": "ADMIN", "name": "security-test-created-admin-type",
            "members": "role_security_member", "project_key": "security-project",
        })
        self.assertTrue(serializer.is_valid(), serializer.errors)
        role = serializer.save(role_key="ADMIN_CREATED_BY_SERVER")
        self.assertEqual(role.role_type, "ADMIN")
        self.assertEqual(role.role_key, "ADMIN_CREATED_BY_SERVER")

    def test_normal_groups_remain_deletable(self):
        delete_user_role_validate(self.role)


class SuperuserLookupTest(TestCase):
    def setUp(self):
        UserRole.objects.filter(role_key=ADMIN_SUPERUSER_KEY).update(is_deleted=True)

    def test_missing_superuser_group_returns_false(self):
        self.assertFalse(UserRole.is_itsm_superuser("role_security_member"))

    def test_duplicate_superuser_groups_do_not_break_lookup(self):
        for index, member in enumerate(("role_security_other", "role_security_member")):
            UserRole.objects.create(
                role_key=ADMIN_SUPERUSER_KEY, role_type="ADMIN",
                name="security-superuser-{}".format(index), members=",{},".format(member),
                access="superuser", project_key="0",
            )
        self.assertTrue(UserRole.is_itsm_superuser("role_security_member"))
        self.assertFalse(UserRole.is_itsm_superuser("role_security_mem"))
        self.assertFalse(UserRole.is_itsm_superuser("role_security_absent"))

    def test_soft_deleted_superuser_group_does_not_grant_access(self):
        UserRole.objects.create(
            role_key=ADMIN_SUPERUSER_KEY, role_type="ADMIN", name="security-deleted-superuser",
            members=",role_security_member,", access="superuser", project_key="0", is_deleted=True,
        )
        self.assertFalse(UserRole.is_itsm_superuser("role_security_member"))
