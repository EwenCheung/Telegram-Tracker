"""Tiny HTTP server: open /health for uptime pings; password-protected dashboard (one tab per module page) and JSON APIs."""
import os
import hmac
import json
import base64
import asyncio
import binascii
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit, parse_qsl


def _response(status: str, body: bytes, content_type='text/plain; charset=utf-8', extra=b'') -> bytes:
    return (f'HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n'
            f'Cache-Control: no-store\r\nConnection: close\r\n').encode() + extra + b'\r\n' + body


SHELL = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dashboard.html')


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
        self._apis: Dict[Tuple[str, str], Callable] = {}  # (method, path) -> fn(query: dict) -> JSON-serialisable
        self._started = False

    def add_page(self, path: str, title: str, file: str):
        self._pages[path] = (title, file)

    def add_api(self, path: str, fn: Callable[[dict], object], method: str = 'GET'):
        # Only GET and DELETE: a cross-site form can't send DELETE, and a cross-site fetch() of it needs a CORS
        # preflight this server never approves - so the browser's saved password can't be abused from other sites.
        if method not in ('GET', 'DELETE'):
            raise ValueError('API method must be GET or DELETE')
        self._apis[(method, path)] = fn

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
        api = self._apis.get((method, path))
        if api is None and not (method == 'GET' and (path == '/' or path in self._pages)):
            return _response('404 Not Found', b'not found')
        if not self.password:
            return _response('403 Forbidden', b'Set DASHBOARD_PASSWORD to enable the dashboard')
        if not self._authorized(headers):
            return _response('401 Unauthorized', b'login required',
                             extra=b'WWW-Authenticate: Basic realm="Telegram Manager"\r\n')

        if api:
            body = json.dumps(api(dict(parse_qsl(url.query)))).encode()
            return _response('200 OK', body, 'application/json')
        if path in self._pages:
            with open(self._pages[path][1], 'rb') as f:
                return _response('200 OK', f.read(), 'text/html; charset=utf-8')
        return self._shell()

    def _shell(self) -> bytes:
        """The dashboard frame: one tab per module page."""
        pages = json.dumps([[p, t] for p, (t, _) in self._pages.items()]).replace('</', '<\\/')
        with open(SHELL, encoding='utf-8') as f:
            page = f.read().replace('"__PAGES__"', pages)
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
