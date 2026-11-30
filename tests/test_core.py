"""Run: python -m unittest"""
import base64
import json
import unittest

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
        self.assertIn(b'Location: /m/', self.web.handle(request('/', 's3cret')))  # one page: redirect


if __name__ == '__main__':
    unittest.main()
