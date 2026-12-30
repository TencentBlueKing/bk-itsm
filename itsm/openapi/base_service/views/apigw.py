# -*- coding: utf-8 -*-
from bkapi.bk_apigateway.client import Client
from django.conf import settings
from django.utils.translation import gettext as _
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from config.default import BK_APIGW_NAME
from itsm.component.constants import ResponseCodeStatus
from itsm.component.decorators import custom_apigw_required, has_verified_gateway_app
from itsm.component.drf import viewsets
from itsm.openapi.base_service.serializers import ApiGwSerializer
from itsm.role.models import UserRole


def grant(app_code, resource_names):
    client = Client(
        stage=settings.BK_APIGW_STAGE_NAME, endpoint=settings.BK_API_URL_TMPL
    )
    # 根据需求，提供应用认证、用户认证信息
    client.update_bkapi_authorization(
        bk_app_code=settings.BK_APP_CODE,
        bk_app_secret=settings.BK_APP_SECRET,
        bk_username="admin",
    )
    # 发起请求，检查 response.raise_for_status()，返回 response.json() 数据
    params = {
        "target_app_code": app_code,
        "grant_dimension": "resource",
        "resource_names": resource_names,
    }
    path_params = {"api_name": BK_APIGW_NAME}
    try:
        result = client.api.grant_permissions(data=params, path_params=path_params)
    except Exception:
        return False
    return result["result"]


def get_grant_targets(request):
    """只允许可信管理应用携带已验证的 ITSM 超管身份发起授权。"""
    if not has_verified_gateway_app(request):
        raise PermissionDenied(_("网关应用身份未验证"))

    rules = getattr(settings, "BK_APIGW_GRANT_RULES", {})
    targets = rules.get(request.app.bk_app_code) if isinstance(rules, dict) else None
    if not isinstance(targets, dict) or not targets:
        raise PermissionDenied(_("当前应用不允许发起网关授权"))

    # 不使用请求体身份或浏览器会话，避免覆盖 JWT 中的真实调用用户。
    user = request.jwt.payload.get("user")
    if not isinstance(user, dict) or user.get("verified") is not True:
        raise PermissionDenied(_("网关用户身份未验证"))
    username = user.get("bk_username", user.get("username"))
    if (
        not isinstance(username, str)
        or not username
        or not UserRole.is_itsm_superuser(username)
    ):
        raise PermissionDenied(_("仅 ITSM 超级管理员可以发起网关授权"))
    return targets


class ApiGwViewSet(viewsets.GenericViewSet):
    serializer_class = ApiGwSerializer

    @custom_apigw_required
    @action(detail=False, methods=["post"])
    def grant(self, request, *args, **kwargs):
        targets = get_grant_targets(request)
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return Response(
                {
                    "result": False,
                    "code": ResponseCodeStatus.VALIDATE_ERROR,
                    "message": _("请求参数不合法"),
                    "data": serializer.errors,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        app_code = serializer.validated_data["app_code"]
        resource_names = serializer.validated_data["resource_names"]
        allowed_resources = targets.get(app_code)
        if (
            not isinstance(allowed_resources, list)
            or not all(isinstance(name, str) for name in allowed_resources)
            or not set(resource_names).issubset(allowed_resources)
        ):
            raise PermissionDenied(_("目标应用或资源不在允许授权范围内"))
        result = grant(app_code, resource_names)
        return Response({"result": result})
