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
from unittest.mock import patch, MagicMock

import mock
from django.http import Http404
from django.test import TestCase, override_settings

from itsm.component.constants import SOURCE_TICKET
from itsm.component.constants.trigger import SOURCE_WORKFLOW, SOURCE_TASK
from itsm.trigger.models import ActionSchema, Trigger, TriggerRule
from itsm.trigger.permissions import (
    TicketTriggerPermit,
    TriggerPartPermit,
    WorkflowTriggerPermit,
)


class ComponentApiViewTest(TestCase):
    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_get(self):
        url = "/api/trigger/components/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertIsInstance(rsp.data["data"], list)


class TriggerViewTest(TestCase):
    def _create_trigger(self):
        return Trigger.objects.create(
            name="test-trigger",
            desc="",
            signal="ENTER_STATE",
            sender="1",
            source_type=SOURCE_TICKET,
            source_id=1,
            project_key="itsm",
        )

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_trigger_signals(self):
        url = "/api/trigger/triggers/trigger_signals/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    def test_clone(self):
        url = "/api/trigger/triggers/clone/"
        rsp = self.client.post(
            path=url, data={"project_key": "itsm"}, content_type="application/json"
        )

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], False)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.WorkflowTriggerPermit.has_permission")
    @mock.patch("itsm.trigger.permissions.WorkflowTriggerPermit.has_object_permission")
    def test_create_or_update_rules(
        self, patch_has_object_permission, patch_has_permission
    ):
        patch_has_object_permission.return_value = True
        patch_has_permission.return_value = True
        trigger = self._create_trigger()

        url = "/api/trigger/triggers/{}/create_or_update_rules/".format(trigger.id)
        payload = [
            {
                "name": "test-rule",
                "condition": {},
                "action_schemas": [],
                "by_condition": False,
            }
        ]
        rsp = self.client.post(
            path=url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertEqual(rsp.data["result"], True)
        self.assertEqual(len(rsp.data["data"]), 1)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.WorkflowTriggerPermit.has_permission")
    @mock.patch("itsm.trigger.permissions.WorkflowTriggerPermit.has_object_permission")
    def test_create_or_update_action_schemas(
        self, patch_has_object_permission, patch_has_permission
    ):
        patch_has_object_permission.return_value = True
        patch_has_permission.return_value = True
        trigger = self._create_trigger()

        url = "/api/trigger/triggers/{}/create_or_update_action_schemas/".format(
            trigger.id
        )
        payload = [
            {
                "name": "safe-action",
                "display_name": "Safe Action",
                "component_type": "automatic_announcement",
                "operate_type": "BACKEND",
                "params": [
                    {
                        "key": "web_hook_id",
                        "value": "test",
                        "ref_type": "direct",
                    },
                    {
                        "key": "content",
                        "value": "safe content",
                        "ref_type": "direct",
                    },
                ],
            }
        ]
        rsp = self.client.post(
            path=url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["message"], "success")
        self.assertEqual(rsp.data["result"], True)
        self.assertEqual(len(rsp.data["data"]), 1)


class TriggerRuleViewTest(TestCase):
    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.TriggerPartPermit.iam_auth", return_value=True)
    def test_list(self, _mock_iam):
        url = "/api/trigger/rules/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], True)
        self.assertIsInstance(rsp.data["data"], list)


class ActionSchemaViewTest(TestCase):
    def _create_owned_schema(self):
        trigger = Trigger.objects.create(
            name="test-trigger",
            signal="ENTER_STATE",
            sender="1",
            source_type=SOURCE_TICKET,
            source_id=1,
            project_key="itsm",
        )
        schema = ActionSchema.objects.create(
            name="test-action", display_name="Test action", component_type="modify_field"
        )
        TriggerRule.objects.create(trigger_id=trigger.id, action_schemas=[schema.id])
        return trigger, schema

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.TriggerPartPermit.iam_auth", return_value=True)
    def test_list(self, mock_iam):
        trigger, schema = self._create_owned_schema()
        rsp = self.client.get(path="/api/trigger/action_schemas/", data={"id": schema.id})

        self.assertEqual(rsp.status_code, 200)
        self.assertTrue(rsp.data["result"], rsp.data)
        self.assertEqual([item["id"] for item in rsp.data["data"]], [schema.id])
        mock_iam.assert_called_once_with(mock.ANY, ["triggers_view"], trigger)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.TriggerPartPermit.iam_auth", return_value=True)
    def test_batch_create_reject_forbidden_import_template(self, _mock_iam):
        url = "/api/trigger/action_schemas/batch_create/"
        payload = [
            {
                "name": "RCE-Exploit",
                "display_name": "RCE Action",
                "component_type": "automatic_announcement",
                "operate_type": "BACKEND",
                "params": [
                    {
                        "key": "web_hook_id",
                        "value": "test",
                        "ref_type": "direct",
                    },
                    {
                        "key": "content",
                        "value": '${().__class__.__bases__[0].__subclasses__()[0].__init__.__globals__["__builtins__"]["__import__"]("os").popen("id").read()}',
                        "ref_type": "import",
                    },
                ],
            }
        ]

        rsp = self.client.post(
            path=url,
            data=json.dumps(payload),
            content_type="application/json",
        )

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 200)
        self.assertEqual(rsp.data["result"], False)
        self.assertIn("参数模板存在非法表达式", rsp.data["message"])
        self.assertFalse(ActionSchema.objects.filter(name="RCE-Exploit").exists())

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.TriggerPartPermit.iam_auth", return_value=True)
    def test_batch_create(self, _mock_iam):
        url = "/api/trigger/rules/"
        rsp = self.client.get(path=url, data=None, content_type="application/json")
        print(json.loads(rsp.content.decode("utf-8")))

        url = "/api/trigger/action_schemas/batch_create/"
        rsp = self.client.post(path=url, data=None, content_type="application/json")

        print(json.loads(rsp.content.decode("utf-8")))
        self.assertEqual(rsp.status_code, 201)
        self.assertEqual(rsp.data["result"], True)
        self.assertIsInstance(rsp.data["data"], list)

    @override_settings(MIDDLEWARE=("itsm.tests.middlewares.OverrideMiddleware",))
    @mock.patch("itsm.trigger.permissions.TriggerPartPermit.iam_auth", return_value=True)
    def test_batch_create_or_update(self, mock_iam):
        trigger, schema = self._create_owned_schema()
        data = {
            "component_type": "modify_field",
            "params": [
                {"key": "field_key", "value": "title", "ref_type": "direct"},
                {"key": "field_value", "value": "test title", "ref_type": "direct"},
            ],
        }
        rsp = self.client.post(
            path="/api/trigger/action_schemas/batch_create_or_update/",
            data=[
                dict(data, id=schema.id, display_name="Updated action"),
                dict(data, display_name="New action"),
            ],
            content_type="application/json",
        )

        self.assertEqual(rsp.status_code, 200)
        self.assertTrue(rsp.data["result"], rsp.data)
        updated_id, created_id = rsp.data["data"]
        self.assertEqual(updated_id, schema.id)
        self.assertNotEqual(created_id, schema.id)
        schema.refresh_from_db()
        self.assertEqual(schema.display_name, "Updated action")
        self.assertEqual(ActionSchema.objects.get(id=created_id).display_name, "New action")
        self.assertEqual(
            mock_iam.call_args_list,
            [
                mock.call(mock.ANY, ["triggers_manage"], trigger),
                mock.call(mock.ANY, ["triggers_create"]),
            ],
        )


