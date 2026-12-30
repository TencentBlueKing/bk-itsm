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

import base64
import os
import pstats
import time
from io import StringIO

from apigw_manager.apigw.providers import CachePublicKeyProvider, DefaultJWTProvider, JWTTokenInvalid
from apigw_manager.apigw.utils import get_configuration
from django.conf import settings
from django.contrib.auth import get_user_model
from django.http import HttpResponse, HttpResponseBadRequest, HttpResponseRedirect, JsonResponse
from django.utils.deprecation import MiddlewareMixin
from pyinstrument import Profiler

from common.log import logger
from common.mymako import render_mako_context
from itsm.auth_iam.utils import IamRequest
from itsm.component.constants import EXEMPT_HTTPS_REDIRECT
from itsm.component.decorators import apigw_forbidden, has_verified_gateway_app, is_local_apigw_exempt
from itsm.component.utils.basic import is_canonical_path, is_openapi_path
from itsm.iadmin.contants import SERVICE_SWITCH
from itsm.iadmin.models import SystemSettings

try:
    import cProfile
except ImportError:
    import profile  # noqa

User = get_user_model()


class ProfilerMiddleware(object):
    def __init__(self, get_response=None):
        self.get_response = get_response
        self.profiler = None

    def __call__(self, request):
        response = None
        if hasattr(self, "process_request"):
            response = self.process_request(request)
        if not response:
            response = self.get_response(request)
        if hasattr(self, "process_response"):
            response = self.process_response(request, response)
        return response

    def can(self, request):
        if settings.PROFILER["enable"]:
            request_paths = settings.PROFILER.get("request_paths", [])
            if not request_paths:
                return True
            for path in request_paths:
                if (
                    path["path"] == request.path
                    and request.method in path["method"]
                    and "profile" in request.GET
                ):
                    return True

    def process_view(self, request, callback, callback_args, callback_kwargs):
        if self.can(request):
            self.profiler = cProfile.Profile()
            self.profiler.enable()

    def process_response(self, request, response):
        if self.can(request):
            self.profiler.disable()

            s = StringIO()

            sortby = settings.PROFILER.get("sort", "time")
            count = settings.PROFILER.get("count", None)
            outputs = settings.PROFILER.get("output", ["console"])

            pstats.Stats(self.profiler, stream=s).sort_stats(sortby).print_stats(count)
            for output in outputs:
                if output == "console":
                    # 安全修复（H8）：Profiler 产生的 stats 包含文件路径/函数名等内部
                    # 实现细节，不要直接 print 到容器 stdout（会被采集为运维侧日志）。
                    # 改走 logger.debug，生产默认不输出；PROFILER 需明示开启才生效。
                    logger.debug(s.getvalue())

                if output == "file":
                    file_location = settings.PROFILER.get("file_location", "profiles")
                    if not os.path.exists(file_location):
                        os.mkdir(file_location)
                    file_loc = os.path.join(
                        file_location,
                        "%s%s-profile%s.log"
                        % (
                            request.method,
                            request.path.replace("/", "-"),
                            int(time.time()),
                        ),
                    )
                    with open(file_loc, "a+") as file:
                        file.write("request path {}".format(request.path))
                        for counter in s.getvalue().split("\n"):
                            if (
                                "django/db/models/" in counter
                                or "pymysql/connections.py" in counter
                                or "site-packages" in counter
                            ):
                                continue

                            file.write("{}\n".format(counter))
                        file.close()
        return response


class InstrumentProfilerMiddleware(ProfilerMiddleware):
    def process_view(self, request, callback, callback_args, callback_kwargs):
        if self.can(request):
            self.profiler = Profiler()
            self.profiler.start()

    def process_response(self, request, response):
        if not (self.can(request) and self.profiler):
            return response
        self.profiler.stop()
        outputs = settings.PROFILER.get("output", ["console"])
        for output in outputs:
            output_text = self.profiler.output_html()
            if output == "console":
                # 安全修复（H8）：pyinstrument 输出 HTML 含完整调用栈与参数信息，
                # 不能直接写入容器 stdout。改为 debug 级别日志，默认不输出。
                logger.debug("pyinstrument profiler html generated, size=%s", len(output_text))

            if output == "file":
                file_location = settings.PROFILER.get("file_location", "profiles")
                if not os.path.exists(file_location):
                    os.mkdir(file_location)

                file_loc = os.path.join(
                    file_location,
                    "%s%s-profile%s.html"
                    % (
                        request.method,
                        request.path.replace("/", "-"),
                        int(time.time()),
                    ),
                )
                with open(file_loc, "a+") as file:
                    try:
                        file.write(output_text)
                    except BaseException:
                        pass
                    finally:
                        file.close()
        if getattr(settings, "PYINSTRUMENT_URL_ARGUMENT", "profile") in request.GET:
            return HttpResponse(output_text)
        return response


class OpenApiAccessMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if is_openapi_path(request.path_info) and not is_canonical_path(request.path_info):
            return HttpResponseBadRequest("Invalid request path")

    def process_view(self, request, view, args, kwargs):
        if not is_openapi_path(request.path_info) or not getattr(view, "_itsm_openapi", False):
            return None
        if not (has_verified_gateway_app(request) or is_local_apigw_exempt(request)):
            return apigw_forbidden()
        request._dont_enforce_csrf_checks = True
        return None


class OpenApiJWTProvider(DefaultJWTProvider):
    def _decode_jwt_header(self, jwt_payload):
        header = super()._decode_jwt_header(jwt_payload)
        if header.get("alg") != self.algorithm:
            raise JWTTokenInvalid
        return header


class OpenApiJWTMiddleware(MiddlewareMixin):
    def __init__(self, get_response):
        super().__init__(get_response)
        gateway_name = get_configuration().gateway_name
        self.provider = OpenApiJWTProvider(
            jwt_key_name="HTTP_X_BKAPI_JWT",
            default_gateway_name=gateway_name,
            algorithm=getattr(settings, "APIGW_JWT_ALGORITHM", "RS512"),
            allow_invalid_jwt_token=False,
            public_key_provider=CachePublicKeyProvider(default_gateway_name=gateway_name),
        )

    def process_request(self, request):
        if not is_openapi_path(request.path_info):
            return None
        try:
            verified_jwt = self.provider.provide(request)
        except JWTTokenInvalid:
            return apigw_forbidden()
        if verified_jwt is not None:
            request.jwt = verified_jwt
        elif not is_local_apigw_exempt(request):
            return apigw_forbidden()
        return None


class ServiceSwitchCheck(MiddlewareMixin):
    """
    手动关闭服务中间件，需要到admin里设置key='SERVICE_SWITCH'这条数据的value
    'on' 为开启服务
    'off' 为关闭服务
    """

    def process_view(self, request, view, args, kwargs):
        """process_view."""

        try:
            if SystemSettings.objects.get(key=SERVICE_SWITCH).value != "on":
                return render_mako_context(request, "close_service.html", {})
        except SystemSettings.DoesNotExist:
            return None

        return None


class NginxAuthProxy(MiddlewareMixin):
    def process_view(self, request, view, args, kwargs):
        """process_view."""

        forwarded_user = request.META.get("HTTP_X_FORWARDED_USER")
        forwarded_auth = request.META.get("HTTP_AUTHORIZATION")

        if forwarded_user and forwarded_auth:
            try:
                auth_infos = forwarded_auth.split()
                if auth_infos[0] != "Basic":
                    return None

                username, password = base64.b64decode(auth_infos[1]).decode().split(":")

                # simple validate
                user = User.objects.get(username=forwarded_user)
                if user.username == username:
                    setattr(request, "user", user)
                    setattr(view, "login_exempt", True)
            except BaseException:
                return None

        return None


class WikiIamAuthMiddleware(MiddlewareMixin):
    """
    设置用户的知识管理员权限
    """

    def process_view(self, request, view, args, kwargs):
        """process_view."""
        if request.user and request.user.username and "/wiki/" in request.path:
            apply_actions = ["knowledge_manage"]
            iam_client = IamRequest(request)
            auth_actions = iam_client.resource_multi_actions_allowed(apply_actions, [])
            request.user.set_property(
                "is_wiki_superuser", 1 if auth_actions.get("knowledge_manage") else 0
            )


class HttpResponseIndexRedirect(HttpResponseRedirect):
    def __init__(self, redirect_to, *args, **kwargs):
        super(HttpResponseIndexRedirect, self).__init__(redirect_to, *args, **kwargs)
        self["Location"] = os.path.join(
            settings.WEIXIN_APP_EXTERNAL_HOST, redirect_to.lstrip("/")
        )


class HttpsMiddleware(MiddlewareMixin):
    def process_request(self, request):
        if settings.ENVIRONMENT == "dev":
            return None

        if settings.RUN_VER == "ieod":
            # 对于openapi 跳转豁免
            if request.path_info.startswith(EXEMPT_HTTPS_REDIRECT):
                return None

            # 如果发现不是woa过来的域名
            if (
                settings.WEIXIN_APP_EXTERNAL_HOST
                and settings.WEIXIN_APP_EXTERNAL_HOST.find(request.get_host()) == -1
            ):
                # 如果 host的值和HTTP_REFERER一致，则跳转
                # 如果是从开发者中心中出来的，此时有HTTP_REFERER
                if (
                    "HTTP_REFERER" not in request.META
                    or request.get_host() in request.META.get("HTTP_REFERER", "")
                ):
                    logger.info("执行跳转: request.path = {}".format(request.path))
                    return HttpResponseIndexRedirect(request.path)

            if not request.is_secure():
                return HttpResponseIndexRedirect(request.path)

        return None


class UserLoginForbiddenMiddleware(MiddlewareMixin):
    def process_response(self, request, response):
        if (
            "/init/" in request.path
            and response.status_code == 302
            and "/account/login_forbidden/" in getattr(response, "url", "")
        ):
            return JsonResponse(
                {
                    "result": True,
                    "data": {"need_target": True, "location": response.url},
                    "message": "",
                    "code": 0,
                }
            )

        return response
