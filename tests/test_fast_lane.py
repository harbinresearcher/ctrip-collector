"""The sight continuation may shorten the wait without widening its swipe."""

import copy
import csv
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

from core import bounds, parse_reviews
from mobile_scoped_store import MobileScopedStore
from runner import collect


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '长白山西景区'


def first_card(root, row):
    parents = {child: node for node in root.iter() for child in node}
    card = next(node for node in root.iter('node') if node.get('text') == row['date'])
    while not any(node.get('text') == row['content'] for node in card.iter('node')):
        card = parents[card]
    return parents[card], card


def shifted_card(card, delta):
    shifted = copy.deepcopy(card)
    for node in shifted.iter('node'):
        left, top, right, bottom = bounds(node)
        node.set('bounds', f'[{left},{top + delta}][{right},{bottom + delta}]')
    return shifted


class FastLaneTests(unittest.TestCase):
    def setUp(self):
        self.first = (FIXTURES / 'ctrip-comments2.xml').read_text('utf-8')
        self.unseen = (FIXTURES / 'ctrip-comments3.xml').read_text('utf-8')
        self.old = parse_reviews(self.first, 'sight')[0]
        self.new, self.second_new = parse_reviews(self.unseen, 'sight')
        self.moved = self.old_screen(-480)
        self.mixed = self.old_screen(-960, include_new=True)
        self.assertEqual([row['content'] for row in parse_reviews(self.mixed, 'sight')],
                         [self.old['content'], self.new['content']])

    def old_screen(self, displacement, *, include_new=False):
        root = ET.fromstring(self.first)
        parent, card = first_card(root, self.old)
        position = list(parent).index(card)
        parent.remove(card)
        parent.insert(position, shifted_card(card, displacement))
        if include_new:
            _, new_card = first_card(ET.fromstring(self.unseen), self.new)
            parent.insert(position + 1, shifted_card(new_card, 720))
        return ET.tostring(root, encoding='unicode')

    def replay(self, frames, *, refresh=False):
        with tempfile.TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'sight', '123')
            try:
                unseen_old = {**self.old, 'content': '另有一条历史点评'}
                store.save(NAME, [self.old, unseen_old], 'earlier.xml')
                self.assertEqual(store.count(), 2)
            finally:
                store.close()
            adb = Mock()
            adb.snapshot.side_effect = frames
            stop = Mock(is_set=lambda: False, wait=Mock(return_value=False))
            report = collect(adb, 'sight', NAME, folder, limit=4, max_swipes=3, stop=stop,
                             object_id='123', refresh=refresh)
            with open(report['sample_csv'], encoding='utf-8-sig', newline='') as stream:
                texts = [row['content'] for row in csv.DictReader(stream)]
            waits = [entry.args[0] for entry in stop.wait.call_args_list]
            distances = [int(call.args[4]) - int(call.args[6]) for call in adb.run.call_args_list]
            return report, texts, waits, distances, adb.snapshot.call_count

    def test_only_shortens_known_moving_sight_screen_and_keeps_all_new_cards(self):
        report, texts, waits, distances, reads = self.replay([self.first, self.moved, self.mixed, self.unseen])
        self.assertEqual((report['reason'], report['new_count'], reads), ('target_reached', 2, 4))
        self.assertEqual(texts, [self.old['content'], self.new['content'], self.second_new['content']])
        self.assertEqual(distances, [641, 1120, 641])
        self.assertEqual(waits, [1.5, 1, 0.4, 1])

    def test_waits_the_original_interval_when_early_screen_is_stale(self):
        root = ET.fromstring(self.mixed)
        ET.SubElement(root[0], 'node', {'package': 'ctrip.android.view', 'text': '加载中。。。'})
        loading = ET.tostring(root, encoding='unicode')
        for early in (self.moved, loading):
            with self.subTest(loading=early == loading):
                report, texts, waits, distances, reads = self.replay(
                    [self.first, self.moved, early, self.mixed, self.unseen])
                self.assertEqual((report['reason'], report['new_count'], reads), ('target_reached', 2, 5))
                self.assertEqual(texts, [self.old['content'], self.new['content'], self.second_new['content']])
                self.assertEqual(distances, [641, 1120, 641])
                self.assertEqual(waits, [1.5, 1, 0.4, 0.6, 1])

    def test_early_screen_halts_for_verification_or_a_different_sight(self):
        root = ET.fromstring(self.mixed)
        ET.SubElement(root[0], 'node', {'package': 'ctrip.android.view', 'text': '请完成验证'})
        challenge = ET.tostring(root, encoding='unicode')
        for early, reason in ((challenge, 'requires_manual_action'),
                              (self.mixed.replace(NAME, '其他景点'), 'identity_unverified')):
            with self.subTest(reason=reason):
                report, texts, waits, distances, reads = self.replay(
                    [self.first, self.moved, early, self.mixed, self.unseen])
                self.assertEqual((report['reason'], report['new_count'], reads), (reason, 0, 3))
                self.assertEqual(texts, [self.old['content']])
                self.assertEqual(distances, [641, 1120])
                self.assertEqual(waits, [1.5, 1, 0.4])

    def test_refresh_shortens_only_the_known_moving_prefix(self):
        report, texts, waits, distances, reads = self.replay(
            [self.first, self.moved, self.mixed, self.unseen], refresh=True)
        self.assertEqual((report['new_count'], reads), (2, 4))
        self.assertEqual(texts, [self.old['content'], self.new['content'], self.second_new['content']])
        self.assertEqual(distances, [641, 1120, 641])
        self.assertEqual(waits, [1, 0.4, 1])
        self.assertEqual(report['review_pacing'], {'early_reads': 1,
                         'confirmed_early_reads': 1, 'fallback_reads': 0})

    def test_refresh_rechecks_a_stale_early_frame_before_saving(self):
        report, texts, waits, distances, reads = self.replay(
            [self.first, self.moved, self.moved, self.mixed, self.unseen], refresh=True)
        self.assertEqual((report['new_count'], reads), (2, 5))
        self.assertEqual(texts, [self.old['content'], self.new['content'], self.second_new['content']])
        self.assertEqual(distances, [641, 1120, 641])
        self.assertEqual(waits, [1, 0.4, 0.6, 1])
        self.assertEqual(report['review_pacing'], {'early_reads': 1,
                         'confirmed_early_reads': 0, 'fallback_reads': 1})
