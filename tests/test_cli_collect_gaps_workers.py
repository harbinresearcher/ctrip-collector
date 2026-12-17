"""--collect-gaps 的并发参数：范围要校验，值要真的传到采集入口。

以前这一段既不校验也不转发：`--workers 3` 静默退化成串行，`--workers 0/99` 也不报错。
"""
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def run(*arguments):
    return subprocess.run([sys.executable, str(ROOT / 'app.py'), *arguments],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          cwd=str(ROOT), timeout=120)


class CollectGapsWorkersTests(unittest.TestCase):
    def test_out_of_range_workers_is_rejected(self):
        # /* ===== 步骤1：范围校验；数据源：0 与 99；操作：1) exit 2 2) 提示可用范围 ===== */
        logger.info('开始并发范围校验用例')
        with tempfile.TemporaryDirectory() as folder:
            for workers in ('0', '99', '-1'):
                with self.subTest(workers=workers):
                    result = run('--collect-gaps', '--workers', workers, '--limit', '1',
                                 '--gap-limit', '1', '--output', folder)
                    self.assertEqual(result.returncode, 2, result.stdout[-200:] + result.stderr[-200:])
                    self.assertIn('--workers 只能是 1 到 3 的整数', result.stderr)
        logger.info('并发范围校验用例完成')

    def test_workers_is_forwarded_to_collect_gaps(self):
        # /* ===== 步骤2：转发；数据源：打桩的 collect_gaps；操作：1) 看清收到的 workers ===== */
        logger.info('开始并发转发用例')
        captured = {}

        def fake_collect_gaps(folder, limit, gap_limit, **options):
            captured.update(options, folder=folder, limit=limit, gap_limit=gap_limit)
            return {'reason': 'no_gap', 'blocked': None, 'selected': [], 'processed': [],
                    'before': {}, 'after': {}, 'output': str(folder)}

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(app, 'collect_gaps', fake_collect_gaps), \
                patch.object(sys, 'argv', ['app.py', '--collect-gaps', '--workers', '3',
                                           '--limit', '2', '--gap-limit', '1', '--output', folder]):
            app.main()
        # 2.1 旧实现这里根本不会出现 workers 键，采集永远单线程。
        self.assertEqual(captured['workers'], 3)
        self.assertEqual(captured['limit'], 2)
        logger.info('并发转发用例完成')

    def test_default_workers_stays_serial(self):
        # /* ===== 步骤3：不传时仍是串行（默认 1），行为与以前一致 ===== */
        logger.info('开始默认串行用例')
        captured = {}

        def fake_collect_gaps(folder, limit, gap_limit, **options):
            captured.update(options)
            return {'reason': 'no_gap', 'blocked': None, 'selected': [], 'processed': [],
                    'before': {}, 'after': {}, 'output': str(folder)}

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(app, 'collect_gaps', fake_collect_gaps), \
                patch.object(sys, 'argv', ['app.py', '--collect-gaps', '--output', folder]):
            app.main()
        self.assertEqual(captured['workers'], 1)
        logger.info('默认串行用例完成')


if __name__ == '__main__':
    unittest.main()