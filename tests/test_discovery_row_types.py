"""目录报告里的坏条目不能算进「已发现对象」。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from coverage_audit import write_coverage_audit

logger = logging.getLogger(__name__)


def discovery(folder, objects, name='discovery-sight-1.json', **extra):
    data = {'kind': 'sight', 'objects': objects}
    data.update(extra)
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


class DiscoveryRowTypeTests(unittest.TestCase):
    def test_junk_rows_are_not_counted_as_discovered(self):
        # /* ===== 步骤1：对象清单里混入 null/数组/字符串；数据源：临时目录；操作：1) 只数对象条目 ===== */
        logger.info('开始目录坏条目测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            discovery(folder, [None, [], 'x', {'kind': 'sight', 'resource_id': 42, 'name': '甲'}])
            audit = write_coverage_audit(folder, persist=False)
            row = audit['directories'][0]
            # 1.1 关键：坏条目不能被算成「已发现 4 个对象」。
            self.assertEqual(row['discovered_objects'], 1)
            self.assertEqual(audit['invalid_rows'], 3)
            self.assertEqual(audit['summary']['coverage']['discovery']['discovered'], 1)
        logger.info('目录坏条目测试完成')

    def test_clean_rows_still_counted(self):
        # /* ===== 步骤2：正常清单；数据源：同构造；操作：1) 照常数满 ===== */
        logger.info('开始目录正常计数测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            discovery(folder, [{'kind': 'sight', 'resource_id': 1, 'name': '甲'},
                               {'kind': 'sight', 'resource_id': 2, 'name': '乙'}])
            audit = write_coverage_audit(folder, persist=False)
            self.assertEqual(audit['directories'][0]['discovered_objects'], 2)
            self.assertEqual(audit['invalid_rows'], 0)
        logger.info('目录正常计数测试完成')


if __name__ == '__main__':
    unittest.main()