"""运行历史里「哪些设置会被记录」的边界（run_settings）与设备锁的序列号校验。

变异测试发现：把对象引用正则、队列编号长度、引用数量上限、设备序列号校验全部放宽，
全量用例仍然全绿。
"""
import logging
import re
import unittest

from local_locks import reserve_android_device
from workbench_run_history import APP_REPLAY_KINDS, run_settings

logger = logging.getLogger(__name__)
QUEUE = 'a' * 32
RUN = 'b' * 32


class RunSettingsTests(unittest.TestCase):
    def test_bounded_settings_are_recorded(self):
        # /* ===== 步骤1：正常请求；数据源：数量/开关/对象；操作：1) 只记这些字段 ===== */
        logger.info('开始正常请求用例')
        settings = run_settings({'limit': 20, 'refresh': True, 'kind': 'hotel',
                                 'object_ref': 'hotel-136039', 'note': '这段自由文本不该被记录',
                                 'session': 'cookie=secret'})
        self.assertEqual(settings['limit'], 20)
        self.assertIs(settings['refresh'], True)
        self.assertEqual(settings['kind'], 'hotel')
        self.assertEqual(settings['object_ref'], 'hotel-136039')
        self.assertNotIn('note', settings)
        self.assertNotIn('session', settings)
        logger.info('正常请求用例完成')

    def test_invalid_object_ref_is_dropped(self):
        # /* ===== 步骤2：引用不合规；数据源：带空格/缺编号/空串；操作：1) 丢弃 ===== */
        logger.info('开始引用不合规用例')
        for bad in ('hotel 136039', 'hotel-', '', 'hotel-0136039', 'hotel-136039; rm -rf /'):
            with self.subTest(ref=bad):
                self.assertNotIn('object_ref', run_settings({'object_ref': bad}))
        logger.info('引用不合规用例完成')

    def test_object_refs_are_capped_at_twenty(self):
        # /* ===== 步骤3：引用数量；数据源：20 条 vs 21 条；操作：1) 20 记录 2) 21 丢弃 ===== */
        logger.info('开始引用数量用例')
        twenty = [f'sight-{index}' for index in range(1, 21)]
        twenty_one = twenty + ['sight-21']
        self.assertEqual(run_settings({'mode': 'app_sight_queue', 'object_refs': twenty})['object_refs'], twenty)
        self.assertNotIn('object_refs', run_settings({'mode': 'app_sight_queue', 'object_refs': twenty_one}))
        self.assertNotIn('object_refs', run_settings({'mode': 'app_sight_queue', 'object_refs': []}))
        logger.info('引用数量用例完成')

    def test_object_refs_reject_bad_items(self):
        # /* ===== 步骤4：引用列表含坏项；数据源：一条不合规；操作：1) 整列丢弃 ===== */
        logger.info('开始坏引用用例')
        self.assertNotIn('object_refs', run_settings({
            'mode': 'app_sight_queue', 'object_refs': ['sight-1', 'not a ref']}))
        logger.info('坏引用用例完成')

    def test_queue_and_batch_ids_must_be_32_hex(self):
        # /* ===== 步骤5：编号格式；数据源：32 位十六进制 vs 31 位/大写/非十六进制；操作：1) 只收合规 ===== */
        logger.info('开始编号格式用例')
        self.assertEqual(run_settings({'mode': 'app_sight_queue', 'queue_id': QUEUE})['queue_id'], QUEUE)
        self.assertEqual(run_settings({'mode': 'sight_booking_batch', 'batch_id': QUEUE})['batch_id'], QUEUE)
        for bad in ('a' * 31, 'a' * 33, 'A' * 32, 'g' * 32, '', None, 123):
            with self.subTest(value=bad):
                self.assertNotIn('queue_id', run_settings({'mode': 'app_sight_queue', 'queue_id': bad}))
                self.assertNotIn('batch_id', run_settings({'mode': 'sight_booking_batch', 'batch_id': bad}))
        logger.info('编号格式用例完成')

    def test_review_kinds_are_filtered_to_known_values(self):
        # /* ===== 步骤6：回放类型；数据源：含未知类型；操作：1) 只保留已知且按固定顺序 ===== */
        logger.info('开始回放类型用例')
        settings = run_settings({'mode': 'app_review_replay',
                                 'review_kinds': ('点评', '网络评论', '不存在')})
        self.assertTrue(all(isinstance(kind, str) for kind in settings['review_kinds']))
        self.assertNotIn('不存在', settings['review_kinds'])
        logger.info('回放类型用例完成')


