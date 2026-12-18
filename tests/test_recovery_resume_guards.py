"""两处「读本地数据」的防线：手机点评库的可用性判定，以及关联队列续跑的请求时间校验。

变异测试发现这些分支全量用例全绿：
- `has_run_tables` 要求两张表都在，改成 `>= 1` 也不会被发现（少一张表时会变成 SQL 报错）；
- `review_database` 拒绝符号链接/目录外的库，删掉也不会被发现；
- `open_saved_review_sample` 校验任务编号，删掉也不会被发现；
- `related_graph` 续跑时要求 `last_request_at` 带时区，删掉也不会被发现。
"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mobile_review_recovery import open_saved_review_sample, review_database, saved_review_runs
from related_graph import digest_report, discover_sight_graph

logger = logging.getLogger(__name__)
RUN = '20261201T011000-abcdef'
A = 'https://you.ctrip.com/sight/city1/1.html'
B = 'https://you.ctrip.com/sight/city1/2.html'


def database(folder, *, runs=True, items=True):
    path = Path(folder) / 'reviews.sqlite3'
    connection = sqlite3.connect(path)
    if runs:
        connection.execute('CREATE TABLE mobile_review_runs (run_id TEXT, kind TEXT, scope TEXT, '
                           'object_id TEXT, place TEXT, started_at TEXT, final_reason TEXT)')
    if items:
        connection.execute('CREATE TABLE mobile_review_run_items (item_id INTEGER PRIMARY KEY, '
                           'run_id TEXT, review_key TEXT, first_source TEXT)')
    connection.commit()
    connection.close()
    return path


class RecoveryGuardTests(unittest.TestCase):
    def test_half_the_run_tables_is_treated_as_no_saved_runs(self):
        # /* ===== 步骤1：只建一半运行表；数据源：缺 items 表；操作：1) 当没有已保存任务 2) 不报 SQL 错 ===== */
        logger.info('开始半张表用例')
        with tempfile.TemporaryDirectory() as folder:
            database(folder, items=False)
            # 1.1 两张表缺一张时按「没有已保存任务」处理，而不是拿 SQL 报错砸给使用者。
            self.assertEqual(saved_review_runs(folder), [])
            with self.assertRaises(LookupError) as caught:
                open_saved_review_sample(folder, RUN)
            self.assertIn('没有已保存的点评任务', str(caught.exception))
        logger.info('半张表用例完成')

    def test_symlinked_database_is_refused(self):
        # /* ===== 步骤2：库是符号链接；数据源：打桩 is_symlink；操作：1) 拒绝读取 ===== */
        logger.info('开始符号链接用例')
        with tempfile.TemporaryDirectory() as folder:
            database(folder)
            with patch.object(Path, 'is_symlink', return_value=True):
                with self.assertRaises(FileNotFoundError) as caught:
                    with review_database(folder):
                        pass
            self.assertIn('本地手机点评数据库不可用', str(caught.exception))
        logger.info('符号链接用例完成')

    def test_invalid_run_id_is_refused_before_touching_the_database(self):
        # /* ===== 步骤3：任务编号非法；数据源：路径式编号；操作：1) 直接拒绝 2) 不连库 ===== */
        logger.info('开始非法编号用例')
        with tempfile.TemporaryDirectory() as folder:
            for bad in ('../etc/passwd', '', None, 20261201, '20261201T011000-ABCDEF'):
                with self.subTest(run_id=bad):
                    with self.assertRaisesRegex(ValueError, '无效的点评任务编号'):
                        open_saved_review_sample(folder, bad)
        logger.info('非法编号用例完成')


class ResumeClockTests(unittest.TestCase):
    def test_naive_last_request_at_is_refused(self):
        # /* ===== 步骤4：续跑时间戳没时区；数据源：被改过的断点报告；操作：1) 拒绝续跑 ===== */
        logger.info('开始续跑时区用例')

        def fetch(url, folder, stop=None, emit=None):
            return {'reason': 'recommendations_read',
                    'source': {'url': url, 'kind': 'sight', 'resource_id': 1, 'poi_id': 101},
                    'objects': [{'kind': 'sight', 'resource_id': 2, 'poi_id': 102, 'url': B,
                                 'identity_status': 'page_link_only',
                                 'observations': [{'relation': 'recommended'}]}]}

        with tempfile.TemporaryDirectory() as folder:
            first = discover_sight_graph(A, folder, max_visits=1, fetch=fetch, delay=0)
            self.assertTrue(first['pending_sights'])
            path = Path(first['report_file'])
            report = json.loads(path.read_text(encoding='utf-8'))
            # 4.1 去掉时区后仍是合法 ISO 字符串，只有校验能拦住它。
            report['last_request_at'] = '2026-12-01T01:00:00'
            report['state_sha256'] = digest_report(report)
            path.write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, '请求时间缺少时区'):
                discover_sight_graph(A, folder, max_visits=2, fetch=fetch, delay=0,
                                     resume_file=path.name)
        logger.info('续跑时区用例完成')


if __name__ == '__main__':
    unittest.main()