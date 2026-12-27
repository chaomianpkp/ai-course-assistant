"""Explicit opt-in to a single public address; local mode remains the default."""
from dataclasses import dataclass
from ipaddress import IPv4Address
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Deployment:
    origin: str
    host: str
    secure: bool

    @classmethod
    def parse(cls, bind, port, origin):
        address = IPv4Address(bind)
        if not 1 <= port <= 65535:
            raise ValueError('监听端口须为 1 至 65535')
        if not origin:
            if str(address) != '127.0.0.1':
                raise ValueError('非本机监听必须指定 KEJI_PUBLIC_ORIGIN')
            return None
        url = urlsplit(origin)
        if url.scheme not in ('http', 'https') or not url.hostname:
            raise ValueError('请指定 http 或 https 的完整访问地址')
        ip = IPv4Address(url.hostname)
        if ip.is_unspecified or ip.is_multicast or url.port == 0:
            raise ValueError('请使用具体的访问 IP 和有效端口')
        default = 443 if url.scheme == 'https' else 80
        host = str(ip) if url.port in (None, default) else f'{ip}:{url.port}'
        if origin != f'{url.scheme}://{host}':
            raise ValueError('访问地址只包含协议、IPv4 和非默认端口，不含路径或末尾斜杠')
        return cls(origin, host, url.scheme == 'https')

    def permits(self, headers, method, path):
        if headers.get_all('Host') != [self.host]:
            return False
        origins = headers.get_all('Origin', [])
        if origins != [self.origin] and (origins or method != 'GET'):
            return False
        # Local browser pairing, host configuration and personal credentials
        # must not become remotely accessible when the server is published.
        if path in ('/api/connector', '/api/agent/native', '/api/settings/teaching',
                    '/api/materials/storage', '/api/blackboard/imports'):
            return False
        if 'X-Keji-Key' in headers or 'X-Keji-Agent' in headers:
            return False
        return not (method != 'GET' and path.startswith('/api/settings/ai'))
