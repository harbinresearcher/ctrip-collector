"""AI 总结导出：报告缺字段时应给出可照做的提示，而不是抛 KeyError。"""
import logging
import tempfile
import unittest
from pathlib import Path

from desktop_export import report_csv

logger = logging.getLogger(__name__)

BASE = {'source': 'ctrip_android_ui', 'generated_by_ai': True, 'kind': 'hotel',
        'resource_id': 123, 'name': '某酒店', 'captured_at': '2026-12-01T00:00:00Z',
        'lead': ['位置好'],
        'sections': [{'topic': '服务', 'body': '态度不错', 'linked_count': '12'}],
        'expanded_boundary_visible': True}


class AISummaryExportTests(unittest.TestCase):
    def test_missing_flag_gives_actionable_error(self):
        # /* ===== 步骤1：缺 expanded_boundary_visible；操作：1) 抛 ValueError 2) 提示带字段名 ===== */
        logger.info('开始 AI 总结缺字段用例')
        payload = {key: value for key, value in BASE.items() if key != 'expanded_boundary_visible'}
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as caught:
                report_csv(Path(tmp), payload)
            # 1.1 旧实现抛 KeyError，界面只能显示「导出失败: 'expanded_boundary_visible'」。
            self.assertIn('expanded_boundary_visible', str(caught.exception))
            self.assertIn('重新采集', str(caught.exception))
        logger.info('AI 总结缺字段用例完成')

    def test_section_without_body_gives_actionable_error(self):
        # /* ===== 步骤2：分段缺正文；操作：1) 抛 ValueError ===== */
        logger.info('开始 AI 总结缺正文用例')
        payload = dict(BASE, sections=[{'topic': '服务'}])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError) as caught:
                report_csv(Path(tmp), payload)
            self.assertIn('正文', str(caught.exception))
        logger.info('AI 总结缺正文用例完成')

    def test_complete_report_still_exports(self):
        # /* ===== 步骤3：字段齐全时照常导出 ===== */
        logger.info('开始 AI 总结正常导出用例')
        with tempfile.TemporaryDirectory() as tmp:
            data = report_csv(Path(tmp), BASE)
            self.assertTrue(data)
            text = data.decode('utf-8-sig')
            self.assertIn('位置好', text)
            self.assertIn('态度不错', text)
        logger.info('AI 总结正常导出用例完成')


if __name__ == '__main__':
    unittest.main()