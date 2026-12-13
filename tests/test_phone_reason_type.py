"""手机报告里的 reason 必须是字符串，坏类型要计入坏证据。"""
import json
import logging
import tempfile
import unittest
from pathlib import Path

from coverage_audit import write_coverage_audit

logger = logging.getLogger(__name__)


def report(folder, name, **fields):
    data = {'kind': 'sight', 'object_id': '110142', 'place': '松桦恋', 'channel': 'android',
            'reason': 'no_review_entry', 'target': 3, 'count': 1}
    data.update(fields)
    (folder / name).write_text(json.dumps(data, ensure_ascii=False), encoding='utf-8')


class PhoneReasonTypeTests(unittest.TestCase):
    def test_dict_reason_is_counted_as_invalid(self):
        # /* ===== 步骤1：reason 写成对象；数据源：临时目录；操作：1) 计入坏证据 2) 不进状态 ===== */
        logger.info('开始非字符串 reason 测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report(folder, 'report-20261213T000000-aaaaaa.json', reason={'a': 1})
            audit = write_coverage_audit(folder, persist=False)
            # 1.1 关键：不能把它当成一个「未知原因」挂到对象上。
            self.assertEqual(audit['invalid_evidence_files'], 1)
            reasons = [obj.get('latest_phone_reason') for obj in audit['objects']]
            self.assertFalse(any(isinstance(reason, (dict, list)) for reason in reasons))
        logger.info('非字符串 reason 测试完成')

    def test_normal_reason_still_works(self):
        # /* ===== 步骤2：正常字符串；数据源：同构造；操作：1) 照常入库 ===== */
        logger.info('开始正常 reason 回归测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report(folder, 'report-20261213T000000-bbbbbb.json')
            audit = write_coverage_audit(folder, persist=False)
            self.assertEqual(audit['invalid_evidence_files'], 0)
            row = next(obj for obj in audit['objects'] if obj['object_key'] == 'sight-110142')
            self.assertEqual(row['latest_phone_reason'], 'no_review_entry')
        logger.info('正常 reason 回归测试完成')

    def test_identity_fields_must_have_right_types(self):
        # /* ===== 步骤3：身份字段类型不对；数据源：同构造；操作：1) 计入坏证据 2) 不建对象行 ===== */
        logger.info('开始身份字段类型测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report(folder, 'report-20261213T000000-cccccc.json',
                   identity_id_verified='true', identity_source=123, identity_verification=5)
            audit = write_coverage_audit(folder, persist=False)
            # 3.1 关键：字符串 "true" 会让「设备侧核过 ID」永远为假，不能算有效证据。
            self.assertEqual(audit['invalid_evidence_files'], 1)
            self.assertEqual([obj['object_key'] for obj in audit['objects']], [])
        logger.info('身份字段类型测试完成')

    def test_valid_identity_fields_are_kept(self):
        # /* ===== 步骤4：类型正确；数据源：同构造；操作：1) 身份入库 ===== */
        logger.info('开始身份字段正常回归测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            report(folder, 'report-20261213T000000-dddddd.json',
                   identity_id_verified=False, identity_source='screen_title',
                   identity_verification='screen_title_name_only')
            audit = write_coverage_audit(folder, persist=False)
            self.assertEqual(audit['invalid_evidence_files'], 0)
            row = next(obj for obj in audit['objects'] if obj['object_key'] == 'sight-110142')
            self.assertEqual(row['phone_identity']['verification'], 'screen_title_name_only')
        logger.info('身份字段正常回归测试完成')


if __name__ == '__main__':
    unittest.main()