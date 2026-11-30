"""Run: python -m unittest"""
import asyncio
import json
import os
import unittest
from unittest import mock

from core.web import WebServer


def request(path, password=None):
    """GET with the login cookie a browser gets after logging in with this password."""
    auth = f'Cookie: theme=dark; session={WebServer(password).session_token()}\r\n' if password else ''
    return f'GET {path} HTTP/1.1\r\nHost: x\r\n{auth}\r\n'.encode()


def login(web, password: str, proto='') -> bytes:
    body = f'password={password}'.encode()
    head = (f'POST /login HTTP/1.1\r\nHost: x\r\nContent-Type: application/x-www-form-urlencoded\r\n'
            f'Content-Length: {len(body)}\r\n{proto}\r\n').encode()
    return call(web, head, body)


def call(web, raw: bytes, body: bytes = b'') -> bytes:
    async def read_body(n):
        return body[:n]
    return asyncio.run(web.handle(raw, read_body))


def status(response: bytes) -> int:
    return int(response.split(b' ', 2)[1])


class WebTest(unittest.TestCase):

    def setUp(self):
        self.web = WebServer('s3cret')
        self.web.add_page('/m/', 'M', __file__)
        self.web.add_api('/m/api', lambda q: {'q': q})

    def test_health_is_open(self):
        self.assertEqual(call(self.web, request('/health')), call(self.web, request('/health', 'wrong')))
        self.assertEqual(status(call(self.web, request('/health'))), 200)

    def test_pages_need_the_password(self):
        for anonymous in (request('/m/'), request('/m/', 'wrong'), request('/')):
            page = call(self.web, anonymous)
            self.assertIn(b'action="/login"', page)  # the password-only login form, no username
            self.assertNotIn(b'WWW-Authenticate', page)
        self.assertEqual(status(call(self.web, request('/m/api'))), 401)
        self.assertEqual(status(call(self.web, request('/m/api', 'wrong'))), 401)
        self.assertIn(b'Run: python -m unittest', call(self.web, request('/m/', 's3cret')))  # the page itself
        self.assertEqual(status(call(WebServer(None), request('/'))), 403)
        self.assertEqual(status(call(WebServer(None), request('/login'))), 403)

    def test_login_sets_the_cookie(self):
        with mock.patch('core.web.asyncio.sleep', mock.AsyncMock()):
            wrong = login(self.web, 'nope')
        self.assertIn(b'Wrong password.', wrong)
        self.assertNotIn(b'Set-Cookie', wrong)
        ok = login(self.web, 's3cret')
        self.assertEqual(status(ok), 303)
        self.assertIn(f'session={self.web.session_token()}; Path=/; HttpOnly; SameSite=Lax'.encode(), ok)
        self.assertNotIn(b'Secure', ok)  # localhost is plain http
        self.assertIn(b'; Secure', login(self.web, 's3cret', 'X-Forwarded-Proto: https\r\n'))
        self.assertNotEqual(WebServer('other').session_token(), self.web.session_token())  # new password logs out

    def test_api_and_routing(self):
        body = call(self.web, request('/m/api?hours=5', 's3cret')).split(b'\r\n\r\n', 1)[1]
        self.assertEqual(json.loads(body), {'q': {'hours': '5'}})
        self.assertEqual(status(call(self.web, request('/nope', 's3cret'))), 404)
        self.assertEqual(status(call(self.web, b'\r\n\r\n')), 400)

    def test_dashboard_shell_has_a_tab_per_page(self):
        response = call(self.web, request('/', 's3cret'))
        self.assertEqual(status(response), 200)
        self.assertIn(b'[["/m/", "M"]]', response)
        self.assertNotIn(b'"__PAGES__"', response)

    def test_delete_api(self):
        self.web.add_api('/m/api', lambda q: {'deleted': q['id']}, method='DELETE')
        delete = request('/m/api?id=7', 's3cret').replace(b'GET', b'DELETE', 1)
        self.assertEqual(json.loads(call(self.web, delete).split(b'\r\n\r\n', 1)[1]), {'deleted': '7'})
        self.assertEqual(status(call(self.web, request('/m/api', 's3cret').replace(b'GET', b'POST', 1))), 404)
        self.assertEqual(status(call(self.web, request('/m/', 's3cret').replace(b'GET', b'DELETE', 1))), 404)


    def test_json_upload(self):
        async def upload(query, body):
            await asyncio.sleep(0)
            return {'got': json.loads(body)}
        self.web.add_api('/m/import', upload, method='POST')
        head = lambda ctype, n, pw='s3cret': request('/m/import', pw).replace(b'GET', b'POST', 1).replace(
            b'\r\n\r\n', f'\r\nContent-Type: {ctype}\r\nContent-Length: {n}\r\n\r\n'.encode())
        ok = call(self.web, head('application/json', 8), b'{"a": 1}')
        self.assertEqual(json.loads(ok.split(b'\r\n\r\n', 1)[1]), {'got': {'a': 1}})
        self.assertEqual(status(call(self.web, head('text/plain', 8), b'{"a": 1}')), 415)  # what a cross-site form sends
        self.assertEqual(status(call(self.web, head('application/json', 26 * 2 ** 20))), 413)
        self.assertEqual(status(call(self.web, head('application/json', 8, 'wrong'), b'{"a": 1}')), 401)


    def test_streamed_api(self):
        async def events(query, body):
            yield {'n': 1}
            yield {'n': 2}
        self.web.add_api('/m/stream', events, method='POST')
        head = request('/m/stream', 's3cret').replace(b'GET', b'POST', 1).replace(
            b'\r\n\r\n', b'\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n')

        async def collect():
            response = await self.web.handle(head, lambda n: asyncio.sleep(0, b'{}'))
            return b''.join([chunk async for chunk in response])
        raw = asyncio.run(collect())
        self.assertIn(b'application/x-ndjson', raw)
        self.assertEqual(raw.split(b'\r\n\r\n', 1)[1], b'{"n": 1}\n{"n": 2}\n')


class AppTest(unittest.TestCase):

    def test_modules_plug_in(self):
        env = {'API_ID': '1', 'API_HASH': 'x', 'BOT_TOKEN': 't', 'SESSION_STRING': '',
               'DB_TYPE': 'sqlite', 'DB_PATH': ':memory:'}
        with mock.patch.dict(os.environ, env), mock.patch('core.app.TelegramClient'):  # no session files, no network
            from core.app import App
            from modules import MODULES
            app = App()
            app.setup(MODULES)
        help_text = app.commands.help_text()
        commands = [line.split()[0] for line in help_text.splitlines()]
        self.assertEqual(commands, ['/list', '/add', '/analyse', '/dashboard'])  # the bot stays this simple
        self.assertEqual(list(app.web._pages), ['/user-tracker/', '/chat-analysis/'])
        self.assertIn('ca', app.commands._buttons)


if __name__ == '__main__':
    unittest.main()
