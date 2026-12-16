"""审计报告留档失败时，对账结果仍要能拿到（目录只读、磁盘被占用都不该让 --audit 直接失败）。"""
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from coverage_audit import write_coverage_audit

logger = logging.getLogger(__name__)


class AuditReportPersistTests(unittest.TestCase):
    def test_write_failure_keeps_report(self):
        # /* ===== 步骤1：报告写不进去；数据源：空目录 + 强制 OSError；操作：1) 不抛异常 2) report_file 置空 ===== */
        logger.info('开始审计留档失败用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            with mock.patch('pathlib.Path.write_text', side_effect=OSError(13, 'Permission denied')):
                report = write_coverage_audit(folder)
            # 1.1 旧实现在这里直接抛 OSError，命令行拿不到任何结果。
            self.assertIsNone(report.get('report_file'))
            self.assertIn('summary', report)
            self.assertIn('objects', report)
        logger.info('审计留档失败用例完成')

    def test_normal_write_returns_path(self):
        # /* ===== 步骤2：正常目录仍写报告 ===== */
        logger.info('开始审计留档正常用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report = write_coverage_audit(folder)
            self.assertIsNotNone(report.get('report_file'))
            self.assertTrue(Path(report['report_file']).is_file())
        logger.info('审计留档正常用例完成')


if __name__ == '__main__':
    unittest.main()