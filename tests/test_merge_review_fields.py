"""评论字段合并与采集限额的两处防线。

变异测试发现：
- 把 `old in ('', [], {})` 里的空列表去掉，全量用例仍然全绿——空列表不再被后来的非空值填补；
- 把列表前缀判断 `new[:len(old)] == old` 改成恒真，也全绿——更短的列表会覆盖更全的旧值；
- `limit < 1` 改成 `limit < 0` 也全绿——limit=0 不再被拒绝。
"""
import logging
import tempfile
import unittest
from pathlib import Path

from network import collect_network, merge_review_fields

logger = logging.getLogger(__name__)


class MergeTests(unittest.TestCase):
    def test_empty_list_is_filled_by_later_observation(self):
        # /* ===== 步骤1：空列表；数据源：上次空、本次有值；操作：1) 用本次填补 ===== */
        logger.info('开始空列表合并用例')
        merged = merge_review_fields({'amenity_labels': [], 'content': '正文'},
                                     {'amenity_labels': ['会员早餐', '亲子酒店'], 'content': '正文'})
        # 1.1 空列表表示「这次没抓到」，不是「确认没有」，后续抓到了就要补上。
        self.assertEqual(merged['amenity_labels'], ['会员早餐', '亲子酒店'])
        logger.info('空列表合并用例完成')

    def test_shorter_list_does_not_replace_the_richer_one(self):
        # /* ===== 步骤2：短列表；数据源：上次 3 项、本次 2 项；操作：1) 保留旧值 ===== */
        logger.info('开始短列表合并用例')
        merged = merge_review_fields({'tags': ['a', 'b', 'c']}, {'tags': ['a', 'b']})
        self.assertEqual(merged['tags'], ['a', 'b', 'c'])
        # 2.1 前缀扩展仍然采信：本次是上次的超集就更新。
        grown = merge_review_fields({'tags': ['a', 'b']}, {'tags': ['a', 'b', 'c']})
        self.assertEqual(grown['tags'], ['a', 'b', 'c'])
        logger.info('短列表合并用例完成')

    def test_empty_string_and_missing_key_are_filled(self):
        # /* ===== 步骤3：空串与缺键；数据源：上次空、本次有值；操作：1) 都补上 ===== */
        logger.info('开始空串合并用例')
        self.assertEqual(merge_review_fields({'title': ''}, {'title': '标题'})['title'], '标题')
        self.assertEqual(merge_review_fields({}, {'title': '标题'})['title'], '标题')
        # 3.1 文本前缀扩展采信，冲突保留旧值。
        self.assertEqual(merge_review_fields({'title': '长白山'}, {'title': '长白山景区'})['title'], '长白山景区')
        self.assertEqual(merge_review_fields({'title': '长白山景区'}, {'title': '长白山'})['title'], '长白山景区')
        logger.info('空串合并用例完成')

    def test_nested_dicts_merge_field_by_field(self):
        # /* ===== 步骤4：嵌套字典；数据源：不同页补到不同字段；操作：1) 逐字段合并 ===== */
        logger.info('开始嵌套合并用例')
        merged = merge_review_fields({'a': {'b': '', 'c': '旧'}}, {'a': {'b': '新', 'd': '新增'}})
        self.assertEqual(merged['a'], {'b': '新', 'c': '旧', 'd': '新增'})
        logger.info('嵌套合并用例完成')


class LimitTests(unittest.TestCase):
    def test_zero_limit_is_refused(self):
        # /* ===== 步骤5：条数上限；数据源：limit=0 与 max_pages=0；操作：1) 都要拒绝 ===== */
        logger.info('开始条数上限用例')
        with tempfile.TemporaryDirectory() as folder:
            for arguments in ({'limit': 0}, {'limit': 1, 'max_pages': 0}, {'limit': -5}):
                with self.subTest(arguments=arguments):
                    with self.assertRaisesRegex(ValueError, '必须大于零'):
                        collect_network({'kind': 'sight', 'resource_id': 9}, Path(folder), **arguments)
        logger.info('条数上限用例完成')


if __name__ == '__main__':
    unittest.main()