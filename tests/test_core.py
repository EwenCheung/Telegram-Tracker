"""Run: python -m unittest"""
import base64
import json
import os
import unittest
from unittest import mock

from core.web import WebServer


def request(path, password=None):
    auth = f'Authorization: Basic {base64.b64encode(f"u:{password}".encode()).decode()}\r\n' if password else ''
    return f'GET {path} HTTP/1.1\r\nHost: x\r\n{auth}\r\n'.encode()


def status(response: bytes) -> int:
    return int(response.split(b' ', 2)[1])


class WebTest(unittest.TestCase):

    def setUp(self):
        self.web = WebServer('s3cret')
        self.web.add_page('/m/', 'M', __file__)
        self.web.add_api('/m/api', lambda q: {'q': q})

    def test_health_is_open(self):
        self.assertEqual(self.web.handle(request('/health')), self.web.handle(request('/health', 'wrong')))
        self.assertEqual(status(self.web.handle(request('/health'))), 200)

    def test_pages_need_the_password(self):
        self.assertEqual(status(self.web.handle(request('/m/'))), 401)
        self.assertEqual(status(self.web.handle(request('/m/', 'wrong'))), 401)
        self.assertEqual(status(self.web.handle(request('/m/', 's3cret'))), 200)
        self.assertEqual(status(WebServer(None).handle(request('/'))), 403)

    def test_api_and_routing(self):
        body = self.web.handle(request('/m/api?hours=5', 's3cret')).split(b'\r\n\r\n', 1)[1]
        self.assertEqual(json.loads(body), {'q': {'hours': '5'}})
        self.assertEqual(status(self.web.handle(request('/nope', 's3cret'))), 404)
        self.assertEqual(status(self.web.handle(b'\r\n\r\n')), 400)

    def test_dashboard_shell_has_a_tab_per_page(self):
        response = self.web.handle(request('/', 's3cret'))
        self.assertEqual(status(response), 200)
        self.assertIn(b'[["/m/", "M"]]', response)
        self.assertNotIn(b'"__PAGES__"', response)

    def test_delete_api(self):
        self.web.add_api('/m/api', lambda q: {'deleted': q['id']}, method='DELETE')
        delete = request('/m/api?id=7', 's3cret').replace(b'GET', b'DELETE', 1)
        self.assertEqual(json.loads(self.web.handle(delete).split(b'\r\n\r\n', 1)[1]), {'deleted': '7'})
        self.assertEqual(status(self.web.handle(request('/m/api', 's3cret').replace(b'GET', b'POST', 1))), 404)
        self.assertEqual(status(self.web.handle(request('/m/', 's3cret').replace(b'GET', b'DELETE', 1))), 404)


class AppTest(unittest.TestCase):

    def test_modules_plug_in(self):
        env = {'API_ID': '1', 'API_HASH': 'x', 'BOT_TOKEN': 't', 'SESSION_STRING': '',
               'DB_TYPE': 'sqlite', 'DB_PATH': ':memory:'}
        with mock.patch.dict(os.environ, env), mock.patch('core.app.TelegramClient'):  # no session files, no network
            from core.app import App
            from modules import MODULES
            app = App()
            for m in MODULES:
                m.setup(app)
            app.commands.attach()
        help_text = app.commands.help_text()
        for cmd in ('/dashboard', '/add', '/remove', '/list', '/report', '/analyse'):
            self.assertIn(cmd, help_text)
        self.assertEqual(list(app.web._pages), ['/user-tracker/', '/chat-analysis/'])
        self.assertIn('ca', app.commands._buttons)


if __name__ == '__main__':
    unittest.main()