class DeviceSerialTests(unittest.TestCase):
    def test_empty_serial_is_refused(self):
        # /* ===== 步骤7：序列号为空；数据源：''/None/123；操作：1) 抛 ValueError 且不进锁 ===== */
        logger.info('开始空序列号用例')
        for bad in ('', None, 123, []):
            with self.subTest(serial=bad):
                with self.assertRaisesRegex(ValueError, '需要已连接设备的序列号'):
                    with reserve_android_device(bad):
                        self.fail('不应进入设备锁')
        logger.info('空序列号用例完成')

    def test_valid_serial_enters_and_leaves_the_lock(self):
        # /* ===== 步骤8：正常序列号；数据源：emulator-5554；操作：1) 能进锁并退出 ===== */
        logger.info('开始正常序列号用例')
        entered = []
        with reserve_android_device('emulator-5554'):
            entered.append(True)
        self.assertEqual(entered, [True])
        logger.info('正常序列号用例完成')


class ReplayKindsTests(unittest.TestCase):
    def test_real_kinds_are_normalized_to_definition_order(self):
        # /* ===== 步骤9：混合输入；数据源：两个真实类别 + 未知 + 重复 + 逆序；操作：1) 只留已知 2) 按定义顺序 3) 去重 ===== */
        logger.info('开始混合类别用例')
        first, second = APP_REPLAY_KINDS[0], APP_REPLAY_KINDS[1]
        settings = run_settings({'mode': 'app_review_replay',
                                 'review_kinds': [second, '不存在', first, second]})
        self.assertEqual(settings['review_kinds'], [first, second])
        logger.info('混合类别用例完成')

    def test_omitted_kinds_default_to_all_known(self):
        # /* ===== 步骤10：省略字段；数据源：不传 review_kinds；操作：1) 取全部已知类别 ===== */
        logger.info('开始省略字段用例')
        self.assertEqual(run_settings({'mode': 'app_review_replay'})['review_kinds'], list(APP_REPLAY_KINDS))
        logger.info('省略字段用例完成')

    def test_empty_and_invalid_types(self):
        # /* ===== 步骤11：空与非法类型；数据源：[]/字符串/None/数字；操作：1) 空列表得 [] 2) 非法类型不带该字段 ===== */
        logger.info('开始空与非法类型用例')
        self.assertEqual(run_settings({'mode': 'app_review_replay', 'review_kinds': []})['review_kinds'], [])
        for bad in ('hotel', None, 3, {'hotel': True}):
            with self.subTest(value=bad):
                self.assertNotIn('review_kinds', run_settings({'mode': 'app_review_replay', 'review_kinds': bad}))
        logger.info('空与非法类型用例完成')

    def test_kinds_only_recorded_for_replay_mode(self):
        # /* ===== 步骤12：别的模式；数据源：coverage 带 review_kinds；操作：1) 不记录 ===== */
        logger.info('开始别的模式用例')
        self.assertNotIn('review_kinds', run_settings({'mode': 'coverage', 'review_kinds': ['hotel']}))
        logger.info('别的模式用例完成')


class GallerySettingsTests(unittest.TestCase):
    def test_resume_run_accepts_only_32_hex(self):
        # /* ===== 步骤13：续采编号；数据源：32 位小写十六进制 vs 31/33 位与大写；操作：1) 只收合规 ===== */
        logger.info('开始续采编号用例')
        self.assertEqual(run_settings({'mode': 'app_gallery', 'gallery_resume_run': RUN})['gallery_resume_run'], RUN)
        for bad in (RUN[:31], RUN + 'a', RUN.upper(), 'g' * 32, '', None, 12):
            with self.subTest(value=bad):
                self.assertNotIn('gallery_resume_run',
                                 run_settings({'mode': 'app_gallery', 'gallery_resume_run': bad}))
        logger.info('续采编号用例完成')

    def test_to_end_accepts_only_bool(self):
        # /* ===== 步骤14：是否采到底；数据源：True/False vs 字符串与数字；操作：1) 只收布尔 ===== */
        logger.info('开始是否采到底用例')
        self.assertIs(run_settings({'mode': 'app_gallery', 'gallery_to_end': True})['gallery_to_end'], True)
        self.assertIs(run_settings({'mode': 'app_gallery', 'gallery_to_end': False})['gallery_to_end'], False)
        for bad in ('true', 1, 0, None, []):
            with self.subTest(value=bad):
                self.assertNotIn('gallery_to_end', run_settings({'mode': 'app_gallery', 'gallery_to_end': bad}))
        logger.info('是否采到底用例完成')

    def test_gallery_fields_do_not_leak_into_other_modes(self):
        # /* ===== 步骤15：别的模式；数据源：coverage/app_sight_queue 带两个图集字段；操作：1) 都不记录 ===== */
        logger.info('开始图集字段串模式用例')
        for mode in ('coverage', 'app_sight_queue', 'app_review_replay'):
            with self.subTest(mode=mode):
                settings = run_settings({'mode': mode, 'gallery_to_end': True, 'gallery_resume_run': RUN})
                self.assertNotIn('gallery_to_end', settings)
                self.assertNotIn('gallery_resume_run', settings)
        logger.info('图集字段串模式用例完成')


if __name__ == '__main__':
    unittest.main()
