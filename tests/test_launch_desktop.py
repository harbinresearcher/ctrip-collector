"""缺 PySide6 时打开桌面工作台必须给可照做的提示，而不是 ImportError 堆栈。"""
import logging
import sys
import unittest
from unittest.mock import patch

import app

logger = logging.getLogger(__name__)


class LaunchDesktopGuardTests(unittest.TestCase):
    def test_missing_desktop_module_gives_actionable_error(self):
        # /* ===== 步骤1：desktop 模块导入失败；数据源：sys.modules 置 None；操作：1) 抛 ValueError ===== */
        logger.info('开始缺桌面组件用例')
        with patch.dict(sys.modules, {'desktop': None}):
            with self.assertRaises(ValueError) as caught:
                app.launch_desktop('data', 'adb', None, False)
            message = str(caught.exception)
            # 1.1 旧实现让 ModuleNotFoundError 冒出 cli()，用户看到的是一屏堆栈。
            self.assertIn('PySide6', message)
            self.assertIn('--check-env', message)
            self.assertIn('--workbench', message)
        logger.info('缺桌面组件用例完成')

    def test_import_error_is_chained(self):
        # /* ===== 步骤2：保留原始 ImportError 作为 __cause__，便于排查 ===== */
        logger.info('开始异常链用例')
        with patch.dict(sys.modules, {'desktop': None}):
            with self.assertRaises(ValueError) as caught:
                app.launch_desktop('data', 'adb')
            self.assertIsInstance(caught.exception.__cause__, ImportError)
        logger.info('异常链用例完成')


if __name__ == '__main__':
    unittest.main()