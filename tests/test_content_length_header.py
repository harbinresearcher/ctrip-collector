"""Content-Length 不是数字时不能把 int() 原文回给页面。"""
import logging
import unittest

from workbench_server import content_length

logger = logging.getLogger(__name__)


class ContentLengthTests(unittest.TestCase):
    def test_missing_header_means_empty_body(self):
        # /* ===== 步骤1：没有请求头；数据源：None；操作：1) 当作 0 ===== */
        logger.info('开始缺省长度测试')
        self.assertEqual(content_length(None), 0)
        self.assertEqual(content_length(''), 0)
        logger.info('缺省长度测试完成')

    def test_numbers_are_parsed(self):
        # /* ===== 步骤2：合法数字；数据源：字符串；操作：1) 转成整数 ===== */
        logger.info('开始长度数字测试')
        self.assertEqual(content_length('2'), 2)
        self.assertEqual(content_length('-5'), -5)
        logger.info('长度数字测试完成')

    def test_non_number_returns_marker(self):
        # /* ===== 步骤3：非数字；数据源：'abc'；操作：1) 返回 -1，交给区间校验报错 ===== */
        logger.info('开始长度非数字测试')
        # 3.1 关键：原实现直接 int()，异常文本会原样出现在 400 响应里。
        self.assertEqual(content_length('abc'), -1)
        self.assertEqual(content_length('1.5'), -1)
        logger.info('长度非数字测试完成')


if __name__ == '__main__':
    unittest.main()