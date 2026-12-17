"""任务刚结束就再启动：状态已是终态时不能说「已有任务运行」。

旧实现实测：状态刚变 finished、后台线程还在释放目录锁的约 3 毫秒内点开始，
100 次尝试 100 次被拒。修法是在终态下先 join 收尾线程再判断。
"""
import logging
import tempfile
import time
import unittest

from workbench_tasks import TaskManager

logger = logging.getLogger(__name__)


def wait_terminal(manager, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        state = manager.snapshot()
        if state['status'] not in ('running', 'stopping'):
            return state
        time.sleep(0.001)
    return manager.snapshot()


class RestartAfterFinishTests(unittest.TestCase):
    def test_start_right_after_finish_is_accepted(self):
        # /* ===== 步骤1：终态后立刻再启动；数据源：空任务；操作：1) 不能被「已有任务运行」拒绝 ===== */
        logger.info('开始刚结束再启动用例')
        with tempfile.TemporaryDirectory() as folder:
            manager = TaskManager(folder)
            rejected = 0
            try:
                for _ in range(10):
                    manager.start(lambda stop, emit: {'reason': 'target_reached'}, mode='loop')
                    self.assertEqual(wait_terminal(manager)['status'], 'finished')
                    # 1.1 只做「刚结束就启动」这一步，随后等它自己跑完再进下一轮。
                    try:
                        manager.start(lambda stop, emit: {'reason': 'target_reached'}, mode='loop')
                    except RuntimeError:
                        rejected += 1
                        time.sleep(0.05)
                    wait_terminal(manager)
                # 1.2 旧实现这里每次都拒绝。
                self.assertEqual(rejected, 0)
            finally:
                manager.close()
        logger.info('刚结束再启动用例完成')

    def test_running_task_still_rejected(self):
        # /* ===== 步骤2：真在跑时仍要拒绝 ===== */
        logger.info('开始运行中拒绝用例')
        with tempfile.TemporaryDirectory() as folder:
            manager = TaskManager(folder)
            try:
                manager.start(lambda stop, emit: stop.wait(2), mode='slow')
                with self.assertRaises(RuntimeError) as caught:
                    manager.start(lambda stop, emit: {'reason': 'target_reached'}, mode='other')
                self.assertIn('已有任务运行', str(caught.exception))
            finally:
                manager.close()
        logger.info('运行中拒绝用例完成')


if __name__ == '__main__':
    unittest.main()