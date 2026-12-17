"""手机队列的默认上限与汇总口径：变异测试发现这三处行为没有用例盯着。

- `DEFAULT_MAX_OBJECTS`（默认 10）没有被断言；
- 缺口队列的截断 `queue[:max_objects]` 只测了身份复核队列，没测缺口队列；
- `summary.with_phone_gap` 只统计「还有缺口」的对象，采满的不许算进去。
"""
import logging
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
import json
import sqlite3

from phone_queue import DEFAULT_MAX_OBJECTS, write_phone_queue

logger = logging.getLogger(__name__)


def snapshot(root, identity, total=50):
    data = {'kind': 'sight', 'resource_id': identity, 'name': f'景点{identity}', 'display_total': total,
            'url': f'https://you.ctrip.com/sight/a1/{identity}.html'}
    (Path(root) / f'sight-{identity}-object.json').write_text(
        json.dumps(data, ensure_ascii=False), encoding='utf-8')


def phone_report(root, identity, total_count):
    data = {'kind': 'sight', 'object_id': str(identity), 'place': f'景点{identity}',
            'reason': 'target_reached', 'run_id': f'20261217T000000-{identity:06d}', 'count': 0,
            'sampling_context': {'scope': 'current_run_ui_controls_only',
                                 'observations': [{'screen': 1, 'visible_filters': [
                                     {'label': '全部', 'display_count': total_count}]}]}}
    (Path(root) / f'report-20261217T000000-{identity:06d}.json').write_text(
        json.dumps(data, ensure_ascii=False), encoding='utf-8')


def phone_rows(root, identity, amount):
    with closing(sqlite3.connect(Path(root) / 'reviews.sqlite3')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS reviews_scoped '
                   '(key TEXT PRIMARY KEY, kind TEXT, object_id TEXT, content TEXT)')
        db.executemany('INSERT OR REPLACE INTO reviews_scoped VALUES(?,?,?,?)',
                       [(f'sight-{identity}-{index}', 'sight', str(identity), f'第{index}条')
                        for index in range(amount)])
        db.commit()


class QueueCapTests(unittest.TestCase):
    def test_default_max_objects_caps_queue_but_not_counts(self):
        # /* ===== 步骤1：默认上限；数据源：12 个有缺口对象；操作：1) 队列截到 10 2) 汇总仍数 12 ===== */
        logger.info('开始默认上限用例')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            for identity in range(1, 13):
                snapshot(root, identity)
                phone_report(root, identity, 50)
            result = write_phone_queue(root)
            # 1.1 旧代码把 DEFAULT_MAX_OBJECTS 改成 3 也不会被任何用例发现。
            self.assertEqual(result['max_objects'], DEFAULT_MAX_OBJECTS)
            self.assertEqual(DEFAULT_MAX_OBJECTS, 10)
            self.assertEqual(len(result['queue']), 10)
            # 1.2 截断只影响列表，不影响汇总口径。
            self.assertEqual(result['summary']['objects'], 12)
            self.assertEqual(result['summary']['with_phone_gap'], 12)
        logger.info('默认上限用例完成')

    def test_explicit_max_objects_truncates_gap_queue(self):
        # /* ===== 步骤2：显式上限；数据源：5 个有缺口对象；操作：1) 队列 2 条 2) 汇总 5 个 ===== */
        logger.info('开始显式上限用例')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            for identity in range(1, 6):
                snapshot(root, identity)
                phone_report(root, identity, 50)
            result = write_phone_queue(root, 2)
            self.assertEqual(len(result['queue']), 2)
            self.assertEqual(result['summary']['objects'], 5)
            self.assertEqual(result['max_objects'], 2)
        logger.info('显式上限用例完成')

    def test_completed_object_is_not_counted_as_gap(self):
        # /* ===== 步骤3：采满不算缺口；数据源：一个采满一个还差；操作：1) 汇总只数 1 2) 队列只有差的那个 ===== */
        logger.info('开始采满口径用例')
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as folder:
            root = Path(folder)
            snapshot(root, identity=1)
            phone_report(root, identity=1, total_count=5)
            phone_rows(root, identity=1, amount=5)      # 已采满
            snapshot(root, identity=2)
            phone_report(root, identity=2, total_count=5)
            phone_rows(root, identity=2, amount=1)      # 还差 4 条
            result = write_phone_queue(root, 10)
            # 3.1 missing==0 的对象既不入队，也不能计进 with_phone_gap。
            self.assertEqual(result['summary']['with_phone_gap'], 1)
            self.assertEqual([entry['object_key'] for entry in result['queue']], ['sight-2'])
            self.assertEqual(result['queue'][0]['missing'], 4)
        logger.info('采满口径用例完成')


if __name__ == '__main__':
    unittest.main()