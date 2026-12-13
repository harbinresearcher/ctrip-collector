"""景点/餐饮的「正文折叠」只认正文容器里的控件，回复侧「展开」不算。"""
import logging
import unittest
from pathlib import Path

from core import parse_reviews

logger = logging.getLogger(__name__)
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


class ReviewExpandScopeTests(unittest.TestCase):
    def test_reply_only_expand_is_not_a_folded_review(self):
        # /* ===== 步骤1：真机样本里「展开」属于被截断的商家回复；数据源：sight-reply-expand.xml；操作：1) 不得标记正文折叠 ===== */
        logger.info('开始回复折叠不误判测试')
        xml = (FIXTURES / 'sight-reply-expand.xml').read_text(encoding='utf-8-sig')
        rows = parse_reviews(xml, 'sight', locate_expansion=True)
        self.assertEqual(len(rows), 2)
        # 1.1 这两张卡的「展开」都紧跟在商家回复后面，正文本身 12/23 字没有折叠。
        for row in rows:
            self.assertFalse(row['has_expand'], row['content'][:20])
            self.assertIsNone(row.get('body_control'))
        # 1.2 整卡文本里确实出现过「展开」，所以这条用例能区分两套判据。
        self.assertTrue(any('展开' in (row.get('raw_texts') or []) for row in rows))
        logger.info('回复折叠不误判测试完成')

    def test_real_folded_body_is_still_marked(self):
        # /* ===== 步骤2：正文真被截断（有「全文」入口）；数据源：sight-review-two-full-text-controls.xml；操作：1) 仍标记折叠 ===== */
        logger.info('开始真折叠不漏检测试')
        xml = (FIXTURES / 'sight-review-two-full-text-controls.xml').read_text(encoding='utf-8-sig')
        rows = parse_reviews(xml, 'sight', locate_expansion=True)
        self.assertEqual(len(rows), 2)
        for row in rows:
            # 2.1 收窄判据不能把真需要补采的正文漏掉。
            self.assertTrue(row['has_expand'], len(row['content']))
            self.assertEqual(row['body_control'][0], '全文')
        logger.info('真折叠不漏检测试完成')


if __name__ == '__main__':
    unittest.main()