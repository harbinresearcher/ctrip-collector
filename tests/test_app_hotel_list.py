import csv
import hashlib
import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from workbench_jobs import make_job


XML = (Path(__file__).parent / 'fixtures' / 'hotel-search.xml').read_text('utf-8')
LOCATION = '抚松(白山)'


class AppHotelListTests(unittest.TestCase):
    def run_search(self, folder, screens, *, location=LOCATION, pages=1):
        with patch('workbench_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = screens
            job = make_job({'mode': 'app_hotel_list', 'name': location, 'hotel_max_pages': pages}, folder, 'adb')
            result = job(Event(), lambda _: None)
            return result, device.run.call_args_list

    def test_historical_search_saves_matching_hotels_and_query(self):
        with TemporaryDirectory() as folder:
            actual, gestures = self.run_search(folder, [XML])
            self.assertEqual(actual['query']['location'], '抚松(白山).')
            self.assertEqual(actual['query']['stay_dates'], ['10-18', '10-19'])
            self.assertEqual(actual['query']['room_guest_label'], '1间1人')
            self.assertEqual(actual['query']['visible_filters'][0], '欢迎度排序')
            self.assertEqual(len(actual['hotels']), 2)
            self.assertEqual(actual['screens'][0]['advertised_cards'], 1)
            first, second = actual['hotels']
            self.assertEqual(first['name'], '长白山万达锦华度假酒店')
            self.assertEqual(first['starting_price_display'], '¥489起')
            self.assertEqual(second['starting_price_display'], '¥592起')
            self.assertEqual(first['review_count_display'], '5722点评')
            self.assertEqual(first['favorites_count_display'], '4.3万收藏')
            self.assertEqual(first['discount_display'], '优惠37')
            self.assertEqual(first.get('comparison_price_display'), '¥526')
            self.assertNotIn('comparison_price_display', second)
            self.assertEqual(first.get('review_grade_label'), '超棒')
            self.assertEqual(first.get('tagline_display'), '亲子趣玩度假c位')
            self.assertEqual(first.get('amenity_labels'), ['会员早餐', '亲子酒店', '儿童托管', '免费拼车接机'])
            self.assertEqual(first.get('ranking_display'), '中国50滑雪酒店')
            self.assertEqual(second.get('ranking_display'), '全球100滑雪酒店')
            self.assertEqual(first['screens_seen'], [1])
            self.assertFalse(actual['complete'])
            self.assertFalse(gestures)
            self.assertEqual(json.loads(Path(actual['report_file']).read_text('utf-8')), actual)
            coverage = make_job({'mode': 'coverage'}, folder)(Event(), lambda _: None)['android']
            self.assertEqual(coverage['hotel_lists'][0]['display_record_count'], 2)

    def test_different_query_stops_and_preserves_first_screen(self):
        with TemporaryDirectory() as folder:
            next_date = XML.replace('text="10-19"', 'text="10-20"', 1)
            actual, gestures = self.run_search(folder, [XML, next_date], pages=3)
            self.assertEqual(actual['reason'], 'query_changed')
            self.assertEqual(len(actual['screens']), 1)
            self.assertEqual(len(gestures), 1)
            self.assertEqual(len(json.loads(Path(actual['report_file']).read_text('utf-8'))['screens']), 1)

    def test_overlapping_cards_merge_only_identical_observations(self):
        with TemporaryDirectory() as folder:
            next_screen = XML.replace('text="592"', 'text="593"', 1)
            actual, gestures = self.run_search(folder, [XML, next_screen], pages=2)
            self.assertEqual(len(gestures), 1)
            self.assertEqual(len(actual['screens']), 2)
            self.assertEqual([row['starting_price_display'] for row in actual['hotels']], ['¥489起', '¥592起', '¥593起'])
            self.assertEqual(actual['hotels'][0]['screens_seen'], [1, 2])

    def test_list_price_context_and_order_can_be_exported_after_reopening(self):
        from hotel_list_export import open_hotel_list_csv

        with TemporaryDirectory() as folder:
            next_screen = XML.replace('text="592"', 'text="593"', 1)
            actual, _ = self.run_search(folder, [XML, next_screen], pages=2)
            report = Path(actual['report_file'])
            with open_hotel_list_csv(folder, report.name) as file:
                csv_rows = list(csv.DictReader(file.read().decode('utf-8-sig').splitlines()))
            self.assertEqual([(row['screen'], row['position_in_screen'], row['starting_price_display'])
                              for row in csv_rows], [('1', '1', '¥489起'), ('1', '2', '¥592起'),
                                                     ('2', '1', '¥489起'), ('2', '2', '¥593起')])
            self.assertEqual(csv_rows[-1]['ui_sha256'], hashlib.sha256(next_screen.encode()).hexdigest())
            self.assertEqual(csv_rows[-1]['captured_at'], actual['screens'][-1]['captured_at'])
            self.assertEqual(csv_rows[-1]['check_out_visible'], '10-19')
            self.assertEqual(csv_rows[-1]['room_guest_label'], '1间1人')
            self.assertEqual(csv_rows[0]['comparison_price_display'], '¥526')
            self.assertEqual(csv_rows[0]['amenity_labels'], '会员早餐｜亲子酒店｜儿童托管｜免费拼车接机')
            self.assertEqual(csv_rows[0]['evidence_scope'], 'screen_observation')

            actual['screens'][-1]['hotel_rows'][-1] = 1
            report.write_text(json.dumps(actual), 'utf-8')
            with self.assertRaisesRegex(ValueError, '逐屏记录无效'):
                open_hotel_list_csv(folder, report.name)

            for screen in actual['screens']:
                del screen['hotel_rows']
            actual['hotels'][0]['name'] = '+某酒店'
            actual['hotels'][0].update(screen=1, position_in_screen=2, ui_sha256='no evidence')
            report.write_text(json.dumps(actual), 'utf-8')
            with open_hotel_list_csv(folder, report.name) as file:
                old_rows = list(csv.DictReader(file.read().decode('utf-8-sig').splitlines()))
            self.assertEqual([row['starting_price_display'] for row in old_rows], ['¥489起', '¥592起', '¥593起'])
            self.assertEqual(old_rows[0]['screens_seen'], '1｜2')
            self.assertEqual(old_rows[0]['evidence_scope'], 'legacy_aggregate')
            self.assertEqual(old_rows[0]['ui_sha256'], '')
            self.assertEqual(old_rows[0]['position_in_screen'], '')
            self.assertEqual(old_rows[0]['name'], "'+某酒店")

    def test_hotel_list_leaves_hidden_price_and_clipped_chip_out(self):
        hidden = XML.replace('text="526"', 'text="526" visible-to-user="false"', 1)
        clipped = hidden.replace('[1169,2139][1401,2192]', '[1169,2139][1441,2192]', 1)
        with TemporaryDirectory() as folder:
            actual, _ = self.run_search(folder, [clipped])
        first = actual['hotels'][0]
        self.assertEqual(first['starting_price_display'], '¥489起')
        self.assertNotIn('comparison_price_display', first)
        self.assertEqual(first.get('amenity_labels'), ['会员早餐', '亲子酒店', '儿童托管'])

    def test_invisible_query_and_card_labels_are_not_captured(self):
        root = ET.fromstring(XML)
        for value in ('10-19', '优惠37', '距县中心驾车21.2公里'):
            node = next(node for node in root.iter('node') if node.get('text') == value)
            node.set('visible-to-user', 'false')
        with TemporaryDirectory() as folder:
            actual, _ = self.run_search(folder, [ET.tostring(root, encoding='unicode')])
        self.assertEqual(actual['query']['stay_dates'], [])
        self.assertNotIn('discount_display', actual['hotels'][0])
        self.assertNotIn('distance_display', actual['hotels'][0])

    def test_requires_matching_location_and_hotel_list_marker(self):
        with TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, '地区'):
                self.run_search(folder, [XML], location='别的城市')
            with self.assertRaisesRegex(ValueError, '列表'):
                self.run_search(folder, [XML.replace('hotel_list_page_view_root', 'another_page')])
            self.assertFalse(list(Path(folder).iterdir()))
