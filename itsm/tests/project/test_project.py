# -*- coding: utf-8 -*-
"""
Tencent is pleased to support the open source community by making BK-ITSM 蓝鲸流程服务 available.

Copyright (C) 2025 Tencent.  All rights reserved.

BK-ITSM 蓝鲸流程服务 is licensed under the MIT License.

License for BK-ITSM 蓝鲸流程服务:
--------------------------------------------------------------------
Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
documentation files (the "Software"), to deal in the Software without restriction, including without limitation
the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software,
and to permit persons to whom the Software is furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all copies or substantial
portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT
LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN
NO EVENT SHALL THE AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE
SOFTWARE OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.
"""
import mock
from django.test import TestCase, override_settings

from itsm.project.models import (
    ServiceCatalog,
    ProjectSettings,
    Project,
    UserProjectAccessRecord,
)
from itsm.sla.models import Sla
from itsm.tests.project.params import CREATE_PROJECT_DATA


class TestProject(TestCase):
    def setUp(self) -> None:
        ProjectSettings.objects.all().delete()
        Project.objects.all().delete()
        ServiceCatalog.objects.all().delete()

    def tearDown(self) -> None:
        ProjectSettings.objects.all().delete()
        Project.objects.all().delete()
        ServiceCatalog.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.auth_iam.utils.grant_instance_creator_related_actions")
    def test_create_project(self, grant_instance_creator_related_actions):
        grant_instance_creator_related_actions.return_value = True
        resp = self.client.post("/api/project/projects/", {})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["result"], False)
        self.assertEqual(resp.data["code"], "VALIDATE_ERROR")

        resp = self.client.post("/api/project/projects/", CREATE_PROJECT_DATA)

        self.assertEqual(resp.status_code, 201)
        self.assertEqual(resp.data["result"], True)

        project_key = resp.data["data"]["key"]
        sla = len(Sla.objects.filter(project_key="test_project"))

        self.assertEqual(sla, 2)

        service_catalog = len(ServiceCatalog.objects.filter(project_key="test_project"))

        self.assertEqual(service_catalog, 10)

        self.assertEqual(
            ProjectSettings.objects.filter(project_id=project_key).exists(), True
        )

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.auth_iam.utils.grant_instance_creator_related_actions")
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission")
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.iam_auth")
    def test_update_records(
        self,
        patch_iam_auth,
        patch_has_permission,
        grant_instance_creator_related_actions,
    ) -> None:
        patch_iam_auth.return_value = True
        patch_has_permission.return_value = True
        grant_instance_creator_related_actions.return_value = True
        resp = self.client.post("/api/project/projects/", CREATE_PROJECT_DATA)

        project_key = resp.data["data"]["key"]

        url = "/api/project/projects/{}/update_project_record/".format(project_key)
        update_project_record_resp = self.client.post(url)

        self.assertEqual(update_project_record_resp.data["result"], True)
        self.assertEqual(update_project_record_resp.data["code"], "OK")

        self.assertEqual(
            UserProjectAccessRecord.objects.filter(project_key=project_key).exists(),
            True,
        )


class TestProjectUpdateSettingsIDOR(TestCase):
    """spec round2 H-A：update_settings 仅可改本路径项目 settings。"""

    def setUp(self):
        Project.objects.all().delete()
        ProjectSettings.objects.all().delete()
        self.project_a = Project.objects.create(key="proj_a", name="A")
        self.project_b = Project.objects.create(key="proj_b", name="B")
        self.setting_b = ProjectSettings.objects.create(
            type="FUNCTION",
            key="some_key",
            value="origin_b",
            project=self.project_b,
        )

    def tearDown(self):
        Project.objects.all().delete()
        ProjectSettings.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission",
                return_value=True)
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_object_permission",
                return_value=True)
    def test_cannot_update_settings_of_other_project(self, *_):
        url = "/api/project/projects/{}/update_settings/".format(self.project_a.key)
        resp = self.client.post(
            url,
            data={
                "id": self.setting_b.id,
                "type": "FUNCTION",
                "key": "some_key",
                "value": "hijacked",
                "project_key": self.project_b.key,
            },
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["result"], False)
        self.setting_b.refresh_from_db()
        self.assertEqual(self.setting_b.value, "origin_b")


