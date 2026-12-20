"""关联发现断点的写入与失败重试（issue #70）。

用临时目录与中文合成报告调用真实 save_checkpoint：写入成功可回读、updated_at 更新、
state_sha256 与 digest_report 一致；写入中途抛 OSError、替换失败两种情况要异常传出、
已有断点字节不变、不留本次临时文件、不误删别人的临时文件，解除故障后能重试成功。
"""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import related_graph
from related_graph import digest_report, save_checkpoint

logger = logging.getLogger(__name__)
STAMP = '2026-12-19T00:00:00+00:00'


def report(report_file):
    return {
        'schema': 1,
        'root_url': 'https://you.ctrip.com/sight/changbaishan136039/136039.html',
        'report_file': str(report_file),
        'state_sha256': '',
        'updated_at': STAMP,
        'objects': [{'url': 'https://you.ctrip.com/sight/长白山/136039.html', 'kind': 'sight',
                     'resource_id': 136039, 'poi_id': 88}],
        'edges': [],
        'expanded_sights': [],
        'pending_sights': ['https://you.ctrip.com/sight/长白山/136039.html'],
        'notes': '中文备注：含逗号,引号"与换行\n第二行',
    }


def temps_in(folder):
    return sorted(path.name for path in Path(folder).iterdir() if path.name.endswith('.tmp'))


class SaveCheckpointTests(unittest.TestCase):
    def test_successful_save_can_be_read_back(self):
        # /* ===== 步骤1：正常写入；数据源：中文报告；操作：1) 摘要一致 2) updated_at 更新 3) 无残留临时文件 ===== */
        logger.info('开始正常写入用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / ('related-graph-' + 'a' * 32 + '.json')
            payload = report(target)
            old_stamp = payload['updated_at']
            save_checkpoint(payload)
            saved = json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(saved['state_sha256'], digest_report(saved))
            self.assertEqual(saved['notes'], payload['notes'])
            self.assertNotEqual(saved['updated_at'], old_stamp)
            self.assertEqual(temps_in(folder), [])
        logger.info('正常写入用例完成')

    def test_partial_write_failure_keeps_old_bytes_and_cleans_up(self):
        # /* ===== 步骤2：写入一半失败；数据源：write_text 抛 OSError；操作：1) 异常传出 2) 旧内容不变 3) 无残留 ===== */
        logger.info('开始半途失败用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / ('related-graph-' + 'b' * 32 + '.json')
            target.write_text('{"旧":"断点"}', encoding='utf-8')
            original = target.read_bytes()
            payload = report(target)
            with patch.object(related_graph.Path, 'write_text', side_effect=OSError('磁盘写入失败')):
                with self.assertRaises(OSError):
                    save_checkpoint(payload)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(temps_in(folder), [])
        logger.info('半途失败用例完成')

    def test_replace_failure_keeps_old_bytes_and_only_removes_own_temp(self):
        # /* ===== 步骤3：替换失败；数据源：replace 抛 OSError；操作：1) 旧内容不变 2) 只删自己的临时文件 ===== */
        logger.info('开始替换失败用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / ('related-graph-' + 'c' * 32 + '.json')
            target.write_text('{"旧":"断点"}', encoding='utf-8')
            original = target.read_bytes()
            bystander = Path(folder) / 'other.tmp'
            bystander.write_text('别人的临时文件', encoding='utf-8')
            payload = report(target)
            with patch.object(related_graph.Path, 'replace', side_effect=OSError('替换失败')):
                with self.assertRaises(OSError):
                    save_checkpoint(payload)
            self.assertEqual(target.read_bytes(), original)
            self.assertEqual(temps_in(folder), ['other.tmp'])
            self.assertEqual(bystander.read_text(encoding='utf-8'), '别人的临时文件')
        logger.info('替换失败用例完成')

    def test_retry_succeeds_after_fault_is_cleared(self):
        # /* ===== 步骤4：解除故障后重试；数据源：先失败一次；操作：1) 第二次成功 2) 内容为新报告 ===== */
        logger.info('开始重试用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / ('related-graph-' + 'd' * 32 + '.json')
            target.write_text('{"旧":"断点"}', encoding='utf-8')
            payload = report(target)
            with patch.object(related_graph.Path, 'replace', side_effect=OSError('替换失败')):
                with self.assertRaises(OSError):
                    save_checkpoint(payload)
            save_checkpoint(payload)
            saved = json.loads(target.read_text(encoding='utf-8'))
            self.assertEqual(saved['root_url'], payload['root_url'])
            self.assertEqual(saved['state_sha256'], digest_report(saved))
            self.assertEqual(temps_in(folder), [])
        logger.info('重试用例完成')

    def test_missing_directory_fails_without_creating_files(self):
        # /* ===== 步骤5：目录不存在；数据源：目标在不存在目录；操作：1) 抛异常 2) 不建目录 ===== */
        logger.info('开始目录不存在用例')
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / 'nope' / ('related-graph-' + 'e' * 32 + '.json')
            payload = report(target)
            with self.assertRaises(OSError):
                save_checkpoint(payload)
            self.assertFalse((Path(folder) / 'nope').exists())
        logger.info('目录不存在用例完成')


if __name__ == '__main__':
    unittest.main()
