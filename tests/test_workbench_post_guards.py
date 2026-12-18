"""工作台 POST 路由的四道校验：请求体上限、Content-Type、必须是 JSON 对象、截图类型。

变异测试发现把这几处判断去掉，全量用例仍然全绿。
"""
import http.client
import json
import logging
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Thread

from workbench_server import create_server

logger = logging.getLogger(__name__)


@contextmanager
def local_http(folder):
    with create_server(folder, port=0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
        try:
            yield connection
        finally:
            connection.close()
            server.shutdown()
            thread.join(timeout=5)


def post(connection, path, body, content_type='application/json'):
    connection.request('POST', path, body=body, headers={'Content-Type': content_type})
    response = connection.getresponse()
    payload = response.read()
    try:
        message = json.loads(payload.decode('utf-8')).get('error', '')
    except ValueError:
        message = ''
    return response.status, message


class PostRouteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_wrong_content_type_is_refused(self):
        # /* ===== 步骤1：类型不对；数据源：text/plain + 合法 JSON；操作：1) 400 ===== */
        logger.info('开始类型不对用例')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/start', b'{"mode": "coverage"}', 'text/plain')
        self.assertEqual(status, 400)
        self.assertIn('需要不超过64KB的JSON请求', message)
        logger.info('类型不对用例完成')

    def test_non_object_json_is_refused(self):
        # /* ===== 步骤2：不是对象；数据源：JSON 数组；操作：1) 400 ===== */
        logger.info('开始非对象用例')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/start', b'[]')
        self.assertEqual(status, 400)
        self.assertIn('请求必须是JSON对象', message)
        logger.info('非对象用例完成')

    def test_oversized_body_is_refused(self):
        # /* ===== 步骤3：体积超限；数据源：>64KB 的 JSON；操作：1) 400 ===== */
        logger.info('开始体积超限用例')
        body = json.dumps({'mode': 'coverage', 'padding': 'x' * 70000}).encode('utf-8')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/start', body)
        self.assertEqual(status, 400)
        self.assertIn('需要不超过64KB的JSON请求', message)
        logger.info('体积超限用例完成')

    def test_broken_json_is_refused(self):
        # /* ===== 步骤4：坏 JSON；数据源：未闭合括号；操作：1) 400 且提示可读 ===== */
        logger.info('开始坏 JSON 用例')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/start', b'{"mode":')
        self.assertEqual(status, 400)
        self.assertIn('请求体不是合法的 JSON', message)
        logger.info('坏 JSON 用例完成')

    def test_screenshot_wrong_type_is_refused(self):
        # /* ===== 步骤5：截图类型；数据源：text/plain 的假图；操作：1) 400 ===== */
        logger.info('开始截图类型用例')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/screenshot-ocr', b'not an image', 'text/plain')
        self.assertEqual(status, 400)
        self.assertIn('请选择不超过 8 MB 的 PNG 或 JPEG 图片', message)
        logger.info('截图类型用例完成')

    def test_unknown_post_route_is_404(self):
        # /* ===== 步骤6：未知路由；数据源：/api/nope；操作：1) 404 ===== */
        logger.info('开始未知路由用例')
        with local_http(self.folder) as connection:
            status, message = post(connection, '/api/nope', b'{}')
        self.assertEqual(status, 404)
        self.assertIn('未知操作', message)
        logger.info('未知路由用例完成')


if __name__ == '__main__':
    unittest.main()