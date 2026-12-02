import copy
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET

from runner import AndroidReadinessError, sight_screen_title
from sight_snapshot import parse_sight_snapshot
from sight_review_navigation import (
    LOADING_READS,
    STANDARD_READS,
    detail_review_entry,
    matching_sight_result,
    open_sight_reviews,
    return_from_sight_reviews,
)


FIXTURES = Path(__file__).parent / 'fixtures'
NAME = '长白山西景区'
ADDRESS = '白山市抚松县松江河镇松天线'


class FastStop(Event):
    def wait(self, timeout=None):
        return self.is_set()


class NavigationDevice:
    def __init__(self, screen='home', review_frames=()):
        self.screen = screen
        self.frames = {name: (FIXTURES / f'sight-review-nav-{name}.xml').read_text('utf-8')
                       for name in ('home', 'search', 'filled', 'detail', 'reviews')}
        self.actions = []
        self.focus_checks = 0
        self.temporary_no_focus = False
        self.cancel_on_check = None
        self.back_calls = []
        self.back_targets = {'reviews': 'detail', 'detail': 'filled'}
        self.delay_back = False
        self.stale_screen = None
        self.keep_search_text = False
        self.search_result_opens_reviews = False
        self.review_frames = iter(review_frames)
        self.review_reads = 0

    def ensure_foreground(self):
        self.focus_checks += 1
        if self.cancel_on_check:
            self.cancel_on_check(self.focus_checks)
        if self.temporary_no_focus and self.screen == 'detail':
            self.temporary_no_focus = False
            raise AndroidReadinessError('focus_unknown', '页面正在切换')

    def snapshot(self):
        if self.stale_screen is not None:
            stale, self.stale_screen = self.stale_screen, None
            return self.frames[stale]
        if self.screen == 'reviews':
            self.review_reads += 1
            return next(self.review_frames, self.frames['reviews'])
        return self.frames[self.screen]

    def run(self, *args):
        if args == ('shell', 'input', 'keyevent', 'KEYCODE_BACK'):
            self.back_calls.append(self.screen)
            if self.delay_back:
                self.stale_screen = self.screen
            self.screen = self.back_targets[self.screen]
            return
        assert args[:3] == ('shell', 'input', 'tap')
        point = tuple(int(value) for value in args[3:])
        states = {'home': ('search', (453, 799)),
                  'filled': ('reviews' if self.search_result_opens_reviews else 'detail', (472, 317)),
                  'detail': ('reviews', (236, 1107))}
        assert self.screen in states, self.screen
        target, expected = states[self.screen]
        assert point == expected, (self.screen, point, expected)
        self.actions.append((self.screen, point))
        self.screen = target

    def enter_text(self, text):
        assert self.screen in ('search', 'filled'), self.screen
        self.actions.append((self.screen, text))
        self.screen = 'filled'
        if self.keep_search_text:
            return
        root = ET.fromstring(self.frames['filled'])
        edit = next(node for node in root.iter('node') if node.get('class') == 'android.widget.EditText')
        edit.set('text', text)
        self.frames['filled'] = ET.tostring(root, encoding='unicode')


