"""工作台 HTTP 接口的两处参数校验：task-history 的查询参数、local-files 的符号链接过滤。

变异测试发现这两处删掉后全量用例仍然全绿。
"""
import http.client
import json
import logging
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from workbench_server import create_server

logger = logging.getLogger(__name__)


@contextmanager
def local_http(folder):
    with create_server(folder, port=0) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
            yield connection
        finally:
            connection.close()
            server.shutdown()
            thread.join(timeout=5)


def get(connection, path):
    connection.request('GET', path)
    response = connection.getresponse()
    body = response.read()
    return response.status, body


class TaskHistoryQueryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_unknown_query_parameter_is_refused(self):
        # /* ===== 步骤1：多余参数；数据源：?run=1&foo=bar；操作：1) 400 ===== */
        logger.info('开始多余参数用例')
        with local_http(self.folder) as connection:
            status, body = get(connection, '/api/task-history?run=1&foo=bar')
        self.assertEqual(status, 400)
        self.assertIn('运行编号无效', json.loads(body.decode('utf-8'))['error'])
        logger.info('多余参数用例完成')

    def test_leading_zero_run_id_is_refused(self):
        # /* ===== 步骤2：前导零；数据源：?run=007；操作：1) 400 ===== */
        logger.info('开始前导零用例')
        with local_http(self.folder) as connection:
            status, body = get(connection, '/api/task-history?run=007')
        self.assertEqual(status, 400)
        self.assertIn('运行编号无效', json.loads(body.decode('utf-8'))['error'])
        logger.info('前导零用例完成')

    def test_missing_run_gives_404(self):
        # /* ===== 步骤3：编号合法但不存在；数据源：?run=1；操作：1) 404 ===== */
        logger.info('开始不存在用例')
        with local_http(self.folder) as connection:
            status, body = get(connection, '/api/task-history?run=1')
        self.assertEqual(status, 404)
        self.assertIn('没有找到该次运行', json.loads(body.decode('utf-8'))['error'])
        logger.info('不存在用例完成')


class LocalFilesSymlinkTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        (self.folder / 'sight-136039.jsonl').write_text('{}\n', encoding='utf-8')

    def tearDown(self):
        self.tmp.cleanup()

    def test_symlinked_file_is_not_listed(self):
        # /* ===== 步骤4：符号链接；数据源：打桩 is_symlink；操作：1) 不出现在媒体源列表 ===== */
        logger.info('开始符号链接列举用例')
        real = Path.is_symlink

        def fake(path):
            return True if path.name == 'sight-136039.jsonl' else real(path)

        with patch.object(Path, 'is_symlink', fake):
            with local_http(self.folder) as connection:
                status, body = get(connection, '/api/local-files')
        self.assertEqual(status, 200)
        payload = json.loads(body.decode('utf-8'))
        names = [item['name'] for item in payload.get('media_sources', [])]
        self.assertNotIn('sight-136039.jsonl', names)
        logger.info('符号链接列举用例完成')

    def test_regular_file_is_listed(self):
        # /* ===== 步骤5：普通文件；数据源：同目录；操作：1) 出现在媒体源列表 ===== */
        logger.info('开始普通文件用例')
        with local_http(self.folder) as connection:
            status, body = get(connection, '/api/local-files')
        payload = json.loads(body.decode('utf-8'))
        names = [item['name'] for item in payload.get('media_sources', [])]
        self.assertIn('sight-136039.jsonl', names)
        logger.info('普通文件用例完成')


if __name__ == '__main__':
    unittest.main()