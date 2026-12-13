import csv
import logging
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import Mock, patch

from workbench_app_jobs import prepare_app_job

from core import parse_reviews
from runner import collect
from workbench_preview import read_scoped_mobile_preview

logger = logging.getLogger(__name__)
FIXTURE = Path(__file__).parent / 'fixtures' / 'hotel-comments2.xml'


def pages():
    collapsed = FIXTURE.read_text('utf-8')
    body = parse_reviews(collapsed, 'hotel')[0]['content']
    root = ET.fromstring(collapsed)
    parents = {child: parent for parent in root.iter() for child in parent}
    node = next(node for node in root.iter('node') if node.get('text') == body)
    control = next(node for node in parents[node].iter('node') if node.get('text') == '展开')
    control.set('text', '收起')
    fuller = body + '。这是展开后新增的内容。'
    node.set('text', fuller)
    return collapsed, ET.tostring(root, encoding='unicode'), fuller


class MobileExpansionTests(unittest.TestCase):
    def test_workbench_backfill_revisits_target_and_skips_saved_body(self):
        before, expanded, _ = pages()
        request = dict(mode='app_reviews', kind='hotel', name='测试酒店', resource_id='123',
                       limit=1, max_swipes=1, expand_reviews=True, reuse_expansions=True)
        stop = Mock(is_set=lambda: False, wait=lambda _: False)
        with tempfile.TemporaryDirectory() as folder, patch('workbench_app_jobs.Adb') as factory:
            device = factory.return_value.__enter__.return_value
            device.snapshot.return_value = before
            collect(device, 'hotel', '测试酒店', folder, limit=1, max_swipes=0, object_id='123', stop=stop)
            device.snapshot.side_effect = [before, before, expanded]
            result = prepare_app_job(request, folder, 'fake-adb')(stop, Mock())
            self.assertEqual(result['review_expansion']['accepted'], 1)
            self.assertEqual(result['read_unique'], 1)
            device.reset_mock()
            device.snapshot.side_effect = [before]
            again = prepare_app_job(request, folder, 'fake-adb')(stop, Mock())
            self.assertEqual(again['review_expansion']['reused'], 1)
            self.assertEqual(again['review_expansion']['attempted'], 0)
            device.run.assert_not_called()
            self.assertEqual(device.snapshot.call_count, 1)
            for invalid in (dict(reuse_expansions='yes'), dict(expand_reviews=False)):
                with self.assertRaises(ValueError):
                    prepare_app_job({**request, **invalid}, folder, 'fake-adb')

    def test_unavailable_hotel_control_cannot_be_tapped(self):
        before, _, _ = pages()
        for attr, value in [('enabled', 'false'), ('visible-to-user', 'false'), ('bounds', '[1,1][50,50]')]:
            with self.subTest(attr=attr), tempfile.TemporaryDirectory() as folder:
                root = ET.fromstring(before)
                parents = {child: node for node in root.iter() for child in node}
                control = [n for n in root.iter('node') if n.get('text') == '展开'][-1]
                target = control if attr == 'bounds' else parents[control]
                target.set(attr, value)
                device = Mock()
                changed = ET.tostring(root, encoding='unicode')
                self.assertNotIn('body_control', parse_reviews(changed, 'hotel', locate_expansion=True)[0])
                # The original screen was actionable, but the pre-tap refresh no longer is.
                device.snapshot.side_effect = [before, changed]
                collect(device, 'hotel', '酒店', folder, limit=1, max_swipes=0, object_id='123',
                        expand_reviews=True, stop=Mock(is_set=lambda: False, wait=lambda _: False))
                device.run.assert_not_called()

    def test_body_expands_while_reply_remains_folded(self):
        before = FIXTURE.with_name('hotel-review-media-two-columns.xml').read_text('utf-8')
        card, = parse_reviews(before, 'hotel', locate_expansion=True)
        root = ET.fromstring(before)
        body = next(n for n in root.iter() if n.get('text') == card['content'])
        longer = card['content'] + '补充展示的一段点评正文。'
        body.set('text', longer)
        parents = {child: node for node in root.iter() for child in node}
        next(n for n in parents[body].iter() if n.get('text') == '展开').set('text', '收起')
        after = ET.tostring(root, encoding='unicode')
        with tempfile.TemporaryDirectory() as folder:
            device = Mock()
            device.snapshot.side_effect = [before, before, after]
            report = collect(device, 'hotel', '酒店', folder, limit=1, max_swipes=0, object_id='123',
                             expand_reviews=True, stop=Mock(is_set=lambda: False, wait=lambda _: False))
            self.assertEqual(report['review_expansion']['accepted'], 1)
            device.run.assert_called_once_with('shell', 'input', 'tap', '1246', '1565')
            item, = read_scoped_mobile_preview(folder)['items']
            self.assertEqual(item['content'], longer)
            self.assertEqual(item['card_fields']['hotel_reply'], '谢谢体验反馈。')


    def test_hotel_reply_only_is_not_a_collapsed_review(self):
        footer = FIXTURE.with_name('hotel-review-media-footer.xml').read_text('utf-8')
        both = FIXTURE.with_name('hotel-review-media-two-columns.xml').read_text('utf-8')
        for locate in (False, True):
            reply_only, body_only = parse_reviews(footer, 'hotel', locate_expansion=locate)
            self.assertFalse(reply_only['has_expand'])
            self.assertNotIn('body_control', reply_only)
            self.assertIn('hotel_reply', reply_only['card_fields'])
            self.assertTrue(body_only['has_expand'])
            double, = parse_reviews(both, 'hotel', locate_expansion=locate)
            self.assertTrue(double['has_expand'])
            self.assertEqual('body_control' in double, locate)


    def test_reply_only_export_preserves_reply_without_marking_user_text_folded(self):
        xml = FIXTURE.with_name('hotel-review-media-footer.xml').read_text('utf-8')
        with tempfile.TemporaryDirectory() as folder:
            device = Mock()
            device.snapshot.return_value = xml
            result = collect(device, 'hotel', '酒店', folder, limit=2, max_swipes=0, object_id='123')
            with Path(result['sample_csv']).open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual([row['has_expand'] for row in rows], ['0', '1'])
            self.assertEqual(rows[0]['hotel_reply'], '谢谢体验反馈。')
            preview = read_scoped_mobile_preview(folder)['items']
            self.assertFalse(next(row for row in preview if row['content'] == rows[0]['content'])['has_expand'])

    def test_refresh_preserves_first_flag_and_exports_latest_body_control(self):
        from mobile_scoped_store import MobileScopedStore
        xml = FIXTURE.with_name('hotel-review-media-footer.xml').read_text('utf-8')
        row = parse_reviews(xml, 'hotel')[0]
        with tempfile.TemporaryDirectory() as folder:
            store = MobileScopedStore(folder, 'hotel', '123')
            try:
                store.save('酒店', [dict(row, has_expand=True)], 'old.xml')
                self.assertEqual(store.save('酒店', [row], 'new.xml'), 0)
                with store.export().open(encoding='utf-8-sig', newline='') as stream:
                    saved, = csv.DictReader(stream)
                self.assertEqual(saved['has_expand'], '1')
                self.assertEqual(saved['latest_has_expand'], '0')
                item, = read_scoped_mobile_preview(folder)['items']
                self.assertTrue(item['has_expand'])
                self.assertEqual(item['card_fields']['latest_has_expand'], 0)
                self.assertEqual(item['card_fields']['hotel_reply'], '谢谢体验反馈。')
            finally:
                store.close()

    def test_existing_target_can_refresh_and_expand_without_adding_duplicate(self):
        logger.info('开始验证已达标的手机点评重新读取')
        before, after, content = pages()
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.return_value = before
            first = collect(adb, 'hotel', '酒店', folder, limit=1, max_swipes=0, object_id='123')
            self.assertEqual(first['count'], 1)
            adb.reset_mock()
            adb.snapshot.side_effect = [before, before, after]
            result = collect(adb, 'hotel', '酒店', folder, limit=1, max_swipes=0,
                             object_id='123', expand_reviews=True, refresh=True,
                             stop=Mock(is_set=lambda: False, wait=lambda _: False))
            self.assertEqual((result['count'], result['new_count'], result['read_unique']), (1, 0, 1))
            self.assertEqual(result['target_scope'], 'current_run')
            self.assertEqual(result['reason'], 'target_reached')
            self.assertEqual(result['review_expansion']['accepted'], 1)
            self.assertEqual(read_scoped_mobile_preview(folder)['items'][0]['content'], content)
        logger.info('已达标的手机点评重新读取验证完成')

    def test_reply_control_and_cancellation_do_not_tap(self):
        logger.info('开始仅回复展开及取消验证')
        before, _, _ = pages()
        root = ET.fromstring(before)
        parents = {child: parent for parent in root.iter() for child in parent}
        body = parse_reviews(before, 'hotel')[0]['content']
        body_node = next(node for node in root.iter('node') if node.get('text') == body)
        controls = next(node for node in parents[body_node] if any(child.get('text') == '展开' for child in node))
        parents[body_node].remove(controls)
        reply = ET.SubElement(parents[parents[body_node]], 'node', {'package': 'ctrip.android.view'})
        ET.SubElement(reply, 'node', {'package': 'ctrip.android.view', 'text': '酒店回复：测试内容'})
        reply.append(controls)
        reply_only = ET.tostring(root, encoding='unicode')
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.return_value = reply_only
            report = collect(adb, 'hotel', '测试酒店', folder, max_swipes=0, object_id='123', expand_reviews=True)
            self.assertEqual(report['review_expansion']['attempted'], 0)
            adb.run.assert_not_called()
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.return_value = before
            is_set = iter((False, True, True))
            report = collect(adb, 'hotel', '测试酒店', folder, max_swipes=0, object_id='123', expand_reviews=True,
                             stop=Mock(is_set=lambda: next(is_set), wait=lambda _: False))
            self.assertEqual(report['reason'], 'stopped_by_user')
            self.assertEqual(report['count'], 1)
            adb.run.assert_not_called()
        logger.info('仅回复展开及取消验证完成')

    def test_expansion_keeps_identity_and_deduplicates_subsequent_screen(self):
        logger.info('开始长评补采与后续同卡去重测试')
        before, after, content = pages()
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.side_effect = [before, before, after, after]
            report = collect(adb, 'hotel', '样本酒店', folder, limit=2, max_swipes=1,
                             stop=Mock(is_set=lambda: False, wait=lambda _: False),
                             object_id='123', expand_reviews=True, refresh=True)
            self.assertEqual(report['count'], 1)
            self.assertEqual(report['read_unique'], 1)
            self.assertEqual(report['reason'], 'screen_budget_reached')
            self.assertEqual(report['review_expansion']['accepted'], 1)
            self.assertEqual([call.args[2] for call in adb.run.call_args_list], ['tap', 'swipe'])
            self.assertEqual(adb.run.call_args_list[0].args[3:], ('1246', '2567'))
            with Path(report['csv']).open(encoding='utf-8-sig', newline='') as stream:
                exported = next(csv.DictReader(stream))
            self.assertEqual(exported['expanded_content'], content)
            self.assertEqual(read_scoped_mobile_preview(folder)['items'][0]['content'], content)
        logger.info('长评补采与后续同卡去重测试完成')

    def test_changed_card_never_receives_expanded_text(self):
        logger.info('开始补采卡片变化测试')
        before, after, _ = pages()
        author = parse_reviews(before, 'hotel')[0]['author']
        changed = after.replace(author, '不同作者')
        with tempfile.TemporaryDirectory() as folder:
            adb = Mock()
            adb.snapshot.side_effect = [before, before, changed]
            report = collect(adb, 'hotel', '样本酒店', folder, max_swipes=0,
                             stop=Mock(is_set=lambda: False, wait=lambda _: False),
                             object_id='123', expand_reviews=True)
            self.assertEqual(report['count'], 1)
            self.assertEqual(report['review_expansion']['accepted'], 0)
            self.assertEqual(report['review_expansion']['unverified'], 1)
            self.assertNotIn('这是展开后新增的内容', read_scoped_mobile_preview(folder)['items'][0]['content'])
        logger.info('补采卡片变化测试完成')
