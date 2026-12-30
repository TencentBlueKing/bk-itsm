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
import json

import mock
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import resolve
from rest_framework.test import APIRequestFactory, force_authenticate

from blueapps.core.celery.celery import app
from itsm.component.constants import PUBLIC_PROJECT_PROJECT_KEY, ResponseCodeStatus
from itsm.postman.models import RemoteApi, RemoteApiInstance, RemoteSystem
from itsm.project.models import Project
from itsm.service.models import CatalogService
from itsm.ticket.managers import IAM_AUTH_CACHE_TTL_ON_EMPTY
from itsm.ticket.models import Ticket, AttentionUsers
from pipeline.engine.models import FunctionSwitch


class TicketViewTest(TestCase):
    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def setUp(self):
        Ticket.objects.all().delete()
        CatalogService.objects.all().delete()
        self.patcher_has_permission = mock.patch(
            "itsm.ticket.permissions.TicketPermissionValidate.has_permission",
            return_value=True,
        )
        self.patcher_has_object_permission = mock.patch(
            "itsm.ticket.permissions.TicketPermissionValidate.has_object_permission",
            return_value=True,
        )
        self.patcher_batch_resource_multi_actions_allowed = mock.patch(
            "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
            return_value={"1": {"ticket_view": True}},
        )
        self.patcher_transform_username = mock.patch(
            "itsm.component.utils.misc.transform_username",
            return_value={"admin": "admin(admin)"},
        )
        self.patcher_transform_single_username = mock.patch(
            "itsm.component.utils.misc.transform_single_username",
            return_value="admin(admin)",
        )
        self.patcher_get_bk_users = mock.patch(
            "itsm.component.utils.client_backend_query.get_bk_users",
            return_value="admin(admin)",
        )
        self.patcher_get_user_departments = mock.patch(
            "itsm.component.utils.client_backend_query.get_user_departments",
            return_value=["1"],
        )

        self.patch_get_bk_users = self.patcher_get_bk_users.start()
        self.patch_transform_single_username = (
            self.patcher_transform_single_username.start()
        )
        self.patch_transform_username = self.patcher_transform_username.start()
        self.patch_has_permission = self.patcher_has_permission.start()
        self.patch_has_object_permission = self.patcher_has_object_permission.start()
        self.patch_batch_resource_multi_actions_allowed = (
            self.patcher_batch_resource_multi_actions_allowed.start()
        )
        self.patch_get_user_departments = self.patcher_get_user_departments.start()

        CatalogService.objects.create(
            service_id=1, is_deleted=False, catalog_id=2, creator="admin"
        )
        FunctionSwitch.objects.init_db()
        data = {
            "catalog_id": 3,
            "service_id": 1,
            "service_type": "request",
            "fields": [
                {
                    "type": "STRING",
                    "id": 1,
                    "key": "title",
                    "value": "test_ticket",
                    "choice": [],
                },
                {
                    "type": "STRING",
                    "id": 5,
                    "key": "apply_content",
                    "value": "测试内容",
                },
                {
                    "type": "STRING",
                    "key": "ZHIDINGSHENPIREN",
                    "value": "test",
                },
                {
                    "type": "STRING",
                    "key": "apply_reason",
                    "value": "test",
                },
            ],
            "creator": "admin",
            "attention": True,
        }
        url = "/api/ticket/receipts/"
        # 建单副作用已移入 transaction.on_commit，TestCase 需显式执行回调，
        # 否则流程/节点状态未初始化，撤销等操作失败。
        with self.captureOnCommitCallbacks(execute=True):
            rsp = self.client.post(
                path=url, data=json.dumps(data), content_type="application/json"
            )
        self.assertEqual(rsp.data["code"], "OK")
        self.assertEqual(rsp.data["message"], "success")

    def tearDown(self):
        self.patcher_has_permission.stop()
        self.patcher_has_object_permission.stop()
        self.patcher_batch_resource_multi_actions_allowed.stop()
        self.patcher_transform_username.stop()
        self.patcher_transform_single_username.stop()
        self.patcher_get_bk_users.stop()
        self.patcher_get_user_departments.stop()
        CatalogService.objects.all().delete()
        Ticket.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.meta.services.domain_validate_service.ContextService.get_context_value"
    )
    def test_create_ticket_should_reject_disallowed_callback_url(
        self, get_context_value
    ):
        get_context_value.return_value = r"^api\.example\.com$"
        data = {
            "catalog_id": 3,
            "service_id": 1,
            "service_type": "request",
            "fields": [
                {
                    "type": "STRING",
                    "id": 1,
                    "key": "title",
                    "value": "test_ticket_callback_url",
                    "choice": [],
                },
                {
                    "type": "STRING",
                    "id": 5,
                    "key": "apply_content",
                    "value": "测试内容",
                },
                {
                    "type": "STRING",
                    "key": "ZHIDINGSHENPIREN",
                    "value": "test",
                },
                {
                    "type": "STRING",
                    "key": "apply_reason",
                    "value": "test",
                },
            ],
            "creator": "admin",
            "attention": True,
            "meta": {
                "callback_url": "https://evil.com/callback",
            },
        }
        url = "/api/ticket/receipts/"
        rsp = self.client.post(
            path=url, data=json.dumps(data), content_type="application/json"
        )
        self.assertNotEqual(rsp.data["code"], "OK")
        self.assertIn("callback_url", str(rsp.data["message"]))

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_total_count(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/total_count/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_get_ticket_output(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/get_ticket_output/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_get_first_state_fields(self):
        url = "/api/ticket/receipts/get_first_state_fields/?service_id=1"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_api_field_choices_without_data(self):
        url = "/api/ticket/receipts/api_field_choices/"
        rsp = self.client.post(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "对应的api配置不存在，请查询")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.esb.backend_component.BaseClient.request")
    def test_api_field_choices(self, request):
        request.return_value = {
            "result": True,
            "code": 0,
            "data": {
                "count": 1,
                "info": [
                    {
                        "bk_biz_developer": "",
                        "bk_biz_id": 2,
                        "bk_biz_maintainer": "admin",
                        "bk_biz_name": "\xe8\x93\x9d\xe9\xb2\xb8",
                        "bk_biz_productor": "",
                        "bk_biz_tester": "",
                        "create_time": "2020-09-24T23:08:55.458+08:00",
                        "default": 0,
                        "language": "1",
                        "last_time": "2021-07-18T11:45:13.27+08:00",
                        "life_cycle": "2",
                        "operator": "",
                        "time_zone": "Asia/Shanghai",
                    }
                ],
            },
            "message": "success",
            "permission": None,
            "request_id": "c760e0b8284b4b788e2664d35c2edece",
        }

        data = {
            "api_instance_id": 1,
            "kv_relation": {"name": "bk_biz_name", "key": "bk_biz_id"},
            "fields": {"name": "test", "key": "001"},
        }
        url = "/api/ticket/receipts/api_field_choices/"
        rsp = self.client.post(path=url, data=data, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.utils.client_backend_query.update_user_departments")
    def test_send_sms(self, update_user_departments):
        update_user_departments.return_value = [
            {"id": "1", "name": "总公司", "family": []}
        ]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        data = {"receiver": "admin"}
        url = "/api/ticket/receipts/{}/send_sms/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        print(json.loads(rsp.content.decode("utf-8")))
        rsp = self.client.post(path=url, data=data, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.utils.client_backend_query.update_user_departments")
    def test_send_email(self, update_user_departments):
        update_user_departments.return_value = [
            {"id": "1", "name": "总公司", "family": []}
        ]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        data = {"receiver": "admin"}
        url = "/api/ticket/receipts/{}/send_email/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.post(path=url, data=data, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_export_excel(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/export_excel/?export_fields=sn"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_export_group_by_service(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/export_group_by_service/?export_fields=sn&service_id__in=1&service_fields=eyI2IjpbInRpdGxlIl19"  # noqa
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_get_global_choices(self):
        url = "/api/ticket/receipts/get_global_choices/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)
        self.assertIsInstance(rsp.data["data"]["export_fields"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_trigger_actions(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/trigger_actions/?operate_type=all".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_withdraw(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/withdraw/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.post(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_fields(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/fields/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_all_fields(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/all_fields/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_derive_tickets(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/derive_tickets/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_master_or_slave(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/master_or_slave/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_table_fields(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp_base = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/table_fields/".format(
            rsp_base.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_sla_task(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/sla_task/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_ticket_base_info(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/{}/ticket_base_info/".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_my_approval_ticket(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/my_approval_ticket/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_tickets_can_operate(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        url = "/api/ticket/receipts/tickets_can_operate/?ids={}".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_tree_view(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        url = "/api/ticket/remark/tree_view/?ticket_id={}&show_type=1".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    def test_remark(self, get_user_departments):
        get_user_departments.return_value = ["1"]
        url = "/api/ticket/receipts/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        url = "/api/ticket/remark/?ticket_id={}".format(
            rsp.data["data"]["items"][0]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)


@override_settings(IAM_SKIP_AUTH=False)
class TicketApiFieldChoicesPermissionTest(TestCase):
    url = "/api/ticket/receipts/api_field_choices/"

    @classmethod
    def setUpTestData(cls):
        cls.project = Project.objects.create(
            key="field-choices-private", name="Private project", creator="owner"
        )
        cls.private_instance = cls.create_instance(cls.project.pk)
        cls.public_instance = cls.create_instance(PUBLIC_PROJECT_PROJECT_KEY)

    @staticmethod
    def create_instance(project_key):
        system = RemoteSystem.objects.create(
            name=project_key, code=project_key, project_key=project_key
        )
        api = RemoteApi.objects.create(
            remote_system=system, name="Choices", path="/choices/", func_name="choices"
        )
        return RemoteApiInstance.objects.create(remote_api=api)

    def setUp(self):
        self.user = get_user_model()(username="ticket-applicant")
        iam_patch = mock.patch(
            "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
            return_value={},
        )
        choice_patch = mock.patch.object(
            RemoteApiInstance,
            "get_api_choice",
            autospec=True,
            return_value=[{"key": "1", "name": "Option 1"}],
        )
        self.iam_allowed = iam_patch.start()
        self.get_api_choice = choice_patch.start()
        self.addCleanup(iam_patch.stop)
        self.addCleanup(choice_patch.stop)

    def post_choices(self, instance, authenticated=True):
        request = APIRequestFactory().post(
            self.url,
            {
                "api_instance_id": instance.pk,
                "kv_relation": {"key": "id", "name": "label"},
                "fields": {"parent": "1"},
            },
            format="json",
        )
        if authenticated:
            force_authenticate(request, user=self.user)
        return resolve(self.url).func(request)

    def test_private_instance_requires_its_own_project_permission(self):
        self.iam_allowed.return_value = {"other-project": {"project_view": True}}

        response = self.post_choices(self.private_instance)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["code"], ResponseCodeStatus.PERMISSION_DENIED)
        self.iam_allowed.assert_called_once_with(
            {"project_view"},
            [
                {
                    "resource_type": "project",
                    "resource_id": self.project.pk,
                    "resource_name": self.project.name,
                    "creator": self.project.creator,
                }
            ],
            project_key=self.project.pk,
        )
        self.get_api_choice.assert_not_called()

    def test_private_instance_with_project_permission_keeps_existing_response(self):
        self.iam_allowed.return_value = {self.project.pk: {"project_view": True}}

        response = self.post_choices(self.private_instance)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["code"], ResponseCodeStatus.OK)
        self.assertEqual(response.data["data"], [{"key": "1", "name": "Option 1"}])
        self.get_api_choice.assert_called_once_with(
            self.private_instance, {"key": "id", "name": "label"}, {"params_parent": "1"}
        )

    def test_public_instance_does_not_require_project_permission(self):
        response = self.post_choices(self.public_instance)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data["result"])
        self.get_api_choice.assert_called_once()
        self.iam_allowed.assert_not_called()

    def test_public_instance_requires_login(self):
        response = self.post_choices(self.public_instance, authenticated=False)

        self.assertEqual(response.status_code, 403)
        self.iam_allowed.assert_not_called()
        self.get_api_choice.assert_not_called()

    def test_soft_deleted_config_is_not_callable(self):
        api = self.private_instance.remote_api
        for obj in (self.private_instance, api, api.remote_system):
            with self.subTest(model=type(obj).__name__):
                queryset = type(obj)._objects.filter(pk=obj.pk)
                queryset.update(is_deleted=True)
                response = self.post_choices(self.private_instance)
                queryset.update(is_deleted=False)

                self.assertEqual(response.status_code, 200)
                self.assertFalse(response.data["result"])
                self.assertEqual(response.data["data"], [])
                self.iam_allowed.assert_not_called()
                self.get_api_choice.assert_not_called()

    def test_soft_deleted_project_is_not_callable(self):
        Project.objects.filter(pk=self.project.pk).update(is_deleted=True)

        response = self.post_choices(self.private_instance)

        self.assertEqual(response.status_code, 403)
        self.iam_allowed.assert_not_called()
        self.get_api_choice.assert_not_called()


class TicketPrintAndProcessorsTest(TestCase):
    def setUp(self):
        app.conf.update(CELERY_ALWAYS_EAGER=True)
        Ticket.objects.all().delete()
        AttentionUsers.objects.all().delete()

        CatalogService.objects.create(
            service_id=1, is_deleted=False, catalog_id=2, creator="admin"
        )

    def tearDown(self):
        Ticket.objects.all().delete()
        AttentionUsers.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.role.models.get_user_departments")
    @mock.patch("itsm.ticket.serializers.ticket.transform_single_username")
    @mock.patch("itsm.component.utils.client_backend_query.get_bk_users")
    @mock.patch("itsm.ticket.permissions.TicketPermissionValidate.has_permission")
    def test_print_ticket(
        self,
        patch_has_permission,
        get_user_departments,
        transform_single_username,
        get_bk_users,
    ):
        patch_has_permission.return_value = True
        get_user_departments.return_value = ["1"]
        get_bk_users.return_value = ["1"]
        transform_single_username.return_value = "admin(管理员)"

        data = {
            "catalog_id": 3,
            "service_id": 1,
            "service_type": "request",
            "fields": [
                {
                    "type": "STRING",
                    "id": 1,
                    "key": "title",
                    "value": "test_ticket",
                    "choice": [],
                },
                {
                    "type": "STRING",
                    "id": 5,
                    "key": "apply_content",
                    "value": "测试内容",
                },
                {
                    "type": "STRING",
                    "key": "ZHIDINGSHENPIREN",
                    "value": "test",
                },
                {
                    "type": "STRING",
                    "key": "apply_reason",
                    "value": "test",
                },
            ],
            "creator": "admin",
            "attention": True,
        }
        url = "/api/ticket/receipts/"
        rsp = self.client.post(
            path=url, data=json.dumps(data), content_type="application/json"
        )

        url = "/api/ticket/receipts/{}/print_ticket/".format(rsp.data["data"]["id"])
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.utils.misc.transform_username")
    @mock.patch("itsm.component.utils.misc.transform_single_username")
    @mock.patch("itsm.component.utils.client_backend_query.get_bk_users")
    @mock.patch("itsm.role.models.get_user_departments")
    @mock.patch("itsm.ticket.permissions.TicketPermissionValidate.has_permission")
    def test_tickets_processors(
        self,
        patch_has_permission,
        get_user_departments,
        patch_get_bk_users,
        patch_transform_single_username,
        patch_transform_username,
    ):
        patch_has_permission.return_value = True
        get_user_departments.return_value = ["1"]
        patch_get_bk_users.return_value = {"admin": "admin(admin)"}
        patch_transform_single_username.return_value = "admin(admin)"
        patch_transform_username.return_value = "admin(admin)"

        data = {
            "catalog_id": 3,
            "service_id": 1,
            "service_type": "request",
            "fields": [
                {
                    "type": "STRING",
                    "id": 1,
                    "key": "title",
                    "value": "test_ticket",
                    "choice": [],
                },
                {
                    "type": "STRING",
                    "id": 5,
                    "key": "apply_content",
                    "value": "测试内容",
                },
                {
                    "type": "STRING",
                    "key": "ZHIDINGSHENPIREN",
                    "value": "test",
                },
                {
                    "type": "STRING",
                    "key": "apply_reason",
                    "value": "test",
                },
            ],
            "creator": "admin",
            "attention": True,
        }
        url = "/api/ticket/receipts/"
        rsp = self.client.post(
            path=url, data=json.dumps(data), content_type="application/json"
        )

        url = "/api/ticket/receipts/tickets_processors/?ids={}".format(
            rsp.data["data"]["id"]
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)


class OperationalDataViewTest(TestCase):
    data_filter = "create_at__gte=2021-01-01&create_at__lte=2031-01-01"
    month_filter = "create_at__gte=2021-01&create_at__lte=2031-01"

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def setUp(self):
        self.patcher = mock.patch(
            "itsm.component.drf.permissions.IamAuthPermit.iam_auth"
        )
        self.mock_iam_auth = self.patcher.start()
        self.mock_iam_auth.return_value = True
        CatalogService.objects.create(
            service_id=1, is_deleted=False, catalog_id=2, creator="admin"
        )
        data = {
            "catalog_id": 3,
            "service_id": 1,
            "service_type": "request",
            "fields": [
                {
                    "type": "STRING",
                    "id": 1,
                    "key": "title",
                    "value": "test_ticket",
                    "choice": [],
                },
                {
                    "type": "STRING",
                    "id": 5,
                    "key": "apply_content",
                    "value": "测试内容",
                },
                {
                    "type": "STRING",
                    "key": "ZHIDINGSHENPIREN",
                    "value": "test",
                },
                {
                    "type": "STRING",
                    "key": "apply_reason",
                    "value": "test",
                },
            ],
            "creator": "admin",
            "attention": True,
        }
        url = "/api/ticket/receipts/"
        rsp = self.client.post(
            path=url, data=json.dumps(data), content_type="application/json"
        )
        self.assertEqual(rsp.data["code"], "OK")
        self.assertEqual(rsp.data["message"], "success")

    def tearDown(self):
        Ticket.objects.all().delete()
        CatalogService.objects.all().delete()
        self.patcher.stop()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_overview_count(self):
        url = "/api/ticket/operational/overview_count/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_compared_same_week(self):
        url = "/api/ticket/operational/compared_same_week/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_service_statistics(self):
        url = "/api/ticket/operational/service_statistics/?{}&page=1".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)
        self.assertIsInstance(rsp.data["data"]["items"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.utils.client_backend_query.get_all_apps")
    def test_biz_statistics(self, all_apps):
        all_apps.return_value = [
            {
                "bk_biz_developer": "",
                "bk_biz_id": 2,
                "bk_biz_maintainer": "admin",
                "bk_biz_name": "test",
                "bk_biz_productor": "",
                "bk_biz_tester": "",
                "create_time": "2020-09-24T23:08:55.458+08:00",
                "default": 0,
                "language": "1",
                "last_time": "2021-07-18T11:45:13.27+08:00",
                "life_cycle": "2",
                "operator": "",
                "time_zone": "Asia/Shanghai",
            }
        ]
        url = "/api/ticket/operational/biz_statistics/?{}&page=1".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)
        self.assertIsInstance(rsp.data["data"]["items"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_category_statistics(self):
        url = "/api/ticket/operational/category_statistics/?{}".format(self.data_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_status_statistics(self):
        url = "/api/ticket/operational/status_statistics/?{}".format(self.data_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_service_count_statistics(self):
        url = "/api/ticket/operational/service_count_statistics/?{}&timedelta=days&resource_type=ticket".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

        url = "/api/ticket/operational/service_count_statistics/?{}&timedelta=days&resource_type=biz".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_top_creator_statistics(self):
        url = "/api/ticket/operational/top_creator_statistics/?{}".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_distribute_statistics(self):
        url = "/api/ticket/operational/distribute_statistics/?{}".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_resource_count_statistics(self):
        url = "/api/ticket/operational/resource_count_statistics/?{}&timedelta=days&resource_type=creator".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

        url = "/api/ticket/operational/resource_count_statistics/?{}&timedelta=days&resource_type=user".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

        url = "/api/ticket/operational/resource_count_statistics/?{}&timedelta=days&resource_type=service".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.utils.client_backend_query.update_user_departments")
    def test_sync_organization(self, update_user_departments):
        update_user_departments.return_value = [
            {"id": "1", "name": "总公司", "family": []}
        ]
        url = "/api/ticket/operational/sync_organization/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_get_tickets(self):
        tickets_filter = "{}&title=test&creator=admin&sn=123456&is_draft=1&service_type=request".format(
            self.data_filter
        )
        url = "/api/ticket/operational/get_tickets/?{}".format(tickets_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_comments(self):
        url = "/api/ticket/operational/comments/?{}".format(self.data_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_ticket_category(self):
        url = "/api/ticket/operational/ticket_category/?{}".format(self.data_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_month_ticket_category(self):
        url = "/api/ticket/operational/month_ticket_category/?{}&service_type=request".format(
            self.month_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_ticket_status(self):
        url = "/api/ticket/operational/ticket_status/?{}&service_type=request".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_whole_close_ratio(self):
        url = "/api/ticket/operational/whole_close_ratio/?{}".format(self.data_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_month_close_ratio(self):
        url = "/api/ticket/operational/month_close_ratio/?{}".format(self.month_filter)
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.component.tasks.adapter_api")
    def test_ticket_processor_rank(self, adapter_api):
        adapter_api.get_all_users.return_value = [
            {
                "id": "admin",
                "name": "admin(admin)",
                "bk_username": "admin",
                "chname": "admin",
            }
        ]
        url = "/api/ticket/operational/ticket_processor_rank/?{}".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_ticket_score(self):
        url = "/api/ticket/operational/ticket_score/?{}&service_type=request".format(
            self.month_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_ticket_time(self):
        url = "/api/ticket/operational/ticket_time/?{}&service_type=request".format(
            self.month_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], dict)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_new_tickets(self):
        url = "/api/ticket/operational/new_tickets/?{}&service_type=request".format(
            self.data_filter
        )
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)


class TicketLogAuthzTest(TestCase):
    """spec round1 H-1：get_ticket_log 必须经过 ticket 对象级权限。"""

    def setUp(self):
        # 列表可见范围会读取组织架构/IAM 鉴权，测试环境不应发起真实外部调用
        self._dept_patcher = mock.patch(
            "itsm.role.models.get_user_departments", return_value=[]
        )
        self._dept_patcher.start()
        self.addCleanup(self._dept_patcher.stop)
        self._iam_patcher = mock.patch(
            "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
            return_value={},
        )
        self._iam_patcher.start()
        self.addCleanup(self._iam_patcher.stop)
        # 清理其它用例写入的 IAM 鉴权缓存，避免跨用例放行串扰
        cache.clear()

        Ticket.objects.all().delete()
        self.creator_ticket = Ticket.objects.create(
            sn="SN-LOG-OWN", title="own", service_id=1, service_type="request",
            creator="admin", current_status="RUNNING", is_draft=False,
        )
        self.other_ticket = Ticket.objects.create(
            sn="SN-LOG-OTHER", title="other", service_id=1, service_type="request",
            creator="bob", current_status="RUNNING", is_draft=False,
        )

    def tearDown(self):
        Ticket.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.ticket.permissions.TicketPermissionValidate.has_object_permission",
        return_value=False,
    )
    def test_get_ticket_log_rejects_unrelated_user(self, _hop):
        url = "/api/ticket/receipts/get_ticket_log/?ticket_id={}".format(
            self.other_ticket.id
        )
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, 403)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.ticket.permissions.TicketPermissionValidate.has_object_permission",
        return_value=True,
    )
    def test_get_ticket_log_allows_authorized_user(self, _hop):
        url = "/api/ticket/receipts/get_ticket_log/?ticket_id={}".format(
            self.creator_ticket.id
        )
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, 200)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_get_ticket_log_list_only_returns_user_visible_tickets(self):
        # 列表模式：Ticket.objects.get_tickets(username, queryset) 应限定为当前用户可见
        # admin 不是 itsm 超管 → 拿不到 bob 创建且自己未参与的单据
        with mock.patch(
            "itsm.role.models.UserRole.is_itsm_superuser", return_value=False
        ):
            url = "/api/ticket/receipts/get_ticket_log/"
            resp = self.client.get(url)

            self.assertEqual(resp.status_code, 200)
            sns = [item.get("sn") for item in resp.data.get("data", {}).get("items", [])]
            self.assertNotIn("SN-LOG-OTHER", sns)


class OperationalDataAuthzTest(TestCase):
    """spec round1 H-2：OperationalDataViewSet 收紧到 IamAuthSystemPermit。"""

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.component.drf.permissions.IamAuthSystemPermit.iam_auth",
        return_value=False,
    )
    def test_get_tickets_rejects_when_iam_denied(self, _iam):
        resp = self.client.get("/api/ticket/operational/get_tickets/")
        self.assertEqual(resp.status_code, 403)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.component.drf.permissions.IamAuthSystemPermit.iam_auth",
        return_value=False,
    )
    def test_workflows_rejects_when_iam_denied(self, _iam):
        resp = self.client.get("/api/ticket/operational/workflows/")
        self.assertEqual(resp.status_code, 403)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch(
        "itsm.component.drf.permissions.IamAuthSystemPermit.iam_auth",
        return_value=False,
    )
    def test_comments_rejects_when_iam_denied(self, _iam):
        resp = self.client.get("/api/ticket/operational/comments/")
        self.assertEqual(resp.status_code, 403)


class DeriveTicketAuthzTest(TestCase):
    """spec round2 H-B：bind/unbind_derive_tickets 需对每个目标单据校验 can_view。"""

    def setUp(self):
        Ticket.objects.all().delete()
        self.from_ticket = Ticket.objects.create(
            sn="SN-FROM", title="from", service_id=1, service_type="request",
            creator="admin", current_status="RUNNING",
        )
        self.invisible_ticket = Ticket.objects.create(
            sn="SN-INVISIBLE", title="invisible", service_id=1,
            service_type="request", creator="bob", current_status="RUNNING",
        )

    def tearDown(self):
        Ticket.objects.all().delete()

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.ticket.models.Ticket.can_derive", return_value=True)
    @mock.patch("itsm.ticket.models.Ticket.can_view", return_value=False)
    def test_bind_rejects_invisible_target_ticket(self, _can_view, _can_derive):
        url = "/api/ticket/receipts/bind_derive_tickets/"
        resp = self.client.post(
            url,
            data=json.dumps(
                {
                    "from_ticket": self.from_ticket.id,
                    "to_tickets": [self.invisible_ticket.id],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.ticket.models.Ticket.can_derive", return_value=True)
    @mock.patch("itsm.ticket.models.Ticket.can_view", return_value=False)
    def test_unbind_rejects_invisible_target_ticket(self, _can_view, _can_derive):
        url = "/api/ticket/receipts/unbind_derive_ticket/"
        resp = self.client.post(
            url,
            data=json.dumps(
                {
                    "from_ticket": self.from_ticket.id,
                    "to_ticket": self.invisible_ticket.id,
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.ticket.models.Ticket.can_derive", return_value=False)
    def test_bind_rejects_when_from_ticket_not_derivable(self, _can_derive):
        url = "/api/ticket/receipts/bind_derive_tickets/"
        resp = self.client.post(
            url,
            data=json.dumps(
                {
                    "from_ticket": self.from_ticket.id,
                    "to_tickets": [self.invisible_ticket.id],
                }
            ),
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["result"], False)


class UnmergeTicketsAuthzTest(TestCase):
    """spec round2 H-D：unmerge_tickets 必须经过 unmerge_authorize_validate。"""

    def test_authorize_validate_rejects_non_owner(self):
        from itsm.ticket.validators import unmerge_authorize_validate
        from rest_framework.exceptions import ValidationError as DRFValidationError

        master = mock.MagicMock(service_id=999)
        service = mock.MagicMock(owners=",alice,")
        with mock.patch(
            "itsm.ticket.models.Ticket.objects.get", return_value=master
        ), mock.patch(
            "itsm.service.models.Service.objects.get", return_value=service
        ), mock.patch(
            "itsm.role.models.UserRole.is_itsm_superuser", return_value=False
        ):
            with self.assertRaises(DRFValidationError):
                unmerge_authorize_validate(1, "bob")

    def test_authorize_validate_allows_service_owner(self):
        from itsm.ticket.validators import unmerge_authorize_validate

        master = mock.MagicMock(service_id=999)
        service = mock.MagicMock(owners=",alice,")
        with mock.patch(
            "itsm.ticket.models.Ticket.objects.get", return_value=master
        ), mock.patch(
            "itsm.service.models.Service.objects.get", return_value=service
        ), mock.patch(
            "itsm.role.models.UserRole.is_itsm_superuser", return_value=False
        ):
            unmerge_authorize_validate(1, "alice")

    def test_authorize_validate_allows_itsm_superuser(self):
        from itsm.ticket.validators import unmerge_authorize_validate

        master = mock.MagicMock(service_id=999)
        service = mock.MagicMock(owners=",alice,")
        with mock.patch(
            "itsm.ticket.models.Ticket.objects.get", return_value=master
        ), mock.patch(
            "itsm.service.models.Service.objects.get", return_value=service
        ), mock.patch(
            "itsm.role.models.UserRole.is_itsm_superuser", return_value=True
        ):
            unmerge_authorize_validate(1, "bob")


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "ticket-manager-scope-cache",
        }
    }
)
class TicketManagerScopeTest(TestCase):
    """TicketManager.get_tickets 的通用过滤条件必须在当前用户可见范围内生效。

    回归背景：overall_current_status__in / exclude_ticket_id__in 曾在命中时直接
    return 未收敛的 queryset，普通用户可借此拿到他人单据（列表与导出同源）。
    """

    def setUp(self):
        # 可见范围过滤会读取组织架构，测试环境不应发起真实 ESB 调用
        self._dept_patcher = mock.patch(
            "itsm.role.models.get_user_departments", return_value=[]
        )
        self._dept_patcher.start()
        self.addCleanup(self._dept_patcher.stop)

        Ticket.objects.all().delete()
        cache.clear()
        self.own_ticket = Ticket.objects.create(
            sn="SN-SCOPE-OWN",
            title="own",
            service_id=1,
            service_type="request",
            creator="admin",
            current_status="RUNNING",
            is_draft=False,
        )
        self.other_ticket = Ticket.objects.create(
            sn="SN-SCOPE-OTHER",
            title="other",
            service_id=1,
            service_type="request",
            creator="bob",
            current_status="RUNNING",
            is_draft=False,
        )

    def tearDown(self):
        Ticket.objects.all().delete()

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    def test_overall_status_filter_only_returns_visible_tickets(self, _iam):
        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            overall_current_status__in="RUNNING",
        )
        sns = set(queryset.values_list("sn", flat=True))
        self.assertIn("SN-SCOPE-OWN", sns)
        self.assertNotIn("SN-SCOPE-OTHER", sns)

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    def test_exclude_ticket_id_filter_only_returns_visible_tickets(self, _iam):
        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            exclude_ticket_id__in="0",
        )
        sns = set(queryset.values_list("sn", flat=True))
        self.assertIn("SN-SCOPE-OWN", sns)
        self.assertNotIn("SN-SCOPE-OTHER", sns)

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    def test_exclude_ticket_id_and_status_filter_combined(self, _iam):
        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            overall_current_status__in="RUNNING",
            exclude_ticket_id__in=str(self.own_ticket.id),
        )
        sns = set(queryset.values_list("sn", flat=True))
        self.assertNotIn("SN-SCOPE-OWN", sns)
        self.assertNotIn("SN-SCOPE-OTHER", sns)

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    @override_settings(USE_IAM=False)
    def test_filters_skip_iam_when_iam_disabled(self, _iam):
        """未开启 IAM 的私有化环境：可见范围只走本地数据，不发起权限中心请求。"""
        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            exclude_ticket_id__in="0",
        )
        sns = set(queryset.values_list("sn", flat=True))
        self.assertIn("SN-SCOPE-OWN", sns)
        self.assertNotIn("SN-SCOPE-OTHER", sns)
        _iam.assert_not_called()

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    def test_followed_ticket_is_visible(self, _iam):
        """仅关注、未参与的单据也要出现在过滤后的列表里。"""
        AttentionUsers.objects.create(
            ticket_id=self.other_ticket.id, follower="admin"
        )

        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            exclude_ticket_id__in="0",
        )
        self.assertIn("SN-SCOPE-OTHER", set(queryset.values_list("sn", flat=True)))

        queryset = Ticket.objects.get_tickets(
            "admin",
            Ticket.objects.all(),
            overall_current_status__in="RUNNING",
        )
        self.assertIn("SN-SCOPE-OTHER", set(queryset.values_list("sn", flat=True)))

    def test_empty_username_returns_nothing(self):
        """openapi get_tickets_by_user 传 user='' 时不能退化成全表。"""
        for extra in (
            {},
            {"exclude_ticket_id__in": "0"},
            {"overall_current_status__in": "RUNNING"},
            {"view_type": "my_todo"},
        ):
            queryset = Ticket.objects.get_tickets("", Ticket.objects.all(), **extra)
            self.assertFalse(queryset.exists(), extra)

        todo_queryset = Ticket.objects.get_todo_tickets(Ticket.objects.all(), "")
        self.assertFalse(todo_queryset.exists())


@override_settings(
    CACHES={
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "iam-auth-ticket-cache",
        }
    }
)
class IamAuthTicketCacheTest(TestCase):
    """服务级 IAM 授权结果缓存：同一用户同一服务集合不重复请求权限中心。"""

    def setUp(self):
        Ticket.objects.all().delete()
        cache.clear()
        Ticket.objects.create(
            sn="SN-IAM-CACHE",
            title="cache",
            service_id=1,
            service_type="request",
            creator="bob",
            current_status="RUNNING",
            is_draft=False,
        )

    def tearDown(self):
        Ticket.objects.all().delete()
        cache.clear()

    def _services(self, queryset):
        return set(queryset.values_list("sn", flat=True))

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={"1": {"ticket_view": True}},
    )
    def test_second_call_hits_cache(self, _iam):
        queryset = Ticket.objects.all()
        first = self._services(
            Ticket.objects.get_iam_auth_tickets(queryset, "admin")
        )
        second = self._services(
            Ticket.objects.get_iam_auth_tickets(queryset, "admin")
        )
        self.assertEqual(first, {"SN-IAM-CACHE"})
        self.assertEqual(first, second)
        self.assertEqual(_iam.call_count, 1)

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={"1": {"ticket_view": True}},
    )
    def test_different_users_do_not_share_cache(self, _iam):
        queryset = Ticket.objects.all()
        Ticket.objects.get_iam_auth_tickets(queryset, "admin")
        Ticket.objects.get_iam_auth_tickets(queryset, "someone")
        self.assertEqual(_iam.call_count, 2)

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    def test_empty_queryset_skips_iam(self, _iam):
        queryset = Ticket.objects.none()
        self.assertFalse(
            Ticket.objects.get_iam_auth_tickets(queryset, "admin").exists()
        )
        _iam.assert_not_called()

    @mock.patch(
        "itsm.auth_iam.utils.IamRequest.batch_resource_multi_actions_allowed",
        return_value={},
    )
    @mock.patch("itsm.ticket.managers.cache.set")
    def test_empty_auth_uses_short_ttl(self, cache_set, _iam):
        Ticket.objects.get_iam_auth_tickets(Ticket.objects.all(), "admin")
        self.assertEqual(cache_set.call_args[0][2], IAM_AUTH_CACHE_TTL_ON_EMPTY)
