"""研究包指标表：屏次类型不对的评分观察要跳过，不能整包导出失败。"""
import csv
import io
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path

from mobile_review_research import _add_overview_table

logger = logging.getLogger(__name__)


class OverviewScreenTypeTests(unittest.TestCase):
    def _rows(self, rating_observations):
        report = {'sampling_context': {'observations': [
            {'screen': 1, 'visible_filters': [{'label': '全部', 'display_count_text': '10'}]}]}}
        manifest = {'run_id': 'r1', 'kind': 'hotel', 'object_id': '9', 'screens': 3,
                    'sampling_context': {'hotel_rating_observations': rating_observations,
                                         'shopping_rating_observations': []}}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bundle.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                _add_overview_table(archive, manifest, report)
            with zipfile.ZipFile(path) as archive:
                raw = archive.read('review-overview.csv').decode('utf-8-sig')
        return list(csv.DictReader(io.StringIO(raw)))

    def test_string_screen_is_skipped_not_crashing(self):
        # /* ===== 步骤1：屏次写成字符串；数据源：构造清单；操作：1) 跳过该行 2) 不抛 TypeError ===== */
        logger.info('开始屏次类型测试')
        rows = self._rows([{'screen': '2', 'scores': {'位置': 4.5}},
                           {'screen': 2, 'scores': {'服务': 4.0}}])
        # 1.1 原实现会让 screen > screens 抛 TypeError，整份研究包导不出来。
        screens = [row['screen'] for row in rows]
        self.assertIn('2', screens)
        self.assertEqual([row['label'] for row in rows if row['metric'] == 'score'], ['服务'])
        logger.info('屏次类型测试完成')

    def test_missing_screen_is_skipped(self):
        # /* ===== 步骤2：缺屏次；数据源：同构造；操作：1) 跳过 ===== */
        logger.info('开始缺屏次测试')
        rows = self._rows([{'scores': {'位置': 4.5}}])
        self.assertEqual([row['metric'] for row in rows], ['filter'])
        logger.info('缺屏次测试完成')

    def _rows_with(self, manifest_extra=None, context=None):
        report = {'sampling_context': {'observations': [
            {'screen': 1, 'visible_filters': [{'label': '全部', 'display_count_text': '10'}]}]}}
        manifest = {'run_id': 'r1', 'kind': 'hotel', 'object_id': '9', 'screens': 3,
                    'sampling_context': context if context is not None else {}}
        manifest.update(manifest_extra or {})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'bundle.zip'
            with zipfile.ZipFile(path, 'w') as archive:
                _add_overview_table(archive, manifest, report)
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if not names:
                    return []
                raw = archive.read(names[0]).decode('utf-8-sig')
        return list(csv.DictReader(io.StringIO(raw)))

    def test_string_screens_limit_is_accepted(self):
        # /* ===== 步骤3：screens 写成字符串；数据源：构造清单；操作：1) 不抛 TypeError ===== */
        logger.info('开始 screens 字符串测试')
        rows = self._rows_with({'screens': '3'})
        # 3.1 原实现 screen > '3' 抛 TypeError，整包导不出来。
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['metric'], 'filter')
        logger.info('screens 字符串测试完成')

    def test_list_sampling_context_does_not_crash(self):
        # /* ===== 步骤4：sampling_context 是数组；数据源：同构造；操作：1) 跳过评分块 ===== */
        logger.info('开始 sampling_context 类型测试')
        rows = self._rows_with(context=[])
        self.assertEqual([row['metric'] for row in rows], ['filter'])
        logger.info('sampling_context 类型测试完成')


if __name__ == '__main__':
    unittest.main()