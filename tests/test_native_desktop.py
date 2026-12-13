import csv
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QPoint, Qt, QSettings
from PySide6.QtTest import QSignalSpy, QTest
from core import parse_reviews
from desktop import Desktop
from mobile_scoped_store import MobileScopedStore
import app


class NativeDesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['desktop-test', '-platform', 'offscreen'])

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.settings = QSettings(str(Path(temporary.name) / 'ui.ini'), QSettings.IniFormat)
        replacement = patch('desktop.QSettings', return_value=self.settings)
        replacement.start()
        self.addCleanup(replacement.stop)

    def test_native_page_archive_and_live_defaults(self):
        with TemporaryDirectory() as tmp:
            run = '20261122T214455-012abc'
            folder = Path(tmp) / 'raw' / run
            folder.mkdir(parents=True)
            for i, name in enumerate(('ctrip-comments.xml', 'sight-guide-overview.xml')):
                (folder / f'{i:05}.xml').write_bytes((Path(__file__).parent / 'fixtures' / name).read_bytes())
            window = Desktop(tmp)
            try:
                window.show()
                window.navigate(1)
                window.mode.setCurrentIndex(window.mode.findData('app_page_fields'))
                window.name.setText('长白山西景区')
                req = window.request()
                self.assertTrue(req['field_capture_text'])
                self.assertEqual(req['field_max_pages'], 1)
                self.assertFalse(req['field_archive_run'])
                window.page_run.setCurrentIndex(window.page_run.findData(run))
                window.page_start.setValue(2)
                with patch('workbench_jobs.Adb') as adb:
                    window.run()
                    window.manager.worker.join(5)
                    window.poll()
                    state = window.manager.snapshot()
                    self.assertEqual(state['status'], 'finished', state['error'])
                    self.assertEqual(state['result']['archive_start_screen'], 2)
                    self.assertGreater(state['result']['visible_text_count'], 0)
                    with Path(state['result']['csv']).open(encoding='utf-8-sig', newline='') as stream:
                        records = list(csv.DictReader(stream))
                    self.assertEqual(len(records), state['result']['visible_text_count'])
                    self.assertEqual(records[0]['screen'], '2')
                    self.assertTrue(records[0]['left'])
                    window.page_format.setCurrentIndex(1)
                    window.labels.setPlainText('游玩建议\n全年')
                    self.assertFalse(window.page_start.isVisible())
                    window.run()
                    window.manager.worker.join(5)
                    window.poll()
                    state = window.manager.snapshot()
                    self.assertEqual(state['status'], 'finished', state['error'])
                    self.assertEqual(state['result']['matched_screens'], 2)
                    self.assertEqual(state['result']['field_labels'], ['游玩建议', '全年'])
                    with Path(state['result']['csv']).open(encoding='utf-8-sig', newline='') as stream:
                        records = list(csv.DictReader(stream))
                    self.assertIn('07:30-17:00开放（13:30停止入园）', [r['value'] for r in records])
                    self.assertIn('not_found', [r['status'] for r in records])
                    adb.assert_not_called()
                window.new_task()
                self.assertEqual(window.mode.currentData(), 'app_reviews')
                self.assertFalse(window.page_run.isVisible())
            finally:
                window.close()
                window.deleteLater()

    def test_interruptible_motion_and_task_phases(self):
        window = Desktop(self.settings.fileName() + '-data')
        try:
            window.show()
            self.app.processEvents()
            QTest.mouseClick(window.nav[1], Qt.LeftButton)
            self.assertTrue(window.tabs.cover.isVisible())
            window.tabs.transition.setCurrentTime(60)
            self.assertTrue(0 < window.tabs.fade.opacity() < 1)
            QTest.mouseClick(window.nav[2], Qt.LeftButton)
            window.tabs.transition.setCurrentTime(240)
            self.assertFalse(window.tabs.cover.isVisible())
            self.assertEqual(window.tabs.currentIndex(), 2)
            changed = QSignalSpy(window.tabs.currentChanged)
            QTest.keyClick(window, Qt.Key_1, Qt.ControlModifier)
            self.assertTrue(changed.count() or changed.wait(1000))
            self.assertEqual(window.tabs.currentIndex(), 0)
            self.assertFalse(window.tabs.cover.isVisible())
            QTest.mouseClick(window.toggle, Qt.LeftButton)
            window.grip.snap.setCurrentTime(60)
            self.assertTrue(64 < window.sidebar.width() < 240)
            QTest.mouseClick(window.toggle, Qt.LeftButton)
            window.grip.snap.setCurrentTime(240)
            self.assertEqual(window.sidebar.width(), 240)
            with patch.object(window.manager, 'snapshot') as snapshot:
                for status, messages, expected in (
                    ('idle', [], 'idle'), ('running', [], 'thinking'),
                    ('running', ['读取点评'], 'running'), ('stopping', [], 'waiting'),
                    ('finished', [], 'finished'), ('error', [], 'error')):
                    snapshot.return_value = dict(status=status, messages=messages)
                    window.poll()
                    window.activity.blend.setCurrentTime(200)
                    self.assertEqual(window.activity.state, expected)
                    self.assertEqual(window.activity.breath.state().name == 'Running',
                                     expected in ('thinking', 'running', 'waiting'))
            window.activity.change('running')
            window.navigate(5)
            window.motion.setChecked(True)
            self.assertFalse(window.tabs.cover.isVisible())
            self.assertEqual(window.activity.breath.state().name, 'Stopped')
            self.assertEqual(window.activity.bars, window.activity.shapes['running'])
            window.motion.setChecked(False)
        finally:
            window.close()
            window.deleteLater()

    def test_dark_mode_grip_and_motion_preference(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.resize(1280, 840)
                window.show()
                self.app.processEvents()
                for i in range(5):
                    window.navigate(i)
                    for option in (window.paper, window.dark, window.motion):
                        self.assertFalse(option.isVisible())
                window.nav[5].click()
                for option in (window.paper, window.dark, window.motion):
                    self.assertTrue(option.isVisible())
                window.navigate(0)
                self.assertTrue(window.paper.isChecked())
                self.assertTrue(window.moth.isVisible())
                self.assertIn('#f0eee6',window.styleSheet())
                window.paper.click()
                self.assertIn('#d4a088',window.styleSheet())
                self.assertTrue(window.moth.isHidden())
                window.paper.click()
                self.assertFalse(window.create_action.shadow.isEnabled())
                light = window.title.font().weight()
                window.dark.click()
                self.app.processEvents()
                self.assertLess(window.title.font().weight(), light)
                for dx, expected in ((-154,64),(155,240)):
                    QTest.mousePress(window.grip, Qt.LeftButton, pos=QPoint(4,320))
                    QTest.mouseMove(window.grip, QPoint(dx+4,320))
                    QTest.mouseRelease(window.grip, Qt.LeftButton, pos=QPoint(4,320))
                    window.grip.snap.setCurrentTime(240)
                    self.app.processEvents()
                    self.assertEqual(window.sidebar.width(), expected)
                window.navigate(1)
                window.motion.click()
                window.advanced.click()
                self.app.processEvents()
                self.assertGreater(window.extra.height(),0)
                window.advanced.click()
                self.app.processEvents()
                self.assertEqual(window.extra.height(),0)
                window.ink.show_message('读取中 123')
                self.assertGreater(window.ink.time,115)
                self.assertEqual(window.ink.animation.currentTime(),0)
                window.copy.source = lambda: '复制测试'
                with patch('desktop_effects.QApplication.clipboard') as clipboard:
                    window.copy.copy_text()
                    clipboard.return_value.setText.assert_called_once_with('复制测试')
                self.assertEqual(window.copy.reset.interval(),2500)
                window.copy.clear_tick()
                self.assertEqual(window.copy.text(),'复制正文')
            finally:
                window.dark.setChecked(False)
                window.motion.setChecked(False)
                window.close()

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
