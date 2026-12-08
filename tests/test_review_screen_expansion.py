import csv
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch
from xml.etree import ElementTree as ET

from core import parse_reviews
from mobile_scoped_store import MobileScopedStore
from runner import collect


FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-review-two-full-text-controls.xml'
NAME = '长白山西景区'


def variant(xml, index, *, expand=False, shift=0, hide=False):
    root = ET.fromstring(xml)
    parents = {child: parent for parent in root.iter() for child in parent}
    controls = [node for node in root.iter('node') if node.get('text') in ('全文', '收起')]
    control = controls[index]
    card = parents[control]
    body = list(card)[list(card).index(control) - 2]
    if shift:
        for node in card.iter('node'):
            x1, y1, x2, y2 = (int(value) for value in re.findall(r'-?[0-9]+', node.attrib['bounds']))
            node.set('bounds', f'[{x1},{y1 + shift}][{x2},{y2 + shift}]')
    if expand:
        control.set('text', '收起')
        body.set('text', body.get('text') + '补充内容见模拟展开页面。')
    if hide:
        control.set('visible-to-user', 'false')
    return ET.tostring(root, encoding='unicode')


def read_sample(report):
    with Path(report['sample_csv']).open(encoding='utf-8-sig', newline='') as source:
        return list(csv.DictReader(source))


class ReviewScreenExpansionTests(unittest.TestCase):
    def test_expands_two_real_card_positions_using_second_cards_new_coordinates(self):
        before = FIXTURE.read_text(encoding='utf-8')
        before_rows = parse_reviews(before, 'sight', locate_expansion=True)
        self.assertEqual(len(before_rows), 2)
        first = variant(variant(before, 0, expand=True), 1, shift=-70)
        both = variant(first, 1, expand=True)
        with TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.side_effect = [before, before, first, first, both]
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = collect(adb, 'sight', NAME, folder, limit=2, object_id='10', max_swipes=0,
                             stop=stop, expand_reviews=True)
            self.assertEqual(result['review_expansion'], {'attempted': 2, 'accepted': 2, 'unverified': 0})
            self.assertEqual([call.args[3:] for call in adb.run.call_args_list], [('1009', '784'), ('1009', '2079')])
            rows = read_sample(result)
            self.assertEqual(len(rows), 2)
            self.assertEqual([row['expanded_content'] for row in rows],
                             [row['content'] + '补充内容见模拟展开页面。' for row in before_rows])
            evidence = Path(folder) / 'raw' / result['run_id']
            self.assertEqual(len(list(evidence.glob('00000-expanded*.xml'))), 2)

    def test_cancelling_after_first_card_preserves_its_text_without_reading_again(self):
        before = FIXTURE.read_text(encoding='utf-8')
        first = variant(before, 0, expand=True)
        stop = Event()
        original_save = MobileScopedStore.save_expansion

        def save_and_cancel(store, row, expanded, source):
            saved = original_save(store, row, expanded, source)
            stop.set()
            return saved

        with TemporaryDirectory() as folder, patch.object(MobileScopedStore, 'save_expansion', save_and_cancel):
            adb = Mock()
            adb.snapshot.side_effect = [before, before, first]
            result = collect(adb, 'sight', NAME, folder, limit=2, object_id='10', max_swipes=0,
                             stop=stop, expand_reviews=True)
            self.assertEqual(result['reason'], 'stopped_by_user')
            self.assertEqual(result['review_expansion']['accepted'], 1)
            self.assertEqual(adb.snapshot.call_count, 3)
            self.assertEqual(adb.run.call_count, 1)
            self.assertEqual(sum(bool(row['expanded_content']) for row in read_sample(result)), 1)

    def test_moved_out_card_is_retryable_when_seen_on_next_screen(self):
        before = FIXTURE.read_text(encoding='utf-8')
        visible = variant(before, 0, expand=True)
        hidden = variant(visible, 1, hide=True)
        both = variant(visible, 1, expand=True)
        with TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.side_effect = [before, before, hidden, visible, visible, both]
            stop = Mock(is_set=lambda: False, wait=lambda _: False)
            result = collect(adb, 'sight', NAME, folder, limit=3, object_id='10', max_swipes=1,
                             stop=stop, expand_reviews=True)
            self.assertEqual(result['review_expansion'], {'attempted': 2, 'accepted': 2, 'unverified': 0})
            self.assertEqual([call.args[2] for call in adb.run.call_args_list], ['tap', 'swipe', 'tap'])
            self.assertEqual(len([row for row in read_sample(result) if row['expanded_content']]), 2)
