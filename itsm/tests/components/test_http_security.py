"""Exercise real Requests preparation/redirects with DNS and transport mocked."""

import copy
import json
import socket
from io import BytesIO
from unittest.mock import patch
from urllib.parse import parse_qsl

import requests
from django.test import SimpleTestCase, override_settings
from requests.adapters import BaseAdapter

from blueking.component.open.client import BaseComponentClient, ComponentClientWithSignature
from common.http_security import (
    UnsafeOutboundURL,
    build_system_url,
    guarded_request,
    is_trusted_gateway,
    validate_api_path,
    validate_outbound_url,
)


def resolve(host, port, **kwargs):
    addresses = {
        "esb.internal": ["10.0.0.10"],
        "api.internal": ["10.0.1.10"],
        "public.example": ["8.8.8.8"],
        "loop.internal": ["127.0.0.1"],
        "mixed.internal": ["10.0.0.10", "169.254.169.254"],
    }.get(host, [host])
    return [
        (socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, port))
        for address in addresses
    ]


class RecordingAdapter(BaseAdapter):
    def __init__(self, responses=()):
        self.responses = list(responses)
        self.calls = []

    def send(self, request, **kwargs):
        self.calls.append((copy.deepcopy(request), kwargs.copy()))
        status, headers = self.responses.pop(0) if self.responses else (200, {})
        response = requests.Response()
        response.status_code = status
        response.headers.update(headers)
        response.url = request.url
        response.request = request
        response._content = b'{"result": true, "data": []}'
        return response

    def close(self):
        pass


