"""新版详情页（标题无 resource-id）也要能判定「平台没有点评」。"""
import logging
import unittest
from pathlib import Path

from sight_snapshot import sight_detail_without_reviews

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-no-rating-new-layout.xml'
NAME = '长白山人参文化博物馆'


class NoRatingNewLayoutTests(unittest.TestCase):
    def test_no_reviews_detected_without_title_id(self):
        # /* ===== 步骤1：新版页标题无 resource-id；数据源：真机样本；操作：1) 仍判「没有点评」 ===== */
        logger.info('开始新版无评分页测试')
        xml = FIXTURE.read_text('utf-8')
        # 1.1 页面是「暂无评分 + 写点评」，没有「N条点评」，也没有旧的四字页签。
        result = sight_detail_without_reviews(xml, NAME)
        self.assertIsNotNone(result)
        self.assertEqual(result['status'], 'no_reviews')
        self.assertEqual(result['marker'], '暂无评分')
        logger.info('新版无评分页测试完成')

    def test_other_name_is_rejected(self):
        # /* ===== 步骤2：名称不符；数据源：同一样本；操作：1) 不认 ===== */
        logger.info('开始新版无评分页防误认测试')
        self.assertIsNone(sight_detail_without_reviews(FIXTURE.read_text('utf-8'), '别的景点'))
        logger.info('新版无评分页防误认测试完成')


if __name__ == '__main__':
    unittest.main()