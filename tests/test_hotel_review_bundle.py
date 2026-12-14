import csv
import io
import json
import unittest
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock
from unittest.mock import patch

from ai_capture import capture_ai
from hotel_review_bundle import open_hotel_review_bundle
from mobile_review_research import open_mobile_review_research
from runner import collect
from workbench_app_jobs import prepare_app_job


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '示例酒店'


class HotelReviewBundleTests(unittest.TestCase):
    def test_old_count_frames_keep_display_strings_and_skip_absent_values(self):
        from hotel_review_bundle import display_counts_csv
        summary = dict(resource_id=123, name='=formula', captured_at='2026-12-13', display_count_observations=[
            dict(stage='visible', sha256='a' * 64, topics=[dict(topic='设施', display_count='1万+')],
                 review_filters=[dict(label='全部', display_count=None), dict(label='差评', display_count='0')])])
        data, count = display_counts_csv(summary)
        self.assertEqual(count, 2)
        rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
        self.assertEqual([row['display_count'] for row in rows], ['1万+', '0'])
        self.assertEqual(rows[0]['hotel_name'], "'=formula")
        self.assertTrue(all(not row['score_text'] for row in rows))

    def test_table_preserves_lead_and_quotes_spreadsheet_formulas(self):
        import hashlib
        from hotel_review_bundle import add_summary_table
        summary = dict(resource_id=123, name='=1+1', captured_at='2026-12-13T00:00:00+08:00',
                       expanded_boundary_visible=False, lead=['说明，第一行\n第二行'],
                       sections=[dict(topic='@主题', body=' +2', linked_count='12+')])
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w') as archive:
            info = add_summary_table(archive, summary, same_run=False)
        with zipfile.ZipFile(stream) as archive:
            data = archive.read(info['file'])
        self.assertEqual(info['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(info['rows'], 2)
        lead, section = csv.DictReader(io.StringIO(data.decode('utf-8-sig')))
        self.assertEqual(lead['body'], summary['lead'][0])
        self.assertEqual(lead['type'], 'lead')
        self.assertEqual(section['hotel_name'], "'=1+1")
        self.assertEqual(section['topic'], "'@主题")
        self.assertEqual(section['body'], "' +2")
        self.assertEqual(section['linked_count_display'], '12+')

    def test_combined_switch_reuses_first_review_screen_and_pins_its_own_summary(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            mock = factory.return_value.__enter__.return_value
            mock.snapshot.return_value = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
            request = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '123',
                       'limit': 1, 'max_swipes': 1, 'save_visible_ai': True}
            report = prepare_app_job(request, folder, 'fake-adb')(Event(), lambda _: None)
            mock.snapshot.assert_called_once()
            mock.run.assert_not_called()
            captured = report['first_screen_ai']
            self.assertEqual(captured['status'], 'saved')
            self.assertEqual(captured['summary_status'], 'partial')
            archive = Path(folder) / 'ai' / captured['source_file']
            self.assertTrue(archive.is_file())
            self.assertEqual(archive.with_suffix('.xml').read_bytes(),
                             (FIXTURES / 'hotel-comments.xml').read_bytes())

            newer = Mock(**{'snapshot.return_value': (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')})
            capture_ai(newer, 'hotel', NAME, '123', folder, stop=Event(), include_gallery=False)
            with open_hotel_review_bundle(folder, {'status': 'finished', 'result': report}) as stream:
                with zipfile.ZipFile(stream) as saved:
                    ai = json.loads(saved.read('ai-summary.json'))
                    self.assertEqual(ai['source_file'], archive.name)
                    self.assertEqual(len(ai['sections']), 1)
                    table = saved.read('ai-sections.csv')
                    rows = list(csv.DictReader(io.StringIO(table.decode('utf-8-sig'))))
                    self.assertEqual(rows[-1]['body'], ai['sections'][0]['body'])
                    self.assertEqual(rows[-1]['same_review_run'], 'yes')
                    self.assertEqual(rows[-1]['expanded_boundary_visible'], 'no')
            with open_mobile_review_research(folder, report['run_id']) as stream, zipfile.ZipFile(stream) as research:
                manifest = json.loads(research.read('manifest.json'))
                self.assertEqual(manifest['ai_summary']['status'], 'included')
                self.assertTrue(manifest['ai_summary']['same_review_run'])
                self.assertEqual(json.loads(research.read('ai-summary.json')), ai)
                self.assertEqual(research.read('ai-sections.csv'), table)
                topics = manifest['sampling_context']['hotel_topics']
                self.assertEqual([row['label'] for row in topics], ['适合带娃', '早餐很棒', '提供接送', '温泉舒适'])
                self.assertEqual(topics[1]['display_count'], '636')
                overview = csv.DictReader(io.StringIO(research.read('review-overview.csv').decode('utf-8-sig')))
                values = {(row['metric'], row['label']): row['display_value'] for row in overview}
                self.assertEqual(values['topic', '早餐很棒'], '636')
                self.assertEqual(values['score', '设施'], '4.6')
                self.assertEqual(manifest['ai_summary']['table']['rows'], len(rows))
            archive.unlink()
            with self.assertRaises(LookupError):
                open_hotel_review_bundle(folder, {'status': 'finished', 'result': report})
            with open_mobile_review_research(folder, report['run_id']) as stream, zipfile.ZipFile(stream) as research:
                manifest = json.loads(research.read('manifest.json'))
                self.assertEqual(manifest['ai_summary']['status'], 'unavailable')
                self.assertEqual(set(research.namelist()), {'manifest.json', 'reviews.csv', 'review-overview.csv'})

    def test_missing_summary_keeps_review_sample_but_does_not_substitute_history(self):
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            mock = factory.return_value.__enter__.return_value
            mock.snapshot.return_value = (FIXTURES / 'hotel-comments2.xml').read_text('utf-8')
            request = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '123',
                       'limit': 1, 'max_swipes': 1, 'save_visible_ai': True}
            report = prepare_app_job(request, folder, 'fake-adb')(Event(), lambda _: None)
            self.assertEqual(report['sample_csv_count'], 1)
            self.assertEqual(report['first_screen_ai']['status'], 'not_visible')
            older = Mock(**{'snapshot.return_value': (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')})
            capture_ai(older, 'hotel', NAME, '123', folder, stop=Event(), include_gallery=False)
            with self.assertRaises(LookupError):
                open_hotel_review_bundle(folder, {'status': 'finished', 'result': report})

    def test_combined_expansion_saves_all_visible_sections_and_continues_reviewing(self):
        preview = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
        expanded = (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')
        second = (FIXTURES / 'hotel-comments2.xml').read_text('utf-8')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = [preview, preview, expanded, preview, second]
            stop = Mock()
            stop.is_set.return_value = stop.wait.return_value = False
            request = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '123',
                       'limit': 2, 'max_swipes': 1, 'save_visible_ai': True, 'expand_first_ai': True}
            result = prepare_app_job(request, folder, 'fake-adb')(stop, Mock())
            self.assertEqual(result['sample_csv_count'], 2)
            captured = result['first_screen_ai']
            self.assertEqual(captured['review_return'], 'confirmed')
            self.assertEqual(captured['summary_status'], 'expanded_visible')
            self.assertEqual(captured['section_count'], 3)
            self.assertEqual([action.args[2] for action in device.run.call_args_list], ['tap', 'tap', 'swipe'])
            with open_hotel_review_bundle(folder, {'status': 'finished', 'result': result}) as stream:
                with zipfile.ZipFile(stream) as saved:
                    sample = list(csv.DictReader(io.StringIO(saved.read('review-sample.csv').decode('utf-8-sig'))))
                    self.assertEqual(len(sample), 2)
                    replies = [row for row in sample if row['hotel_reply']]
                    self.assertEqual(len(replies), 1)
                    self.assertTrue(replies[0]['content'].startswith('房间干净整洁'))
                    self.assertTrue(replies[0]['hotel_reply'].startswith('尊敬的宾客'))
                    summary = json.loads(saved.read('ai-summary.json'))
                    self.assertEqual([item['topic'] for item in summary['sections']],
                                     ['设施与活动', '卫生与环境', '客人建议'])
                    self.assertEqual([item['stage'] for item in summary['display_count_observations']],
                                     ['preview', 'expanded'])
                    table = saved.read('ai-counts.csv')
                    counts = list(csv.DictReader(io.StringIO(table.decode('utf-8-sig'))))
                    self.assertEqual([(row['stage'], row['display_count']) for row in counts
                                      if row['label'] == '设施与活动'], [('preview', '3364'), ('expanded', '3372')])
                    self.assertIn(('review_filter', '全部', '5722'),
                                  [(row['type'], row['label'], row['display_count']) for row in counts])
                    self.assertEqual(len(set(row['ui_sha256'] for row in counts)), 2)
                    ratings = [row for row in counts if row['type'] == 'rating']
                    self.assertEqual(len(ratings), 8)
                    self.assertEqual([(row['stage'], row['score_text']) for row in ratings
                                      if row['label'] == '设施'], [('preview', '4.6'), ('expanded', '4.6')])
                    self.assertTrue(all(not row['display_count'] for row in ratings))
                    info = json.loads(saved.read('manifest.json'))['ai_summary']['table']['counts']
                    self.assertEqual(info['rows'], len(counts))
            with open_mobile_review_research(folder, result['run_id']) as body, zipfile.ZipFile(body) as saved:
                self.assertEqual(saved.read('ai-counts.csv'), table)

    def test_expansion_keeps_summary_and_first_reviews_when_return_unverified(self):
        preview = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
        expanded = (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')
        second = (FIXTURES / 'hotel-comments2.xml').read_text('utf-8')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = [preview, preview, expanded, second]
            stop = Mock()
            stop.is_set.return_value = stop.wait.return_value = False
            request = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '123',
                       'limit': 2, 'max_swipes': 1, 'save_visible_ai': True, 'expand_first_ai': True}
            result = prepare_app_job(request, folder, 'fake-adb')(stop, Mock())
            self.assertEqual(result['sample_csv_count'], 1)
            self.assertEqual(result['reason'], 'ai_review_return_unverified')
            self.assertEqual(result['first_screen_ai']['section_count'], 3)
            self.assertEqual([action.args[2] for action in device.run.call_args_list], ['tap', 'tap'])

    def test_changed_first_screen_keeps_initial_data_and_never_taps(self):
        preview = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
        other_screen = (FIXTURES / 'hotel-comments2.xml').read_text('utf-8')
        with TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            adb = factory.return_value.__enter__.return_value
            adb.snapshot.side_effect = [preview, other_screen]
            request = {'mode': 'app_reviews', 'kind': 'hotel', 'name': NAME, 'resource_id': '123',
                       'limit': 2, 'max_swipes': 1, 'save_visible_ai': True, 'expand_first_ai': True}
            result = prepare_app_job(request, folder, 'fake-adb')(Event(), Mock())
            self.assertEqual(result['reason'], 'ai_review_return_unverified')
            self.assertEqual(result['sample_csv_count'], 1)
            self.assertEqual(result['first_screen_ai']['expansion_status'], 'review_context_changed')
            self.assertEqual(result['first_screen_ai']['summary_status'], 'partial')
            adb.run.assert_not_called()

    def setup_run(self, folder):
        page = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
        device = Mock(**{'snapshot.return_value': page})
        result = collect(device, 'hotel', NAME, folder, limit=1, max_swipes=0, object_id='123')
        return {'status': 'finished', 'result': result}

    def test_bundle_uses_only_the_same_declared_name_and_id_and_leaves_out_raw_evidence(self):
        with TemporaryDirectory() as folder:
            snapshot = self.setup_run(folder)
            ai = Mock(**{'snapshot.return_value': (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')})
            capture_ai(ai, 'hotel', NAME, '00123', folder, stop=Event(), include_gallery=False)
            capture_ai(ai, 'hotel', '同号不同名', '123', folder, stop=Event(), include_gallery=False)
            capture_ai(ai, 'hotel', NAME, '456', folder, stop=Event(), include_gallery=False)
            with open_hotel_review_bundle(folder, snapshot) as body, zipfile.ZipFile(body) as saved:
                self.assertEqual(set(saved.namelist()), {'manifest.json', 'ai-summary.json', 'ai-sections.csv', 'ai-counts.csv', 'review-sample.csv'})
                manifest = json.loads(saved.read('manifest.json'))
                summary = json.loads(saved.read('ai-summary.json'))
                rows = list(csv.DictReader(io.StringIO(saved.read('review-sample.csv').decode('utf-8-sig'))))
                self.assertEqual((summary['name'], summary['resource_id']), (NAME, 123))
                self.assertTrue(summary['sections'])
                self.assertNotIn('header_texts', summary)
                self.assertNotIn('evidence', summary)
                self.assertEqual(len(rows), manifest['review_sample']['row_count'])
                self.assertEqual(manifest['identity_verification'], 'operator_declared_id_and_name_only')
                self.assertFalse(manifest['complete'])

    def test_research_bundle_includes_verified_count_observations_without_raw_pages(self):
        before = (FIXTURES / 'hotel-comments.xml').read_text('utf-8')
        after = (FIXTURES / 'hotel-ai-expanded.xml').read_text('utf-8')
        with TemporaryDirectory() as folder:
            snapshot = self.setup_run(folder)
            ai = Mock()
            ai.snapshot.side_effect = [before, after]
            stop = Mock()
            stop.is_set.return_value = stop.wait.return_value = False
            original = capture_ai(ai, 'hotel', NAME, '123', folder, stop, include_gallery=False)
            capture_path = Path(original['evidence']).with_suffix('.json')
            stale = json.loads(capture_path.read_text('utf-8'))
            stale['sections'][0]['linked_count'] = '999'
            stale['expanded_boundary_visible'] = False
            capture_path.write_text(json.dumps(stale, ensure_ascii=False), 'utf-8')

            with open_hotel_review_bundle(folder, snapshot) as body, zipfile.ZipFile(body) as saved:
                self.assertEqual(set(saved.namelist()), {'manifest.json', 'ai-summary.json', 'ai-sections.csv', 'ai-counts.csv', 'review-sample.csv'})
                summary = json.loads(saved.read('ai-summary.json'))
                self.assertEqual(summary['display_count_observations'], original['display_count_observations'])

                self.assertEqual(summary['topic_count_changes'], original['topic_count_changes'])
                self.assertEqual(summary['sections'][0]['linked_count'], '3372')
                self.assertTrue(summary['expanded_boundary_visible'])
                rows = csv.DictReader(io.StringIO(saved.read('ai-sections.csv').decode('utf-8-sig')))
                sections = [row for row in rows if row['type'] == 'section']
                self.assertEqual([row['topic'] for row in sections], ['设施与活动', '卫生与环境', '客人建议'])
                self.assertEqual(sections[0]['linked_count_display'], '3372')
                self.assertEqual(sections[0]['same_review_run'], 'no')
                self.assertEqual(sections[0]['expanded_boundary_visible'], 'yes')
                self.assertNotIn('header_texts', summary)

    def test_no_current_sample_or_no_matching_summary_is_an_explicit_failure(self):
        with TemporaryDirectory() as folder:
            run = self.setup_run(folder)
            with self.assertRaisesRegex(LookupError, '同名'):
                open_hotel_review_bundle(folder, run)
            run['status'] = 'running'
            with self.assertRaises(ValueError):
                open_hotel_review_bundle(folder, run)
