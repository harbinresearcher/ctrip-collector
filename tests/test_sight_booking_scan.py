import csv
import hashlib
import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET

from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
FIRST = (FIXTURES / 'sight-detail-no-reviews.xml').read_text('utf-8')
NAME = '长白山大峡谷漂流'


class SightBookingScanTests(unittest.TestCase):
    def run_scan(self, folder, frames, pages=2, *, name=NAME):
        with patch('workbench_jobs.Adb') as adb:
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = frames
            job = make_job({'mode': 'sight_booking', 'name': name, 'max_pages': pages}, folder, 'adb')
            stop = Event()
            with patch.object(stop, 'wait', return_value=False):
                result = job(stop, lambda _: None)
            return result, device.run.call_args_list

    def test_missing_price_evidence_is_not_inferred(self):
        frame = FIRST.replace('undefined-delete-price', 'unknown').replace('已优惠82', '已优惠')
        with TemporaryDirectory() as folder:
            result, _ = self.run_scan(folder, [frame, frame], pages=1)
            report = json.loads(next(Path(folder).glob('sight-booking-*.json')).read_text('utf-8'))
            ticket = next(item for item in report['screens'][0]['items'] if item['item_kind'] == 'ticket')
            self.assertEqual(ticket['display_price'], '¥98')
            self.assertIsNone(ticket['struck_price'])
            self.assertIsNone(ticket['discount_label'])

    def test_reobserved_ticket_keeps_both_prices_and_their_evidence(self):
        from sight_booking_scan import open_sight_booking_csv

        second = FIRST.replace('text="98" resource-id="undefined-price"', 'text="108" resource-id="undefined-price"')
        self.assertNotEqual(second, FIRST)
        with TemporaryDirectory() as folder:
            report, gestures = self.run_scan(folder, [FIRST, second])
            self.assertEqual(len(gestures), 1)
            self.assertEqual(gestures[0].args[:3], ('shell', 'input', 'swipe'))
            self.assertEqual(report['reason'], 'screen_limit')
            self.assertFalse(report['complete'])
            output = Path(report['report_file'])
            self.assertEqual(json.loads(output.read_text('utf-8')), report)
            with open_sight_booking_csv(folder, output.name) as handle:
                rows = [row for row in csv.DictReader(io.StringIO(handle.read().decode('utf-8-sig')))
                        if row['item_kind'] == 'ticket']
            self.assertEqual([row['display_price'] for row in rows], ['¥98', '¥108'])
            self.assertEqual([row['screen'] for row in rows], ['1', '2'])
            self.assertEqual(rows[1]['ui_sha256'], hashlib.sha256(second.encode()).hexdigest())
            self.assertIn('随时退', rows[1]['booking_conditions'])
            self.assertEqual(rows[0]['sold_label'], '已售3')
            self.assertEqual(rows[0]['struck_price'], '¥180')
            self.assertEqual(rows[0]['discount_label'], '已优惠82')
            coverage = make_job({'mode': 'coverage'}, folder)(Event(), lambda _: None)
            self.assertEqual(coverage['android']['sight_booking_runs'][0]['observation_count'], 4)

    def test_tour_card_keeps_visible_conditions_and_leaves_clipped_price_blank(self):
        xml = (FIXTURES / 'sight-detail-review-notes-tab.xml').read_text('utf-8')
        with TemporaryDirectory() as folder:
            report, gestures = self.run_scan(folder, [xml], pages=1, name='长白山雾凇漂流风景区')
            self.assertEqual(gestures, [])
            tour, = [row for row in report['screens'][0]['items'] if row['item_kind'] == 'tour']
            self.assertEqual(tour['title'], '长白山冬季雾凇漂流')
            self.assertEqual(tour['category'], '一日游')
            self.assertEqual(tour['booking_conditions'], ['可订明日', '有条件退', '立即确认'])
            self.assertIsNone(tour['display_price'])

    def test_scroll_does_not_cross_floating_assistant_or_nested_horizontal_strip(self):
        from sight_booking_scan import booking_screen

        for name, fixture, obstruction in (
            ('长白山雾凇漂流风景区', 'sight-detail-review-notes-tab.xml', (0, 2101, 1080, 2248)),
            ('松桦恋', 'sight-detail-notes-street-only.xml', (195, 2062, 1057, 2147)),
        ):
            _, _, _, gesture, _ = booking_screen((FIXTURES / fixture).read_text('utf-8'), name)
            self.assertIsNotNone(gesture)
            x, start, _, end, _ = map(int, gesture)
            left, top, right, bottom = obstruction
            self.assertFalse(left <= x < right and max(end, top) < min(start, bottom))

    def test_tour_filter_change_stops_before_mixing_results(self):
        first = (FIXTURES / 'sight-detail-notes-street-only.xml').read_text('utf-8')
        second = first.replace('综合排序', '价格最低').replace('text="出发城市"', 'text="延吉"')
        with TemporaryDirectory() as folder:
            report, gestures = self.run_scan(folder, [first, second], name='松桦恋')
            self.assertEqual(report['screens'][0]['tour_filters'], ['综合排序', '出发城市'])
            self.assertEqual(report['reason'], 'context_changed')
            self.assertEqual(len(report['screens']), 1)
            self.assertEqual(len(gestures), 1)

    def test_optional_tour_filters_can_enter_the_viewport(self):
        second = (FIXTURES / 'sight-detail-notes-street-only.xml').read_text('utf-8')
        root = ET.fromstring(second)
        parents = {child: parent for parent in root.iter() for child in parent}
        row = next(node for node in root.iter('node') if node.get('resource-id') == 'ta_qucik_filter')
        parents[row].remove(row)
        first = ET.tostring(root, encoding='unicode')
        with TemporaryDirectory() as folder:
            report, _ = self.run_scan(folder, [first, second], name='松桦恋')
        self.assertEqual(len(report['screens']), 2)
        self.assertEqual(report['screens'][0]['tour_filters'], [])
        self.assertEqual(report['screens'][1]['tour_filters'], ['综合排序', '出发城市'])

    def test_hidden_ticket_shelf_and_other_selected_tab_do_not_leak_items(self):
        from sight_booking_scan import booking_screen

        root = ET.fromstring(FIRST)
        shelf = next(node for node in root.iter('node') if node.get('resource-id', '').startswith('shelf-card-list-'))
        shelf.set('visible-to-user', 'false')
        _, items, _, _, _ = booking_screen(ET.tostring(root, encoding='unicode'), NAME)
        self.assertEqual([item['item_kind'] for item in items], ['admission_display'])
        tab = next(node for node in root.iter('node') if node.get('content-desc') == '周边')
        tab.set('selected', 'true')
        with self.assertRaisesRegex(ValueError, '请切到'):
            booking_screen(ET.tostring(root, encoding='unicode'), NAME)

    def test_wrong_address_or_filter_change_preserves_only_verified_screen(self):
        address_changed = FIRST.replace('白山市抚松县白桦路', '另一地址')
        filter_changed = FIRST.replace('text="订11月30日"', 'text="订12月1日"')
        self.assertNotEqual(address_changed, FIRST)
        self.assertNotEqual(filter_changed, FIRST)
        for second in (address_changed, filter_changed):
            with self.subTest(second=hashlib.sha256(second.encode()).hexdigest()[:8]), TemporaryDirectory() as folder:
                report, gestures = self.run_scan(folder, [FIRST, second], pages=3)
                self.assertEqual(report['reason'], 'context_changed')
                self.assertEqual(len(report['screens']), 1)
                self.assertEqual(len(gestures), 1)

    def test_repeat_stops_without_claiming_end_of_tickets(self):
        with TemporaryDirectory() as folder:
            report, gestures = self.run_scan(folder, [FIRST, FIRST], pages=3)
            self.assertEqual(report['reason'], 'repeated_screen')
            self.assertEqual(len(report['screens']), 1)
            self.assertEqual(len(gestures), 1)
            self.assertFalse(report['complete'])

    def test_restriction_notice_stops_scanning_and_keeps_confirmed_screen(self):
        root = ET.fromstring(FIRST)
        ET.SubElement(root[0], 'node', package='ctrip.android.view', text='请求过于频繁，请稍后再试',
                      **{'visible-to-user': 'true'})
        with TemporaryDirectory() as folder:
            report, gestures = self.run_scan(folder, [FIRST, ET.tostring(root, encoding='unicode')], pages=3)
            self.assertEqual(report['reason'], 'requires_manual_action')
            self.assertEqual(len(report['screens']), 1)
            self.assertEqual(len(gestures), 1)
