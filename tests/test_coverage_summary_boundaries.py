"""覆盖率总表的边界：正好采满必须算「已完成」，差一条才算「部分」。

变异测试发现：把 `collected >= web_target` 改成 `>`，全量用例仍然全绿——
也就是说「正好采满」的对象被算成未完成，也没有用例盯着。
"""
import json
import logging
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from coverage_audit import write_coverage_audit

logger = logging.getLogger(__name__)


def object_snapshot(root, identity, total):
    (Path(root) / f'sight-{identity}-object.json').write_text(json.dumps(
        {'kind': 'sight', 'resource_id': identity, 'name': f'景点{identity}', 'display_total': total,
         'url': f'https://you.ctrip.com/sight/a1/{identity}.html'}, ensure_ascii=False), encoding='utf-8')


def network_rows(root, identity, amount):
    with closing(sqlite3.connect(Path(root) / 'network.sqlite3')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS network_reviews '
                   '(object_key TEXT, comment_id TEXT, data TEXT, fetched_at TEXT)')
        db.executemany('INSERT INTO network_reviews VALUES(?,?,?,?)',
                       [(f'sight-{identity}', f'{identity}-{index}', '{}', 't') for index in range(amount)])
        db.commit()


class SummaryBoundaryTests(unittest.TestCase):
    def test_exactly_reached_target_counts_as_complete(self):
        # /* ===== 步骤1：正好采满；数据源：目标 2 已采 2；操作：1) complete 计 1 2) partial 计 0 ===== */
        logger.info('开始正好采满用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            object_snapshot(root, 1, 2)
            network_rows(root, 1, 2)
            report = write_coverage_audit(root)
            counts = report['summary']['coverage']['objects']
            # 1.1 差值 0 就是完成：`>=` 写成 `>` 时这里会变成 partial=1、complete=0。
            self.assertEqual((counts['complete'], counts['partial'], counts['unknown_target']), (1, 0, 0))
            self.assertTrue(report['objects'][0]['complete'])
            self.assertEqual(report['objects'][0]['missing'], 0)
        logger.info('正好采满用例完成')

    def test_one_row_short_is_partial(self):
        # /* ===== 步骤2：差一条；数据源：目标 3 已采 2；操作：1) partial 计 1 ===== */
        logger.info('开始差一条用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            object_snapshot(root, 2, 3)
            network_rows(root, 2, 2)
            counts = write_coverage_audit(root)['summary']['coverage']['objects']
            self.assertEqual((counts['complete'], counts['partial']), (0, 1))
        logger.info('差一条用例完成')

    def test_unknown_target_is_counted_separately(self):
        # /* ===== 步骤3：没有目标；数据源：对象没有 display_total；操作：1) 不冒充完成也不冒充部分 ===== */
        logger.info('开始无目标用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'sight-3-object.json').write_text(json.dumps(
                {'kind': 'sight', 'resource_id': 3, 'name': '景点3',
                 'url': 'https://you.ctrip.com/sight/a1/3.html'}, ensure_ascii=False), encoding='utf-8')
            network_rows(root, 3, 1)
            counts = write_coverage_audit(root)['summary']['coverage']['objects']
            self.assertEqual((counts['complete'], counts['partial'], counts['unknown_target']), (0, 0, 1))
        logger.info('无目标用例完成')

    def test_phone_reaching_target_alone_is_complete(self):
        # /* ===== 步骤4：只有手机通道达标；数据源：网页无目标、手机 2/2；操作：1) 也算完成 ===== */
        logger.info('开始手机达标用例')
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'sight-4-object.json').write_text(json.dumps(
                {'kind': 'sight', 'resource_id': 4, 'name': '景点4',
                 'url': 'https://you.ctrip.com/sight/a1/4.html'}, ensure_ascii=False), encoding='utf-8')
            run_id = '20261201T011000-abcdef'
            (root / f'report-{run_id}.json').write_text(json.dumps(
                {'run_id': run_id, 'kind': 'sight', 'object_id': '4', 'place': '景点4',
                 'reason': 'target_reached',
                 'sampling_context': {'selected_filter': '全部',
                                      'observations': [{'selected_filter': '全部', 'visible_filters': [
                                          {'label': '全部', 'display_count_text': '2'}]}]},
                 'review_count_check': {'scope': 'current_run_fingerprints_vs_app_filter_label',
                                        'filter': '全部', 'state': 'compared_display_only',
                                        'display_total': 2, 'current_run_unique': 2,
                                        'display_count_labels': ['2']}}, ensure_ascii=False),
                encoding='utf-8')
            with closing(sqlite3.connect(Path(root) / 'reviews.sqlite3')) as db:
                db.execute('CREATE TABLE reviews_scoped (key TEXT PRIMARY KEY, kind TEXT, object_id TEXT, content TEXT)')
                db.executemany('INSERT INTO reviews_scoped VALUES(?,?,?,?)',
                               [(f'key-{index}', 'sight', '4', '正文') for index in range(2)])
                db.commit()
            report = write_coverage_audit(root)
            obj = report['objects'][0]
            self.assertEqual((obj['phone_target'], obj['phone_collected']), (2, 2))
            self.assertEqual(report['summary']['coverage']['objects']['complete'], 1)
        logger.info('手机达标用例完成')


if __name__ == '__main__':
    unittest.main()