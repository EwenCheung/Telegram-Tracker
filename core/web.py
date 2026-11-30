"""Tiny HTTP server: open /health for uptime pings; password-protected dashboard (one tab per module page) and JSON APIs.

Login is a password-only form at /login; it sets a cookie that stays valid until DASHBOARD_PASSWORD changes."""
import os
import hmac
from hashlib import sha256
import json
import asyncio
import inspect
from http.cookies import CookieError, SimpleCookie
from typing import Awaitable, Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit, parse_qsl


def _response(status: str, body: bytes, content_type='text/plain; charset=utf-8', extra=b'') -> bytes:
    return (f'HTTP/1.1 {status}\r\nContent-Type: {content_type}\r\nContent-Length: {len(body)}\r\n'
            f'Cache-Control: no-store\r\nConnection: close\r\n').encode() + extra + b'\r\n' + body


MAX_UPLOAD_MB = 25  # ponytail: a JSON file this size takes ~10x the memory to parse; Render free has 512 MB
SHELL = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dashboard.html')
LOGIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'login.html')
COOKIE = 'session'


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

    def add_api(self, path: str, fn: Callable, method: str = 'GET'):
        """fn(query) for GET/DELETE, fn(query, body) for POST. Returns a JSON-serialisable value, or is async, or is an
        async generator - then each yielded value is streamed as one JSON line (NDJSON) as soon as it's ready.

        Safe from other websites: the login cookie is SameSite=Lax, so cross-site POST, DELETE and fetch() requests
        arrive without it. GET APIs must only read.
        """
        if method not in ('GET', 'DELETE', 'POST'):
            raise ValueError('API method must be GET, DELETE or POST')
        self._apis[(method, path)] = fn

    @property
    def enabled(self) -> bool:
        return bool(self.password and self._pages)

    def session_token(self) -> str:
        """Cookie value: derived from the password, so changing DASHBOARD_PASSWORD logs everyone out."""
        return hmac.new(self.password.encode(), b'dashboard-session', sha256).hexdigest()

    def _authorized(self, headers: dict) -> bool:
        try:
            morsel = SimpleCookie(headers.get('cookie', '')).get(COOKIE)
        except CookieError:
            return False
        return bool(morsel) and hmac.compare_digest(morsel.value, self.session_token())

    async def _login(self, headers: dict, read_body) -> bytes:
        """POST /login with the form's password: set the cookie and go to the dashboard, or show the form again."""
        size = headers.get('content-length', '')
        length = int(size) if size.isdigit() and int(size) <= 4096 else 0
        body = (await read_body(length)).decode(errors='replace') if read_body and length else ''
        password = dict(parse_qsl(body)).get('password', '')
        if not hmac.compare_digest(password.encode(), self.password.encode()):
            await asyncio.sleep(1)  # ponytail: slows guessing per request; add a lockout if it's ever exposed widely
            return self._login_page('Wrong password.')
        secure = '; Secure' if headers.get('x-forwarded-proto') == 'https' else ''
        cookie = f'Set-Cookie: {COOKIE}={self.session_token()}; Path=/; HttpOnly; SameSite=Lax; Max-Age=2592000{secure}\r\n'
        return _response('303 See Other', b'', extra=cookie.encode() + b'Location: /\r\n')

    @staticmethod
    def _login_page(error: str = '') -> bytes:
        with open(LOGIN, encoding='utf-8') as f:
            page = f.read().replace('__ERROR__', error)
        return _response('200 OK', page.encode(), 'text/html; charset=utf-8')

    async def handle(self, request: bytes, read_body: Optional[Callable[[int], Awaitable[bytes]]] = None):
        """Raw HTTP request head -> raw HTTP response (bytes, or an async iterator of bytes when streaming).

        read_body(n) reads a POST body; it's only called once the request is logged in.
        """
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
        if path == '/login' and method in ('GET', 'POST'):
            if not self.password:
                return _response('403 Forbidden', b'Set DASHBOARD_PASSWORD to enable the dashboard')
            return await self._login(headers, read_body) if method == 'POST' else self._login_page()
        api = self._apis.get((method, path))
        if api is None and not (method == 'GET' and (path == '/' or path in self._pages)):
            return _response('404 Not Found', b'not found')
        if not self.password:
            return _response('403 Forbidden', b'Set DASHBOARD_PASSWORD to enable the dashboard')
        if not self._authorized(headers):
            return _response('401 Unauthorized', b'login required') if api else self._login_page()

        if api:
            query = dict(parse_qsl(url.query))
            if method == 'POST':
                if not headers.get('content-type', '').startswith('application/json'):
                    return _response('415 Unsupported Media Type', b'send JSON (Content-Type: application/json)')
                size = headers.get('content-length', '')
                length = int(size) if size.isdigit() else 0
                if length > MAX_UPLOAD_MB * 2 ** 20:
                    return _response('413 Payload Too Large', f'over {MAX_UPLOAD_MB} MB'.encode())
                result = api(query, await read_body(length) if read_body and length else b'')
            else:
                result = api(query)
            if inspect.isasyncgen(result):
                return self._stream(result)
            if inspect.isawaitable(result):
                result = await result
            return _response('200 OK', json.dumps(result).encode(), 'application/json')
        if path in self._pages:
            with open(self._pages[path][1], 'rb') as f:
                return _response('200 OK', f.read(), 'text/html; charset=utf-8')
        return self._shell()

    @staticmethod
    async def _stream(items):
        yield (b'HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson; charset=utf-8\r\nCache-Control: no-store\r\n'
               b'X-Accel-Buffering: no\r\nConnection: close\r\n\r\n')
        try:
            async for item in items:
                yield json.dumps(item).encode() + b'\n'
        finally:
            await items.aclose()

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
                read_body = lambda n: asyncio.wait_for(reader.readexactly(n), timeout=300)  # noqa: E731
                response = await self.handle(request, read_body)
                if isinstance(response, bytes):
                    writer.write(response)
                    await writer.drain()
                else:  # streamed: send each chunk as it comes; stops if the browser goes away
                    try:
                        async for chunk in response:
                            writer.write(chunk)
                            await writer.drain()
                    finally:
                        await response.aclose()
            except (asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError):
                pass
            except Exception as e:  # a module's API failed: answer instead of dropping the connection
                print(f'web: {e!r}', flush=True)
                writer.write(_response('500 Internal Server Error', b'server error'))
            finally:
                writer.close()

        await asyncio.start_server(serve, '0.0.0.0', port)
        self._started = True
