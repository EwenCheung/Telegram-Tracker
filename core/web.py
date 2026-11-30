"""Tiny HTTP server: open /health for uptime pings, password-protected pages and JSON APIs from modules."""
import os
import hmac
import html
import json
import base64
import asyncio
import binascii
from typing import Callable, Dict, Optional
from urllib.parse import urlsplit, parse_qsl


def _response(status: str, body: bytes, content_type='text/plain; charset=utf-8', extra=b'') -> bytes:
    return (f'HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n'
            f'Cache-Control: no-store\r\nConnection: close\r\n').encode() + extra + b'\r\n' + body


def public_url() -> Optional[str]:
    """Render provides RENDER_EXTERNAL_URL; locally the server is on localhost:$PORT."""
    if os.getenv('RENDER_EXTERNAL_URL'):
        return os.getenv('RENDER_EXTERNAL_URL').rstrip('/')
    if os.getenv('PORT'):
        return f"http://localhost:{os.getenv('PORT')}"
    return None


class WebServer:

    def __init__(self, password: Optional[str]):
        self.password = password
        self._pages: Dict[str, tuple] = {}     # path -> (title, html file)
        self._apis: Dict[str, Callable] = {}   # path -> fn(query: dict) -> JSON-serialisable
        self._started = False

    def add_page(self, path: str, title: str, file: str):
        self._pages[path] = (title, file)

    def add_api(self, path: str, fn: Callable[[dict], object]):
        self._apis[path] = fn

    @property
    def enabled(self) -> bool:
        return bool(self.password and self._pages)

    def _authorized(self, headers: dict) -> bool:
        try:
            scheme, value = headers.get('authorization', '').split(' ', 1)
            password = base64.b64decode(value).decode().split(':', 1)[1]
        except (ValueError, IndexError, binascii.Error, UnicodeDecodeError):
            return False
        return scheme.lower() == 'basic' and hmac.compare_digest(password, self.password)

    def handle(self, request: bytes) -> bytes:
        """Raw HTTP request head -> raw HTTP response."""
        lines = request.decode('latin-1').split('\r\n')
        try:
            method, target, _ = lines[0].split(' ', 2)
        except ValueError:
            return _response('400 Bad Request', b'bad request')
        headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(':') for l in lines[1:] if ':' in l)}
        url = urlsplit(target)
        path = url.path

        if path == '/health':
            return _response('200 OK', b'ok')
        if method != 'GET' or (path != '/' and path not in self._pages and path not in self._apis):
            return _response('404 Not Found', b'not found')
        if not self.password:
            return _response('403 Forbidden', b'Set DASHBOARD_PASSWORD to enable the dashboard')
        if not self._authorized(headers):
            return _response('401 Unauthorized', b'login required',
                             extra=b'WWW-Authenticate: Basic realm="Telegram Manager"\r\n')

        if path in self._apis:
            body = json.dumps(self._apis[path](dict(parse_qsl(url.query)))).encode()
            return _response('200 OK', body, 'application/json')
        if path in self._pages:
            with open(self._pages[path][1], 'rb') as f:
                return _response('200 OK', f.read(), 'text/html; charset=utf-8')
        return self._index()

    def _index(self) -> bytes:
        if len(self._pages) == 1:  # one dashboard: go straight to it
            return _response('302 Found', b'', extra=f'Location: {next(iter(self._pages))}\r\n'.encode())
        links = ''.join(f'<li><a href="{html.escape(p)}">{html.escape(t)}</a></li>' for p, (t, _) in self._pages.items())
        page = f'<!doctype html><meta charset="utf-8"><title>Telegram Manager</title><h1>Telegram Manager</h1><ul>{links}</ul>'
        return _response('200 OK', page.encode(), 'text/html; charset=utf-8')

    async def start(self, port: int):
        if self._started:
            return

        async def serve(reader, writer):
            try:
                request = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), timeout=10)
                writer.write(self.handle(request))
                await writer.drain()
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                pass
            finally:
                writer.close()

        await asyncio.start_server(serve, '0.0.0.0', port)
        self._started = True
