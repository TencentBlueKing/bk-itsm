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

from apigw_manager.apigw.authentication import ApiGatewayJWTAppMiddleware
from apigw_manager.apigw.providers import DecodedJWT
from django.utils.deprecation import MiddlewareMixin


class OverrideMiddleware(MiddlewareMixin):
    def process_request(self, request):
        class Base(object):
            pass

        request.user = Base()
        request.source = "WEB"
        request.user.username = "admin"
        request.user.is_superuser = True
        request.user.is_authenticated = True
        request.user.is_active = True
        request.permission_exempt = True
        request.META.update({"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"})

        request.jwt = DecodedJWT("test-gateway", {})
        request.app = ApiGatewayJWTAppMiddleware.App(bk_app_code="test-app", verified=True)


class OverrideTestMiddleware(MiddlewareMixin):
    def process_request(self, request):
        class Base(object):
            pass

        request.user = Base()
        request.user.username = "test"
        request.user.is_superuser = True
        request.user.is_authenticated = True
        request.user.is_active = True
        request.permission_exempt = True
        request.META.update({"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"})

        request.jwt = {}
