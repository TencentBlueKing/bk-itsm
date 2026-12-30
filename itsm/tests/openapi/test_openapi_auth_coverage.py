# -*- coding: utf-8 -*-
"""OpenAPI 与 SOPS 请求入口的安全回归。"""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import jwt
from apigw_manager.apigw.authentication import ApiGatewayJWTAppMiddleware
from apigw_manager.apigw.providers import CachePublicKeyProvider, DecodedJWT, JWTTokenInvalid
from cryptography.hazmat.primitives.asymmetric import rsa
from django.contrib.auth.models import AnonymousUser
from django.http import HttpResponse
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
from rest_framework.permissions import IsAuthenticated
from rest_framework.views import APIView

from common.middlewares import DisableCSRFCheck
from itsm.component.decorators import custom_apigw_required
from itsm.component.drf.mixins import ApiGenericMixin
from itsm.component.misc_middlewares import OpenApiJWTProvider
from sops_proxy.views import SopsProxy


@override_settings(
    ENVIRONMENT="prod",
    RUN_VER="ieod",
    BK_APIGW_REQUIRE_EXEMPT=True,
    MIDDLEWARE=(
        "itsm.component.misc_middlewares.OpenApiAccessMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "itsm.component.misc_middlewares.OpenApiJWTMiddleware",
        "apigw_manager.apigw.authentication.ApiGatewayJWTAppMiddleware",
    ),
)
class TestOpenApiEntry(SimpleTestCase):
    paths = (
        "/openapi/ticket/proceed_approval/",
        "/openapi/devops_plugin/services/",
        "/openapi/v2/service/",
        "/openapi/v2/",
    )

    def test_ieod_missing_jwt_is_forbidden(self):
        for path in self.paths:
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)

    def test_invalid_jwt_is_forbidden(self):
        with patch.object(OpenApiJWTProvider, "provide", side_effect=JWTTokenInvalid):
            self.assertEqual(self.client.get(self.paths[2]).status_code, 403)

    def test_unverified_app_is_forbidden(self):
        jwt = DecodedJWT("test", {"app": {"bk_app_code": "test-app", "verified": False}})
        with patch.object(OpenApiJWTProvider, "provide", return_value=jwt):
            self.assertEqual(self.client.get(self.paths[2]).status_code, 403)

    @override_settings(APIGW_JWT_ALGORITHM="RS512")
    def test_verified_app_reaches_router_without_browser_login(self):
        private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        token = jwt.encode(
            {
                "exp": datetime.now(timezone.utc) + timedelta(minutes=5),
                "app": {"bk_app_code": "test-app", "verified": True},
            },
            private_key,
            algorithm="RS512",
        )
        client = Client(enforce_csrf_checks=True)
        view = resolve(self.paths[2]).func.cls
        with patch.object(CachePublicKeyProvider, "provide", return_value=private_key.public_key()), patch.object(
            view, "create", autospec=True, return_value=HttpResponse(status=204)
        ) as create:
            response = client.post(self.paths[2], SCRIPT_NAME="/itsm", HTTP_X_BKAPI_JWT=token)
        self.assertEqual(response.status_code, 204)
        create.assert_called_once()

    def test_only_openapi_routes_have_login_exemption(self):
        for path in self.paths:
            self.assertTrue(resolve(path).func.login_exempt)
        self.assertFalse(getattr(resolve("/o/bk_sops/static/plugin.js").func, "login_exempt", False))

    def test_gateway_provider_not_called_for_proxy(self):
        with patch.object(OpenApiJWTProvider, "provide") as verify:
            response = self.client.get("/o/bk_sops/static/plugin.js")
        self.assertEqual(response.status_code, 401)
        verify.assert_not_called()


@override_settings(ENVIRONMENT="prod", RUN_VER="ieod", BK_APIGW_REQUIRE_EXEMPT=True)
class TestCustomApigwRequired(SimpleTestCase):
    @staticmethod
    @custom_apigw_required
    def handler(view, request):
        return HttpResponse("ok")

    def test_placeholder_jwt_is_forbidden(self):
        request = RequestFactory().get("/openapi/v2/")
        request.jwt = object()
        request.app = ApiGatewayJWTAppMiddleware.App("test-app", True)
        self.assertEqual(self.handler(None, request).status_code, 403)

    def test_verified_app_is_allowed(self):
        request = RequestFactory().get("/openapi/v2/")
        request.jwt = DecodedJWT("test", {})
        request.app = ApiGatewayJWTAppMiddleware.App("test-app", True)
        self.assertEqual(self.handler(None, request).status_code, 200)

    def test_regular_drf_permissions_are_unchanged(self):
        class View(ApiGenericMixin, APIView):
            pass

        request = RequestFactory().get("/api/service/")
        view = View()
        view.request = request
        self.assertIsInstance(view.get_permissions()[0], IsAuthenticated)


class TestSopsProxyAccess(SimpleTestCase):
    def request(self, path, method="get", login=False, csrf=False):
        secret = "a" * 32
        factory = RequestFactory()
        factory.cookies["bkitsm_csrftoken"] = secret
        headers = {"HTTP_X_CSRFTOKEN": secret} if csrf else {}
        request = getattr(factory, method)("/o/bk_sops/" + path, **headers)
        request.user = SimpleNamespace(is_authenticated=True) if login else AnonymousUser()
        return request

    @override_settings(CSRF_COOKIE_NAME="bkitsm_csrftoken")
    def test_proxy_rejects_before_forwarding(self):
        with patch.object(SopsProxy, "_created_proxy_response") as forward:
            for path, method, login, status in (
                ("static/plugin.js", "get", False, 401),
                ("api/v3/resource_config/", "post", False, 401),
                ("not-a-plugin-route/", "get", True, 404),
                ("static/plugin.js", "post", True, 405),
                ("api/v3/resource_config/", "post", True, 403),
            ):
                with self.subTest(path=path, method=method, login=login):
                    request = self.request(path, method, login)
                    DisableCSRFCheck(lambda req: None).process_request(request)
                    self.assertEqual(SopsProxy.as_view()(request, path=path).status_code, status)
            forward.assert_not_called()

    @override_settings(CSRF_COOKIE_NAME="bkitsm_csrftoken")
    def test_logged_in_write_with_csrf_reaches_forwarding(self):
        path = "api/v3/resource_config/"
        request = self.request(path, "post", login=True, csrf=True)
        with patch.object(SopsProxy, "_created_proxy_response") as forward, patch.object(
            SopsProxy, "_replace_host_on_redirect_location"
        ), patch.object(SopsProxy, "_set_content_type"), patch(
            "sops_proxy.views.get_django_response", return_value=HttpResponse("ok")
        ):
            response = SopsProxy.as_view()(request, path=path)
        self.assertEqual(response.status_code, 200)
        forward.assert_called_once_with(request, path)
