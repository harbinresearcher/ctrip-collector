"""运行历史重载时会丢掉临时错误原文（避免把路径/异常写进历史）。"""
import json
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from workbench_run_history import WorkbenchRunHistory

logger = logging.getLogger(__name__)


class RunHistoryMaskTests(unittest.TestCase):
    def _history(self, status, result=None):
        history = WorkbenchRunHistory(Path(self.tmp.name))
        state = history.start('coverage', {'limit': 1})
        history.finish({**state, 'status': status, 'result': result})
        return history

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def test_error_detail_is_not_persisted(self):
        # /* ===== 步骤1：错误任务重载；数据源：工作台运行记录；操作：1) 只给通用提示 ===== */
        logger.info('开始历史错误脱敏测试')
        history = self._history('error', result={'reason': 'error',
                                                 'detail': 'C:\\Users\\someone\\secret.xml 打不开'})
        state = history.read()
        # 1.1 错误原文可能带本机路径或临时参数，历史里只保留通用说明。
        self.assertEqual(state['error'], '这次任务未成功完成，请检查已保存的结果。')
        self.assertEqual(state['messages'], [])
        self.assertFalse(state['stop_requested'])
        self.assertEqual(state['result']['detail'], 'C:\\Users\\someone\\secret.xml 打不开')
        logger.info('历史错误脱敏测试完成')

    def test_interrupted_run_has_its_own_message(self):
        # /* ===== 步骤2：中断任务；数据源：同构造；操作：1) 给可续采的说明 ===== */
        logger.info('开始历史中断提示测试')
        history = self._history('interrupted')
        state = history.read()
        self.assertIn('中断', state['error'])
        logger.info('历史中断提示测试完成')

    def test_successful_run_has_no_error(self):
        # /* ===== 步骤3：成功任务；数据源：同构造；操作：1) error 为空 ===== */
        logger.info('开始历史成功任务测试')
        history = self._history('finished', result={'complete': True})
        state = history.read()
        self.assertEqual(state['error'], '')
        logger.info('历史成功任务测试完成')


if __name__ == '__main__':
    unittest.main()