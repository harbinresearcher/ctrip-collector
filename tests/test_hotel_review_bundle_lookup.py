"""酒店 AI 总结定位的四道校验：目录形态、来源字段、时间戳时区、空总结。

变异测试发现这四处全量用例都没盯住，删掉判断也不会红。
"""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hotel_review_bundle import latest_matching_summary

logger = logging.getLogger(__name__)
HOTEL = 123456
NAME = '长白山万达锦华度假酒店'
FILE = f'hotel-{HOTEL}-20261201T000000000000Z.json'
CAPTURED = '2026-12-01T00:00:00+08:00'


def record(**overrides):
    base = {'source': 'ctrip_android_ui', 'generated_by_ai': True, 'kind': 'hotel',
            'resource_id': HOTEL, 'name': NAME, 'captured_at': CAPTURED,
            'lead': ['总结首句'], 'sections': [{'topic': '位置', 'body': '离雪场很近'}]}
    base.update(overrides)
    return base


def write(output, payload):
    folder = Path(output) / 'ai'
    folder.mkdir(parents=True, exist_ok=True)
    (folder / FILE).write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
    return folder


class SummaryLookupTests(unittest.TestCase):
    def test_normal_summary_is_loaded(self):
        # /* ===== 步骤0：基线；数据源：合法总结；操作：1) 能定位并读回正文 ===== */
        logger.info('开始基线用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, record())
            summary = latest_matching_summary(Path(folder), HOTEL, NAME)
        self.assertEqual(summary['resource_id'], HOTEL)
        self.assertEqual(summary['lead'], ['总结首句'])
        self.assertEqual(summary['sections'][0]['body'], '离雪场很近')
        logger.info('基线用例完成')

    def test_source_field_is_required(self):
        # /* ===== 步骤1：来源不对；数据源：source 改成别的；操作：1) 不采信 ===== */
        logger.info('开始来源字段用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, record(source='public_comment_api'))
            with self.assertRaises(LookupError):
                latest_matching_summary(Path(folder), HOTEL, NAME)
        logger.info('来源字段用例完成')

    def test_naive_captured_at_is_refused(self):
        # /* ===== 步骤2：时间戳没时区；数据源：captured_at 去掉时区；操作：1) 不采信 ===== */
        logger.info('开始无时区用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, record(captured_at='2026-12-01T00:00:00'))
            with self.assertRaises(LookupError):
                latest_matching_summary(Path(folder), HOTEL, NAME)
        logger.info('无时区用例完成')

    def test_empty_summary_is_refused(self):
        # /* ===== 步骤3：空总结；数据源：lead 与 sections 都空；操作：1) 不当作可用总结 ===== */
        logger.info('开始空总结用例')
        with tempfile.TemporaryDirectory() as folder:
            write(folder, record(lead=[], sections=[]))
            with self.assertRaises(LookupError):
                latest_matching_summary(Path(folder), HOTEL, NAME)
        logger.info('空总结用例完成')

    def test_symlinked_ai_folder_is_refused(self):
        # /* ===== 步骤4：目录是链接；数据源：只让 ai 目录显示为链接；操作：1) 不读链接指向的内容 ===== */
        logger.info('开始符号链接目录用例')
        real = Path.is_symlink

        def fake(path):
            # 4.1 只把 ai 目录当成链接：文件层链接由 open_output_file 自己拦，测不到目录层这道判断。
            return True if path.name == 'ai' else real(path)

        with tempfile.TemporaryDirectory() as folder:
            write(folder, record())
            with patch.object(Path, 'is_symlink', fake):
                with self.assertRaises(LookupError):
                    latest_matching_summary(Path(folder), HOTEL, NAME)
        logger.info('符号链接目录用例完成')


if __name__ == '__main__':
    unittest.main()