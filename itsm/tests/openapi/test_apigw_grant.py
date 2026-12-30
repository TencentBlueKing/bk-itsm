# -*- coding: utf-8 -*-
"""网关授权接口仅允许可信管理应用携带已验证的超管身份授权指定资源。"""

from types import SimpleNamespace
from unittest.mock import patch

from apigw_manager.apigw.authentication import ApiGatewayJWTAppMiddleware
from apigw_manager.apigw.providers import DecodedJWT
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APIRequestFactory, force_authenticate

from itsm.openapi.base_service.views.apigw import ApiGwViewSet


@override_settings(
    ENVIRONMENT="prod",
    RUN_VER="ieod",
    BK_APIGW_REQUIRE_EXEMPT=False,
    BK_APIGW_STAGE_NAME="stag",
    BK_API_URL_TMPL="https://gateway.example.invalid/api/{api_name}/{stage}/",
    BK_APP_CODE="test-itsm",
    BK_APP_SECRET="test-only",
    BK_APIGW_GRANT_RULES={
        "trusted-manager": {"target-app": ["get_ticket_info", "create_ticket"]},
    },
)
class TestApiGatewayGrant(SimpleTestCase):
    def setUp(self):
        self.factory = APIRequestFactory()
        self.view = ApiGwViewSet.as_view({"post": "grant"})
        self.superuser = self.enterContext(
            patch(
                "itsm.openapi.base_service.views.apigw.UserRole.is_itsm_superuser",
                return_value=True,
            )
        )
        self.client_class = self.enterContext(
            patch("itsm.openapi.base_service.views.apigw.Client")
        )
        self.client = self.client_class.return_value
        self.client.api.grant_permissions.return_value = {"result": True}
        self.data = {"app_code": "target-app", "resource_names": ["get_ticket_info"]}

    def request(
        self,
        data=None,
        caller="trusted-manager",
        user=None,
        verified=True,
        browser=None,
    ):
        request = self.factory.post(
            "/openapi/v2/api_gateway/grant/",
            self.data if data is None else data,
            format="json",
        )
        payload = {
            "user": {"bk_username": "itsm-admin", "verified": True}
            if user is None
            else user
        }
        request.jwt = DecodedJWT("test-itsm", payload)
        request.app = ApiGatewayJWTAppMiddleware.App(caller, verified)
        if browser:
            force_authenticate(
                request,
                user=SimpleNamespace(
                    username=browser, is_authenticated=True, is_active=True
                ),
            )
        return request

    def assert_denied(self, request):
        response = self.view(request)
        self.assertEqual(response.status_code, 403)
        self.client_class.assert_not_called()
        return response

    def test_non_whitelisted_caller_cannot_use_body_app_code(self):
        self.assert_denied(self.request(caller="ordinary-app"))
        self.superuser.assert_not_called()

    def test_missing_or_unverified_gateway_app_is_denied(self):
        for value in (None, object()):
            with self.subTest(jwt=value):
                request = self.request(browser="browser-admin")
                request.jwt = value
                self.assert_denied(request)
        self.assert_denied(self.request(verified=False))
        self.superuser.assert_not_called()

    def test_missing_or_unverified_jwt_user_cannot_use_browser_or_body_identity(self):
        data = {**self.data, "username": "itsm-admin", "operator": "itsm-admin"}
        for user in (
            {},
            [],
            "itsm-admin",
            {"bk_username": "itsm-admin", "verified": False},
            {"bk_username": "itsm-admin", "verified": "true"},
        ):
            with self.subTest(user=user):
                self.assert_denied(
                    self.request(data=data, user=user, browser="browser-admin")
                )
        self.superuser.assert_not_called()

    def test_invalid_username_or_non_superuser_is_denied(self):
        for username in (None, "", ["itsm-admin"]):
            with self.subTest(username=username):
                self.assert_denied(
                    self.request(user={"bk_username": username, "verified": True})
                )
        self.superuser.assert_not_called()
        self.superuser.return_value = False
        self.assert_denied(
            self.request(user={"bk_username": "ordinary-user", "verified": True})
        )
        self.superuser.assert_called_once_with("ordinary-user")

    def test_target_and_resource_must_be_explicitly_allowed(self):
        for data in (
            {**self.data, "app_code": "other-app"},
            {**self.data, "resource_names": ["create_service"]},
            {**self.data, "resource_names": ["get_ticket_info", "create_service"]},
        ):
            with self.subTest(data=data):
                self.assert_denied(self.request(data=data))

    def test_empty_or_malformed_rules_fail_closed(self):
        for rules in (
            {},
            [],
            None,
            {"trusted-manager": []},
            {"trusted-manager": {}},
            {"trusted-manager": {"target-app": "get_ticket_info"}},
            {"trusted-manager": {"target-app": [None]}},
            {"trusted-manager": {"target-app": []}},
            {"trusted-manager": {"target-app": ["*"]}},
        ):
            with (
                self.subTest(rules=rules),
                override_settings(BK_APIGW_GRANT_RULES=rules),
            ):
                self.assert_denied(self.request())

    def test_invalid_parameters_never_reach_grant_permissions(self):
        for data in (
            {},
            {"app_code": "target-app"},
            {**self.data, "app_code": ""},
            {**self.data, "resource_names": None},
            {**self.data, "resource_names": []},
            {**self.data, "resource_names": "get_ticket_info"},
            {**self.data, "resource_names": [None]},
            {**self.data, "resource_names": [""]},
            {**self.data, "resource_names": [" "]},
            {**self.data, "resource_names": ["*"]},
            {**self.data, "resource_names": ["get_*"]},
            {**self.data, "stage": "prod"},
            {**self.data, "stage": None},
        ):
            with self.subTest(data=data):
                response = self.view(self.request(data=data))
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.data["result"])
                self.client_class.assert_not_called()

    def test_authorized_request_keeps_response_and_uses_server_stage(self):
        for data in (self.data, {**self.data, "stage": "stag"}):
            with self.subTest(data=data):
                response = self.view(self.request(data=data))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.data["data"], {"result": True})
                self.assertTrue(response.data["result"])
        self.client_class.assert_called_with(
            stage="stag",
            endpoint="https://gateway.example.invalid/api/{api_name}/{stage}/",
        )
        self.superuser.assert_called_with("itsm-admin")
        self.assertEqual(self.client.api.grant_permissions.call_count, 2)
        self.assertEqual(
            self.client.api.grant_permissions.call_args.kwargs["data"],
            {
                "target_app_code": "target-app",
                "grant_dimension": "resource",
                "resource_names": ["get_ticket_info"],
            },
        )

    def test_legacy_jwt_username_is_supported_and_browser_identity_is_ignored(self):
        response = self.view(
            self.request(
                user={"username": "jwt-admin", "verified": True},
                browser="different-browser-user",
            )
        )
        self.assertEqual(response.status_code, 200)
        self.superuser.assert_called_once_with("jwt-admin")

    @override_settings(ENVIRONMENT="dev", RUN_VER="open", BK_APIGW_REQUIRE_EXEMPT=True)
    def test_local_gateway_exemption_cannot_bypass_grant_checks(self):
        request = self.request(browser="browser-admin")
        del request.jwt
        request.META["REMOTE_ADDR"] = "127.0.0.1"
        self.assert_denied(request)

    def test_downstream_failure_keeps_existing_response(self):
        self.client.api.grant_permissions.side_effect = RuntimeError(
            "downstream unavailable"
        )
        response = self.view(self.request())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["data"], {"result": False})
