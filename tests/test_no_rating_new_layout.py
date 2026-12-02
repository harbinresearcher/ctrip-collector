"""Replay the scoped App header evidence for a sight with no rating."""

import copy
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

from sight_snapshot import sight_detail_without_reviews


FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-no-rating-new-layout.xml'
NAME = '长白山人参文化博物馆'
TITLE_ID = 'gs_spotdetail_view_name'
MARKER = '暂无评分'


class NoRatingNewLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = ET.parse(FIXTURE).getroot()
        self.title = next(node for node in self.root.iter('node') if node.get('resource-id') == TITLE_ID)
        self.parents = {child: parent for parent in self.root.iter() for child in parent}
        self.marker = next(node for node in self.root.iter('node') if node.get('text') == MARKER)

    def detected(self, name=NAME):
        return sight_detail_without_reviews(ET.tostring(self.root, encoding='unicode'), name)

    def test_original_archived_header_is_detected(self):
        self.assertEqual(self.detected(), {'status': 'no_reviews', 'name': NAME, 'marker': MARKER})

    def test_detail_header_without_title_id_is_detected(self):
        # The archived frame has a title ID. Remove just that ID to exercise the fallback.
        self.title.attrib.pop('resource-id')
        self.assertEqual(self.detected(), {'status': 'no_reviews', 'name': NAME, 'marker': MARKER})

    def test_other_name_is_rejected(self):
        self.title.attrib.pop('resource-id')
        self.assertIsNone(self.detected('别的景点'))

    def test_duplicate_resource_titles_are_rejected(self):
        other_title = copy.deepcopy(self.title)
        next(node for node in other_title if node.get('text', '').strip() == NAME).set('text', '同页其他景点')
        self.parents[self.title].append(other_title)
        self.assertIsNone(self.detected())

    def test_no_rating_from_an_unrelated_card_is_rejected(self):
        self.title.attrib.pop('resource-id')
        rating_row = self.parents[self.marker]
        self.parents[rating_row].remove(rating_row)
        self.root.find('node').append(rating_row)
        self.assertIsNone(self.detected())

    def test_hidden_title_or_rating_evidence_is_rejected(self):
        title_label = next(node for node in self.title if node.get('text', '').strip() == NAME)
        for node in (self.title, title_label, self.marker, self.parents[self.marker]):
            with self.subTest(node=node.get('text') or node.get('resource-id')):
                node.set('visible-to-user', 'false')
                self.assertIsNone(self.detected())
                node.set('visible-to-user', 'true')

    def test_unanchored_title_and_rating_text_are_insufficient(self):
        self.title.attrib.pop('resource-id')
        hot = next(node for node in self.title if node.get('resource-id') == 'c_spotdetail_view_hot')
        self.title.remove(hot)
        self.assertIsNone(self.detected())
