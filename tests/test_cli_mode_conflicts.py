"""命令行模式互斥：同时给了两个只读/自检命令时必须报错，不能悄悄只跑一个。"""
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def run(*arguments):
    return subprocess.run([sys.executable, str(ROOT / 'app.py'), *arguments],
                          capture_output=True, text=True, encoding='utf-8', errors='replace',
                          cwd=str(ROOT), timeout=120)


class ModeConflictTests(unittest.TestCase):
    def test_check_is_not_swallowed_by_readonly_commands(self):
        # /* ===== 步骤1：--check 与只读命令混用；数据源：空输出目录；操作：1) 必须报错 ===== */
        logger.info('开始设备自检互斥用例')
        with tempfile.TemporaryDirectory() as tmp:
            for other in (('--audit',), ('--coverage',), ('--collect-gaps', '--gap-limit', '1')):
                with self.subTest(other=other):
                    result = run('--check', *other, '--output', tmp)
                    # 1.1 原实现会跑另一个命令并返回 0，--check 被静默忽略。
                    self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
                    self.assertIn('--check' if '--check' in result.stderr else '设备自检', result.stderr)
        logger.info('设备自检互斥用例完成')

    def test_readonly_pairs_are_rejected(self):
        # /* ===== 步骤2：两个只读命令同时给；数据源：同构造；操作：1) 报错 ===== */
        logger.info('开始只读命令互斥用例')
        with tempfile.TemporaryDirectory() as tmp:
            for pair in (('--audit', '--coverage'), ('--coverage', '--phone-queue'),
                         ('--audit', '--phone-queue')):
                with self.subTest(pair=pair):
                    result = run(*pair, '--output', tmp)
                    self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
        logger.info('只读命令互斥用例完成')

    def test_single_readonly_command_still_runs(self):
        # /* ===== 步骤3：单独一个只读命令不能被误拦 ===== */
        logger.info('开始单独只读命令用例')
        with tempfile.TemporaryDirectory() as tmp:
            result = run('--coverage', '--output', tmp)
            # 3.1 空目录会报「没有数据」，但退出码不是 2（不是参数错误）。
            self.assertNotEqual(result.returncode, 2, result.stderr[-300:])
        logger.info('单独只读命令用例完成')

    def test_check_env_and_phone_queue_rejected_with_backup(self):
        # /* ===== 步骤4：自检/队列与备份类命令混用；数据源：临时目录；操作：1) 必须报错 ===== */
        logger.info('开始自检与备份类互斥用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            backup = folder / 'backup'
            backup.mkdir()
            for head, tail in ((('--check-env',), ('--backup', str(backup))),
                               (('--check-env',), ('--verify-backup', str(backup))),
                               (('--check-env',), ('--phone-queue',)),
                               (('--phone-queue',), ('--backup', str(backup))),
                               (('--phone-queue',), ('--verify-backup', str(backup)))):
                with self.subTest(head=head, tail=tail):
                    result = run(*head, *tail, '--output', str(folder))
                    self.assertEqual(result.returncode, 2, result.stdout[-300:] + result.stderr[-300:])
        logger.info('自检与备份类互斥用例完成')

    def test_single_backup_command_still_runs(self):
        # /* ===== 步骤5：单独备份不能被误拦 ===== */
        logger.info('开始单独备份用例')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            result = run('--backup', str(folder / 'out'), '--output', str(folder))
            self.assertNotEqual(result.returncode, 2, result.stderr[-300:])
        logger.info('单独备份用例完成')


if __name__ == '__main__':
    unittest.main()