@override_settings(
    ITSM_HTTP_TRUSTED_GATEWAYS=["https://esb.internal/api"],
    ITSM_HTTP_CA_BUNDLE="",
    ITSM_HTTP_LEGACY_TLS_ORIGINS=None,
)
class HttpSecurityTests(SimpleTestCase):
    def setUp(self):
        self.dns = patch("common.http_security.socket.getaddrinfo", side_effect=resolve)
        self.dns.start()
        self.addCleanup(self.dns.stop)
        self.adapter = RecordingAdapter()
        transport = patch("requests.sessions.Session.get_adapter", return_value=self.adapter)
        transport.start()
        self.addCleanup(transport.stop)
        # The legacy signer is outside this change; exercise its dispatch boundary.
        signer = patch("blueking.component.open.client.get_signature", return_value="test-signature")
        signer.start()
        self.addCleanup(signer.stop)

    def component_client(self, signed=False):
        cls = ComponentClientWithSignature if signed else BaseComponentClient
        return cls(
            app_code="test-app",
            app_secret="test-secret",
            language="en",
            common_args={"bk_username": "system", "access_token": "platform-token"},
        )

    def test_private_ipv4_and_ula_are_compatible(self):
        for url in ("http://api.internal:8080/data", "http://10.2.3.4/data", "https://[fd00::10]/"):
            with self.subTest(url=url):
                guarded_request("GET", url)
        self.assertEqual(len(self.adapter.calls), 3)

    def test_special_addresses_are_rejected_before_transport(self):
        for host in (
            "127.0.0.1",
            "[::1]",
            "[::ffff:127.0.0.1]",
            "169.254.169.254",
            "[fe80::1]",
            "0.0.0.0",
            "[::]",
            "224.0.0.1",
            "240.0.0.1",
            "loop.internal",
            "mixed.internal",
        ):
            with self.subTest(host=host), self.assertRaises(UnsafeOutboundURL):
                guarded_request("GET", "http://" + host + "/")
        self.assertEqual(self.adapter.calls, [])

    def test_malformed_url_is_rejected(self):
        for url in (
            "file:///etc/passwd",
            "https://user:password@api.internal/",
            "https://api.internal:0/",
            "https://api.internal:99999/",
            "https://api.internal/\r\n",
            "https://api.internal\\evil/",
            "http://[fe80::1%25eth0]/",
            "https://",
        ):
            with self.subTest(url=url), self.assertRaises(UnsafeOutboundURL):
                validate_outbound_url(url)

    def test_dns_failure_is_closed(self):
        with patch("common.http_security.socket.getaddrinfo", side_effect=socket.gaierror):
            with self.assertRaises(UnsafeOutboundURL):
                guarded_request("GET", "http://api.internal/")
        self.assertEqual(self.adapter.calls, [])

    def test_empty_dns_is_closed(self):
        with patch("common.http_security.socket.getaddrinfo", return_value=[]):
            with self.assertRaises(UnsafeOutboundURL):
                validate_outbound_url("http://api.internal/")

    def test_gateway_requires_exact_origin_and_path_boundary(self):
        self.assertTrue(is_trusted_gateway("https://ESB.INTERNAL:443/api/v2/cc/"))
        for url in (
            "https://esb.internal.evil/api/",
            "http://esb.internal/api/",
            "https://esb.internal:444/api/",
            "https://esb.internal/apievil/",
            "https://esb.internal/other/",
            "https://esb.internal/api/%2e%2e/other/",
            "https://esb.internal/api/%252e%252e/other/",
        ):
            with self.subTest(url=url):
                self.assertFalse(is_trusted_gateway(url))

    @override_settings(ITSM_HTTP_TRUSTED_GATEWAYS=None)
    def test_effective_default_gateway_is_preserved(self):
        self.assertTrue(is_trusted_gateway("http://esb.internal/api/", "http://esb.internal"))
        self.assertFalse(is_trusted_gateway("http://api.internal/api/", "http://esb.internal"))

    @override_settings(ITSM_HTTP_TRUSTED_GATEWAYS=[])
    def test_empty_gateway_list_disables_auth_not_private_api_access(self):
        self.component_client().request("GET", "https://esb.internal/api/")
        request = self.adapter.calls[0][0]
        self.assertNotIn("X-Bkapi-Authorization", request.headers)

    @override_settings(ITSM_HTTP_TRUSTED_GATEWAYS="invalid")
    def test_invalid_gateway_config_is_closed(self):
        with self.assertRaises(UnsafeOutboundURL):
            self.component_client().request("GET", "https://esb.internal/api/")
        self.assertEqual(self.adapter.calls, [])

    def test_gateway_receives_platform_auth(self):
        self.component_client().request("GET", "https://esb.internal/api/data", params={})
        auth = json.loads(self.adapter.calls[0][0].headers["X-Bkapi-Authorization"])
        self.assertEqual(auth["bk_app_secret"], "test-secret")
        self.assertEqual(auth["bk_username"], "system")

    def test_matching_host_is_generated_from_url(self):
        for url, host in (
            ("https://esb.internal/api/data", "ESB.INTERNAL:443"),
            ("http://api.internal/data", "api.internal:80"),
            ("http://api.internal:8080/data", "api.internal:8080"),
            ("https://[fd00::10]/data", "[fd00::10]:443"),
            ("https://esb.internal/api/data", b"esb.internal"),
        ):
            with self.subTest(url=url, host=host):
                headers = {"hOsT": host}
                guarded_request("GET", url, headers=headers)
                self.assertNotIn("Host", self.adapter.calls[-1][0].headers)
                self.assertEqual(headers, {"hOsT": host})

    def test_conflicting_host_is_rejected_before_transport(self):
        for host in ("api.internal", "esb.internal:444", "esb.internal/other", "esb.internal?x=1"):
            with self.subTest(host=host), self.assertRaises(UnsafeOutboundURL):
                guarded_request("GET", "https://esb.internal/api/data", headers={"Host": host})
        self.assertEqual(self.adapter.calls, [])

    def test_sdk_conflicting_host_is_rejected_before_transport(self):
        for signed in (False, True):
            with self.subTest(signed=signed), self.assertRaises(UnsafeOutboundURL):
                self.component_client(signed=signed).request(
                    "GET", "https://esb.internal/api/data", headers={"Host": "api.internal"}
                )
        self.assertEqual(self.adapter.calls, [])

    def test_sdk_matching_host_preserves_gateway_auth(self):
        self.component_client().request(
            "GET", "https://esb.internal/api/data", headers={"Host": "esb.internal"}
        )
        request = self.adapter.calls[0][0]
        self.assertNotIn("Host", request.headers)
        self.assertIn("X-Bkapi-Authorization", request.headers)

    def test_redirect_does_not_inherit_explicit_host(self):
        for location in ("/api/final", "https://api.internal/data"):
            with self.subTest(location=location):
                self.adapter.calls.clear()
                self.adapter.responses = [(307, {"Location": location})]
                guarded_request("GET", "https://esb.internal/api/data", headers={"Host": "esb.internal"})
                self.assertEqual(len(self.adapter.calls), 2)
                for request, _ in self.adapter.calls:
                    self.assertNotIn("Host", request.headers)

    def test_third_party_get_keeps_own_auth_and_drops_platform_auth(self):
        headers = {"Authorization": "Bearer third-party", "x-BKAPI-AUTHORIZATION": "injected"}
        params = {"q": "ok", "access_token": "third-party-token", "bk_app_secret": "injected"}
        self.component_client().request("GET", "http://api.internal/data", params=params, headers=headers)
        request = self.adapter.calls[0][0]
        self.assertNotIn("X-Bkapi-Authorization", request.headers)
        self.assertEqual(request.headers["Authorization"], "Bearer third-party")
        self.assertIn("access_token=third-party-token", request.url)
        self.assertNotIn("platform-token", request.url)
        self.assertNotIn("bk_app_secret", request.url)
        self.assertIn("bk_app_secret", params)
        self.assertIn("x-BKAPI-AUTHORIZATION", headers)

    def test_third_party_post_preserves_business_body(self):
        data = {"payload": {"id": 7}, "bk_app_secret": "injected"}
        self.component_client().request("POST", "https://api.internal/data", data=data)
        self.assertEqual(json.loads(self.adapter.calls[0][0].body), {"payload": {"id": 7}})
        self.assertIn("bk_app_secret", data)

    def test_signed_client_only_signs_gateway(self):
        self.component_client(signed=True).request("GET", "https://esb.internal/api/data", params={})
        self.component_client(signed=True).request("GET", "http://api.internal/data", params={"q": "ok"})
        self.assertIn("bk_signature=", self.adapter.calls[0][0].url)
        self.assertNotIn("bk_signature", self.adapter.calls[1][0].url)
        self.assertNotIn("platform-token", self.adapter.calls[1][0].url)

    def test_cross_origin_redirect_strips_credentials(self):
        self.adapter.responses = [(302, {"Location": "https://api.internal/data"})]
        self.component_client().request("GET", "https://esb.internal/api/data")
        self.assertIn("X-Bkapi-Authorization", self.adapter.calls[0][0].headers)
        self.assertNotIn("X-Bkapi-Authorization", self.adapter.calls[1][0].headers)

    def test_cross_origin_307_strips_platform_json_and_query(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data?bk_token=leak&q=ok"})]
        self.component_client().request(
            "POST",
            "https://esb.internal/api/data",
            data={"bk_app_secret": "test-secret", "access_token": "platform-token", "id": 7},
        )
        request = self.adapter.calls[1][0]
        self.assertEqual(json.loads(request.body), {"id": 7})
        self.assertNotIn("bk_token", request.url)
        self.assertEqual(int(request.headers["Content-Length"]), len(request.body))

    def test_cross_origin_redirect_strips_form_auth(self):
        data = [
            ("bk_app_code", "test-app"),
            ("bk_app_secret", "test-secret"),
            ("bk_username", "system"),
            ("bk_token", "token"),
            ("bk_signature", "signature"),
            ("bk_timestamp", "timestamp"),
            ("bk_nonce", "nonce"),
            ("access_token", "platform-token"),
            ("access_token", "another-token"),
            ("id", "7"),
            ("id", "8"),
            ("empty", ""),
            ("name", "中文 + &"),
        ]
        original = copy.deepcopy(data)
        for status in (307, 308):
            with self.subTest(status=status):
                self.adapter.calls.clear()
                self.adapter.responses = [(status, {"Location": "https://api.internal/data"})]
                guarded_request(
                    "POST", "https://esb.internal/api/data", data=data,
                    headers={"Authorization": "Bearer platform", "X-Bkapi-Authorization": "platform"},
                )
                first = self.adapter.calls[0][0]
                second = self.adapter.calls[1][0]
                self.assertEqual(parse_qsl(first.body, keep_blank_values=True), data)
                self.assertEqual(parse_qsl(second.body, keep_blank_values=True), data[-4:])
                self.assertIn("Authorization", first.headers)
                self.assertNotIn("Authorization", second.headers)
                self.assertNotIn("X-Bkapi-Authorization", second.headers)
                self.assertEqual(int(second.headers["Content-Length"]), len(second.body.encode("utf-8")))
        self.assertEqual(data, original)

    def test_cross_origin_dict_form_is_cleaned(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data"})]
        data = {"bk_app_secret": "test-secret", "access_token": "platform-token", "id": "7"}
        guarded_request("POST", "https://esb.internal/api/data", data=data)
        self.assertEqual(parse_qsl(self.adapter.calls[1][0].body), [("id", "7")])
        self.assertEqual(data["bk_app_secret"], "test-secret")

    def test_encoded_form_preserves_business_encoding(self):
        body = "%62k_app_secret=secret&access_token=token&name=%e4%b8%ad&empty=&id=7&id=8"
        expected = "name=%e4%b8%ad&empty=&id=7&id=8"
        for encoded in (body, body.encode("ascii")):
            with self.subTest(body_type=type(encoded).__name__):
                self.adapter.calls.clear()
                self.adapter.responses = [(308, {"Location": "https://api.internal/data"})]
                guarded_request(
                    "POST", "https://esb.internal/api/data", data=encoded,
                    headers={"Content-Type": "Application/X-Www-Form-Urlencoded; charset=UTF-8"},
                )
                second = self.adapter.calls[1][0]
                self.assertEqual(second.body, expected if isinstance(encoded, str) else expected.encode("ascii"))
                self.assertEqual(int(second.headers["Content-Length"]), len(expected))

    def test_bytes_content_type_is_compatible(self):
        for content_type, body, expected in (
            (b"application/x-www-form-urlencoded; charset=UTF-8", b"bk_token=token&id=7", b"id=7"),
            (b"application/json", b'{"bk_token": "token", "id": 7}', '{"id": 7}'),
        ):
            with self.subTest(content_type=content_type):
                self.adapter.calls.clear()
                self.adapter.responses = [(307, {"Location": "https://public.example/data"})]
                guarded_request(
                    "POST", "https://api.internal/data", data=body, headers={"Content-Type": content_type}
                )
                for request, _ in self.adapter.calls:
                    self.assertEqual(request.body, expected)
                    self.assertEqual(request.headers["Content-Type"], content_type)

    def test_cross_origin_streaming_form_is_rejected_before_second_transport(self):
        for status in (307, 308):
            with self.subTest(status=status):
                self.adapter.calls.clear()
                self.adapter.responses = [(status, {"Location": "https://api.internal/data"})]
                with self.assertRaises(UnsafeOutboundURL):
                    guarded_request(
                        "POST", "https://esb.internal/api/data",
                        data=BytesIO(b"bk_app_secret=secret&access_token=token&id=7"),
                        headers={"Content-Type": "application/x-www-form-urlencoded"},
                    )
                self.assertEqual(len(self.adapter.calls), 1)

    def test_same_origin_streaming_form_is_preserved(self):
        for url, location in (
            ("https://esb.internal/api/data", "/api/final"),
            ("https://api.internal/data", "/final"),
        ):
            with self.subTest(url=url):
                self.adapter.calls.clear()
                self.adapter.responses = [(307, {"Location": location})]
                body = b"access_token=third-party&id=7"
                guarded_request(
                    "POST", url, data=BytesIO(body),
                    headers={"Content-Type": "application/x-www-form-urlencoded"},
                )
                self.assertEqual(len(self.adapter.calls), 2)
                for request, _ in self.adapter.calls:
                    self.assertEqual(request.body.getvalue(), body)

    def test_unencoded_unicode_form_uses_byte_content_length(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data"})]
        guarded_request(
            "POST", "https://esb.internal/api/data", data="bk_token=secret&name=中文",
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
        request = self.adapter.calls[1][0]
        self.assertEqual(request.body, "name=中文")
        self.assertEqual(int(request.headers["Content-Length"]), len(request.body.encode("utf-8")))

    def test_form_cleaned_to_empty_has_zero_content_length(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data"})]
        guarded_request(
            "POST", "https://esb.internal/api/data", data={"bk_app_secret": "secret", "access_token": "token"}
        )
        request = self.adapter.calls[1][0]
        self.assertEqual(request.body, "")
        self.assertEqual(request.headers["Content-Length"], "0")
        self.assertNotIn("Transfer-Encoding", request.headers)

    def test_form_rewrite_removes_stale_chunked_header(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data"})]
        guarded_request(
            "POST", "https://esb.internal/api/data", data={"bk_token": "token", "id": "7"},
            headers={"Transfer-Encoding": "chunked"},
        )
        request = self.adapter.calls[1][0]
        self.assertEqual(request.body, "id=7")
        self.assertEqual(request.headers["Content-Length"], "4")
        self.assertNotIn("Transfer-Encoding", request.headers)

    def test_same_origin_gateway_form_keeps_credentials(self):
        self.adapter.responses = [(307, {"Location": "/api/final"})]
        data = {"bk_app_secret": "secret", "access_token": "token", "id": "7"}
        guarded_request("POST", "https://esb.internal/api/data", data=data)
        self.assertEqual(self.adapter.calls[1][0].body, self.adapter.calls[0][0].body)

    def test_untrusted_form_preserves_third_party_auth(self):
        self.adapter.responses = [(307, {"Location": "/final"})]
        guarded_request(
            "POST", "https://api.internal/data",
            data={"bk_token": "injected", "access_token": "third-party", "id": "7"},
            headers={"Authorization": "Bearer third-party"},
        )
        for request, _ in self.adapter.calls:
            self.assertEqual(parse_qsl(request.body), [("access_token", "third-party"), ("id", "7")])
            self.assertEqual(request.headers["Authorization"], "Bearer third-party")

    def test_form_without_auth_is_not_reencoded_on_redirect(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data"})]
        body = "name=%e4%b8%ad&empty=&id=7&id=8"
        guarded_request(
            "POST", "https://esb.internal/api/data", data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(self.adapter.calls[1][0].body, body)
        self.assertEqual(self.adapter.calls[1][0].headers["Content-Length"], str(len(body)))

    def test_signed_redirect_drops_signature(self):
        self.adapter.responses = [(307, {"Location": "https://api.internal/data?bk_signature=old&bk_username=x"})]
        self.component_client(signed=True).request("POST", "https://esb.internal/api/data", data={"id": 7})
        request = self.adapter.calls[1][0]
        self.assertNotIn("bk_signature", request.url)
        self.assertNotIn("access_token", json.loads(request.body))

    def test_redirect_to_another_trusted_gateway_still_drops_auth(self):
        with override_settings(ITSM_HTTP_TRUSTED_GATEWAYS=["https://esb.internal", "https://api.internal"]):
            self.adapter.responses = [(302, {"Location": "https://api.internal/data"})]
            self.component_client().request("GET", "https://esb.internal/api/data")
        self.assertNotIn("X-Bkapi-Authorization", self.adapter.calls[1][0].headers)

    def test_same_origin_redirect_is_compatible(self):
        self.adapter.responses = [(302, {"Location": "/api/final"})]
        response = self.component_client().request("GET", "https://esb.internal/api/data")
        self.assertEqual(response.status_code, 200)
        self.assertIn("X-Bkapi-Authorization", self.adapter.calls[1][0].headers)

    def test_redirect_outside_gateway_prefix_drops_auth(self):
        self.adapter.responses = [(302, {"Location": "/other"})]
        self.component_client().request("GET", "https://esb.internal/api/data")
        self.assertNotIn("X-Bkapi-Authorization", self.adapter.calls[1][0].headers)

    def test_redirect_to_special_ip_is_blocked(self):
        for location in ("http://127.0.0.1/", "http://169.254.169.254/", "http://loop.internal/"):
            with self.subTest(location=location):
                self.adapter.calls.clear()
                self.adapter.responses = [(302, {"Location": location})]
                with self.assertRaises(UnsafeOutboundURL):
                    guarded_request("GET", "http://api.internal/data")
                self.assertEqual(len(self.adapter.calls), 1)

    def test_redirect_limit_is_preserved(self):
        self.adapter.responses = [(302, {"Location": "/again"})] * 32
        with self.assertRaises(requests.TooManyRedirects):
            guarded_request("GET", "http://api.internal/data")

    def test_legacy_private_tls_and_public_verification(self):
        guarded_request("GET", "https://api.internal/data")
        guarded_request("GET", "https://public.example/data")
        self.assertFalse(self.adapter.calls[0][1]["verify"])
        self.assertTrue(self.adapter.calls[1][1]["verify"])

    @override_settings(ITSM_HTTP_LEGACY_TLS_ORIGINS=[])
    def test_strict_tls_can_be_enabled_for_all_targets(self):
        guarded_request("GET", "https://api.internal/data", verify=False)
        self.assertTrue(self.adapter.calls[0][1]["verify"])

    @override_settings(ITSM_HTTP_LEGACY_TLS_ORIGINS=["https://api.internal"])
    def test_legacy_tls_can_be_limited_to_exact_origins(self):
        guarded_request("GET", "https://api.internal/data")
        guarded_request("GET", "https://esb.internal/api/data")
        self.assertFalse(self.adapter.calls[0][1]["verify"])
        self.assertTrue(self.adapter.calls[1][1]["verify"])

    @override_settings(ITSM_HTTP_CA_BUNDLE="enterprise-ca.pem")
    def test_enterprise_ca_takes_priority_over_legacy_exception(self):
        guarded_request("GET", "https://api.internal/data")
        self.assertEqual(self.adapter.calls[0][1]["verify"], "enterprise-ca.pem")

    def test_tls_failure_does_not_retry_with_verification_disabled(self):
        with patch.object(self.adapter, "send", side_effect=requests.exceptions.SSLError("invalid cert")) as send:
            with self.assertRaises(requests.exceptions.SSLError):
                guarded_request("GET", "https://public.example/data")
        send.assert_called_once()
        self.assertTrue(send.call_args.kwargs["verify"])

    def test_raw_text_post_and_headers_are_preserved(self):
        guarded_request(
            "POST",
            "http://api.internal/data",
            data="plain text",
            headers={"Content-Type": "text/plain", "Authorization": "Basic third-party"},
        )
        request = self.adapter.calls[0][0]
        self.assertEqual(request.body, "plain text")
        self.assertEqual(request.headers["Authorization"], "Basic third-party")

    def test_legacy_same_origin_absolute_path_remains_usable(self):
        self.assertEqual(
            build_system_url("https://api.internal", "https://api.internal/data"), "https://api.internal/data"
        )
        self.assertEqual(build_system_url("http://api.internal/base/", "data"), "http://api.internal/base/data")

    def test_runtime_path_cannot_change_origin(self):
        for path in ("//public.example/data", "https://public.example/data", "http://api.internal/data"):
            with self.subTest(path=path), self.assertRaises(UnsafeOutboundURL):
                build_system_url("https://api.internal", path)

    def test_new_paths_must_be_relative(self):
        self.assertEqual(validate_api_path("/data?q=http://api.internal"), "/data?q=http://api.internal")
        for path in ("", "//api.internal/data", "https://api.internal/data", "\\evil", "data\n"):
            with self.subTest(path=path), self.assertRaises(UnsafeOutboundURL):
                validate_api_path(path)

    def test_sdk_logs_do_not_include_credentials(self):
        with self.assertLogs("component", level="DEBUG") as logs:
            self.component_client().request("GET", "https://esb.internal/api/data", params={"bk_token": "sensitive"})
        output = " ".join(logs.output)
        self.assertNotIn("sensitive", output)
        self.assertNotIn("test-secret", output)
        self.assertNotIn("platform-token", output)