class SightReviewNavigationTests(unittest.TestCase):
    def test_real_anchors_and_reviews_title_are_retained_in_fixtures(self):
        device = NavigationDevice()
        self.assertEqual(parse_sight_snapshot(device.frames['detail'], NAME)['address_text'], ADDRESS)
        self.assertEqual(sight_screen_title(ET.fromstring(device.frames['reviews'])), NAME)

    def test_follows_real_home_search_detail_and_reviews_with_temporary_focus_loss(self):
        device = NavigationDevice()
        device.temporary_no_focus = True
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.actions, [('home', (453, 799)), ('search', NAME),
                                          ('filled', (472, 317)), ('detail', (236, 1107))])
        self.assertFalse(device.temporary_no_focus)

    def test_waits_for_verified_detail_beyond_normal_window_on_observed_loading_page(self):
        device = NavigationDevice()
        loading = (FIXTURES / 'sight-review-nav-loading.xml').read_text('utf-8')
        transition = (FIXTURES / 'sight-review-nav-transition.xml').read_text('utf-8')
        # The archived app trace showed 18 loader frames followed by three empty content frames.
        pending_frames = iter([loading] * 18 + [transition] * 3)
        original_snapshot = device.snapshot

        def snapshot():
            if device.screen == 'detail' and (frame := next(pending_frames, None)) is not None:
                return frame
            return original_snapshot()

        with patch.object(device, 'snapshot', side_effect=snapshot):
            self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.actions[-1], ('detail', (236, 1107)))

    def test_waits_beyond_normal_window_when_verified_reviews_show_loader(self):
        loading = (FIXTURES / 'sight-review-nav-reviews-loading.xml').read_text('utf-8')
        pending = loading.replace('加载中。。。', '')
        # In the observed transition the loader appeared in the final two standard reads.
        device = NavigationDevice(review_frames=[pending] * (STANDARD_READS - 2) + [loading] * 2)
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.review_reads, STANDARD_READS + 1)
        self.assertEqual(device.actions[-1], ('detail', (236, 1107)))
        self.assertEqual(len(device.actions), 4)

    def test_reviews_loader_never_confirms_arrival_and_never_exceeds_budget(self):
        loading = (FIXTURES / 'sight-review-nav-reviews-loading.xml').read_text('utf-8')
        root = ET.fromstring(loading)
        loader = next(node for node in root.iter('node') if node.get('text') == '加载中。。。')
        parent = next(node for node in root.iter('node') if loader in node)
        parent.remove(loader)
        root.find('node').append(loader)
        unscoped = ET.tostring(root, encoding='unicode')
        root.find('node').remove(loader)
        parent.append(loader)
        loader.set('visible-to-user', 'false')
        hidden = ET.tostring(root, encoding='unicode')

        root = ET.fromstring(loading)
        tab = next(node for node in root.iter('node') if node.get('content-desc') == '用户点评')
        tab.remove(tab[1])
        unselected = ET.tostring(root, encoding='unicode')

        for name, frame, budget in (
            ('matching_loader', loading, LOADING_READS),
            ('wrong_title', loading.replace(NAME, '另一景点'), STANDARD_READS),
            ('missing_loader', loading.replace('加载中。。。', ''), STANDARD_READS),
            ('hidden_loader', hidden, STANDARD_READS),
            ('outside_review_pane', unscoped, STANDARD_READS),
            ('unselected_tab', unselected, STANDARD_READS),
        ):
            with self.subTest(name=name):
                device = NavigationDevice(review_frames=[frame] * LOADING_READS)
                with self.assertRaisesRegex(RuntimeError, '未确认已进入'):
                    open_sight_reviews(device, NAME, ADDRESS, FastStop())
                self.assertEqual(device.review_reads, budget)
                self.assertEqual(len(device.actions), 4)

    def test_loading_page_never_repeats_the_search_tap_when_it_stalls(self):
        loading = (FIXTURES / 'sight-review-nav-loading.xml').read_text('utf-8')
        transition = (FIXTURES / 'sight-review-nav-transition.xml').read_text('utf-8')
        for last_frame in (loading, transition):
            with self.subTest(emptied=last_frame == transition):
                device = NavigationDevice()
                detail_frames = iter([loading] + [last_frame] * LOADING_READS)
                original_snapshot = device.snapshot
                detail_reads = 0

                def snapshot():
                    nonlocal detail_reads
                    if device.screen == 'detail':
                        detail_reads += 1
                        return next(detail_frames)
                    return original_snapshot()

                with patch.object(device, 'snapshot', side_effect=snapshot):
                    with self.assertRaisesRegex(RuntimeError, '景点详情或点评'):
                        open_sight_reviews(device, NAME, ADDRESS, FastStop())
                self.assertEqual(detail_reads, LOADING_READS)
                self.assertEqual(device.actions[-1], ('filled', (472, 317)))
                self.assertEqual(len(device.actions), 3)

    def test_stops_when_a_visible_message_replaces_the_detail_loader(self):
        loading = (FIXTURES / 'sight-review-nav-loading.xml').read_text('utf-8')
        transition = (FIXTURES / 'sight-review-nav-transition.xml').read_text('utf-8')
        for package, message, error, pattern in (
            ('ctrip.android.view', '服务暂不可用', RuntimeError, '景点详情或点评'),
            ('ctrip.android.view', '请先登录', ValueError, '登录或验证'),
            ('com.android.permissioncontroller', '需要 Android 权限', RuntimeError, '景点详情或点评'),
        ):
            with self.subTest(message=message):
                device = NavigationDevice()
                visible_message = ET.fromstring(transition)
                ET.SubElement(visible_message, 'node', {'package': package, 'text': message})
                frames = iter([loading] * STANDARD_READS + [ET.tostring(visible_message, encoding='unicode')])
                original_snapshot = device.snapshot

                def snapshot():
                    if device.screen == 'detail':
                        return next(frames)
                    return original_snapshot()

                with patch.object(device, 'snapshot', side_effect=snapshot):
                    with self.assertRaisesRegex(error, pattern):
                        open_sight_reviews(device, NAME, ADDRESS, FastStop())
                self.assertEqual(device.actions[-1], ('filled', (472, 317)))

    def test_home_search_works_with_observed_rotating_suggestion(self):
        device = NavigationDevice()
        device.frames['home'] = device.frames['home'].replace('目的地/酒店/景点/关键字/航班号',
                                                             '上海当地游·景点·酒店')
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.actions[0], ('home', (453, 799)))

    def test_waits_for_search_control_on_partially_loaded_home(self):
        device = NavigationDevice()
        device.frames['partial'] = (FIXTURES / 'sight-review-nav-partial-home.xml').read_text('utf-8')
        device.stale_screen = 'partial'
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.actions[0], ('home', (453, 799)))

    def test_return_verifies_detail_and_waits_through_stale_frames(self):
        device = NavigationDevice('reviews')
        device.delay_back = True
        device.temporary_no_focus = True
        self.assertEqual(return_from_sight_reviews(device, NAME, FastStop()), 'search')
        self.assertEqual(device.back_calls, ['reviews', 'detail'])
        self.assertEqual(device.actions, [])

    def test_return_uses_existing_verified_scene(self):
        for screen, expected, actions in (('home', 'home', []), ('filled', 'search', []),
                                          ('detail', 'search', ['detail']),
                                          ('reviews', 'search', ['reviews', 'detail'])):
            with self.subTest(screen=screen):
                device = NavigationDevice(screen)
                next_name = NAME if screen == 'reviews' else None
                self.assertEqual(return_from_sight_reviews(device, NAME, FastStop(), next_name=next_name), expected)
                self.assertEqual(device.back_calls, actions)

    def test_return_stops_before_unknown_or_wrong_next_screen(self):
        device = NavigationDevice('reviews')
        device.frames['detail'] = device.frames['detail'].replace(NAME, '另一景点')
        with self.assertRaisesRegex(ValueError, '景点.*名称'):
            return_from_sight_reviews(device, NAME, FastStop())
        self.assertEqual(device.back_calls, ['reviews'])

        device = NavigationDevice('reviews')
        device.back_targets['reviews'] = 'reviews'
        with self.assertRaisesRegex(RuntimeError, '返回'):
            return_from_sight_reviews(device, NAME, FastStop())
        self.assertEqual(device.back_calls, ['reviews'])

    def test_return_never_sends_back_from_wrong_starting_screen(self):
        for screen in ('reviews', 'detail', 'filled'):
            with self.subTest(screen=screen):
                device = NavigationDevice(screen)
                with self.assertRaises(ValueError):
                    return_from_sight_reviews(device, '其他景点', FastStop())
                self.assertEqual(device.back_calls, [])

    def test_return_rechecks_stop_before_sending_back(self):
        device = NavigationDevice('reviews')
        stop = FastStop()
        device.cancel_on_check = lambda count: stop.set() if count == 2 else None
        with self.assertRaises(InterruptedError):
            return_from_sight_reviews(device, NAME, stop)
        self.assertEqual(device.back_calls, [])

    def test_open_reuses_verified_editor_only_when_allowed(self):
        device = NavigationDevice('filled')
        root = ET.fromstring(device.frames['filled'])
        edit = next(node for node in root.iter('node') if node.get('class') == 'android.widget.EditText')
        edit.set('text', '已完成的景点')
        device.frames['filled'] = ET.tostring(root, encoding='unicode')
        with self.assertRaisesRegex(ValueError, '首页'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())
        self.assertEqual(device.actions, [])
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop(), allow_search=True), 'opened')
        self.assertEqual(device.actions, [('filled', NAME), ('filled', (472, 317)), ('detail', (236, 1107))])

    def test_verified_search_result_may_restore_the_exact_reviews_tab(self):
        device = NavigationDevice()
        device.search_result_opens_reviews = True
        self.assertEqual(open_sight_reviews(device, NAME, ADDRESS, FastStop()), 'opened')
        self.assertEqual(device.actions, [('home', (453, 799)), ('search', NAME), ('filled', (472, 317))])

        device = NavigationDevice()
        device.search_result_opens_reviews = True
        device.frames['reviews'] = device.frames['reviews'].replace(NAME, '其他景点')
        with self.assertRaisesRegex(ValueError, '点评页.*名称不符'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())

    def test_detail_callback_reads_accepted_frame_before_tapping_reviews(self):
        device = NavigationDevice()
        loading = (FIXTURES / 'sight-review-nav-loading.xml').read_text('utf-8')
        frames = iter([loading, device.frames['detail']])
        original_snapshot = device.snapshot
        observed = []

        def snapshot():
            return next(frames) if device.screen == 'detail' else original_snapshot()

        def on_detail(xml):
            self.assertEqual(device.screen, 'detail')
            self.assertEqual(device.actions[-1], ('filled', (472, 317)))
            observed.append(xml)

        with patch.object(device, 'snapshot', side_effect=snapshot):
            state = open_sight_reviews(device, NAME, ADDRESS, FastStop(), on_detail=on_detail)
        self.assertEqual(state, 'opened')
        self.assertEqual(observed, [ET.tostring(ET.fromstring(device.frames['detail']), encoding='unicode')])
        self.assertEqual(device.actions[-1], ('detail', (236, 1107)))

    def test_detail_callback_is_skipped_when_search_opens_reviews_directly(self):
        device = NavigationDevice()
        device.search_result_opens_reviews = True
        observed = []
        state = open_sight_reviews(device, NAME, ADDRESS, FastStop(), on_detail=observed.append)
        self.assertEqual(state, 'opened')
        self.assertEqual(observed, [])
        self.assertEqual(device.actions[-1], ('filled', (472, 317)))

    def test_detail_callback_is_skipped_on_conflicting_detail_address(self):
        device = NavigationDevice()
        device.frames['detail'] = device.frames['detail'].replace(ADDRESS, ADDRESS + '支路')
        observed = []
        with self.assertRaisesRegex(ValueError, '详情地址与目录不符'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop(), on_detail=observed.append)
        self.assertEqual(observed, [])
        self.assertEqual(device.actions[-1], ('filled', (472, 317)))

    def test_already_open_does_not_need_search_address_or_tap(self):
        device = NavigationDevice('reviews')
        self.assertEqual(open_sight_reviews(device, NAME, '', FastStop()), 'already_open')
        self.assertEqual(device.actions, [])

    def test_queue_entry_never_accepts_current_reviews_by_name_alone(self):
        device = NavigationDevice('reviews')
        with self.assertRaisesRegex(ValueError, '首页'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop(), require_address_search=True)
        self.assertEqual(device.actions, [])

    def test_same_title_without_review_controls_is_not_a_review_page(self):
        for screen in ('reviews', 'home'):
            with self.subTest(screen=screen):
                device = NavigationDevice(screen)
                device.frames['reviews'] = device.frames['reviews'].replace('text="全部"', 'text="推荐笔记"')
                self.assertEqual(sight_screen_title(ET.fromstring(device.frames['reviews'])), NAME)
                with self.assertRaisesRegex(RuntimeError, '未确认.*点评'):
                    open_sight_reviews(device, NAME, ADDRESS, FastStop())
                expected_taps = 0 if screen == 'reviews' else 4
                self.assertEqual(len(device.actions), expected_taps)

    def test_other_starting_page_stops_before_any_tap(self):
        for screen, name in (('search', NAME), ('reviews', '其他景点'), ('detail', NAME)):
            with self.subTest(screen=screen, name=name):
                device = NavigationDevice(screen)
                with self.assertRaisesRegex(ValueError, '首页'):
                    open_sight_reviews(device, name, ADDRESS, FastStop())
                self.assertEqual(device.actions, [])

    def test_missing_address_stops_before_search(self):
        device = NavigationDevice()
        with self.assertRaisesRegex(ValueError, '地址'):
            open_sight_reviews(device, NAME, '', FastStop())
        self.assertEqual(device.actions, [])

    def test_wrong_address_stale_input_or_offscreen_result_never_opens_candidate(self):
        for before, after in ((ADDRESS, f'{ADDRESS}支路'), (f'text="{NAME}"', 'text="上一次的查询"'),
                              ('[95,290][850,345]', '[95,2390][850,2445]')):
            with self.subTest(before=before):
                device = NavigationDevice()
                self.assertIn(before, device.frames['filled'])
                device.frames['filled'] = device.frames['filled'].replace(before, after, 1)
                device.keep_search_text = before == f'text="{NAME}"'
                with self.assertRaisesRegex(RuntimeError, '搜索'):
                    open_sight_reviews(device, NAME, ADDRESS, FastStop())
                self.assertEqual(device.actions, [('home', (453, 799)), ('search', NAME)])

    def test_ambiguous_matching_result_never_opens_candidate(self):
        device = NavigationDevice()
        root = ET.fromstring(device.frames['filled'])
        results = next(node for node in root.iter('node') if node.get('class') == 'android.widget.ListView')
        results.append(copy.deepcopy(results[0]))
        device.frames['filled'] = ET.tostring(root, encoding='unicode')
        with self.assertRaisesRegex(ValueError, '多个'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())
        self.assertEqual(device.actions, [('home', (453, 799)), ('search', NAME)])

    def test_real_address_line_can_omit_repeated_sight_name(self):
        device = NavigationDevice('filled')
        name = '云冈石窟'
        address = '山西省大同市云冈区云冈镇1号'
        xml = device.frames['filled'].replace(f'吉林-抚松-{NAME}-{ADDRESS}', f'山西-大同-{address}')
        xml = xml.replace(NAME, name)
        root = ET.fromstring(xml)
        self.assertIsNotNone(matching_sight_result(root, name, address))
        self.assertIsNone(matching_sight_result(root, name, '大同市云冈区云冈镇1号'))

    def test_real_detail_with_phone_button_keeps_only_the_address(self):
        xml = (FIXTURES / 'sight-review-nav-detail-yungang.xml').read_text('utf-8')
        address = '山西省大同市云冈区云冈镇1号'
        self.assertEqual(parse_sight_snapshot(xml, '云冈石窟').get('address_text'), address)
        entry = detail_review_entry(ET.fromstring(xml), '云冈石窟', address)
        self.assertEqual(entry.get('text'), '4.3万条点评')

    def test_detail_address_mismatch_never_opens_reviews(self):
        device = NavigationDevice()
        device.frames['detail'] = device.frames['detail'].replace(ADDRESS, '同名景点的另一处地址')
        with self.assertRaisesRegex(ValueError, '地址'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())
        self.assertEqual(device.actions[-1], ('filled', (472, 317)))

    def test_address_granularity_only_accepts_the_whole_expected_value(self):
        detail = (FIXTURES / 'sight-detail-ticket.xml').read_text('utf-8')
        self.assertEqual(detail_review_entry(ET.fromstring(detail), NAME, '抚松').get('text'), '1097条点评')
        with self.assertRaisesRegex(ValueError, '地址'):
            detail_review_entry(ET.fromstring(detail), NAME, '另一县松天线')

    def test_address_granularity_does_not_catch_non_address_errors(self):
        detail = ET.parse(FIXTURES / 'sight-detail-ticket.xml').getroot()
        with patch('sight_review_navigation.detail_review_entry_by_title_id',
                   side_effect=ValueError('景点详情名称与目录不符')), \
                patch('sight_review_navigation.review_notes_tab') as notes:
            with self.assertRaisesRegex(ValueError, '名称'):
                detail_review_entry(detail, NAME, '抚松')
        notes.assert_not_called()

    def test_full_address_navigation_rejects_known_detail_granularity_mismatch(self):
        device = NavigationDevice()
        device.frames['filled'] = device.frames['filled'].replace(ADDRESS, '抚松')
        device.frames['detail'] = (FIXTURES / 'sight-detail-ticket.xml').read_text('utf-8')
        with self.assertRaisesRegex(ValueError, '地址'):
            open_sight_reviews(device, NAME, '抚松', FastStop(), require_full_search_address=True)
        self.assertEqual(device.actions[-1], ('filled', (472, 317)))

    def test_another_reviews_title_after_open_stops_with_mismatch(self):
        device = NavigationDevice()
        device.frames['reviews'] = device.frames['reviews'].replace(NAME, '另一个景点')
        with self.assertRaisesRegex(ValueError, '点评'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())

    def test_cancel_at_final_foreground_check_prevents_action(self):
        device = NavigationDevice()
        stop = FastStop()

        def cancel_before_tap(focus_checks):
            if focus_checks == 2:
                stop.set()

        device.cancel_on_check = cancel_before_tap
        with self.assertRaises(InterruptedError):
            open_sight_reviews(device, NAME, ADDRESS, stop)
        self.assertEqual(device.actions, [])

    def test_manual_verification_screen_never_taps(self):
        device = NavigationDevice()
        root = ET.fromstring(device.frames['home'])
        window = root.find('node')
        ET.SubElement(window, 'node', {'package': 'ctrip.android.view', 'text': '请完成验证'})
        device.frames['home'] = ET.tostring(root, encoding='unicode')
        with self.assertRaisesRegex(ValueError, '验证'):
            open_sight_reviews(device, NAME, ADDRESS, FastStop())
        self.assertEqual(device.actions, [])
