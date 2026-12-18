"""景点详情快照校验（validate_queue_detail）：状态、字段集合、身份、地址/来源、门票与可见字段。

变异测试发现「状态必须在 DETAIL_STATUS 内」「门票必须逐张校验」这两处删掉后全量用例仍全绿。
"""
import logging
import unittest

from sight_queue_detail import validate_queue_detail

logger = logging.getLogger(__name__)
QUEUE_ID = '0123456789abcdef0123456789abcdef'
ITEM = {'object_ref': 'sight-136039', 'object_id': '136039', 'name': '长白山万达滑雪场',
        'address': '吉林省白山市抚松县松江河镇'}
DIGEST = 'a' * 64
STAMP = '2026-12-01T00:00:00+08:00'
TICKET = {'title': '成人票', 'display_price': '¥199', 'booking_conditions': ['随时退'],
          'badges': ['免排队'], 'sold_label': None}


def snapshot(**overrides):
    base = {'queue_id': QUEUE_ID, 'kind': 'sight', 'source_channel': 'android_ui_snapshot',
            'identity_verification': 'screen_title_and_exact_address',
            'object_ref': ITEM['object_ref'], 'object_id': ITEM['object_id'], 'name': ITEM['name'],
            'address_text': ITEM['address'], 'complete': False,
            'serialized_tree_sha256': DIGEST, 'captured_at': STAMP, 'ticket_cards': [dict(TICKET)]}
    base.update(overrides)
    return base


def detail(**overrides):
    base = {'status': 'saved', 'snapshot': snapshot()}
    base.update(overrides)
    return base


class QueueDetailTests(unittest.TestCase):
    def test_valid_detail_passes(self):
        # /* ===== 步骤1：正常记录；数据源：一页门票；操作：1) 不抛异常 ===== */
        logger.info('开始正常记录用例')
        validate_queue_detail(detail(), QUEUE_ID, ITEM)
        logger.info('正常记录用例完成')

    def test_unknown_status_is_refused(self):
        # /* ===== 步骤2：状态不在白名单；数据源：status='done'；操作：1) 拒绝 ===== */
        logger.info('开始未知状态用例')
        with self.assertRaisesRegex(ValueError, '状态无效'):
            validate_queue_detail({'status': 'done'}, QUEUE_ID, ITEM)
        logger.info('未知状态用例完成')

    def test_non_saved_status_must_not_carry_snapshot(self):
        # /* ===== 步骤3：非 saved 带快照；数据源：status='unverified' + snapshot；操作：1) 字段不符即拒绝 ===== */
        logger.info('开始非 saved 带快照用例')
        with self.assertRaisesRegex(ValueError, '字段无效'):
            validate_queue_detail({'status': 'unverified', 'snapshot': snapshot()}, QUEUE_ID, ITEM)
        logger.info('非 saved 带快照用例完成')

    def test_ticket_with_extra_field_is_refused(self):
        # /* ===== 步骤4：门票字段多余；数据源：多一个 unknown 键；操作：1) 拒绝 ===== */
        logger.info('开始门票字段用例')
        bad = dict(TICKET, unknown='x')
        with self.assertRaisesRegex(ValueError, '可见字段无效'):
            validate_queue_detail(detail(snapshot=snapshot(ticket_cards=[bad])), QUEUE_ID, ITEM)
        logger.info('门票字段用例完成')

    def test_ticket_with_wrong_type_is_refused(self):
        # /* ===== 步骤5：门票字段类型错；数据源：booking_conditions 是字符串；操作：1) 拒绝 ===== */
        logger.info('开始门票类型用例')
        bad = dict(TICKET, booking_conditions='随时退')
        with self.assertRaisesRegex(ValueError, '可见字段无效'):
            validate_queue_detail(detail(snapshot=snapshot(ticket_cards=[bad])), QUEUE_ID, ITEM)
        logger.info('门票类型用例完成')

    def test_address_mismatch_is_refused(self):
        # /* ===== 步骤6：地址不符；数据源：换了地址；操作：1) 拒绝 ===== */
        logger.info('开始地址不符用例')
        with self.assertRaisesRegex(ValueError, '地址或来源无效'):
            validate_queue_detail(detail(snapshot=snapshot(address_text='另一个省某处')), QUEUE_ID, ITEM)
        logger.info('地址不符用例完成')

    def test_naive_captured_at_is_refused(self):
        # /* ===== 步骤7：时间戳没时区；数据源：captured_at 去时区；操作：1) 拒绝 ===== */
        logger.info('开始无时区用例')
        with self.assertRaisesRegex(ValueError, '地址或来源无效'):
            validate_queue_detail(detail(snapshot=snapshot(captured_at='2026-12-01T00:00:00')), QUEUE_ID, ITEM)
        logger.info('无时区用例完成')


if __name__ == '__main__':
    unittest.main()
