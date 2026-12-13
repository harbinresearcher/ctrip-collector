import tempfile
import unittest
import csv
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock

from runner import collect

FIXTURE = Path(__file__).parent / 'fixtures' / 'hotel-comments.xml'


def mark_filter(xml, label):
    root = ET.fromstring(xml)
    group = next(node for node in root.iter('node') if node.get('content-desc', '').startswith(label + ', '))
    group.set('selected', 'true')
    return ET.tostring(root, encoding='unicode')


class MobileReviewContextTests(unittest.TestCase):
    def test_hotel_ratings_survive_export_without_ai_capture(self):
        import json
        import zipfile
        from mobile_review_research import open_mobile_review_research
        xml = FIXTURE.read_text('utf-8')
        with tempfile.TemporaryDirectory() as folder:
            report = collect(Mock(**{'snapshot.return_value': xml}), 'hotel', '测试酒店', folder,
                             limit=1, max_swipes=1, object_id='123')
            self.assertNotIn('first_screen_ai', report)
            with open_mobile_review_research(folder, report['run_id']) as stream, zipfile.ZipFile(stream) as archive:
                manifest = json.loads(archive.read('manifest.json'))
            ratings = manifest['sampling_context']['hotel_rating_observations']
            self.assertEqual(len(ratings), 1)
            self.assertEqual(ratings[0]['screen'], 1)
            self.assertEqual(ratings[0]['scores'], {'卫生': '4.7', '环境': '4.7', '服务': '4.7', '设施': '4.6'})

    def test_hidden_hotel_dimension_is_not_inferred(self):
        from mobile_review_context import read_review_context
        root = ET.fromstring(FIXTURE.read_text('utf-8'))
        next(node for node in root.iter('node') if node.get('text') == '设 施').set('visible-to-user', 'false')
        result = read_review_context(root, 'hotel')
        self.assertNotIn('设施', result['hotel_ratings'])
        self.assertEqual(result['hotel_ratings']['卫生'], '4.7')

    def test_run_csv_excludes_previous_unseen_rows_and_follows_replay_order(self):
        from core import parse_reviews
        from workbench_result_files import open_task_csv
        original = FIXTURE.read_text('utf-8')
        body = parse_reviews(original, 'hotel')[0]['content']
        first = original.replace(body, '这次首先读到的点评')
        with tempfile.TemporaryDirectory() as folder:
            def load_report(frames, target=500, refresh=False):
                stop = Mock(is_set=lambda: False, wait=lambda _: False)
                device = Mock()
                device.snapshot.side_effect = frames
                return collect(device, 'hotel', '测试酒店', folder, limit=target, max_swipes=len(frames)-1,
                               object_id='123', refresh=refresh, stop=stop)

            old = original.replace(body, '上次才看到的点评')
            load_report([old, original])
            report = load_report([first, original, first], refresh=True)
            self.assertEqual((report['new_count'], report['count']), (1, 3))
            self.assertEqual(report['sample_csv_count'], 2)
            with open_task_csv(folder, {'status': 'finished', 'result': report}, sample=True) as stream:
                rows = list(csv.DictReader(stream.read().decode('utf-8-sig').splitlines()))
            self.assertEqual([row['content'] for row in rows], ['这次首先读到的点评', body])
            self.assertEqual([row['run_order'] for row in rows], ['1', '2'])
            self.assertTrue(rows[1]['run_first_seen_source'].endswith('/00001.xml')
                            or rows[1]['run_first_seen_source'].endswith('\\00001.xml'))
            with Path(report['csv']).open(encoding='utf-8-sig', newline='') as source:
                self.assertIn('上次才看到的点评', [row['content'] for row in csv.DictReader(source)])
            skipped = load_report([old], target=1)
            self.assertIsNone(skipped['sample_csv'])
            self.assertEqual(skipped['sample_csv_count'], 0)
            self.assertTrue(Path(report['sample_csv']).is_file())

    def test_new_and_seen_counts_are_separate_from_the_selected_filter_total(self):
        xml = mark_filter(FIXTURE.read_text('utf-8'), '全部')
        with tempfile.TemporaryDirectory() as folder:
            first = collect(Mock(**{'snapshot.return_value': xml}), 'hotel', '测试酒店', folder,
                            max_swipes=0, object_id='123')
            second = collect(Mock(**{'snapshot.return_value': xml}), 'hotel', '测试酒店', folder,
                             max_swipes=0, object_id='123')
            self.assertEqual(first['new_count'], 1)
            self.assertEqual(second['new_count'], 0)
            counts = second['review_count_check']
            self.assertEqual(counts['current_run_unique'], 1)
            self.assertEqual(counts['display_total'], 5722)
            self.assertEqual(counts['difference'], 5721)
            self.assertEqual(counts['state'], 'compared_display_only')
            self.assertEqual(second['reason'], 'screen_budget_reached')
            self.assertFalse(second['complete'])

    def test_unknown_approximate_or_changed_total_is_not_used_for_a_difference(self):
        base = FIXTURE.read_text('utf-8')
        explicit = mark_filter(base, '全部')
        cases = (('selection_unconfirmed', [base]), ('selection_unconfirmed', [explicit,base]),
                 ('approximate_count', [explicit.replace('5722', '5千+')]),
                 ('count_not_stable', [explicit,explicit.replace('5722', '5723')]))
        for expected, screens in cases:
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as folder:
                device = Mock()
                device.snapshot.side_effect = screens
                stop = Mock(is_set=lambda: False, wait=lambda _: False)
                report = collect(device, 'hotel', '测试酒店', folder, max_swipes=len(screens)-1,
                                 object_id='123', stop=stop)
                check = report['review_count_check']
                self.assertEqual(check['state'], expected)
                self.assertIsNone(check['display_total'])
                self.assertIsNone(check['difference'])
                self.assertFalse(report['complete'])

    def test_hotel_topics_require_visible_app_tag_and_keep_display_text(self):
        from mobile_review_context import read_review_context
        root = ET.fromstring(FIXTURE.read_text('utf-8'))
        labels = ['适合带娃678', '早餐很棒636', '提供接送355', '温泉舒适265']
        result = read_review_context(root, 'hotel')
        self.assertEqual([item['text'] for item in result['hotel_topics']], labels)
        self.assertEqual(result['hotel_topics'][0]['display_count'], '678')
        self.assertNotIn('hotel_topics', read_review_context(root, 'sight'))
        nodes = {n.get('text'): n for n in root.iter('node')}
        nodes[labels[0]].set('visible-to-user', 'false')
        nodes[labels[1]].set('package', 'foreign')
        nodes[labels[2]].set('text', '提供接送1.2万+')
        self.assertEqual([item['display_count'] for item in read_review_context(root, 'hotel')['hotel_topics']],
                         ['1.2万+', '265'])

    def test_historical_filter_counts_are_not_proof_of_active_filter_or_sort(self):
        from mobile_review_context import read_review_context
        xml = FIXTURE.read_text('utf-8')
        result = read_review_context(ET.fromstring(xml), 'hotel')
        self.assertEqual(result['visible_filters'], [
            {'label': '全部', 'display_count': '5722'},
            {'label': '有图·视频', 'display_count': '2753'},
            {'label': '差评', 'display_count': '63'},
        ])
        self.assertIsNone(result['selected_filter'])
        self.assertTrue(result['latest_control_visible'])
        self.assertIsNone(result['sort_order'])
        sight_xml = (FIXTURE.parent / 'ctrip-comments2.xml').read_text('utf-8')
        result = read_review_context(ET.fromstring(sight_xml), 'sight')
        self.assertIn({'label': '消费后评价', 'display_count': 551, 'display_count_text': '551'},
                      result['visible_filters'])
        self.assertIsNone(result['selected_filter'])

    def test_latest_seen_after_earlier_reviews_does_not_describe_the_whole_sample(self):
        base = FIXTURE.read_text('utf-8')
        root = ET.fromstring(base)
        control = next(node for node in root.iter('node')
                       if node.get('resource-id') == 'htl_x_htlcmtlist_tab_tag_exposure'
                       and any(child.get('text') == '最新' for child in node))
        control.set('selected', 'true')
        latest = ET.tostring(root, encoding='unicode')
        parent = next(node for node in root.iter() if control in node)
        parent.remove(control)
        toolbar_out_of_view = ET.tostring(root, encoding='unicode')
        for frames, expected in (([base, latest], None), ([latest, base], None),
                                 ([latest, latest], '最新'), ([latest, toolbar_out_of_view], '最新')):
            with self.subTest(first_confirmed=frames[0] == latest, expected=expected), tempfile.TemporaryDirectory() as folder:
                device = Mock(**{'snapshot.side_effect': frames})
                stop = Mock(is_set=lambda: False, wait=lambda _: False)
                report = collect(device, 'hotel', '测试酒店', folder, max_swipes=1,
                                 object_id='123', stop=stop)
                context = report['sampling_context']
                self.assertEqual(report['sample_csv_count'], 1)
                self.assertEqual(context['sort_order'], expected)
                self.assertIn('最新', [observation['sort_order'] for observation in context['observations']])

    def test_sight_report_uses_the_original_rounded_filter_label(self):
        path = FIXTURE.parent / 'ctrip-comments2.xml'
        root = ET.parse(path).getroot()
        group = next(node for node in root.iter('node')
                     if node.get('resource-id') == 'o_gs_comments_newlist_filter1'
                     and any(child.get('text') == '全部' for child in node))
        group.set('selected', 'true')
        next(child for child in group if child.get('text') == '1095').set('text', '4.3w')
        xml = ET.tostring(root, encoding='unicode')
        with tempfile.TemporaryDirectory() as folder:
            report = collect(Mock(**{'snapshot.return_value': xml}), 'sight', '长白山西景区',
                             folder, max_swipes=0, object_id='136039')
            counts = report['review_count_check']
            self.assertEqual(counts['display_count_labels'], ['4.3w'])
            self.assertEqual(counts['state'], 'approximate_count')
            self.assertIsNone(counts['display_total'])

    def test_explicit_filter_change_stops_before_storing_new_screen(self):
        from core import parse_reviews
        xml = FIXTURE.read_text('utf-8')
        original = parse_reviews(xml, 'hotel')[0]['content']
        changed = xml.replace(original, '第二个筛选组的额外点评')
        adb = Mock()
        adb.snapshot.side_effect = [mark_filter(xml, '全部'), mark_filter(changed, '差评')]
        stop = Mock(is_set=lambda: False, wait=lambda _: False)
        with tempfile.TemporaryDirectory() as folder:
            report = collect(adb, 'hotel', '测试酒店', folder, max_swipes=5, object_id='123', stop=stop)
            self.assertEqual(report['reason'], 'review_filter_changed')
            self.assertEqual(report['count'], 1)
            self.assertEqual(report['sampling_context']['selected_filter'], '全部')
            self.assertEqual(report['sampling_context']['rejected_context']['selected_filter'], '差评')
            self.assertNotIn('第二个筛选组', Path(report['csv']).read_text(encoding='utf-8-sig'))
            self.assertEqual(adb.run.call_count, 1)
