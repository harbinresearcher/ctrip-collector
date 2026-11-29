"""停滞、空白和重复屏都不构成点评列表到底的证据。"""
import logging
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

from core import parse_reviews
from runner import collect, progress_reason

logger = logging.getLogger(__name__)


class ProgressReasonTests(unittest.TestCase):
    def test_screen_not_moving_is_stalled(self):
        # /* ===== 步骤1：屏幕连续不变；数据源：计数；操作：1) 判 stalled_unverified ===== */
        logger.info('开始卡住判定测试')
        # 1.1 滑不动是「我们卡住了」，不是平台到顶。
        self.assertEqual(progress_reason(5, 0, 0), 'stalled_unverified')
        self.assertEqual(progress_reason(6, 0, 9), 'stalled_unverified')
        logger.info('卡住判定测试完成')

    def test_no_cards_is_stalled(self):
        # /* ===== 步骤2：一直解析不出卡片；数据源：空屏计数；操作：1) 判 stalled_unverified ===== */
        logger.info('开始空白屏判定测试')
        self.assertEqual(progress_reason(0, 15, 0), 'stalled_unverified')
        logger.info('空白屏判定测试完成')

    def test_moving_but_no_new_reviews_is_unverified(self):
        self.assertEqual(progress_reason(0, 0, 6), 'stalled_unverified')
        self.assertEqual(progress_reason(2, 0, 7), 'stalled_unverified')
        self.assertIsNone(progress_reason(0, 6, 6))

    def test_changing_empty_frames_wait_for_empty_budget_and_do_not_prove_list_end(self):
        xml = (Path(__file__).parent / 'fixtures' / 'hotel-comments2.xml').read_text('utf-8')
        date = parse_reviews(xml, 'hotel')[0]['date']
        root = ET.fromstring(xml)
        for node in root.iter('node'):
            if node.get('text') == date:
                node.set('text', '')
        marker = ET.SubElement(root[0], 'node', {'package': 'ctrip.android.view', 'text': '正在加载'})
        self.assertEqual(parse_reviews(ET.tostring(root, encoding='unicode'), 'hotel'), [])
        frames = []
        for frame in range(15):
            marker.set('text', f'正在加载 {frame}')
            frames.append(ET.tostring(root, encoding='unicode'))
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.side_effect = frames
            stop = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
            report = collect(adb, 'hotel', '样例酒店', folder, max_swipes=14, stop=stop, object_id='123')
            self.assertEqual((report['reason'], report['screens'], report['count']),
                             ('stalled_unverified', 15, 0))

    def test_healthy_progress_returns_none(self):
        # /* ===== 步骤4：正常推进；数据源：计数很小；操作：1) 不停 ===== */
        logger.info('开始正常推进测试')
        self.assertIsNone(progress_reason(0, 0, 0))
        self.assertIsNone(progress_reason(1, 0, 3))
        logger.info('正常推进测试完成')


if __name__ == '__main__':
    unittest.main()
