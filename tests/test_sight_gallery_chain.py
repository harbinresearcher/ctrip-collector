import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from test_sight_photo_gallery import GRID, NAME, PREVIEW, frame, viewer
from sight_photo_gallery import read_viewer
from workbench_jobs import make_job


class FastStop(Event):
    def wait(self, timeout=None):
        return self.is_set()


class SightGalleryChainTests(unittest.TestCase):
    def test_manual_verification_over_an_otherwise_matching_viewer_blocks_turning_the_page(self):
        photo = viewer(1, 2)
        prompt = '<node package="ctrip.android.view" text="请完成验证" bounds="[25,45][320,620]"/>'
        with self.assertRaisesRegex(ValueError, '登录或验证'):
            read_viewer(photo.replace('</hierarchy>', prompt + '</hierarchy>'), 2)

    def run_chain(self, output, *, changed=False, interrupt=False):
        preview = PREVIEW.replace('共896张', '共2张')
        one, two = viewer(1, 2), viewer(2, 2)
        colors = [frame(), frame(), frame('green' if changed else 'red'), frame('green' if changed else 'red')]
        if not changed:
            colors.extend([frame('green'), frame('green')])
        with (patch('workbench_jobs.Adb') as adb,
              patch('sight_gallery_chain.SEGMENT_PAGES', 1),
              patch('sight_photo_gallery.read_gallery_screenshot', side_effect=colors)):
            device = adb.return_value.__enter__.return_value
            device.snapshot.side_effect = [preview, GRID, one, one, one, one, two, two]
            if interrupt:
                device.run.side_effect = [None, None, KeyboardInterrupt()]
            request = {'mode': 'sight_gallery', 'name': NAME, 'sight_gallery_to_end': True}
            result = make_job(request, output, 'test-adb')(FastStop(), lambda _: None)
        return result, [item.args[2] for item in device.run.call_args_list]

    def test_rolls_over_without_reopening_gallery_and_records_both_archives(self):
        with TemporaryDirectory() as output:
            result, commands = self.run_chain(output)
            self.assertEqual(result['source_method'], 'android_sight_photo_gallery_chain')
            self.assertEqual(result['reason'], 'gallery_end_reached')
            self.assertFalse(result['complete'])
            self.assertEqual((result['first_page'], result['last_page'], result['page_count']), (1, 2, 2))
            self.assertEqual(commands, ['tap', 'tap', 'swipe'])
            first, last = result['segments']
            self.assertEqual((first['first_page'], last['first_page']), (1, 2))
            self.assertEqual(last['previous_run_id'], first['run_id'])
            with ZipFile(Path(output) / last['archive']) as final:
                self.assertEqual(json.loads(final.read('manifest.json'))['previous_run_id'], first['run_id'])
            self.assertEqual(json.loads(Path(result['file']).read_text('utf-8')), result)

    def test_rollover_with_changed_anchor_keeps_published_segment(self):
        with TemporaryDirectory() as output:
            result, commands = self.run_chain(output, changed=True)
            self.assertEqual(result['reason'], 'continuation_unverified')
            self.assertEqual(result['page_count'], 1)
            self.assertEqual(len(result['segments']), 1)
            self.assertEqual(commands, ['tap', 'tap'])
            self.assertEqual(len(list(Path(output).glob('*.zip'))), 1)
            self.assertEqual(json.loads(Path(result['file']).read_text('utf-8')), result)

    def test_process_exit_at_rollover_leaves_previous_archive_in_the_saved_chain(self):
        from sight_gallery_chain import list_gallery_chains, open_saved_gallery, read_gallery_chain

        with TemporaryDirectory() as output:
            with self.assertRaises(KeyboardInterrupt):
                self.run_chain(output, interrupt=True)
            choice, = list_gallery_chains(Path(output))
            saved = read_gallery_chain(output, choice['chain_id'])
            self.assertEqual(saved['reason'], 'interrupted')
            self.assertEqual((saved['first_page'], saved['last_page'], saved['page_count']), (1, 1, 1))
            self.assertFalse(saved['reached_display_end'])
            stream, filename = open_saved_gallery(output, saved['segments'][0]['run_id'])
            with stream, ZipFile(stream) as archive:
                self.assertEqual(filename, saved['segments'][0]['archive'])
                self.assertEqual(json.loads(archive.read('manifest.json'))['first_page'], 1)
