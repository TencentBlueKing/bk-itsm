"""DRF 请求体大小限制及项目异常响应回归测试，无数据库依赖。"""

from types import SimpleNamespace

from django.core.exceptions import RequestDataTooBig
from django.test import SimpleTestCase, override_settings
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.renderers import JSONRenderer
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.test import APIRequestFactory
from rest_framework.views import APIView

from itsm.component.constants import ResponseCodeStatus
from itsm.component.drf.mixins import ApiGenericMixin, PermissionApiGenericMixin
from itsm.component.drf.parsers import ExtraJSONParser
from itsm.component.generics import exception_handler


class RequestBodyProbe(ApiGenericMixin, APIView):
    authentication_classes = []
    permission_classes = []
    parser_classes = [JSONParser, ExtraJSONParser, FormParser, MultiPartParser]
    renderer_classes = [JSONRenderer]

    def get_exception_handler(self):
        return exception_handler

    def post(self, request):
        data = request.data
        self.business_action(data)
        return Response({"value": data["value"]})

    put = post
    patch = post

    def business_action(self, data):
        pass


class PermissionRequestBodyProbe(PermissionApiGenericMixin, RequestBodyProbe):
    serializer_class = SimpleNamespace(Meta=SimpleNamespace(model=object()))


class UnusedRequestBodyProbe(RequestBodyProbe):
    def post(self, request):
        return Response({"value": "unused"})


@override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=1024)
class RequestBodyLimitTests(SimpleTestCase):
    content_types = (
        "application/json",
        "application/x-www-form-urlencoded",
        "text/json",
    )

    def setUp(self):
        self.factory = APIRequestFactory()

    def make_request(self, content_type="application/json", size=1025, method="POST", trace=False):
        if content_type == "application/x-www-form-urlencoded":
            body = b"value=" + b"a" * (size - len(b"value="))
        else:
            body = b'{"value":"' + b"a" * (size - len(b'{"value":""}')) + b'"}'
        request = self.factory.generic(method, "/body-limit-test/", body, content_type=content_type)
        if trace:
            request.otel_trace_id = "body-limit-test-trace"
        return request

    def test_parser_boundaries(self):
        for content_type in self.content_types:
            for method in ("POST", "PUT", "PATCH"):
                for size in (1023, 1024, 1025):
                    with self.subTest(content_type=content_type, method=method, size=size):
                        raw = self.make_request(content_type, size, method)
                        request = Request(raw, parsers=[parser() for parser in RequestBodyProbe.parser_classes])
                        if size > 1024:
                            with self.assertRaises(RequestDataTooBig):
                                _ = request.data
                            self.assertFalse(raw._read_started)
                        else:
                            self.assertIn("value", request.data)

    def test_oversized_requests_return_413_without_running_business_action(self):
        from unittest.mock import patch

        for content_type in self.content_types:
            for method in ("POST", "PUT", "PATCH"):
                for trace in (False, True):
                    with self.subTest(content_type=content_type, method=method, trace=trace):
                        raw = self.make_request(content_type, method=method, trace=trace)
                        with patch.object(RequestBodyProbe, "business_action") as action:
                            response = RequestBodyProbe.as_view()(raw)
                        self.assertEqual(response.status_code, 413)
                        self.assertIs(response.data["result"], False)
                        self.assertEqual(response.data["code"], ResponseCodeStatus.VALIDATE_ERROR)
                        self.assertTrue(response.data["message"])
                        self.assertEqual(response.data["data"], {})
                        self.assertFalse(raw._read_started)
                        action.assert_not_called()
                        if trace:
                            self.assertEqual(response.data["trace_id"], raw.otel_trace_id)
                        else:
                            self.assertNotIn("trace_id", response.data)
                        response.render()

    def test_small_requests_preserve_success_and_trace(self):
        for content_type in self.content_types:
            with self.subTest(content_type=content_type):
                raw = self.make_request(content_type, size=100, trace=True)
                response = RequestBodyProbe.as_view()(raw)
                self.assertEqual(response.status_code, 200)
                self.assertIs(response.data["result"], True)
                self.assertTrue(response.data["data"]["value"])
                self.assertEqual(response.data["trace_id"], raw.otel_trace_id)

    def test_permission_response_metadata_preserves_413(self):
        raw = self.make_request(trace=True)
        response = PermissionRequestBodyProbe.as_view()(raw)
        self.assertEqual(response.status_code, 413)
        self.assertIs(response.data["result"], False)
        self.assertIn("auth_meta", response.data["data"])
        self.assertEqual(response.data["trace_id"], raw.otel_trace_id)
        response.render()

    def test_response_formatting_does_not_parse_an_unused_body(self):
        raw = self.make_request(trace=True)
        response = UnusedRequestBodyProbe.as_view()(raw)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["trace_id"], raw.otel_trace_id)
        self.assertFalse(raw._read_started)
