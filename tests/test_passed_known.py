"""续采要先读过本地旧点评，避免把前几屏的重复当作停滞。"""
import tempfile
import xml.etree.ElementTree as ET
import logging
import unittest
from pathlib import Path
from unittest.mock import Mock

from core import parse_reviews
from mobile_scoped_store import MobileScopedStore
from runner import collect, progress_reason

logger = logging.getLogger(__name__)


class PassedKnownTests(unittest.TestCase):
    def test_no_new_before_known_region_is_not_capped(self):
        # /* ===== 步骤1：还没滑过旧点评；数据源：续采从顶部开始；操作：1) 不判到顶 ===== */
        logger.info('开始已知区未通过测试')
        # 1.1 已采 119 条时，前几屏全是旧数据，不能因为 6 屏没新增就说到底了。
        self.assertIsNone(progress_reason(0, 0, 6, passed_known=False))
        self.assertIsNone(progress_reason(0, 0, 20, passed_known=False))
        logger.info('已知区未通过测试完成')

    def test_no_new_after_known_region_is_unverified(self):
        # /* ===== 步骤2：已滑过旧点评；仍只能证实采集停滞 ===== */
        logger.info('开始已知区通过测试')
        self.assertEqual(progress_reason(0, 0, 6, passed_known=True), 'stalled_unverified')
        logger.info('已知区通过测试完成')

    def test_six_saved_screens_do_not_prevent_reading_a_seventh_new_review(self):
        xml = (Path(__file__).parent / 'fixtures' / 'hotel-comments2.xml').read_text('utf-8')
        body = parse_reviews(xml, 'hotel')[0]['content']
        pages = []
        for index in range(7):
            root = ET.fromstring(xml)
            match = next(node for node in root.iter('node') if node.get('text') == body)
            match.set('text', f'回放第 {index + 1} 条酒店点评')
            pages.append(ET.tostring(root, encoding='unicode'))
        for refresh in (False, True):
            with self.subTest(refresh=refresh), tempfile.TemporaryDirectory() as folder:
                store = MobileScopedStore(folder, 'hotel', '123')
                try:
                    for page in pages[:6]:
                        store.save('样例酒店', parse_reviews(page, 'hotel'), 'fixture.xml')
                    self.assertEqual(store.count(), 6)
                finally:
                    store.close()
                adb = Mock()
                adb.snapshot.side_effect = pages
                stop = Mock(is_set=Mock(return_value=False), wait=Mock(return_value=False))
                report = collect(adb, 'hotel', '样例酒店', folder, limit=7, max_swipes=6, stop=stop,
                                 object_id='123', refresh=refresh)
                self.assertEqual((report['reason'], report['screens'], report['new_count']),
                                 ('target_reached', 7, 1))
                self.assertEqual(report['sample_csv_count'], 7)
                if refresh:
                    self.assertEqual(report['read_unique'], 7)

    def test_stall_is_reported_regardless(self):
        # /* ===== 步骤3：屏幕不动；数据源：计数；操作：1) 一直是卡住 ===== */
        logger.info('开始卡住不受影响测试')
        # 3.1 滑不动与是否滑过旧数据无关，照样算卡住。
        self.assertEqual(progress_reason(5, 0, 0, passed_known=False), 'stalled_unverified')
        self.assertEqual(progress_reason(0, 15, 0, passed_known=True), 'stalled_unverified')
        logger.info('卡住不受影响测试完成')


if __name__ == '__main__':
    unittest.main()
