import logging
import copy
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from sight_snapshot import parse_sight_snapshot

logger = logging.getLogger(__name__)
TICKET_FIXTURE = Path(__file__).parent / 'fixtures' / 'sight-detail-ticket.xml'
MODERN_FIXTURE = TICKET_FIXTURE.with_name('sight-detail-review-notes-tab.xml')
FREE_FIXTURE = TICKET_FIXTURE.with_name('sight-detail-notes-street-only.xml')
NEARBY_HOTEL_FIXTURE = TICKET_FIXTURE.with_name('sight-detail-no-rating-new-layout.xml')
YUNGANG_NOTICE_FIXTURE = TICKET_FIXTURE.with_name('sight-yungang-notice-detail.xml')


class SightSnapshotTests(unittest.TestCase):
    def test_modern_detail_keeps_visible_notice_separate_from_clipped_restriction_and_ticket(self):
        snapshot = parse_sight_snapshot(YUNGANG_NOTICE_FIXTURE.read_text('utf-8'), '云冈石窟')
        self.assertEqual(snapshot['notice_display'], '公告：闭馆公告')
        self.assertEqual(snapshot['admission_texts'], ['需提前1天购票', '门票¥100起'])
        self.assertEqual(snapshot['price_texts'], ['门票¥100起'])
        self.assertNotIn('admission_restriction_entry_label', snapshot)
        self.assertFalse(snapshot['complete'])

    def test_modern_notice_omits_marker_without_visible_text_and_rejects_ambiguity(self):
        root = ET.parse(YUNGANG_NOTICE_FIXTURE).getroot()
        marker = next(node for node in root.iter('node') if node.get('resource-id') == 'c_spotdetail_notice_view')
        group = next(node for node in marker if any(child.get('text') == '公告：闭馆公告' for child in node))
        label = next(node for node in group if node.get('text') == '公告：闭馆公告')
        label.set('visible-to-user', 'false')
        self.assertIsNone(parse_sight_snapshot(ET.tostring(root, encoding='unicode'), '云冈石窟')['notice_display'])

        label.set('visible-to-user', 'true')
        ET.SubElement(group, 'node', dict(label.attrib, text='公告：临时调整'))
        self.assertIsNone(parse_sight_snapshot(ET.tostring(root, encoding='unicode'), '云冈石窟')['notice_display'])

    def test_modern_detail_keeps_preview_tour_separate_from_tickets(self):
        snapshot = parse_sight_snapshot(MODERN_FIXTURE.read_text('utf-8'), '长白山雾凇漂流风景区')
        self.assertEqual(snapshot['layout'], 'booking_review_nearby')
        self.assertEqual(snapshot['review_display']['count_text'], '101条点评')
        self.assertEqual(snapshot['address_text'], '吉林省白山市抚松县松天线')
        self.assertEqual(snapshot['opening_texts'], ['今日已闭园', '明天08:00-15:30开放（15:30停止入园）'])
        self.assertEqual(snapshot['admission_texts'], ['需购票', '门票¥228起'])
        self.assertEqual(snapshot['price_texts'], ['门票¥228起'])
        self.assertEqual(snapshot['booking_filters'], ['订今日', '订明日', '更多日期', '积分当钱花'])
        self.assertEqual(snapshot['ticket_categories'], ['超值精选', '景点门票', '热门活动'])
        self.assertEqual(snapshot['ticket_cards'], [])
        self.assertEqual(snapshot['shelf_tour_cards'], [{
            'title': '长白山冬季雾凇漂流',
            'category': '一日游',
            'booking_conditions': ['可订明日', '有条件退', '立即确认'],
            'badges': ['上门接送', '无购物', '无自费', '2份起订'],
            'display_price': None,
            'sold_label': None,
        }])
        self.assertFalse(snapshot['complete'])

    def test_free_admission_is_anchored_to_header_and_not_the_nearby_tour(self):
        root = ET.parse(FREE_FIXTURE).getroot()
        promo = next(node for node in root.iter('node') if node.get('text') == '登录解锁更低价')
        promo.set('text', '门票¥1起')
        xml = ET.tostring(root, encoding='unicode')
        snapshot = parse_sight_snapshot(xml, '松桦恋')
        self.assertEqual(snapshot['opening_texts'], ['开园中', '07:00-18:00开放'])
        self.assertEqual(snapshot['admission_texts'], ['免费开放', '无需购票'])
        self.assertEqual(snapshot['price_texts'], [])
        self.assertEqual(len(snapshot['shelf_tour_cards']), 1)
        tour = snapshot['shelf_tour_cards'][0]
        self.assertIn('长白山西坡天池一日游', tour['title'])
        self.assertEqual(tour['category'], '一日游')
        self.assertEqual(tour['booking_conditions'], [])
        self.assertIsNone(tour['display_price'])
        with self.assertRaises(ValueError):
            parse_sight_snapshot(xml, '长白山西坡天池一日游')

    def test_modern_header_ignores_hotel_shelves_with_a_shared_card_marker(self):
        xml = NEARBY_HOTEL_FIXTURE.read_text('utf-8')
        snapshot = parse_sight_snapshot(xml, '长白山人参文化博物馆')
        self.assertEqual(snapshot['opening_texts'], ['开放时间', '全年全天开放'])
        self.assertEqual(snapshot['admission_texts'], ['门票信息', '具体收费状况需咨询景区官方'])
        self.assertEqual(snapshot['shelf_tour_cards'], [])

    def test_modern_ticket_marker_binds_title_and_offered_price(self):
        root = ET.parse(TICKET_FIXTURE.with_name('sight-detail-no-reviews.xml')).getroot()
        xml = ET.tostring(root, encoding='unicode')
        snapshot = parse_sight_snapshot(xml, '长白山大峡谷漂流')
        self.assertEqual(snapshot['price_texts'], ['门票¥98起'])
        self.assertEqual(snapshot['ticket_cards'], [{
            'title': '长白山大峡谷漂流票(不限人群)',
            'display_price': '¥98',
            'booking_conditions': ['可订明日', '随时退', '无需取票'],
            'badges': ['销量最高'],
            'sold_label': '已售3', 'struck_price': '¥180', 'discount_label': '已优惠82',
        }])
        self.assertEqual(snapshot['shelf_tour_cards'], [])

        marker = next(node for node in root.iter('node') if node.get('resource-id') == 'ctrip_ticketcardcontent_expo')
        marker.set('bounds', '[0,0][0,0]')
        snapshot = parse_sight_snapshot(ET.tostring(root, encoding='unicode'), '长白山大峡谷漂流')
        self.assertEqual(snapshot['ticket_cards'], [])

    def test_modern_detail_requires_the_actual_tab_group_and_visible_title(self):
        root = ET.parse(MODERN_FIXTURE).getroot()
        title_group = next(node for node in root.iter('node')
                           if node.get('resource-id') == 'gs_spotdetail_view_name')
        nearby_tab = next(node for node in root.iter('node') if node.get('content-desc') == '周边')
        for target in (title_group, nearby_tab):
            target.set('visible-to-user', 'false')
            with self.assertRaises(ValueError):
                parse_sight_snapshot(ET.tostring(root, encoding='unicode'), '长白山雾凇漂流风景区')
            target.set('visible-to-user', 'true')

    def test_historical_detail_binds_ticket_fields_to_the_visible_product(self):
        logger.info('开始历史票品卡片核对')
        xml = TICKET_FIXTURE.read_text('utf-8')
        snapshot = parse_sight_snapshot(xml, '长白山西景区')
        self.assertEqual(snapshot['review_display'], {'score_text': '4.4', 'scale_text': '/5', 'count_text': '1097条点评'})
        self.assertEqual(snapshot['parent_sight_name'], '长白山景区')
        self.assertEqual(snapshot['ranking_labels'], ['长白山必打卡景点榜 No.1'])
        self.assertEqual(snapshot['address_text'], '白山市抚松县松江河镇松天线')
        self.assertEqual(len(snapshot['ticket_cards']), 1)
        ticket = snapshot['ticket_cards'][0]
        self.assertEqual(ticket['title'], '西景区组合票(7天内班期)(成人票)')
        self.assertEqual(ticket['display_price'], '¥190起')
        self.assertEqual(ticket['booking_conditions'], ['可订明日', '有条件退', '无需取票'])
        self.assertEqual(ticket['sold_label'], '已售2000+')
        self.assertFalse(snapshot['complete'])
        with self.assertRaises(ValueError):
            parse_sight_snapshot(xml, '长白山景区')
        logger.info('历史票品卡片核对完成')

    def test_foreign_or_missing_price_cannot_be_borrowed_from_page(self):
        logger.info('开始核对票品价格归属')
        root = ET.parse(TICKET_FIXTURE).getroot()
        price = next(node for node in root.iter('node') if node.get('resource-id') == 'undefined-price')
        parents = {child: parent for parent in root.iter() for child in parent}
        first_card = parents[parents[price]]
        second_card = copy.deepcopy(first_card)
        next(node for node in second_card.iter('node') if node.get('text') == '西景区组合票(7天内班期)(成人票)').set('text', '另一张票')
        next(node for node in second_card.iter('node') if node.get('resource-id') == 'undefined-price').set('text', '88')
        parents[first_card].append(second_card)
        price.set('package', 'other.app')
        price.set('text', '1')
        snapshot = parse_sight_snapshot(ET.tostring(root, encoding='unicode'), '长白山西景区')
        self.assertEqual(snapshot['price_texts'], ['门票¥190起'])
        self.assertIsNone(snapshot['ticket_cards'][0]['display_price'])
        self.assertEqual(snapshot['ticket_cards'][1]['display_price'], '¥88起')
        logger.info('票品价格归属核对完成')

    def test_capture_checks_foreground_and_records_time(self):
        # /* ===== 步骤1：核验保存边界；数据源：模拟设备；操作：1) 前后核验 2) 写结构化结果 ===== */
        logger.info('开始实时采集测试')
        import tempfile
        from pathlib import Path
        from unittest.mock import Mock, patch
        from sight_snapshot import capture_sight_snapshot
        device = Mock()
        device.snapshot.return_value = '<hierarchy/>'
        with tempfile.TemporaryDirectory() as folder, patch('sight_snapshot.parse_sight_snapshot', return_value={'complete': False}):
            # 1.1 前台切出时禁止保存结果。
            device.ensure_foreground.side_effect = [None, RuntimeError('changed')]
            with self.assertRaises(RuntimeError):
                capture_sight_snapshot(device, folder, '景点')
            self.assertEqual(list(Path(folder).iterdir()), [])
            device.ensure_foreground.side_effect = None
            result = capture_sight_snapshot(device, folder, '景点')
            self.assertIn('+08:00', result['captured_at'])
            self.assertTrue(Path(result['file']).is_file())
        logger.info('实时采集测试完成')

    def test_visible_fields_and_identity(self):
        # /* ===== 步骤1：核验详情；数据源：模拟界面；操作：1) 提取原文 2) 排除其他应用 ===== */
        logger.info('开始景点字段测试')
        texts = ['测试景区', '点评/笔记', '须知', '预订', '今日已闭园', '明日07:30-17:00开放', '门票¥190起', '优待政策', '儿童等']
        xml = '<hierarchy>' + ''.join('<node package="ctrip.android.view" text="'+t+'"/>' for t in texts) + '<node package="other" text="门票¥1起"/></hierarchy>'
        # 1.1 名称不匹配必须拒绝，政策入口不等于政策全文。
        result = parse_sight_snapshot(xml, '测试景区')
        self.assertEqual(result['opening_texts'], ['今日已闭园', '明日07:30-17:00开放'])
        self.assertEqual(result['price_texts'], ['门票¥190起'])
        self.assertFalse(result['complete'])
        self.assertEqual(result['policy_status'], 'entry_visible_content_not_captured')
        with self.assertRaises(ValueError):
            parse_sight_snapshot(xml, '其他景区')
        with self.assertRaises(ValueError):
            parse_sight_snapshot('<hierarchy/>', '测试景区')
        logger.info('景点字段测试完成')
