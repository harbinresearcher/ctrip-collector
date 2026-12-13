"""分页游标不是数字时给中文提示，不泄露 int() 原文。"""
import logging
import unittest

from workbench_server import cursor_before

logger = logging.getLogger(__name__)


class CursorBeforeTests(unittest.TestCase):
    def test_missing_cursor_means_first_page(self):
        # /* ===== 步骤1：没传游标；数据源：None；操作：1) 返回 None ===== */
        logger.info('开始游标缺省测试')
        self.assertIsNone(cursor_before(None))
        logger.info('游标缺省测试完成')

    def test_number_is_parsed(self):
        # /* ===== 步骤2：数字游标；数据源：字符串；操作：1) 转成整数 ===== */
        logger.info('开始游标数字测试')
        self.assertEqual(cursor_before('3'), 3)
        self.assertEqual(cursor_before('-5'), -5)
        logger.info('游标数字测试完成')

    def test_non_number_is_readable(self):
        # /* ===== 步骤3：非数字；数据源：'abc'；操作：1) 中文提示，不是 int() 原文 ===== */
        logger.info('开始游标非数字测试')
        with self.assertRaises(ValueError) as caught:
            cursor_before('abc')
        self.assertEqual(str(caught.exception), '无效的评论分页游标')
        # 3.1 关键：不能把 `invalid literal for int() with base 10: 'abc'` 回给页面。
        self.assertNotIn('invalid literal', str(caught.exception))
        logger.info('游标非数字测试完成')


if __name__ == '__main__':
    unittest.main()