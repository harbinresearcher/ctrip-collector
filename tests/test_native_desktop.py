import csv
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from core import parse_reviews
from desktop import Desktop
from mobile_scoped_store import MobileScopedStore
import app


class NativeDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['desktop-test', '-platform', 'offscreen'])

    def test_no_arguments_launches_native_window(self):
        with patch.object(sys, 'argv', ['app.py']), patch('desktop.launch') as launch:
            app.main()
            launch.assert_called_once()

    def test_native_replay_and_pending(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            run = '20261019T041653-614150'
            source = Path('raw') / run / '00000.xml'
            (folder / source).parent.mkdir(parents=True)
            xml = (Path(__file__).parent / 'fixtures' / 'hotel-comments2.xml').read_text('utf8')
            (folder / source).write_text(xml, 'utf8')
            db = MobileScopedStore(folder, 'hotel', '123')
            try:
                db.start_run(run, '酒店')
                db.save('酒店', parse_reviews(xml, 'hotel'), str(source), observed_keys={}, run_id=run)
                db.finish_run(run, 'target_reached')
            finally:
                db.close()
            window = Desktop(folder, 'adb')
            try:
                self.assertEqual([v.text() for v in window.metrics], ['1','0','1'])
                window.search.setText('不存在的对象')
                window.search_data()
                self.assertEqual(window.grid.rowCount(), 0)
                window.search.setText('酒店')
                window.search_data()
                self.assertEqual(window.grid.rowCount(), 1)
                window.search.clear()
                window.source.setCurrentIndex(window.source.findData('pending'))
                self.assertEqual(window.grid.rowCount(), 1)
                window.backfill.click()
                self.assertEqual(window.request()['resource_id'], '123')
                self.assertTrue(window.request()['reuse_expansions'])
                window.mode.setCurrentIndex(window.mode.findData('app_review_replay'))
                window.start.click()
                window.manager.worker.join(10)
                window.poll()
                state = window.manager.snapshot()
                self.assertEqual(state['status'], 'finished', state['error'])
                self.assertEqual(state['result']['matched_reviews'], 1)
                self.assertEqual(window.history.rowCount(), 1)
                with Path(state['result']['csv']).open(encoding='utf-8-sig', newline='') as stream:
                    item, = csv.DictReader(stream)
                self.assertEqual(item['object_id'], '123')
            finally:
                window.manager.close()
                window.deleteLater()

    def test_sidebar_breakpoints_and_drawer(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.show()
                for width, rail in ((1240,240), (960,64), (720,0), (560,0), (1280,240)):
                    window.resize(width, 720)
                    self.app.processEvents()
                    self.assertEqual(window.sidebar.width() if window.sidebar.isVisible() else 0, rail)
                    self.assertEqual(window.viewport.horizontalScrollBar().maximum(), 0)
                    if not rail:
                        window.toggle.click()
                        self.assertTrue(window.sidebar.isVisible())
                        window.scrim.click()
                        self.assertFalse(window.sidebar.isVisible())
            finally:
                window.manager.close()
                window.deleteLater()
