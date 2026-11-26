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

import logging
import time

from django.conf import settings

from itsm.component.constants import (
    ASSIGN_LEADER,
    CMDB,
    GENERAL,
    NODE_FAILED,
    ORGANIZATION,
    PERSON,
    STARTER,
    STARTER_LEADER,
    SYSTEM_OPERATE,
    TRANSITION_OPERATE,
)
from itsm.ticket.serializers import StatusSerializer
from itsm.ticket.models import Ticket, TicketGlobalVariable
from pipeline.component_framework.component import Component
from pipeline.core.flow.activity import StaticIntervalGenerator

from blueking.apigw.bkapis.bk_sops import BkSopsApi
from bkapi_client_core.exceptions import APIGatewayResponseError
from bkapi_client_core.exceptions import HTTPResponseError

from .itsm_base_service import ItsmBaseService

logger = logging.getLogger("celery")


class BkOpsService(ItsmBaseService):
    __need_schedule__ = True
    interval = StaticIntervalGenerator(10)
    # 查询失败后再请求的次数。首次调用之外最多再试 3 次。
    QUERY_RETRY_TIMES = 3
    QUERY_RETRY_INTERVAL = 1
    # create_task 仅 HTTP 502 时，5 秒后再调一次。第一次即使已经建出任务也不使用。
    CREATE_TASK_RETRY_STATUS = 502
    CREATE_TASK_RETRY_INTERVAL = 5

    @staticmethod
    def call_query_api(api_name, bk_username, path_params=None, params=None):
        """调用查询接口。异常或返回失败时，间隔 1 秒再试，最多再试 3 次。"""
        total = BkOpsService.QUERY_RETRY_TIMES + 1
        last_result = None
        for attempt in range(1, total + 1):
            try:
                result = BkSopsApi.call_api_with_auth(
                    api_name,
                    bk_username=bk_username,
                    path_params=path_params,
                    params=params,
                )
            except (APIGatewayResponseError, HTTPResponseError) as error:
                logger.warning(
                    "[bk_sops][query] %s 第 %s/%s 次异常, error=%s",
                    api_name, attempt, total, error,
                )
                if attempt >= total:
                    raise
                time.sleep(BkOpsService.QUERY_RETRY_INTERVAL)
                continue

            if BkOpsService.is_api_success(result):
                if attempt > 1:
                    logger.info(
                        "[bk_sops][query] %s 第 %s 次成功", api_name, attempt
                    )
                return result

            last_result = result
            logger.warning(
                "[bk_sops][query] %s 第 %s/%s 次返回失败, detail=%s",
                api_name,
                attempt,
                total,
                BkOpsService.build_api_error_message(api_name, result),
            )
            if attempt >= total:
                return result
            time.sleep(BkOpsService.QUERY_RETRY_INTERVAL)
        return last_result

    @staticmethod
    def call_create_task(bk_username, path_params, data):
        """调用 system_create_task。HTTP 502 时等待 5 秒再调一次，其他错误立即抛出。"""
        for attempt in (1, 2):
            try:
                return BkSopsApi.call_api_with_auth(
                    "system_create_task",
                    bk_username=bk_username,
                    path_params=path_params,
                    data=data,
                )
            except (APIGatewayResponseError, HTTPResponseError) as error:
                status_code = getattr(error, "response_status_code", None)
                if (
                    attempt == 1
                    and status_code == BkOpsService.CREATE_TASK_RETRY_STATUS
                ):
                    logger.warning(
                        "[bk_sops][execute] create_task 返回 502，忽略本次结果，%s 秒后重试一次, operator=%s, error=%s",
                        BkOpsService.CREATE_TASK_RETRY_INTERVAL,
                        bk_username,
                        error,
                    )
                    time.sleep(BkOpsService.CREATE_TASK_RETRY_INTERVAL)
                    continue
                raise

    @staticmethod
    def is_api_success(api_result):
        return isinstance(api_result, dict) and api_result.get("result") is True

    @staticmethod
    def build_api_error_message(api_name, api_result):
        if api_result is None:
            return "{} 调用失败，返回结果为空".format(api_name)

        if not isinstance(api_result, dict):
            return "{} 调用失败，返回结果类型异常：{}".format(api_name, repr(api_result))

        return (
            "{} 调用失败，code={}, message={}, trace_id={}, data={}"
        ).format(
            api_name,
            api_result.get("code"),
            api_result.get("message"),
            api_result.get("trace_id"),
            api_result.get("data"),
        )

    # 仅这些类型能解析出真实用户名；VARIABLE/IAM 等返回变量名或角色标识，不可用
    OPERATOR_RESOLVABLE_TYPES = {
        PERSON,
        GENERAL,
        CMDB,
        ORGANIZATION,
        STARTER,
        STARTER_LEADER,
        ASSIGN_LEADER,
    }

    @classmethod
    def resolve_operator(cls, current_node, state_id, fallback_operator=None):
        """解析 SOPS API 账号，返回 (operator, processors_str)"""
        system_account = getattr(settings, "SYSTEM_USE_API_ACCOUNT", "admin")

        raw_processors = []
        processors_type = current_node.processors_type
        if processors_type in cls.OPERATOR_RESOLVABLE_TYPES:
            if processors_type == PERSON:
                raw_processors = [
                    p.strip()
                    for p in (current_node.processors or "").strip(",").split(",")
                    if p.strip() and p.strip() != "system"
                ]
            else:
                try:
                    from itsm.role.models import UserRole

                    resolved = UserRole.get_users_by_type(
                        current_node.ticket.bk_biz_id,
                        processors_type,
                        current_node.processors,
                        current_node.ticket,
                    )
                    raw_processors = [
                        u for u in (resolved or []) if u and u.isascii() and u != "system"
                    ]
                except Exception as error:
                    logger.warning(
                        "[bk_sops] state_id=%s 角色解析异常, processors_type=%s, processors=%s, error=%s",
                        state_id,
                        processors_type,
                        current_node.processors,
                        error,
                    )

        operator = fallback_operator or next((u for u in raw_processors if u != "system"), None)
        if not operator:
            operator = system_account
            logger.warning(
                "[bk_sops] state_id=%s 无法解析处理人, processors_type=%s, processors=%s, 回退系统账号=%s",
                state_id,
                processors_type,
                current_node.processors,
                operator,
            )

        # 通知接收人保留全部处理人；无法解析时用 operator（避免通知无人可发）
        processors = ",".join(raw_processors) or operator
        return operator, processors

    def prepare_task_params(self, state, ticket, sops_info):
        values = ticket.get_output_fields(return_format="dict", need_display=True)
        if sops_info["bk_biz_id"]["value_type"] == "variable":
            bk_biz_id = values.get(sops_info["bk_biz_id"]["value"], 0)
        else:
            bk_biz_id = sops_info["bk_biz_id"]["value"]

        constants = sops_info["constants"]
        for constant in constants:
            if constant["value_type"] == "variable":
                constant["value"] = values.get(constant["value"], "")
        constants = {constant["key"]: constant["value"] for constant in constants}

        exclude_task_nodes_id = sops_info.get("exclude_task_nodes_id", [])
        template_source = sops_info.get("template_source", "common")

        params = {
            "bk_biz_id": bk_biz_id,
            "template_id": str(sops_info["template_id"]),
            "flow_type": "common",
            "template_source": template_source,
            "name": "ITSM-" + state["name"],
            "constants": constants,
            "exclude_task_nodes_id": exclude_task_nodes_id,
        }

        return params

    def update_info(self, current_node, sops_result, **kwargs):
        """更新任务上下文"""

        sops_result.value = kwargs.get("result", "")
        sops_result.save()

        current_node.contexts.update(**kwargs)
        current_node.save()

    def do_exit_plugins(self, result, **kwargs):
        if not result:
            current_node = kwargs.get("current_node")
            sops_result = kwargs.get("sops_result")
            error_message = kwargs.get("error")
            processors = kwargs.get("processors")
            error_message_template = kwargs.get("error_message_template")
            ticket = kwargs.get("ticket")
            state_id = kwargs.get("state_id")
            self.update_info(
                current_node, sops_result, error_message=error_message, result=result
            )
            current_node.set_failed_status(
                operator=processors,
                message=error_message_template,
                detail_message=error_message,
            )
            ticket.node_status.filter(state_id=state_id).update(
                action_type=TRANSITION_OPERATE
            )
            # 发送通知
            ticket.notify(
                state_id=state_id,
                receivers=processors,
                message=error_message_template,
                action=NODE_FAILED,
                retry=False,
            )

    def execute(self, data, parent_data):
        if super(BkOpsService, self).execute(data, parent_data):
            return True

        ticket_id = parent_data.inputs.ticket_id
        state_id = data.inputs.state_id
        ticket = Ticket.objects.get(id=ticket_id)
        ticket.do_before_enter_state(state_id, by_flow=self.by_flow)
        data.set_outputs("params_sops_result_%s" % state_id, False)
        current_node = ticket.node_status.get(state_id=state_id)

        operator, processors = self.resolve_operator(current_node, state_id)
        logger.info("[bk_sops] operator resolved: %s (processors: %s)", operator, processors)
        data.set_outputs("operator", operator)

        error_message_template = "标准运维任务【{name}】执行失败，失败信息 {detail_message}"

        # 创建全局变量
        sops_result, created = TicketGlobalVariable.objects.get_or_create(
            key="sops_result_" + str(state_id),
            name="sops_result_" + str(state_id),
            state_id=state_id,
            ticket_id=ticket_id,
            value="",
        )

        # first step create_task
        state = ticket.state(state_id)
        sops_info = (
            current_node.query_params
            if current_node.query_params
            else state["extras"]["sops_info"]
        )
        task_params = self.prepare_task_params(state, ticket, sops_info)
        api_info = [
            {
                "key": "api_info",
                "name": "api信息",
                "value": StatusSerializer.build_sops_info(sops_info, task_params),
                "show_result": True,
            }
        ]
        current_node.create_action_log(
            "system",
            "开始执行标准运维任务【{name}】",
            source=SYSTEM_OPERATE,
            action_type=SYSTEM_OPERATE,
            fields=api_info,
        )
        self.update_info(current_node, sops_result, task_params=task_params)
        try:
            logger.info("[bk_sops][execute] 开始 create_task, operator=%s, template_id=%s, bk_biz_id=%s",
                        operator, task_params["template_id"], task_params["bk_biz_id"])
            create_result = self.call_create_task(
                operator,
                path_params={
                    "template_id": task_params["template_id"],
                    "bk_biz_id": str(task_params["bk_biz_id"]),
                },
                data={
                    "flow_type": task_params["flow_type"],
                    "template_source": task_params["template_source"],
                    "name": task_params["name"],
                    "constants": task_params["constants"],
                    "exclude_task_nodes_id": task_params["exclude_task_nodes_id"],
                },
            )
            logger.info("[bk_sops][execute] create_task 响应, operator=%s, response=%s", operator, create_result)
        except (APIGatewayResponseError, HTTPResponseError) as error:
            logger.error(
                "[bk_sops][execute] create_task 失败, operator=%s, error=%s, task_params=%s",
                operator, str(error), task_params,
            )
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=str(error),
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            return False

        if not self.is_api_success(create_result):
            detail_message = self.build_api_error_message("system_create_task", create_result)
            logger.error(
                "[bk_sops][execute] create_task 返回异常, operator=%s, detail=%s, task_params=%s",
                operator, detail_message, task_params,
            )
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=detail_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            return False

        sops_task_id = create_result.get("data", {}).get("task_id")
        task_url = create_result.get("data", {}).get("task_url")
        logger.info("[bk_sops][execute] create_task 成功, sops_task_id=%s, task_url=%s", sops_task_id, task_url)

        if not sops_task_id:
            detail_message = "system_create_task 调用成功但未返回 task_id，response={}".format(create_result)
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=detail_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            return False

        # second_step execute
        try:
            logger.info("[bk_sops][execute] 开始 start_task, operator=%s, sops_task_id=%s, bk_biz_id=%s",
                        operator, sops_task_id, task_params["bk_biz_id"])

            start_result = BkSopsApi.call_api_with_auth(
                "system_start_task",
                bk_username=operator,
                path_params={
                    "task_id": sops_task_id,
                    "bk_biz_id": str(task_params["bk_biz_id"]),
                }
            )
            logger.info(
                "[bk_sops][execute] start_task 响应, operator=%s, sops_task_id=%s, response=%s",
                operator, sops_task_id, start_result,
            )
            if not self.is_api_success(start_result):
                error_message = self.build_api_error_message("system_start_task", start_result)
                logger.error(
                    "[bk_sops][execute] start_task 返回异常, operator=%s, sops_task_id=%s, detail=%s",
                    operator, sops_task_id, error_message,
                )
                self.do_exit_plugins(
                    result=False,
                    current_node=current_node,
                    sops_result=sops_result,
                    error=error_message,
                    processors=processors,
                    error_message_template=error_message_template,
                    ticket=ticket,
                    state_id=state_id,
                )
                return False
            self.update_info(current_node, sops_result, task_url=task_url)
        except (APIGatewayResponseError, HTTPResponseError) as error:
            error_message = (
                "start task error，error  info %s , task id %s",
                str(error),
                sops_task_id,
            )
            logger.error("[bk_sops][execute] start_task 失败, operator=%s, sops_task_id=%s, error=%s",
                         operator, sops_task_id, str(error))
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=error_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            return False

        logger.info(
            "[bk_sops_execute] start sops task success, task_id = {}".format(
                sops_task_id
            )
        )
        data.set_outputs("sops_task_id", sops_task_id)
        data.set_outputs("bk_biz_id", task_params["bk_biz_id"])
        data.set_outputs("api_info", api_info)
        data.set_outputs("operator", operator)

        return True

    def schedule(self, data, parent_data, callback_data=None):

        error_message_template = "标准运维任务【{name}】schedule 执行失败，失败信息 {detail_message}"

        sops_task_id = data.outputs.get("sops_task_id", None)
        logger.info(
            "[bk_sops_schedule] start query task status, task_id = {}".format(
                sops_task_id
            )
        )

        bk_biz_id = data.outputs.get("bk_biz_id", None)
        api_info = data.outputs.get("api_info", None)
        state_id = data.inputs.state_id
        ticket = Ticket.objects.get(id=parent_data.inputs.ticket_id)
        current_node = ticket.node_status.get(state_id=state_id)

        operator, processors = self.resolve_operator(
            current_node, state_id, data.outputs.get("operator")
        )

        sops_result, created = TicketGlobalVariable.objects.get_or_create(
            key="sops_result_" + str(state_id),
            name="sops_result_" + str(state_id),
            state_id=state_id,
            ticket_id=ticket.id,
            value="",
        )

        if not sops_task_id:
            error_message = "invalid callback_data, sops_task_id is null"
            data.outputs.ex_data = error_message
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=error_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            self.finish_schedule()
            return False

        try:
            logger.info("[bk_sops][schedule] 开始 get_task_status, operator=%s, sops_task_id=%s, bk_biz_id=%s",
                        operator, sops_task_id, bk_biz_id)
            task_result = self.call_query_api(
                "system_get_task_status",
                bk_username=operator,
                path_params={
                    "task_id": sops_task_id,
                    "bk_biz_id": str(bk_biz_id),
                }
            )
            logger.info(
                "[bk_sops][schedule] get_task_status 响应, operator=%s, sops_task_id=%s, response=%s",
                operator, sops_task_id, task_result,
            )
        except (APIGatewayResponseError, HTTPResponseError) as error:
            logger.error("[bk_sops][schedule] get_task_status 失败, operator=%s, sops_task_id=%s, error=%s",
                         operator, sops_task_id, str(error))
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=str(error),
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            self.finish_schedule()
            return False

        if not self.is_api_success(task_result):
            detail_message = self.build_api_error_message("system_get_task_status", task_result)
            logger.error(
                "[bk_sops][schedule] get_task_status 返回异常, operator=%s, sops_task_id=%s, detail=%s",
                operator, sops_task_id, detail_message,
            )
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=detail_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            self.finish_schedule()
            return False

        current_status = task_result.get("data", {}).get("state")
        logger.info(
            "[bk_sops_schedule] get task state success, state = {}".format(
                current_status
            )
        )

        if current_status in ["CREATED", "RUNNING", "SUSPENDED"]:
            # 还在执行过程中，继续轮询
            logger.info(
                "[bk_sops_schedule] task_id = {}, state={}".format(
                    sops_task_id, current_status
                )
            )
            return True
        if current_status in ["FAILED", "REVOKED"]:
            data.set_outputs("params_sops_result_%s" % state_id, False)
            error_message = self.get_detail_message(
                sops_task_id, bk_biz_id, task_result, current_node, operator
            )
            self.do_exit_plugins(
                result=False,
                current_node=current_node,
                sops_result=sops_result,
                error=error_message,
                processors=processors,
                error_message_template=error_message_template,
                ticket=ticket,
                state_id=state_id,
            )
            self.finish_schedule()
            return False

        if current_status in ["FINISHED"]:
            logger.info(
                "[bk_sops_schedule] task_id = {}, state={}".format(
                    sops_task_id, current_status
                )
            )
            data.set_outputs("params_sops_result_%s" % state_id, True)
            self.finish_schedule()
            self.update_info(current_node, sops_result, result=True)
            current_node.set_status(status=current_status)
            current_node.create_action_log(
                "system",
                "标准运维任务【%s】执行成功" % current_node.name,
                source=SYSTEM_OPERATE,
                action_type=SYSTEM_OPERATE,
                fields=api_info,
            )

            for field in ticket.get_output_fields(state_id):
                data.set_outputs("params_%s" % field["key"], field["value"])

            ticket.do_before_exit_state(state_id)

            return True

    @staticmethod
    def get_detail_message(sops_task_id, bk_biz_id, task_info, task_node, operator):
        status_data = task_info.get("data") if isinstance(task_info.get("data"), dict) else task_info
        children = status_data.get("children") or {}
        if not isinstance(children, dict):
            children = {}
        failed_children = [
            child
            for child in children.values()
            if isinstance(child, dict) and child.get("state") == "FAILED"
        ]
        error_messages = []
        for child in failed_children:
            try:
                result = BkOpsService.call_query_api(
                    "system_get_task_node_detail",
                    bk_username=operator,
                    path_params={
                        "task_id": sops_task_id,
                        "bk_biz_id": str(bk_biz_id),
                    },
                    params={"node_id": child["id"]}
                )
                if BkOpsService.is_api_success(result):
                    detail = result.get("data") if isinstance(result.get("data"), dict) else {}
                    ex_data = detail.get("ex_data") or result.get("ex_data") or "未知错误"
                    error_messages.append(
                        "{}:{}".format(child["name"], ex_data)
                    )
                else:
                    error_messages.append(
                        "{}:{}".format(
                            child["name"], BkOpsService.build_api_error_message("system_get_task_node_detail", result)
                        )
                    )
            except (APIGatewayResponseError, HTTPResponseError) as error:
                error_messages.append(
                    "{}:{}".format(child["name"], str(error))
                )
        return "\n".join(error_messages)

    def outputs_format(self):
        return []


class BkOpsComponent(Component):
    name = "标准运维"
    code = "bk_sops"
    bound_service = BkOpsService