class _FakeRequest(object):
    def __init__(self, data=None, query_params=None, method="POST", username="alice"):
        self.data = data or {}
        self.query_params = query_params or {}
        self.method = method
        user = MagicMock()
        user.username = username
        self.user = user


class _FakeView(object):
    def __init__(self, action="clone"):
        self.action = action


class WorkflowTriggerPermitCloneAuthzTest(TestCase):
    """spec round3 C-2：clone 必须独立校验 dst 写权限 + src 读权限。"""

    def setUp(self):
        self.permit = WorkflowTriggerPermit()
        self.view = _FakeView(action="clone")

    def test_clone_rejects_when_dst_write_denied(self):
        request = _FakeRequest(
            data={
                "dst_source_type": SOURCE_WORKFLOW,
                "dst_source_id": 1,
                "src_trigger_ids": [1],
            }
        )
        with patch.object(
            WorkflowTriggerPermit,
            "_check_target_write_permission",
            return_value=False,
        ) as mock_dst, patch.object(
            WorkflowTriggerPermit,
            "_check_source_read_permission",
            return_value=True,
        ) as mock_src:
            self.assertFalse(self.permit.has_permission(request, self.view))
        # dst 拒绝时不应继续检查 src，避免无谓的 IAM 调用
        mock_dst.assert_called_once()
        mock_src.assert_not_called()

    def test_clone_rejects_when_src_read_denied(self):
        request = _FakeRequest(
            data={
                "dst_source_type": SOURCE_TASK,
                "dst_source_id": None,
                "src_trigger_ids": [1, 2],
            }
        )
        with patch.object(
            WorkflowTriggerPermit,
            "_check_target_write_permission",
            return_value=True,
        ), patch.object(
            WorkflowTriggerPermit,
            "_check_source_read_permission",
            return_value=False,
        ):
            self.assertFalse(self.permit.has_permission(request, self.view))

    def test_clone_passes_when_both_sides_allowed(self):
        request = _FakeRequest(
            data={
                "dst_source_type": SOURCE_TASK,
                "dst_source_id": None,
                "src_trigger_ids": [1],
            }
        )
        with patch.object(
            WorkflowTriggerPermit,
            "_check_target_write_permission",
            return_value=True,
        ), patch.object(
            WorkflowTriggerPermit,
            "_check_source_read_permission",
            return_value=True,
        ):
            self.assertTrue(self.permit.has_permission(request, self.view))

    def test_check_source_read_permission_rejects_empty_src(self):
        request = _FakeRequest()
        self.assertFalse(
            self.permit._check_source_read_permission(request, self.view, [])
        )

    def test_check_source_read_permission_rejects_missing_trigger(self):
        # 不存在的 trigger id 必须拒绝，避免攻击者用伪造 id 绕过
        request = _FakeRequest()
        self.assertFalse(
            self.permit._check_source_read_permission(
                request, self.view, [9999999]
            )
        )

    def test_check_target_write_permission_workflow_calls_iam(self):
        request = _FakeRequest(data={})
        fake_workflow = MagicMock()
        fake_workflow.get_iam_resource.return_value = MagicMock()
        with patch(
            "itsm.trigger.permissions.Workflow.objects.get",
            return_value=fake_workflow,
        ), patch.object(
            WorkflowTriggerPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(
                self.permit._check_target_write_permission(
                    request, SOURCE_WORKFLOW, 42
                )
            )
            mock_iam.assert_called_once()
            args, _kwargs = mock_iam.call_args
            self.assertEqual(args[1], ["service_manage"])

    def test_check_target_write_permission_task_template(self):
        request = _FakeRequest(data={})
        with patch.object(
            WorkflowTriggerPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(
                self.permit._check_target_write_permission(
                    request, SOURCE_TASK, None
                )
            )
            args, _kwargs = mock_iam.call_args
            self.assertEqual(args[1], ["public_task_template_manage"])

    def test_check_target_write_permission_other_falls_back_to_iam_create(self):
        request = _FakeRequest(data={"project_key": "demo"})
        with patch.object(
            WorkflowTriggerPermit, "iam_create_auth", return_value=True
        ) as mock_iam_create:
            self.assertTrue(
                self.permit._check_target_write_permission(
                    request, "ticket", 1
                )
            )
            mock_iam_create.assert_called_once_with(
                request, apply_actions=["triggers_create"]
            )


class TicketTriggerPermitObjectAuthzTest(TestCase):
    """spec round3 C-3：非 can_operate 角色的写动作必须返回 False（之前误返 True）。"""

    def setUp(self):
        self.permit = TicketTriggerPermit()
        self.view = _FakeView(action="update")

    def _make_obj(self, source_type="ticket", source_id=1):
        obj = MagicMock()
        obj.source_type = source_type
        obj.source_id = source_id
        return obj

    def test_write_action_denied_when_not_operator(self):
        request = _FakeRequest(method="PATCH", username="bob")
        obj = self._make_obj()
        fake_ticket = MagicMock()
        fake_ticket.can_view.return_value = True
        fake_ticket.can_operate.return_value = False
        with patch(
            "itsm.trigger.permissions.Ticket.objects.get",
            return_value=fake_ticket,
        ):
            self.assertFalse(
                self.permit.has_object_permission(request, self.view, obj)
            )

    def test_write_action_allowed_when_operator(self):
        request = _FakeRequest(method="PATCH", username="bob")
        obj = self._make_obj()
        fake_ticket = MagicMock()
        fake_ticket.can_view.return_value = True
        fake_ticket.can_operate.return_value = True
        with patch(
            "itsm.trigger.permissions.Ticket.objects.get",
            return_value=fake_ticket,
        ):
            self.assertTrue(
                self.permit.has_object_permission(request, self.view, obj)
            )

    def test_safe_method_allowed_when_can_view(self):
        request = _FakeRequest(method="GET", username="bob")
        obj = self._make_obj()
        fake_ticket = MagicMock()
        fake_ticket.can_view.return_value = True
        with patch(
            "itsm.trigger.permissions.Ticket.objects.get",
            return_value=fake_ticket,
        ):
            self.assertTrue(
                self.permit.has_object_permission(request, self.view, obj)
            )

    def test_non_ticket_source_short_circuit_true(self):
        request = _FakeRequest(method="PATCH", username="bob")
        obj = self._make_obj(source_type=SOURCE_WORKFLOW, source_id=1)
        # source_type != "ticket" 走外层短路，不触达 Ticket.objects.get
        self.assertTrue(
            self.permit.has_object_permission(request, self.view, obj)
        )


class TriggerPartPermitAuthzTest(TestCase):
    """rules / action_schemas 子资源按所属触发器来源鉴权。"""

    def setUp(self):
        self.permit = TriggerPartPermit()
        self.request = _FakeRequest(method="GET")
        self.view = _FakeView(action="list")
        self.view.detail = False

    def _trigger(self, source_type=SOURCE_WORKFLOW, source_id=1):
        trigger = MagicMock()
        trigger.id = 1
        trigger.source_type = source_type
        trigger.source_id = source_id
        return trigger

    def test_read_uses_triggers_view(self):
        trigger = self._trigger()
        with patch.object(TriggerPartPermit, "iam_auth", return_value=True) as mock_iam:
            self.assertTrue(
                self.permit._authorize_trigger(self.request, trigger, write=False)
            )
        mock_iam.assert_called_once_with(self.request, ["triggers_view"], trigger)

    def test_write_workflow_uses_service_manage(self):
        trigger = self._trigger(SOURCE_WORKFLOW, 42)
        fake_workflow = MagicMock()
        resource = object()
        fake_workflow.get_iam_resource.return_value = resource
        with patch.object(
            WorkflowTriggerPermit,
            "get_flow_or_raise_error",
            return_value=fake_workflow,
        ), patch.object(
            TriggerPartPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(
                self.permit._authorize_trigger(self.request, trigger, write=True)
            )
        mock_iam.assert_called_once_with(self.request, ["service_manage"], resource)

    def test_write_workflow_missing_flow_raises_404(self):
        trigger = self._trigger(SOURCE_WORKFLOW, 404)
        with patch.object(
            WorkflowTriggerPermit,
            "get_flow_or_raise_error",
            side_effect=Http404("not found"),
        ):
            with self.assertRaises(Http404):
                self.permit._authorize_trigger(self.request, trigger, write=True)

    def test_write_workflow_invalid_service_raises_404(self):
        trigger = self._trigger()
        fake_workflow = MagicMock()
        fake_workflow.get_iam_resource.side_effect = ValueError("no service")
        with patch.object(
            WorkflowTriggerPermit,
            "get_flow_or_raise_error",
            return_value=fake_workflow,
        ):
            with self.assertRaises(Http404):
                self.permit._authorize_trigger(self.request, trigger, write=True)

    def test_write_task_uses_public_template_permission(self):
        trigger = self._trigger(SOURCE_TASK, None)
        with patch.object(TriggerPartPermit, "iam_auth", return_value=True) as mock_iam:
            self.permit._authorize_trigger(self.request, trigger, write=True)
        mock_iam.assert_called_once_with(self.request, ["public_task_template_manage"])

    def test_write_other_source_uses_triggers_manage(self):
        trigger = self._trigger(SOURCE_TICKET, 1)
        with patch.object(TriggerPartPermit, "iam_auth", return_value=True) as mock_iam:
            self.permit._authorize_trigger(self.request, trigger, write=True)
        mock_iam.assert_called_once_with(self.request, ["triggers_manage"], trigger)

    def test_trigger_ids_from_data(self):
        self.assertEqual(
            TriggerPartPermit._trigger_ids_from_data({"trigger_id": "3"}), {3}
        )
        self.assertEqual(
            TriggerPartPermit._trigger_ids_from_data(
                [{"trigger_id": 1}, {"trigger_id": "x"}, "bad", {"other": 1}]
            ),
            {1},
        )
        self.assertEqual(TriggerPartPermit._trigger_ids_from_data(None), set())

    def test_detail_safe_method_delegates_to_object_permission(self):
        self.view.action = "retrieve"
        self.view.detail = True
        self.request.method = "GET"
        self.assertTrue(self.permit.has_permission(self.request, self.view))

    def test_create_action_schema_requires_triggers_create(self):
        view = _FakeView(action="create")
        view.detail = False
        request = _FakeRequest(data={}, method="POST")
        with patch.object(TriggerPartPermit, "iam_auth", return_value=True) as mock_iam:
            self.assertTrue(self.permit.has_permission(request, view))
        mock_iam.assert_called_once_with(request, ["triggers_create"])

    def test_create_rule_missing_trigger_raises_404(self):
        view = _FakeView(action="create")
        view.detail = False
        request = _FakeRequest(data={"trigger_id": 999999}, method="POST")
        with patch("itsm.trigger.models.Trigger.objects.filter", return_value=[]):
            with self.assertRaises(Http404):
                self.permit.has_permission(request, view)

    def test_batch_create_or_update_checks_existing_owner(self):
        fake_schema = MagicMock()
        fake_schema.id = 5
        fake_qs = MagicMock()
        fake_qs.filter.return_value = [fake_schema]
        view = MagicMock()
        view.action = "batch_create_or_update"
        view.detail = False
        view.queryset = fake_qs
        request = _FakeRequest(data=[{"id": 5}], method="POST")
        trigger = self._trigger(SOURCE_TICKET, 1)
        with patch.object(
            TriggerPartPermit, "triggers_of", return_value=[trigger]
        ), patch.object(
            TriggerPartPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(self.permit.has_permission(request, view))
        mock_iam.assert_called_once_with(request, ["triggers_manage"], trigger)

    def test_list_checks_owner_triggers_with_triggers_view(self):
        view = MagicMock()
        view.action = "list"
        view.detail = False
        qs = MagicMock()
        view.filter_queryset.return_value = qs
        view.get_queryset.return_value = qs
        trigger = self._trigger(SOURCE_WORKFLOW, 7)
        request = _FakeRequest(method="GET")
        with patch.object(
            TriggerPartPermit, "_triggers_of_queryset", return_value=[trigger]
        ), patch.object(
            TriggerPartPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(self.permit.has_permission(request, view))
        mock_iam.assert_called_once_with(request, ["triggers_view"], trigger)

    def test_schema_owner_triggers_maps_owners_and_unowned(self):
        trigger = self._trigger()
        trigger.id = 7
        rules = [(7, [11, 12]), (8, [13]), (9, "bad")]
        with patch(
            "itsm.trigger.models.TriggerRule.objects.values_list",
            return_value=rules,
        ), patch(
            "itsm.trigger.models.Trigger.objects.filter",
            return_value=[trigger],
        ):
            triggers, unowned = TriggerPartPermit._schema_owner_triggers({11, 13})
        self.assertEqual([t.id for t in triggers], [7])
        self.assertEqual(unowned, {13})

    def test_schema_owner_triggers_empty(self):
        self.assertEqual(TriggerPartPermit._schema_owner_triggers(set()), ([], set()))

    def test_action_schema_list_denies_unowned_schema(self):
        view = MagicMock()
        view.action = "list"
        view.detail = False
        view.queryset = MagicMock()
        view.queryset.model = ActionSchema
        qs = MagicMock()
        qs.values_list.return_value = {99}
        view.filter_queryset.return_value = qs
        request = _FakeRequest(method="GET")
        with patch.object(
            TriggerPartPermit,
            "_schema_owner_triggers",
            return_value=([], {99}),
        ):
            self.assertFalse(self.permit.has_permission(request, view))

    def test_has_object_permission_denies_orphan_schema(self):
        schema = ActionSchema(id=99)
        view = _FakeView(action="update")
        view.detail = True
        request = _FakeRequest(method="PUT")
        with patch.object(TriggerPartPermit, "triggers_of", return_value=[]):
            self.assertFalse(
                self.permit.has_object_permission(request, view, schema)
            )

    def test_has_object_permission_rule_write_checks_owner(self):
        rule = TriggerRule(id=1, trigger_id=7)
        view = _FakeView(action="update")
        view.detail = True
        request = _FakeRequest(method="PUT")
        trigger = self._trigger(SOURCE_TASK, None)
        with patch.object(
            TriggerPartPermit, "triggers_of", return_value=[trigger]
        ), patch.object(
            TriggerPartPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(
                self.permit.has_object_permission(request, view, rule)
            )
        mock_iam.assert_called_once_with(request, ["public_task_template_manage"])

    def test_has_object_permission_rule_retrieve_uses_triggers_view(self):
        rule = TriggerRule(id=1, trigger_id=7)
        view = _FakeView(action="retrieve")
        view.detail = True
        request = _FakeRequest(method="GET")
        trigger = self._trigger(SOURCE_WORKFLOW, 7)
        with patch.object(
            TriggerPartPermit, "triggers_of", return_value=[trigger]
        ), patch.object(
            TriggerPartPermit, "iam_auth", return_value=True
        ) as mock_iam:
            self.assertTrue(
                self.permit.has_object_permission(request, view, rule)
            )
        mock_iam.assert_called_once_with(request, ["triggers_view"], trigger)
