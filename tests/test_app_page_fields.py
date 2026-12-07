import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from workbench_jobs import make_job


FIXTURES = Path(__file__).parent / 'fixtures'
COMMENTS = (FIXTURES / 'ctrip-comments.xml').read_text('utf-8')
GUIDE = (FIXTURES / 'sight-guide-overview.xml').read_text('utf-8')
NAME = '长白山西景区'
RUN = '20261122T214455-012abc'

COMMENTS_SECOND = (FIXTURES / 'ctrip-comments2.xml').read_text('utf-8')
COMMENTS_THIRD = (FIXTURES / 'ctrip-comments3.xml').read_text('utf-8')


class ImmediateEvent(Event):
    def wait(self, timeout=None):
        return self.is_set()


class AppPageFieldsTests(unittest.TestCase):
    def test_current_screen_extracts_selected_fields_and_writes_a_report(self):
        with TemporaryDirectory() as tmp, patch('workbench_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = COMMENTS
            request = {'mode': 'app_page_fields', 'name': NAME, 'field_labels': ['游玩建议', '营业时间']}
            result = make_job(request, tmp, 'test-adb')(Event(), lambda _: None)
            self.assertEqual(result['input_source'], 'live_android')
            fields = {field['label']: field for field in result['screens'][0]['fields']}
            self.assertTrue(fields['游玩建议']['values'][0].startswith('提前关注天气'))
            self.assertEqual(fields['游玩建议']['status'], 'matched')
            self.assertEqual(fields['营业时间']['status'], 'not_found')
            self.assertNotIn('游玩体验', {field['label'] for field in result['screens'][0]['fields']})
            self.assertEqual(result['matched_screens'], 1)
            self.assertFalse(result['complete'])
            device.snapshot.assert_called_once_with()
            device.run.assert_not_called()
            self.assertEqual(json.loads(Path(result['report_file']).read_text('utf-8')), result)

    def test_saved_run_uses_two_real_layouts_and_keeps_unmatched_pages_out(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            archive = folder / 'raw' / RUN
            archive.mkdir(parents=True)
            (archive / '00000.xml').write_text(COMMENTS, encoding='utf-8')
            (archive / '00001.xml').write_text(GUIDE, encoding='utf-8')
            (archive / '00002.xml').write_text(COMMENTS.replace(NAME, '另一景点', 1), encoding='utf-8')
            request = {'mode': 'app_page_fields', 'name': NAME, 'field_labels': ['游玩建议', '全年'],
                       'field_archive_run': RUN}
            with patch('workbench_jobs.Adb') as factory:
                result = make_job(request, folder)(Event(), lambda _: None)
                factory.assert_not_called()
            self.assertEqual(result['input_source'], 'saved_android_pages')
            self.assertEqual(result['matched_screens'], 2)
            self.assertEqual(result['skipped_screens'], [{'screen': 3, 'reason': 'title_mismatch'}])
            self.assertEqual(result['screens'][1]['fields'][1]['values'], ['07:30-17:00开放（13:30停止入园）'])
            self.assertNotIn('observed_at', result['screens'][1])
            self.assertEqual((archive / '00001.xml').read_text('utf-8'), GUIDE)

    def test_multiple_explicit_values_are_visible_and_foreign_windows_are_ignored(self):
        root = ET.fromstring(COMMENTS)
        node = next(node for node in root.iter('node') if node.get('text') == '天气晴朗')
        node.set('text', '游玩体验：精选二')
        foreign = ET.SubElement(root, 'node', {'package':'other.app'})
        ET.SubElement(foreign, 'node', {'package':'ctrip.android.view', 'text':'游玩体验：伪值',
                                       'bounds':'[100,300][500,400]'})
        with TemporaryDirectory() as tmp, patch('workbench_jobs.Adb') as factory:
            factory.return_value.__enter__.return_value.snapshot.return_value = ET.tostring(root, encoding='unicode')
            request = {'mode':'app_page_fields', 'name': NAME, 'field_labels': ['游玩体验']}
            result = make_job(request, tmp, 'adb')(Event(), lambda _: None)
            field = result['screens'][0]['fields'][0]
            self.assertEqual(field['status'], 'multiple')
            self.assertEqual(len(field['values']), 2)
            self.assertIn('精选二', field['values'])
            self.assertNotIn('伪值', field['values'])

    def scan_live(self, folder, frames, *, pages=3, stop=None):
        stop = ImmediateEvent() if stop is None else stop
        request = {'mode': 'app_page_fields', 'name': NAME,
                   'field_labels': ['游玩建议', '游玩时长', '营业时间'], 'field_max_pages': pages}
        with patch('workbench_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.side_effect = frames
            def run(*args):
                if callable(getattr(stop, 'on_swipe', None)):
                    stop.on_swipe()

            device.run.side_effect = run
            result = make_job(request, folder, 'test-adb')(stop, lambda _: None)
        self.assertEqual(json.loads(Path(result['report_file']).read_text('utf-8')), result)
        return result, device

    def test_live_read_accumulates_fields_across_three_historical_reviews_screens(self):
        with TemporaryDirectory() as folder:
            report, device = self.scan_live(folder, [COMMENTS, COMMENTS_SECOND, COMMENTS_THIRD])
            self.assertEqual(report['matched_screens'], 3)
            self.assertEqual(report['reason'], 'screen_limit')
            self.assertFalse(report['complete'])
            self.assertEqual(report['requested_screens'], 3)
            fields = {row['label']: row for row in report['field_summary']}
            self.assertEqual(fields['游玩建议']['values'][0]['screens'], [1])
            self.assertEqual(fields['游玩时长']['values'], [{'value': '5小时', 'screens': [3]}])
            self.assertEqual(fields['营业时间']['status'], 'not_found')
            self.assertEqual(device.run.call_count, 2)
            self.assertTrue(all(call.args[:3] == ('shell', 'input', 'swipe')
                                for call in device.run.call_args_list))
            self.assertEqual(device.snapshot.call_count, 3)

    def test_no_motion_requires_rereading_but_never_swiping_twice(self):
        with TemporaryDirectory() as folder:
            report, device = self.scan_live(folder, [COMMENTS, COMMENTS, COMMENTS])
            self.assertEqual(report['reason'], 'no_movement')
            self.assertEqual(report['total_screens'], 2)
            self.assertEqual(report['matched_screens'], 1)
            self.assertEqual(report['skipped_screens'], [{'screen': 2, 'reason': 'no_movement'}])
            self.assertEqual(device.run.call_count, 1)
            self.assertEqual(device.snapshot.call_count, 3)

    def test_first_duplicate_can_clear_on_a_second_read_without_another_gesture(self):
        with TemporaryDirectory() as folder:
            report, device = self.scan_live(folder, [COMMENTS, COMMENTS, COMMENTS_SECOND], pages=2)
            self.assertEqual(report['reason'], 'screen_limit')
            self.assertEqual(report['matched_screens'], 2)
            self.assertEqual(device.run.call_count, 1)
            self.assertEqual(device.snapshot.call_count, 3)

    def test_identity_change_or_verification_prompt_preserves_only_the_first_screen(self):
        for frame, reason in (
            (COMMENTS_SECOND.replace(NAME, '另一景点', 1), 'title_mismatch'),
            (COMMENTS_SECOND.replace(NAME, '请完成验证', 1), 'operator_action_required'),
            (COMMENTS_SECOND.replace('[165,201][1125,287]', '[165,251][1125,337]', 1), 'title_mismatch'),
            (RuntimeError('device disconnected'), 'device_unavailable'),
            ('<bad xml', 'unreadable_screen'),
        ):
            with self.subTest(reason=reason), TemporaryDirectory() as folder:
                report, device = self.scan_live(folder, [COMMENTS, frame])
                self.assertEqual(report['reason'], reason)
                self.assertEqual(report['matched_screens'], 1)
                self.assertEqual(report['skipped_screens'], [{'screen': 2, 'reason': reason}])
                self.assertEqual(device.run.call_count, 1)

    def test_unproved_scrolling_and_cancelled_wait_do_not_read_an_extra_screen(self):
        stop = ImmediateEvent()
        def cancel_after_checkpoint():
            checkpoint, = map(lambda path: json.loads(path.read_text('utf-8')),
                              Path(folder).glob('app-page-fields-*.json'))
            self.assertEqual((checkpoint['reason'], checkpoint['matched_screens']), ('in_progress', 1))
            stop.set()

        stop.on_swipe = cancel_after_checkpoint
        for frame, event, reason, gestures in (
            (GUIDE, None, 'no_scroll_target', 0),
            (COMMENTS, stop, 'cancelled', 1),
        ):
            with self.subTest(reason=reason), TemporaryDirectory() as folder:
                report, device = self.scan_live(folder, [frame], stop=event)
                self.assertEqual(report['reason'], reason)
                self.assertEqual(report['matched_screens'], 1)
                self.assertEqual(device.run.call_count, gestures)
                device.snapshot.assert_called_once_with()

    def test_invalid_labels_and_archive_id_rejected_before_io(self):
        with TemporaryDirectory() as tmp:
            request = {'mode':'app_page_fields', 'name': NAME, 'field_labels': ['游玩建议']}
            with self.assertRaisesRegex(ValueError, '标签'):
                make_job(dict(request, field_labels=['游玩建议', ' 游玩建议 ']), tmp, 'adb')
            with self.assertRaisesRegex(ValueError, '编号'):
                make_job(dict(request, field_archive_run='../another'), tmp)
            for pages in (True, 0, 21, 2.5, '3'):
                with self.subTest(pages=pages), self.assertRaisesRegex(ValueError, '屏数'):
                    make_job(dict(request, field_max_pages=pages), tmp, 'adb')
