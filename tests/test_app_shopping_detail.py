import json
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock
from xml.etree import ElementTree as ET

from app_shopping_detail import capture_shopping_detail, parse_shopping_detail
from coverage_report import write_coverage_report


XML = (Path(__file__).parent / 'fixtures' / 'app-shopping-detail.xml').read_text('utf-8')
NAME = '比斯特上海购物村'


class ShoppingDetailTests(unittest.TestCase):
    def test_fields_stay_under_the_confirmed_public_shop_header(self):
        result = parse_shopping_detail(XML, NAME)
        self.assertEqual(result['score_display'], '4.7')
        self.assertEqual(result['review_count_display'], '683条点评')
        self.assertEqual(result['opening_status_display'], '营业中')
        self.assertEqual(result['opening_hours_display'], '10:00-22:00开放')
        self.assertEqual(result['category_labels'], ['奥特莱斯', '香水', '时装'])
        self.assertEqual(result['address_display'], '上海市浦东新区申迪东路88号')
        self.assertEqual(result['nearby_display'], '距国际旅游度假区1路区间购物村东站369m')
        self.assertIn('优享购', result['badges'])
        self.assertIn('100元现金券等多重权益', result['offers'])
        self.assertFalse(result['complete'])

    def test_public_coupon_preview_keeps_the_visible_card_fields(self):
        result = parse_shopping_detail(XML, NAME)
        self.assertEqual(result['coupon_count_display'], 1)
        self.assertTrue(result['more_coupons_visible'])
        self.assertEqual(result['coupon_previews'], [{
            'title': '100元现金券等多重权益',
            'eligibility_display': '携程黄金贵宾及以上可享',
            'action_label': '免费领取',
            'claimed_count_display': '已领586',
        }])

    def test_native_entries_and_review_module_label_remain_distinct_from_header_count(self):
        result = parse_shopping_detail(XML, NAME)
        self.assertEqual(result['album_entry_label'], '相册')
        self.assertIs(result['brand_entry_marker_visible'], True)
        self.assertEqual(result['review_module_status_display'], '暂无点评')
        self.assertEqual(result['review_write_entry_label'], '写点评')
        self.assertEqual(result['review_invitation_display'], '快来发表第一条评论～')
        self.assertEqual(result['review_count_display'], '683条点评')
        self.assertIs(result['review_entry_visible'], True)

    def test_hides_unverified_entries_and_detached_review_status(self):
        root = ET.fromstring(XML)
        ids = {'shopPOI_headPictureModule_morePicExp', 'shopPOI_brandEnterExp', 'shopPOI_CommentWritingExp'}
        for node in root.iter('node'):
            if node.get('resource-id') in ids:
                node.set('visible-to-user', 'false')
            if node.get('text') == '暂无点评':
                node.set('bounds', '[35,1538][243,1608]')

        result = parse_shopping_detail(ET.tostring(root, encoding='unicode'), NAME)
        self.assertFalse({'album_entry_label', 'brand_entry_marker_visible', 'review_module_status_display',
                          'review_write_entry_label', 'review_invitation_display'} & result.keys())
        self.assertEqual(result['review_count_display'], '683条点评')

    def test_review_invitation_and_status_require_a_known_review_module(self):
        unknown = XML.replace('shopPOI_CommentModuleExp', 'unrelated_section')
        result = parse_shopping_detail(unknown, NAME)
        self.assertNotIn('review_module_status_display', result)
        self.assertNotIn('review_invitation_display', result)
        self.assertNotIn('review_write_entry_label', result)

    def test_coupon_cards_keep_their_own_qualifiers_and_ignore_hidden_actions(self):
        root = ET.fromstring(XML)
        parents = {child: node for node in root.iter() for child in node}
        action = next(node for node in root.iter('node') if node.get('text') == '免费领取')
        card = parents[parents[action]]
        section = parents[card]

        adjacent = deepcopy(card)
        for node in adjacent.iter('node'):
            original = node.get('text')
            if original == '100元现金券等多重权益':
                node.set('text', '夏季优惠')
            elif original == '携程黄金贵宾及以上可享':
                node.set('text', '')
            elif original == '已领586':
                node.set('text', '已领1.2万+')
        section.append(adjacent)
        outside = deepcopy(adjacent)
        next(node for node in outside.iter('node') if node.get('text') == '夏季优惠').set('text', '其他栏目')
        parents[section].append(outside)
        action.set('visible-to-user', 'false')

        result = parse_shopping_detail(ET.tostring(root, encoding='unicode'), NAME)
        self.assertEqual(result['coupon_previews'], [{
            'title': '夏季优惠',
            'action_label': '免费领取',
            'claimed_count_display': '已领1.2万+',
        }])
        self.assertIn('100元现金券等多重权益', result['offers'])
        self.assertNotIn('其他栏目', result['offers'])

    def test_unknown_coupon_layout_has_no_confirmed_coupon_fields(self):
        result = parse_shopping_detail(XML.replace('C_GO_POI_module_exposure', 'unknown_coupon_layout'), NAME)
        self.assertEqual(result['offers'], [])
        self.assertEqual(result['coupon_previews'], [])
        self.assertNotIn('coupon_count_display', result)
        self.assertNotIn('more_coupons_visible', result)

    def test_hidden_coupon_section_has_no_visible_preview(self):
        root = ET.fromstring(XML)
        section = next(node for node in root.iter('node')
                       if any(child.get('text') == '优惠卡券' for child in node))
        section.set('visible-to-user', 'false')
        result = parse_shopping_detail(ET.tostring(root, encoding='unicode'), NAME)
        self.assertEqual(result['coupon_previews'], [])
        self.assertNotIn('coupon_count_display', result)

    def test_coupon_details_outside_their_card_are_excluded(self):
        root = ET.fromstring(XML)
        for node in root.iter('node'):
            if node.get('text') in {'携程黄金贵宾及以上可享', '已领586'}:
                node.set('bounds', '[100,100][200,200]')
        preview, = parse_shopping_detail(ET.tostring(root, encoding='unicode'), NAME)['coupon_previews']
        self.assertNotIn('eligibility_display', preview)
        self.assertNotIn('claimed_count_display', preview)

    def test_inventory_for_older_shopping_reports_leaves_coupon_preview_count_unknown(self):
        with TemporaryDirectory() as folder:
            output = Path(folder)
            record = parse_shopping_detail(XML, NAME)
            record.pop('coupon_previews')
            (output / ('app-shopping-detail-' + 'a' * 32 + '.json')).write_text(
                json.dumps(record, ensure_ascii=False), encoding='utf-8')
            subdirectory = output / 'subdirectory'
            subdirectory.mkdir()
            # The workbench accepts directory aliases, including Windows short paths.
            summary, = write_coverage_report(subdirectory / '..', include_android=True)['android']['shopping_details']
            self.assertEqual(summary['offer_count'], 1)
            self.assertIsNone(summary['coupon_preview_count'])

    def test_rejects_other_shop_and_missing_detail_markers(self):
        with self.assertRaisesRegex(ValueError, '名称'):
            parse_shopping_detail(XML, '另一家商场')
        with self.assertRaisesRegex(ValueError, '详情'):
            parse_shopping_detail(XML.replace('shopPOI_headPictureModule_exp', 'other_app_hero'), NAME)

    def test_job_saves_json_and_leaves_device_untouched(self):
        device = Mock()
        device.snapshot.return_value = XML
        with TemporaryDirectory() as folder:
            result = capture_shopping_detail(device, folder, NAME)
            self.assertEqual(json.loads(Path(result['file']).read_text('utf-8')), result)
            summary, = write_coverage_report(folder, include_android=True)['android']['shopping_details']
            self.assertEqual((summary['offer_count'], summary['coupon_preview_count'],
                              summary['coupon_count_display']), (1, 1, 1))
        self.assertEqual(device.ensure_foreground.call_count, 2)
        device.run.assert_not_called()
