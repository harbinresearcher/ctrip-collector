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

    def check_report_csv(self, window, result, folder):
        target = Path(folder) / 'export.csv'
        window.show_report(result)
        window.navigate(4)
        self.assertTrue(window.export_report.isVisible())
        with patch('desktop.QFileDialog.getSaveFileName', return_value=(str(target), 'CSV')):
            window.export_report.click()
        with target.open(encoding='utf-8-sig', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(rows)
        self.assertNotIn(str(folder), target.read_text('utf-8-sig'))
        target.unlink()
        window.show_report(None)
        self.assertFalse(window.export_report.isVisible())
        window.navigate(1)
        return rows

    def test_detail_to_reviews_requires_explicit_id_and_checked_entry(self):
        from threading import Event
        from workbench_jobs import make_job
        fixtures = Path(__file__).parent / 'fixtures'
        detail = (fixtures / 'hotel-detail.xml').read_text('utf8')
        comments = (fixtures / 'hotel-comments.xml').read_text('utf8')
        with TemporaryDirectory() as tmp, patch('workbench_app_jobs.Adb') as adb:
            window = Desktop(tmp, 'adb')
            try:
                window.show()
                window.navigate(4)
                with patch('workbench_jobs.Adb') as catalog:
                    catalog.return_value.__enter__.return_value.snapshot.return_value = detail
                    report = make_job(dict(mode='app_hotel', name='长白山万达锦华度假酒店'), tmp, 'adb')(
                        Event(), lambda _: None)
                window.code.setText('999')
                window.show_report(report)
                self.assertTrue(window.from_detail.isVisible())
                window.from_detail.click()
                self.assertEqual(window.tabs.currentIndex(), 1)
                self.assertEqual(window.code.text(), '')
                self.assertTrue(window.hotel_address.isVisible())
                window.code.setText('431826')
                window.limit.setValue(1)
                req = window.request()
                self.assertEqual(req['hotel_detail_address'], '抚松长白山国际度假区白云路455号')
                device = adb.return_value.__enter__.return_value
                device.snapshot.side_effect = [detail, comments]
                result = make_job(req, tmp, 'adb')(Event(), lambda _: None)
                self.assertEqual(result['hotel_review_entry']['matched_display_count'], 5722)
                self.assertEqual(result['new_count'], 1)
                window.kind.setCurrentIndex(window.kind.findData('shopping'))
                self.assertNotIn('open_hotel_reviews', window.request())
                window.new_task()
                self.assertFalse(window.hotel_address.isVisible())
                self.assertNotIn('open_hotel_reviews', window.request())
            finally:
                window.close()
                window.deleteLater()

    def test_review_progress_distinguishes_run_from_storage_and_filter(self):
        from mobile_review_context import summarize_review_count
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.show()
                window.navigate(4)
                report = dict(kind='hotel', target=500, count=505, new_count=2,
                              reason='target_reached', review_count_check=summarize_review_count(
                                  '全部', True, {'5722'}, 3))
                window.show_report(report)
                text = window.review_progress.text()
                self.assertIn('本次去重 3 条', text)
                self.assertIn('累计目标 500 条已达到', text)
                self.assertIn('相差 5719 条', text)
                self.assertIn('未验证全量', text)
                report.update(target_scope='current_run', reason='stalled_unverified')
                for raw, confirmed in [({'5千+'}, True), ({'5722', '5723'}, True), ({'5722'}, False)]:
                    report['review_count_check'] = summarize_review_count('全部', confirmed, raw, 3)
                    window.show_report(report)
                    text = window.review_progress.text()
                    self.assertIn('距本次目标还差 497 条', text)
                    self.assertNotIn('相差', text)
                    self.assertIn('未继续推进', text)
                report['review_count_check'] = summarize_review_count('全部', True, {'2'}, 3)
                window.show_report(report)
                self.assertIn('超过页面显示数 1 条', window.review_progress.text())
                window.show_report(None)
                self.assertFalse(window.review_progress.isVisible())
                window.navigate(1)
                self.assertIn('累计目标', window.tip.text())
                window.ai.setChecked(True)
                self.assertIn('本次目标', window.tip.text())
            finally:
                window.close()
                window.deleteLater()

    def test_review_exports_and_ai_sections(self):
        import json
        from threading import Event
        from zipfile import ZipFile
        from workbench_jobs import make_job

        with TemporaryDirectory() as tmp, patch('workbench_app_jobs.Adb') as factory:
            folder = Path(tmp)
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = (Path(__file__).parent / 'fixtures' / 'hotel-comments.xml').read_text('utf8')
            request = dict(mode='app_reviews', kind='hotel', name='长白山万达锦华度假酒店', resource_id='123',
                           limit=1, max_swipes=1, save_visible_ai=True)
            result = make_job(request, tmp, 'adb')(Event(), lambda _: None)
            window = Desktop(tmp)
            try:
                window.show()
                window.navigate(4)
                window.show_report(result)
                for action, filename in [(window.review_csv, 'body.csv'), (window.review_zip, 'research.zip')]:
                    self.assertTrue(action.isVisible())
                    with patch('desktop.QFileDialog.getSaveFileName', return_value=(str(folder / filename), '')):
                        action.click()
                        worker = window.review_export
                        self.assertTrue(worker.wait(5000))
                        self.assertIsNone(worker.error)
                        self.app.processEvents()
                with (folder / 'body.csv').open(encoding='utf-8-sig', newline='') as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 1)
                self.assertTrue(rows[0]['content'])
                with ZipFile(folder / 'research.zip') as bundle:
                    self.assertIn('reviews.csv', bundle.namelist())
                    self.assertIn('ai-sections.csv', bundle.namelist())
                    self.assertEqual(json.loads(bundle.read('manifest.json'))['run_id'], result['run_id'])
                existing = folder / 'body.csv'
                before = existing.read_bytes()
                window.show_report(dict(result, run_id='20261122T214455-012abc'))
                with patch('desktop.QFileDialog.getSaveFileName', return_value=(str(existing), '')), \
                        patch('desktop.QMessageBox.warning') as warning:
                    window.review_csv.click()
                    self.assertTrue(window.review_export.wait(5000))
                    self.app.processEvents()
                    warning.assert_called_once()
                    self.assertTrue(window.review_csv.isEnabled())
                self.assertEqual(existing.read_bytes(), before)
                summary = json.loads(next((folder / 'ai').glob('*.json')).read_text('utf8'))
                window.show_report(summary)
                counts_file = folder / 'ai-counts.csv'
                with patch('desktop.QFileDialog.getSaveFileName', return_value=(str(counts_file), '')):
                    window.ai_counts.click()
                with counts_file.open(encoding='utf-8-sig', newline='') as stream:
                    counts = list(csv.DictReader(stream))
                self.assertIn('3364', [row['display_count'] for row in counts])
                ai_rows = self.check_report_csv(window, summary, folder)
                self.assertFalse(window.ai_counts.isVisible())
                self.assertEqual(len(ai_rows), len(summary['lead']) + len(summary['sections']))
                self.assertIn('linked_count_display', ai_rows[0])
                self.assertFalse(window.review_zip.isVisible())
            finally:
                window.close()
                window.deleteLater()

    def test_report_export_follows_history_and_clears(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.show()
                for city in ('上海', '抚松'):
                    result = {'source_method': 'android_city_mustsee_snapshot', 'city': city,
                              'objects': [{'name': city + '景区'}]}
                    window.manager.start(lambda stop, emit: result, mode='app_city', request={'name': city})
                    window.manager.worker.join(5)
                window.refresh()
                window.open_run(1, 0)
                self.assertEqual(window.current_result['city'], '上海')
                target = Path(tmp) / 'history.csv'
                with patch('desktop.QFileDialog.getSaveFileName', return_value=(str(target), 'CSV')):
                    window.export_report.click()
                self.assertIn('上海景区', target.read_text('utf-8-sig'))
                self.assertNotIn('抚松', target.read_text('utf-8-sig'))
                window.open_run(0, 0)
                self.assertEqual(window.current_result['city'], '抚松')
                before = target.read_bytes()
                window.show_report({'source_method': 'android_city_mustsee_snapshot', 'objects': []})
                with patch('desktop.QMessageBox.warning') as warning:
                    window.export_report.click()
                    warning.assert_called_once()
                self.assertEqual(target.read_bytes(), before)
                window.show_report({'source_method': 'unsupported'})
                self.assertFalse(window.export_report.isVisible())
            finally:
                window.close()
                window.deleteLater()

    def test_native_catalog_and_hotel_batch(self):
        from threading import Event
        from workbench_jobs import make_job
        fixtures = Path(__file__).parent / 'fixtures'
        listing = (fixtures / 'hotel-search.xml').read_text('utf8')
        detail = (fixtures / 'hotel-detail.xml').read_text('utf8')
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp, 'adb')
            try:
                window.show()
                window.navigate(1)
                window.mode.setCurrentIndex(window.mode.findData('catalog'))
                window.catalog.setCurrentIndex(window.catalog.findData('app_hotel_list'))
                window.name.setText('抚松(白山)')
                with patch('workbench_jobs.Adb') as factory:
                    factory.return_value.__enter__.return_value.snapshot.return_value = listing
                    result = make_job(window.request(), tmp, 'adb')(Event(), lambda _: None)
                self.check_report_csv(window, result, tmp)
                window.mode.setCurrentIndex(window.mode.findData('app_hotel_batch'))
                window.set_batch_file(Path(result['report_file']))
                window.resize(1320, 900)
                self.app.processEvents()
                window.resize(720, 900)
                self.app.processEvents()
                self.assertEqual(window.viewport.horizontalScrollBar().maximum(), 0)
                self.assertEqual(window.request()['rows'], [])
                window.hotels.item(0).setCheckState(Qt.Checked)
                req = window.request()
                self.assertEqual(req['rows'], [0])
                with patch('app_hotel_batch.Adb') as factory:
                    factory.return_value.__enter__.return_value.snapshot.side_effect = [listing, detail, detail]
                    stop = Event()
                    with patch.object(stop, 'wait', return_value=False):
                        batch = make_job(req, tmp, 'adb')(stop, lambda _: None)
                self.assertEqual(batch['recorded_count'], 1)
                self.check_report_csv(window, batch, tmp)
                from desktop_export import report_csv
                with self.assertRaisesRegex(ValueError, '批次已变化'):
                    report_csv(tmp, dict(batch, items=[]))
                import json
                report = Path(result['report_file'])
                data = json.loads(report.read_text('utf8'))
                data['hotels'].reverse()
                report.write_text(json.dumps(data), encoding='utf8')
                with self.assertRaisesRegex(ValueError, '已变化'):
                    make_job(req, tmp, 'adb')
                with self.assertRaises(ValueError):
                    window.set_batch_file(report.parent.parent / report.name)
                window.set_batch_file(Path(tmp) / f"hotel-detail-batch-{batch['batch_id']}.json")
                self.assertEqual(window.request(), dict(mode='app_hotel_batch', batch_id=batch['batch_id']))
                window.new_task()
                self.assertEqual(window.hotels.count(), 0)
                window.mode.setCurrentIndex(window.mode.findData('catalog'))
                window.catalog.setCurrentIndex(window.catalog.findData('app_restaurant_list'))
                window.name.setText('上海')
                with patch('workbench_jobs.Adb') as factory:
                    factory.return_value.__enter__.return_value.snapshot.return_value = (
                        fixtures / 'restaurant-list.xml').read_text('utf8')
                    result = make_job(window.request(), tmp, 'adb')(Event(), lambda _: None)
                self.assertEqual(result['query']['city'], '上海')
                result['restaurants'][0]['name'] = '=1+1'
                rows = self.check_report_csv(window, result, tmp)
                self.assertEqual(rows[0]['name'], "'=1+1")
                self.assertEqual(len(rows), len(result['restaurants']))
            finally:
                window.close()
                window.deleteLater()

    def test_catalog_detail_and_discovery_routes(self):
        from threading import Event
        from workbench_jobs import make_job
        samples = [
            ('app_city', '抚松', 'app-city-recommendations', 'city_mustsee'),
            ('app_search_products', '云冈石窟', 'app-search-products-yungang', 'search_product'),
            ('app_hotel', '长白山万达锦华度假酒店', 'hotel-detail', 'hotel_detail'),
            ('app_restaurant_detail', 'Mercato by Jean-Georges意大利餐厅', 'app-restaurant-detail', 'restaurant_detail'),
            ('app_shopping_list', '上海', 'app-shopping-list', 'shopping_list'),
            ('app_shopping_detail', '比斯特上海购物村', 'app-shopping-detail', 'shopping_detail'),
        ]
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp, 'adb')
            try:
                window.show()
                window.mode.setCurrentIndex(window.mode.findData('catalog'))
                for mode, name, fixture, method in samples:
                    with self.subTest(mode=mode), patch('workbench_jobs.Adb') as factory:
                        window.catalog.setCurrentIndex(window.catalog.findData(mode))
                        window.name.setText(name)
                        factory.return_value.__enter__.return_value.snapshot.return_value = (
                            Path(__file__).parent / 'fixtures' / (fixture + '.xml')).read_text('utf8')
                        result = make_job(window.request(), tmp, 'adb')(Event(), lambda _: None)
                        self.assertEqual(result['source_method'], 'android_' + method + '_snapshot')
                        self.check_report_csv(window, result, tmp)
                        if mode in ('app_shopping_detail', 'app_restaurant_detail'):
                            window.navigate(4)
                            window.show_report(result)
                            window.from_detail.click()
                            self.assertEqual(window.request()['kind'], mode.split('_')[1])
                            self.assertEqual(window.name.text(), name)
                            self.assertNotIn('open_hotel_reviews', window.request())
                            window.mode.setCurrentIndex(window.mode.findData('catalog'))
            finally:
                window.close()
                window.deleteLater()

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

    def test_settings_survive_reopen_without_reusing_task_overrides(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp, 'auto-adb')
            try:
                window.show()
                window.navigate(5)
                self.assertFalse(hasattr(window, 'account'))
                prefs = window.preferences
                prefs.kind.setCurrentIndex(prefs.kind.findData('shopping'))
                prefs.fields['limit'][0].setValue(860)
                prefs.fields['page_count'][0].setValue(5)
                prefs.fields['advanced'][0].click()
                prefs.fields['images'][0].click()
                prefs.fields['swipes'][0].setValue(45)
                prefs.serial.setText('emulator-5554')
                window.new_task()
                self.assertEqual(window.request()['kind'], 'shopping')
                self.assertEqual(window.request()['max_swipes'], 45)
                self.assertTrue(window.request()['save_review_thumbnails'])
                window.serial.setText('override')
                window.limit.setValue(1)
                window.new_task()
                self.assertEqual(window.serial.text(), 'emulator-5554')
                self.assertEqual(window.limit.value(), 860)
                prefs.geometry.click()
                window.close()
                self.assertFalse(self.settings.contains('geometry'))
                window.deleteLater()
                window = Desktop(tmp, 'auto-adb')
                self.assertEqual(window.request()['limit'], 860)
                self.assertEqual(window.page_count.value(), 5)
                self.assertEqual(window.serial.text(), 'emulator-5554')
                window.preferences.reset()
                window.new_task()
                self.assertEqual(window.request()['limit'], 500)
                self.assertFalse(window.advanced.isChecked())
                self.assertFalse(window.request()['save_review_thumbnails'])
            finally:
                window.close()
                window.deleteLater()

    def test_integrated_titlebar_and_no_hidden_page_overflow(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.resize(1320, 900)
                window.show()
                self.app.processEvents()
                self.assertTrue(window.windowFlags() & Qt.FramelessWindowHint)
                self.assertEqual(window.viewport.verticalScrollBar().maximum(), 0)
                window.titlebar.maximize.click()
                self.app.processEvents()
                self.assertTrue(window.isMaximized())
                self.assertEqual(window.titlebar.maximize.accessibleName(), '还原')
                QTest.mouseDClick(window.titlebar, Qt.LeftButton, pos=QPoint(80, 26))
                self.app.processEvents()
                self.assertFalse(window.isMaximized())
                window.resize(540, 780)
                window.navigate(3)
                self.app.processEvents()
                self.assertEqual(window.history.horizontalScrollBar().maximum(), 0)
                self.assertEqual(window.viewport.horizontalScrollBar().maximum(), 0)
                window.titlebar.close_button.click()
                self.assertFalse(window.isVisible())
            finally:
                window.close()
                window.deleteLater()

    def test_sidebar_soft_selection_and_compact_labels(self):
        with TemporaryDirectory() as tmp:
            window = Desktop(tmp)
            try:
                window.resize(1320, 900)
                window.show()
                self.app.processEvents()
                self.assertTrue(all(not item.toolTip() for item in window.nav))
                QTest.mouseClick(window.nav[4], Qt.LeftButton)
                slide = window.navigation.slide
                slide.setCurrentTime(100)
                mid = window.navigation.position
                self.assertTrue(0 < mid < 4)
                QTest.mouseClick(window.nav[0], Qt.LeftButton)
                self.assertAlmostEqual(window.navigation.position, mid)
                slide.setCurrentTime(slide.duration())
                self.assertEqual(window.navigation.position, 0)
                window.motion.setChecked(True)
                QTest.mouseClick(window.nav[3], Qt.LeftButton)
                self.assertEqual(window.navigation.position, 3)
                self.assertEqual(slide.state().name, 'Stopped')
                window.toggle.click()
                self.assertEqual(window.nav[3].toolTip(), '任务历史')
                self.assertEqual(window.nav[3].text(), '')
                window.nav[5].click()
                self.assertEqual(window.title.text(), '设置')
                self.assertEqual(window.navigation.amount, 0)
                window.motion.setChecked(False)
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
