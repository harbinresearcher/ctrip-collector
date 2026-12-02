"""Navigation rules observed in district search and the Oriental Pearl detail header."""
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from sight_review_navigation import detail_review_entry, matching_sight_result, text


FIXTURES = Path(__file__).parent / 'fixtures'
PEARL = '东方明珠'
PEARL_ADDRESS = '上海市浦东新区世纪大道1号'
PEARL_DETAIL_FACTS = {
    'name': PEARL,
    'review_display': {'score_text': '4.7', 'scale_text': '/5', 'count_text': '18万条点评'},
}


class GalleryNavigationEvidenceTests(unittest.TestCase):
    def test_district_search_still_works_and_gallery_requires_full_suffix(self):
        root = ET.parse(FIXTURES / 'sight-search-district-address.xml').getroot()
        self.assertIsNotNone(matching_sight_result(root, '松桦恋', '抚松'))
        self.assertIsNone(matching_sight_result(root, '松桦恋', '抚松', require_full_search_address=True))
        self.assertIsNotNone(matching_sight_result(
            root, '松桦恋', '长白山西坡北锦江谷地锦江大峡谷内', require_full_search_address=True))

    def test_uses_exact_visible_street_adjacent_to_map_in_same_title_header(self):
        root = ET.parse(FIXTURES / 'sight-pearl-map-row-redacted.xml').getroot()
        # The live parser returned the count, with no address. Navigation uses the
        # separately preserved street/map row; never derive an exact total from this label.
        with patch('sight_review_navigation.parse_sight_snapshot', return_value=PEARL_DETAIL_FACTS):
            entry = detail_review_entry(root, PEARL, PEARL_ADDRESS)
            self.assertIsNotNone(entry)
            self.assertEqual(text(entry), '18万条点评')

    def test_rejects_same_name_wrong_hidden_or_unassociated_street(self):
        with patch('sight_review_navigation.parse_sight_snapshot', return_value=PEARL_DETAIL_FACTS):
            root = ET.parse(FIXTURES / 'sight-pearl-map-row-redacted.xml').getroot()
            self.assertIsNone(detail_review_entry(root, PEARL, '上海市浦东新区世纪大道88号'))
            with self.assertRaisesRegex(ValueError, '名称'):
                detail_review_entry(root, '东方明珠附近景点', PEARL_ADDRESS)
            street = next(node for node in root.iter('node') if text(node) == PEARL_ADDRESS)
            street.set('visible-to-user', 'false')
            self.assertIsNone(detail_review_entry(root, PEARL, PEARL_ADDRESS))
            street.attrib.pop('visible-to-user')
            parent = next(node for node in root.iter('node') if street in node)
            parent.remove(street)
            root.find('node').append(street)
            self.assertIsNone(detail_review_entry(root, PEARL, PEARL_ADDRESS))

    def test_canonical_address_mismatch_still_stops(self):
        root = ET.parse(FIXTURES / 'sight-pearl-map-row-redacted.xml').getroot()
        parsed = dict(PEARL_DETAIL_FACTS, address_text='上海市浦东新区世纪大道88号')
        with patch('sight_review_navigation.parse_sight_snapshot', return_value=parsed):
            with self.assertRaisesRegex(ValueError, '地址'):
                detail_review_entry(root, PEARL, PEARL_ADDRESS)
