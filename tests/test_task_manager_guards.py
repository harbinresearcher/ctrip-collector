"""工作台任务管理器的两处守卫：关闭后拒绝启动、目录锁冲突翻译成可读提示。

变异测试发现这两处删掉后全量用例仍然全绿。
"""
import logging
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_locks import FileLockBusy
from workbench_tasks import TaskManager

logger = logging.getLogger(__name__)


def idle_job(stop, emit):
    emit('已开始')
    return {'complete': True}


class CloseGuardTests(unittest.TestCase):
    def test_start_after_close_is_refused(self):
        # /* ===== 步骤1：关闭后启动；数据源：close() 之后 start()；操作：1) 拒绝并说明原因 ===== */
        logger.info('开始关闭后启动用例')
        with tempfile.TemporaryDirectory() as folder:
            manager = TaskManager(Path(folder))
            try:
                manager.close()
                with self.assertRaisesRegex(RuntimeError, '工作台正在关闭，无法启动任务'):
                    manager.start(idle_job)
            finally:
                manager.close()
        logger.info('关闭后启动用例完成')

    def test_normal_start_still_works(self):
        # /* ===== 步骤2：基线；数据源：未关闭的管理器；操作：1) 能启动并跑完 ===== */
        logger.info('开始基线用例')
        with tempfile.TemporaryDirectory() as folder:
            manager = TaskManager(Path(folder))
            try:
                manager.start(idle_job)
                manager.worker.join(timeout=10)
                self.assertFalse(manager.worker.is_alive())
                self.assertEqual(manager.snapshot()['status'], 'finished')
            finally:
                manager.close()
        logger.info('基线用例完成')


class LockBusyTests(unittest.TestCase):
    def test_directory_lock_conflict_gives_actionable_message(self):
        # /* ===== 步骤3：目录锁被占；数据源：reserve 抛 FileLockBusy；操作：1) 转成可读 RuntimeError ===== */
        logger.info('开始目录锁冲突用例')
        with tempfile.TemporaryDirectory() as folder:
            manager = TaskManager(Path(folder))
            try:
                assert manager.history is not None, '需要历史目录才能模拟锁冲突'
                with patch.object(manager.history, 'reserve', side_effect=FileLockBusy('busy')):
                    with self.assertRaisesRegex(RuntimeError, '此输出目录已有工作台任务运行，请等待保存完成。'):
                        manager.start(idle_job)
                self.assertEqual(manager.snapshot()['status'], 'idle')
            finally:
                manager.close()
        logger.info('目录锁冲突用例完成')


if __name__ == '__main__':
    unittest.main()