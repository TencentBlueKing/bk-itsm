"""Compatible outbound HTTP guards; ordinary private-network APIs remain supported.

DNS is checked before each request, including redirects. This is not DNS pinning:
the connection may resolve again, so network egress controls are still necessary.
"""

import ipaddress
import json
import os
import socket
from urllib.parse import parse_qsl, unquote, unquote_plus, urlencode, urljoin, urlsplit, urlunsplit

import requests
from django.conf import settings


class UnsafeOutboundURL(ValueError):
    """A destination or its security configuration cannot be used safely."""


PLATFORM_KEYS = frozenset(
    {
        "bk_app_code",
        "bk_app_secret",
        "bk_username",
        "bk_token",
        "bk_signature",
        "bk_timestamp",
        "bk_nonce",
    }
)
PLATFORM_HEADERS = frozenset({"x-bkapi-authorization", "x-devops-uid"})


def parse_http_url(url):
    if not isinstance(url, str) or not url or len(url) > 2048:
        raise UnsafeOutboundURL("无效的 HTTP 地址")
    if "\\" in url or any(ord(char) <= 32 or ord(char) == 127 for char in url):
        raise UnsafeOutboundURL("HTTP 地址包含非法字符")
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError
        if parsed.username is not None or parsed.password is not None or "%" in parsed.hostname:
            raise ValueError
        hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
        port = parsed.port if parsed.port is not None else (443 if parsed.scheme == "https" else 80)
        if not hostname or not 0 < port <= 65535:
            raise ValueError
    except (ValueError, UnicodeError) as error:
        raise UnsafeOutboundURL("无效的 HTTP 目标") from error
    return parsed, (parsed.scheme, hostname, port)


def validate_outbound_url(url):
    """Reject special addresses while preserving ordinary RFC1918/ULA targets."""
    _, origin = parse_http_url(url)
    try:
        results = socket.getaddrinfo(origin[1], origin[2], type=socket.SOCK_STREAM)
        addresses = {ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in results}
    except (OSError, ValueError) as error:
        raise UnsafeOutboundURL("HTTP 目标解析失败") from error
    if not addresses:
        raise UnsafeOutboundURL("HTTP 目标没有可用地址")
    for address in addresses:
        address = getattr(address, "ipv4_mapped", None) or address
        if (
            address.is_loopback
            or address.is_link_local
            or address.is_unspecified
            or address.is_multicast
            or address.is_reserved
        ):
            raise UnsafeOutboundURL("不允许访问该 HTTP 目标地址")
    return addresses


def build_system_url(domain, path):
    """Permit legacy absolute paths only when they keep the configured origin."""
    _, origin = parse_http_url(domain)
    if not isinstance(path, str) or "\\" in path:
        raise UnsafeOutboundURL("无效的接口路径")
    url = urljoin(domain, path)
    if parse_http_url(url)[1] != origin:
        raise UnsafeOutboundURL("接口路径不能改变系统目标")
    return url


def validate_api_path(path):
    if not isinstance(path, str) or not path or any(ord(char) <= 32 or ord(char) == 127 for char in path):
        raise UnsafeOutboundURL("无效的接口路径")
    try:
        parsed = urlsplit(path)
    except ValueError as error:
        raise UnsafeOutboundURL("无效的接口路径") from error
    if parsed.scheme or parsed.netloc or path.startswith("//") or "\\" in path:
        raise UnsafeOutboundURL("接口路径必须是相对路径")
    return path


def is_trusted_gateway(url, default_gateway=None):
    parsed, origin = parse_http_url(url)
    gateways = getattr(settings, "ITSM_HTTP_TRUSTED_GATEWAYS", None)
    if gateways is None:
        gateway = (
            default_gateway
            or os.environ.get("BK_COMPONENT_API_URL")
            or getattr(settings, "BK_PAAS_INNER_HOST", "")
            or getattr(settings, "BK_PAAS_HOST", "")
        )
        gateways = [gateway] if gateway else []
    if not isinstance(gateways, (list, tuple)):
        raise UnsafeOutboundURL("可信网关配置无效")
    path = parsed.path
    for _ in range(3):
        decoded = unquote(path)
        if decoded == path:
            break
        path = decoded
    if unquote(path) != path:
        return False
    if "\\" in path or any(part in (".", "..") for part in path.split("/")):
        return False
    for gateway in gateways:
        configured, gateway_origin = parse_http_url(gateway)
        prefix = configured.path.rstrip("/")
        if origin == gateway_origin and (not prefix or path == prefix or path.startswith(prefix + "/")):
            return True
    return False


