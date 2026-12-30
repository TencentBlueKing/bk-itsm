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

from django.utils.translation import gettext as _
from rest_framework import serializers

from itsm.component.constants import (
    ADMIN_STATICS_MANAGER_KEY,
    ADMIN_SUPERUSER_KEY,
    DEFAULT_PROJECT_PROJECT_KEY,
    WIKI_ADMIN_SUPERUSER_KEY,
    WORKFLOW_SUPERUSER_KEY,
)
from itsm.component.utils.basic import list_by_separator
from itsm.component.utils.client_backend_query import get_bk_users
from itsm.role.models import RoleType, UserRole


PROTECTED_ROLE_KEYS = (
    ADMIN_STATICS_MANAGER_KEY,
    ADMIN_SUPERUSER_KEY,
    WIKI_ADMIN_SUPERUSER_KEY,
    WORKFLOW_SUPERUSER_KEY,
)


class UserRoleValidator(object):
    def __init__(self, role=None):
        self.role = role

    def __call__(self, value):

        role_type = value.get("role_type", getattr(self.role, "role_type", ""))
        name = value.get("name", getattr(self.role, "name", ""))
        access = value.get("access", getattr(self.role, "access", ""))
        project_key = (
            self.role.project_key
            if self.role
            else value.get("project_key", DEFAULT_PROJECT_PROJECT_KEY)
        )
        members = list_by_separator(value.get("members", ""))

        role_id = getattr(self.role, "id", None)
        if role_id != value.get("id", role_id):
            raise serializers.ValidationError(_("角色 ID 异常"))

        # 用户组编辑权限不能用于改变角色身份；兼容前端原样提交这两个字段。
        if self.role:
            for field in ("role_key", "role_type"):
                if field in value and value[field] != getattr(self.role, field):
                    raise serializers.ValidationError(
                        {field: _("角色标识和类型不允许修改")}
                    )

        if not RoleType.objects.filter(type=role_type).exists():
            raise serializers.ValidationError(_("{}角色类型不存在").format(role_type))

        if (
            UserRole.objects.filter(
                name=name, role_type=role_type, project_key=project_key
            )
            .exclude(pk__in=[self.role.id] if self.role else [])
            .exists()
        ):
            raise serializers.ValidationError(_("该角色名称已存在"))

        # 不允许修改特殊角色的名称和权限范围
        if self.role and self.role.role_key in PROTECTED_ROLE_KEYS:
            if self.role.access != access:
                raise serializers.ValidationError(_("该管理员权限页面不允许修改"))
            if self.role.name != name:
                raise serializers.ValidationError(_("该管理员角色名不允许修改"))

        bk_users = get_bk_users(users=members)
        if not set(members).issubset(set(bk_users)):
            raise serializers.ValidationError(
                _("【{}】用户不存在").format(
                    ",".join(list(set(members).difference(set(bk_users))))
                )
            )


def delete_user_role_validate(instance):
    """删除时校验"""
    if instance.role_key in PROTECTED_ROLE_KEYS:
        raise serializers.ValidationError(_("该角色不能删除"))
