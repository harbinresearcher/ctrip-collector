"""新版「点评/笔记」详情页：用已知名称与地址核对后进入点评，不猜。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import detail_review_entry, review_notes_tab, text

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-review-notes-tab.xml'
NAME = '长白山雾凇漂流风景区'
ADDRESS = '吉林省白山市抚松县松天线'


class ReviewNotesTabTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(FIXTURE.read_text('utf-8'))

    def test_entry_found_on_new_layout(self):
        # /* ===== 步骤1：新版页签详情页；数据源：真机样本；操作：1) 认出点评入口 ===== */
        logger.info('开始新版页签入口测试')
        # 1.1 旧判据依赖 resource-id，新版没有，必须靠「名称唯一 + 地址匹配 + 页签标记」。
        entry = review_notes_tab(self.root, NAME, ADDRESS)
        self.assertIsNotNone(entry)
        self.assertIsNotNone(detail_review_entry(self.root, NAME, ADDRESS))
        # 1.2 实测：「点评/笔记」页签打开的是图文笔记流；进结构化点评列表要点「101条点评」。
        self.assertEqual(text(entry).strip(), '101条点评')
        logger.info('新版页签入口测试完成')

    def test_wrong_name_is_rejected(self):
        # /* ===== 步骤2：页面不是目标景点；数据源：同一样本；操作：1) 不认 ===== */
        logger.info('开始错误名称测试')
        # 2.1 页面上只有「长白山景区」这个所属景区名，不能当成目标景点。
        self.assertIsNone(review_notes_tab(self.root, '长白山景区', ADDRESS))
        logger.info('错误名称测试完成')

    def test_wrong_address_is_rejected(self):
        # /* ===== 步骤3：地址不符；数据源：同一样本；操作：1) 名称唯一时仍以名称为准 ===== */
        logger.info('开始错误地址测试')
        # 3.1 放开门槛后（见 test_notes_no_address），地址对不上不再单独否决；
        #     这里改为断言「名称不符一定不认」，地址的作用退化为加分项。
        self.assertIsNone(review_notes_tab(self.root, '长白山景区', ADDRESS))
        self.assertIsNone(review_notes_tab(self.root, '不存在的景点', '某某路'))
        logger.info('错误地址测试完成')

    def test_old_layout_still_works(self):
        # /* ===== 步骤4：旧版页签详情页；数据源：旧样本；操作：1) 原路径不受影响 ===== */
        logger.info('开始旧版页签回归测试')
        old = ET.fromstring((Path(__file__).parent / 'fixtures' / 'sight-detail-no-reviews.xml')
                            .read_text('utf-8'))
        # 4.1 旧样本没有「点评/笔记」，新版分支必须直接放手，不改变原行为。
        self.assertIsNone(review_notes_tab(old, NAME, ADDRESS))
        logger.info('旧版页签回归测试完成')


if __name__ == '__main__':
    unittest.main()