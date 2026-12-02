"""详情页只印街道、目录只给区县时，仍应能进点评（名称唯一 + 有点评计数为准）。"""
import logging
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from sight_review_navigation import detail_review_entry, review_notes_tab, text

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-notes-street-only.xml'


class NotesNoAddressTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.fromstring(FIXTURE.read_text('utf-8'))

    def test_entry_found_without_address_overlap(self):
        # /* ===== 步骤1：地址对不上但名称唯一；数据源：真机样本；操作：1) 仍能进点评 ===== */
        logger.info('开始地址无交集测试')
        # 1.1 目录是「抚松」，页面印的是街道，两边没有公共片段；实测 8 个对象因此被判 arrival_failed。
        entry = review_notes_tab(self.root, '松桦恋', '抚松')
        self.assertIsNotNone(entry)
        self.assertEqual(text(entry).strip(), '23条点评')
        self.assertIsNotNone(detail_review_entry(self.root, '松桦恋', '抚松'))
        logger.info('地址无交集测试完成')

    def test_other_name_is_still_rejected(self):
        # /* ===== 步骤2：放开门槛后仍不能认错对象；数据源：同一样本；操作：1) 不认 ===== */
        logger.info('开始名称唯一性测试')
        self.assertIsNone(review_notes_tab(self.root, '长白山景区', '抚松'))
        logger.info('名称唯一性测试完成')


if __name__ == '__main__':
    unittest.main()