def without_platform_headers(headers):
    return {key: value for key, value in (headers or {}).items() if key.lower() not in PLATFORM_HEADERS}


def without_platform_params(values):
    """Leave third-party access_token / Authorization authentication intact."""
    if values is None:
        return None
    return {key: value for key, value in values.items() if key not in PLATFORM_KEYS}


def _validate_host_header(request):
    _, origin = parse_http_url(request.url)
    host = request.headers.get("Host")
    if host is not None:
        try:
            if isinstance(host, bytes):
                host = host.decode("ascii")
            parsed, host_origin = parse_http_url("{}://{}/".format(origin[0], host))
        except (UnsafeOutboundURL, UnicodeError) as error:
            raise UnsafeOutboundURL("Host 请求头必须与 HTTP 地址一致") from error
        if parsed.path != "/" or host_origin != origin:
            raise UnsafeOutboundURL("Host 请求头必须与 HTTP 地址一致")
        request.headers.pop("Host", None)
    return origin


def _strip_platform_auth(request, cross_origin):
    for key in list(request.headers):
        if key.lower() in PLATFORM_HEADERS or (cross_origin and key.lower() == "authorization"):
            del request.headers[key]
    keys = PLATFORM_KEYS | ({"access_token"} if cross_origin else set())
    parsed = urlsplit(request.url)
    query = parse_qsl(parsed.query, keep_blank_values=True)
    filtered = [(key, value) for key, value in query if key not in keys]
    if filtered != query:
        request.url = urlunsplit(parsed._replace(query=urlencode(filtered)))
    content_type = request.headers.get("Content-Type", "")
    if isinstance(content_type, bytes):
        content_type = content_type.decode("latin-1")
    content_type = content_type.split(";", 1)[0].strip().lower()
    if (
        cross_origin
        and content_type == "application/x-www-form-urlencoded"
        and request.body is not None
        and not isinstance(request.body, (str, bytes))
    ):
        raise UnsafeOutboundURL("跨来源重定向不能安全转发流式表单")
    if isinstance(request.body, (str, bytes)):
        if content_type == "application/x-www-form-urlencoded":
            separator, equals = (b"&", b"=") if isinstance(request.body, bytes) else ("&", "=")
            fields = request.body.split(separator)
            filtered = []
            for field in fields:
                key = field.split(equals, 1)[0]
                if isinstance(key, bytes):
                    key = key.decode("latin-1")
                if unquote_plus(key) not in keys:
                    filtered.append(field)
            if filtered == fields:
                return
            request.body = separator.join(filtered)
        else:
            try:
                body = json.loads(request.body)
            except (ValueError, UnicodeError):
                return
            if not isinstance(body, dict) or not keys.intersection(body):
                return
            request.body = json.dumps({key: value for key, value in body.items() if key not in keys})
        body_bytes = request.body.encode("utf-8") if isinstance(request.body, str) else request.body
        request.headers.pop("Transfer-Encoding", None)
        request.headers["Content-Length"] = str(len(body_bytes))


def _tls_verify(url, addresses):
    ca_bundle = getattr(settings, "ITSM_HTTP_CA_BUNDLE", "")
    if ca_bundle:
        return ca_bundle
    legacy = getattr(settings, "ITSM_HTTP_LEGACY_TLS_ORIGINS", None)
    if legacy is None:
        # Compatibility default: retain old TLS behavior only on private networks.
        return not all((getattr(address, "ipv4_mapped", None) or address).is_private for address in addresses)
    if not isinstance(legacy, (list, tuple)):
        raise UnsafeOutboundURL("TLS 兼容配置无效")
    origin = parse_http_url(url)[1]
    return origin not in {parse_http_url(item)[1] for item in legacy}


class GuardedSession(requests.Session):
    """Requests calls send again for every redirect; guard every destination."""

    def __init__(self, url, default_gateway=None):
        super().__init__()
        self.initial_origin = parse_http_url(url)[1]
        self.default_gateway = default_gateway

    def send(self, request, **kwargs):
        origin = _validate_host_header(request)
        addresses = validate_outbound_url(request.url)
        cross_origin = origin != self.initial_origin
        if cross_origin or not is_trusted_gateway(request.url, self.default_gateway):
            _strip_platform_auth(request, cross_origin)
        kwargs["verify"] = _tls_verify(request.url, addresses)
        return super().send(request, **kwargs)


def guarded_request(method, url, default_gateway=None, **kwargs):
    with GuardedSession(url, default_gateway) as session:
        return session.request(method, url, **kwargs)
