"""研究包指标表：页面文本里的公式前缀要转义，数字要保持数字。"""
import csv
import io
import logging
import tempfile
import unittest
import zipfile
from pathlib import Path

from mobile_review_research import _add_overview_table

logger = logging.getLogger(__name__)


def overview_rows(scores, filters=(('全部', '1099'),)):
    # /* ===== 步骤0：拼出最小报告与清单；数据源：给定指标；操作：1) 生成 zip 2) 读回 CSV 行 ===== */
    report = {'sampling_context': {'observations': [
        {'screen': 1, 'visible_filters': [
            {'label': label, 'display_count_text': count} for label, count in filters]}]}}
    manifest = {'run_id': 'r1', 'kind': 'hotel', 'object_id': '9', 'screens': 3,
                'sampling_context': {'hotel_rating_observations': [{'screen': 1, 'scores': scores}],
                                     'shopping_rating_observations': []}}
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'bundle.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            _add_overview_table(archive, manifest, report)
        with zipfile.ZipFile(path) as archive:
            raw = archive.read('review-overview.csv').decode('utf-8-sig')
    return list(csv.DictReader(io.StringIO(raw)))


class OverviewEscapeTests(unittest.TestCase):
    def test_formula_prefix_in_value_is_escaped(self):
        # /* ===== 步骤1：指标值是 =... 或 @...；数据源：构造得分；操作：1) 必须被前缀转义 ===== */
        logger.info('开始指标值转义测试')
        rows = overview_rows({'位置': '=1+1', '早餐': '@SUM(A1)', '服务': '-2'})
        values = {row['label']: row['display_value'] for row in rows}
        # 1.1 关键：原实现把 value 直接写进 CSV，Excel 会把 =1+1 当公式执行。
        self.assertEqual(values['位置'], "'=1+1")
        self.assertEqual(values['早餐'], "'@SUM(A1)")
        self.assertEqual(values['服务'], "'-2")
        logger.info('指标值转义测试完成')

    def test_numbers_stay_numbers(self):
        # /* ===== 步骤2：指标值是数字；数据源：同构造；操作：1) 原样输出，不变成空串 ===== */
        logger.info('开始数字保持测试')
        rows = overview_rows({'服务': 4.5, '干净': 5})
        values = {row['label']: row['display_value'] for row in rows}
        self.assertEqual(values['服务'], '4.5')
        self.assertEqual(values['干净'], '5')
        # 2.1 筛选计数是字符串数字，既不该加前缀也不该丢。
        filters = {row['label']: row['display_value'] for row in rows if row['metric'] == 'filter'}
        self.assertEqual(filters['全部'], '1099')
        logger.info('数字保持测试完成')


if __name__ == '__main__':
    unittest.main()