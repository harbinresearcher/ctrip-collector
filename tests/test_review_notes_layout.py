"""新版「点评/笔记」页签的景点详情页：目前认不出，记录为已知布局缺口。

样本来自真机（长白山雾凇漂流风景区）：顶部页签是「预订 / 点评/笔记 / 周边」，
没有旧的「景点详情 / 用户点评」，标题块的结构也不同（第一个子节点是「加入路线」而不是标题 TextView）。
这个用例是**记录缺口**用的：等实现支持后，断言会失败，届时把它改成正向断言。
"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from runner import sight_screen_title

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-review-notes-tab.xml'


class ReviewNotesLayoutTests(unittest.TestCase):
    def test_layout_is_documented_as_unrecognised(self):
        # /* ===== 步骤1：新版页签版式；数据源：真机样本；操作：1) 记录「当前认不出」 ===== */
        logger.info('开始新版页签版式记录测试')
        root = ET.fromstring(FIXTURE.read_text('utf-8'))
        # 1.1 页面确实是「点评/笔记」版式，不是采集失败或空页。
        texts = {node.get('text', '') for node in root.iter('node')
                 if node.get('package') == 'ctrip.android.view'}
        self.assertIn('点评/笔记', texts)
        self.assertIn('101条点评', texts)
        # 1.2 标题判定目前返回 None：这一版式属于已知缺口，需要在采集端显式上报，不能静默跳过。
        self.assertIsNone(sight_screen_title(root))
        logger.info('新版页签版式记录测试完成')


if __name__ == '__main__':
    unittest.main()