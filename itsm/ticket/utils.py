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
import copy
import json
import time
from typing import Dict

import jmespath
from jinja2.sandbox import SandboxedEnvironment
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.translation import gettext as _

from common.http_security import guarded_request, is_trusted_gateway, without_platform_headers
from common.log import logger
from common.redis import Cache
from common.template.template import Template
from itsm.component.constants import GENERAL_NOTICE
from itsm.component.exceptions import GetCustomApiDataError
from itsm.component.utils.misc import transform_single_username
from itsm.iadmin.contants import ACTION_CHOICES_DICT
from itsm.iadmin.models import CustomNotice
from itsm.task.models import Task as TicketTask


START_ERROR_CACHE_KEY = "ticket_start_error"


def safe_after_commit(ticket, action, callback):
    """Run a post-commit side effect without turning a created ticket into an error.

    The ticket and its attachment ownership are already committed, so a failure
    here must only be recorded (log + Redis marker for alerting/compensation).
    Raising would make the caller see a failure and retry, creating duplicates.
    """
    try:
        callback()
        return True
    except Exception:
        logger.exception(
            "[create_ticket] after_commit failed, action=%s ticket_id=%s sn=%s",
            action,
            getattr(ticket, "id", None),
            getattr(ticket, "sn", None),
        )
        try:
            Cache().hset(
                START_ERROR_CACHE_KEY,
                "%s:%s" % (ticket.sn, action),
                int(time.time()),
            )
        except Exception:
            logger.exception(
                "[create_ticket] record start error failed, sn=%s",
                getattr(ticket, "sn", None),
            )
        return False


def translate(message, cxt, related_operators=None):
    try:
        return _(message).format(
            operator=transform_single_username(cxt["operator"], related_operators),
            name=cxt["from_state_name"],
            detail_message=cxt["detail_message"],
            action=_(cxt["action"]).lower(),
        )

    except BaseException:
        return _(message)


def translate_constant_2(constant):
    temp_constant = []
    for item in constant:
        # py2->py3: 'str' object has no attribute 'decode'
        temp_constant.append((item[0], _(item[1])))
    constant = temp_constant
    return constant


def translate_constant_export_fields_dict(value):
    translated_fields = []
    for index, item in enumerate(value):
        new_field = item.copy()
        new_field["name"] = _(item["name"])
        translated_fields.append(new_field)
    return translated_fields


def compute_list_difference(current, new):
    """
    计算A列表相较于B列表多出来的部分
    """
    return list(set(new).difference(set(current)))


def get_custom_notify(ticket, action, notify_type, used_by=None):
    if not notify_type:
        notify_type = GENERAL_NOTICE
    query_params = {
        "action": action,
        "notify_type": notify_type,
    }
    if used_by:
        query_params["used_by"] = used_by
    try:
        custom_notify = CustomNotice.objects.get(
            project_key=ticket.project_key, **query_params
        )
    except CustomNotice.DoesNotExist:
        custom_notify = CustomNotice.objects.get(**query_params, project_key="public")

    return custom_notify


def build_message(_notify, task_id, ticket, message, action, ticket_fields=None, **kwargs):
    if task_id:
        custom_notify = get_custom_notify(ticket, action, _notify.type, used_by="TASK")
    else:
        custom_notify = get_custom_notify(ticket, action, _notify.type)

    if task_id is not None:
        kwargs["task_id"] = task_id

    # 获取单据上下文，自定义字段值优先放入，再由内置通知变量覆盖同名字段。
    # 上下文获取失败不允许中断通知任务：降级为空上下文继续渲染。
    if ticket_fields is None:
        try:
            ticket_fields = ticket.get_output_fields(
                return_format="dict", need_display=True
            )
        except Exception as error:
            logger.exception(
                "get ticket fields context failed, ticket_id={}, error: {}".format(
                    getattr(ticket, "id", None), error
                )
            )
            ticket_fields = {}
    # 复制一份，避免调用方缓存的 ticket_fields 被后续 update 污染
    context = dict(ticket_fields)
    context.update(ticket.get_notify_context())
    context.update(
        message=message, action=_(ACTION_CHOICES_DICT.get(action, "待处理")), **kwargs
    )

    # 获取任务上下文
    if task_id:
        try:
            task = TicketTask.objects.get(id=task_id)
            context.update(
                {item["key"]: item["value"] for item in task.get_output_context()}
            )
        except TicketTask.DoesNotExist:
            logger.error("Failed to get task context: task_id={}".format(task_id))
            return None

    try:
        content = Template(custom_notify.content_template).render(context)
        title = Template(custom_notify.title_template).render(context)
        return content, title
    except NameError as error:
        logger.error(
            "context render failed, error: {}, title: {}->{}, content: {}->{}".format(
                error,
                context,
                custom_notify.title_template,
                context,
                custom_notify.content_template,
            )
        )
        return None


def get_custom_api_data(field):
    """
    config:
    {
        "method": "get post patch delete put",
        "url": "http:// or  https://",
        "query_params": {"key": "value"},
        "headers": {},
        "body": {},
        "ref_path":"data"
    }

    kv_relations : {
                  "key": "bk_biz_id",
                  "name": "bk_biz_name"
                }
    """
    config = field.meta.get("api_config", {})
    kv_relation = field.kv_relation
    envs = field.ticket.meta.get("envs", {})
    method = config.get("method", "GET")
    url = SandboxedEnvironment().from_string(config.get("url", "")).render(envs)
    query_params = config.get("query_params", {})
    headers = without_platform_headers(config.get("headers", {}))
    body = config.get("body", {})
    ref_path = config.get("ref_path", "data")

    auth_headers = {
        "bk_app_code": settings.APP_ID,
        "bk_app_secret": settings.APP_TOKEN,
        "bk_username": settings.SYSTEM_USE_API_ACCOUNT,
    }

    try:
        if is_trusted_gateway(url):
            headers["x-bkapi-authorization"] = json.dumps(auth_headers)
        response = guarded_request(
            method,
            url,
            data=body,
            params=query_params,
            headers=headers,
            timeout=10,
        )
    except Exception as e:
        raise GetCustomApiDataError("外部接口请求失败") from e

    try:
        resp_data = response.json()
    except Exception as e:
        raise GetCustomApiDataError("请求失败，返回内容非Json，error={}".format(e))

    data = jmespath.search(ref_path, resp_data)
    if data is None:
        raise GetCustomApiDataError("请求失败，data 为None")

    if not isinstance(data, list):
        raise GetCustomApiDataError("请求失败，data 非 list，请检查路径")

    kv_data = []

    try:
        for item in data:
            kv_data.append(
                {"key": item[kv_relation["key"]], "name": item[kv_relation["name"]]}
            )

    except KeyError as e:
        raise GetCustomApiDataError("kv_relation配置不正确，error={}".format(e))

    return kv_data


def get_user_profile(username):
    """获取用户属性"""
    try:
        BkUser = get_user_model()
        creator = BkUser.objects.get(username=username)
        user_profile = json.loads(creator.get_property("profile"))
        profile = {
            "name": user_profile.get("name") or "",
            "phone": "",
            "departments": user_profile.get("name") or [],
        }
    except Exception:
        profile = {"name": "", "phone": "", "departments": []}
    return profile


def filter_sensitive_info(ticket_meta: Dict):
    meta = copy.deepcopy(ticket_meta)
    meta.pop("headers", None)
    meta.pop("callback_url", None)
    return meta