class TestMigrationProjectAuthz(TestCase):
    """spec round2 M-A：migration_project 必须对源/目标项目都有 project_edit。"""

    def setUp(self):
        Project.objects.all().delete()
        self.proj_old = Project.objects.create(key="old_proj", name="old")
        self.proj_new = Project.objects.create(key="new_proj", name="new")
        self.migration_data = {
            "resource_type": "service", "resource_id": 1,
            "old_project_key": "old_proj", "new_project_key": "new_proj",
        }

    def tearDown(self):
        Project.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission",
                return_value=True)
    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed"
    )
    @mock.patch(
        "itsm.project.handler.migration_handler.MigrationHandlerDispatcher.migrate"
    )
    def test_migration_rejects_incomplete_project_permissions(
        self, mock_migrate, mock_batch, _permit
    ):
        for allowed in (
            {},
            {"old_proj": {"project_edit": True}},
            {"new_proj": {"project_edit": True}},
            {"old_proj": {"project_edit": True}, "new_proj": {"project_edit": False}},
            {"old_proj": {"project_edit": False}, "new_proj": {"project_edit": True}},
            {"old_proj": {"project_edit": True}, "new_proj": {"project_edit": 1}},
        ):
            with self.subTest(allowed=allowed):
                mock_batch.return_value = allowed
                resp = self.client.post(
                    "/api/project/projects/migration_project/",
                    data=self.migration_data, content_type="application/json",
                )
                self.assertEqual(resp.status_code, 403)
                mock_migrate.assert_not_called()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission",
                return_value=True)
    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed"
    )
    @mock.patch(
        "itsm.project.handler.migration_handler.MigrationHandlerDispatcher.migrate"
    )
    def test_migration_allows_when_both_project_authorized(
        self, mock_migrate, mock_batch, _permit
    ):
        mock_batch.return_value = {
            "old_proj": {"project_edit": True},
            "new_proj": {"project_edit": True},
        }
        resp = self.client.post(
            "/api/project/projects/migration_project/",
            data=self.migration_data,
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        mock_migrate.assert_called_once()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission",
                return_value=True)
    def test_migration_rejects_when_project_not_exists(self, _permit):
        resp = self.client.post(
            "/api/project/projects/migration_project/",
            data=dict(self.migration_data, new_project_key="ghost_proj"),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 403)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.drf.permissions.IamAuthPermit.has_permission", return_value=True)
    @mock.patch("itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed")
    @mock.patch("itsm.project.handler.migration_handler.MigrateIamRequest.grant_or_revoke_instance_permission")
    @mock.patch("itsm.project.handler.migration_handler.Service")
    @mock.patch("itsm.project.handler.migration_handler.ServiceCatalog")
    @mock.patch("itsm.project.handler.migration_handler.CatalogService")
    @mock.patch("itsm.project.handler.migration_handler.Ticket")
    def test_service_migration_requires_permissions_and_does_not_expand_them(
        self, tickets, _bindings, _catalogs, services, grant, batch, _permit
    ):
        required = {"service_manage": True, "ticket_view": True}
        for permissions, expected_status in (
            ({}, 403),
            ({"service_manage": False, "ticket_view": True}, 403),
            ({"service_manage": True}, 403),
            ({"service_manage": 1, "ticket_view": True}, 403),
            (required, 200),
            (dict(required, service_view=False), 200),
            (dict(required, service_view=True), 200),
        ):
            with self.subTest(permissions=permissions):
                service = mock.Mock(
                    id=1, project_key="old_proj", creator="owner", bounded_catalogs=["root"],
                    auth_resource={"resource_type": "service"},
                )
                service.name = "restricted"
                ticket = mock.Mock(project_key="old_proj")
                services.objects.filter.return_value.first.return_value = service
                tickets.objects.filter.return_value = [ticket]
                grant.reset_mock()
                batch.side_effect = [
                    {"old_proj": {"project_edit": True}, "new_proj": {"project_edit": True}},
                    {"1": permissions},
                ]
                resp = self.client.post(
                    "/api/project/projects/migration_project/",
                    data=self.migration_data, content_type="application/json",
                )
                self.assertEqual(resp.status_code, expected_status)
                if expected_status == 403:
                    service.save.assert_not_called()
                    ticket.save.assert_not_called()
                    grant.assert_not_called()
                    self.assertEqual((service.project_key, ticket.project_key), ("old_proj", "old_proj"))
                else:
                    service.save.assert_called_once()
                    ticket.save.assert_called_once()
                    self.assertEqual((service.project_key, ticket.project_key), ("new_proj", "new_proj"))
                    expected_actions = ["service_manage", "ticket_view"]
                    if permissions.get("service_view") is True:
                        expected_actions.insert(1, "service_view")
                    self.assertEqual(grant.call_args.args[0], expected_actions)
                    self.assertEqual(grant.call_args.kwargs, {"operate": "grant", "project_key": "new_proj"})
