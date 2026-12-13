"""配额状态文件坏了要停下来，不能白送一份额度。"""
import json
import logging
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from drive import drive_rounds, read_state

logger = logging.getLogger(__name__)


class DriveStateTests(unittest.TestCase):
    def test_truncated_state_is_an_error_not_zero(self):
        # /* ===== 步骤1：写一半的状态文件；数据源：临时目录；操作：1) 报错 2) 不按 0 起算 ===== */
        logger.info('开始截断状态文件测试')
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'drive-state.json'
            state_path.write_text('{"date": "2026-12-13", "collected', encoding='utf-8')
            state = read_state(tmp, datetime.now().date().isoformat())
            self.assertIsNone(state['collected_today'])
            self.assertIn('无法读取', state['error'])
        logger.info('截断状态文件测试完成')

    def test_invalid_date_is_an_error(self):
        # /* ===== 步骤2：日期字段写坏；数据源：同构造；操作：1) 不当成「昨天」 ===== */
        logger.info('开始脏日期测试')
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'drive-state.json'
            state_path.write_text(json.dumps({'date': 'not-a-date', 'collected_today': 5}), encoding='utf-8')
            state = read_state(tmp, datetime.now().date().isoformat())
            self.assertIsNone(state['collected_today'])
            self.assertIn('日期无效', state['error'])
        logger.info('脏日期测试完成')

    def test_negative_or_non_integer_count_is_an_error(self):
        # /* ===== 步骤3：计数字段非法；数据源：同构造；操作：1) 报错 ===== */
        logger.info('开始非法计数测试')
        day = datetime.now().date().isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'drive-state.json'
            for bad in (-3, 'x', 1.5, None):
                with self.subTest(value=bad):
                    state_path.write_text(json.dumps({'date': day, 'collected_today': bad}), encoding='utf-8')
                    state = read_state(tmp, day)
                    self.assertIsNone(state['collected_today'])
                    self.assertIn('collected_today', state['error'])
        logger.info('非法计数测试完成')

    def test_previous_day_still_resets(self):
        # /* ===== 步骤4：昨天的正常记录；数据源：同构造；操作：1) 从 0 起算 ===== */
        logger.info('开始隔天归零测试')
        with tempfile.TemporaryDirectory() as tmp:
            state_path = Path(tmp) / 'drive-state.json'
            state_path.write_text(json.dumps({'date': '2026-12-01', 'collected_today': 9}), encoding='utf-8')
            state = read_state(tmp, datetime.now().date().isoformat())
            self.assertEqual(state['collected_today'], 0)
            self.assertIsNone(state['error'])
        logger.info('隔天归零测试完成')

    def test_drive_stops_instead_of_collecting(self):
        # /* ===== 步骤5：状态坏了直接跑；数据源：同构造；操作：1) 抛 ValueError 且不落采集 ===== */
        logger.info('开始驱动循环拒绝启动测试')
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'drive-state.json').write_text('not json', encoding='utf-8')
            with self.assertRaises(ValueError) as caught:
                # 5.0 传入不会被调用的采集入口：目的是走到配额状态检查，
                #     不是真的去采集网络内容。
                drive_rounds(tmp, 1, 1, 1, 1, 1, daily_quota=5, emit=lambda _: None,
                             collector=lambda *a, **k: {'reason': 'target_reached', 'count': 0})
            self.assertIn('配额状态文件', str(caught.exception))
            # 5.1 关键：坏状态不能被覆盖成「今天已采 0 条」。
            self.assertEqual((Path(tmp) / 'drive-state.json').read_text(encoding='utf-8'), 'not json')
        logger.info('驱动循环拒绝启动测试完成')


if __name__ == '__main__':
    unittest.main()