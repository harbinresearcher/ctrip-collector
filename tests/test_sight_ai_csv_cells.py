"""景点 AI 总结 CSV 的多字段公式防护与特殊字符（issue #66）。

用合成 bundle 调用真实 sight_queue_ai_csv，逐字段核对：前导空白 + `=`/`+`/`-`/`@` 会被加防护前缀，
其余内容原样保留；BOM、行顺序、position、空值以及「原始入参未被改写」一并验证。
预期值全部手写，不用生产函数反推。
"""
import csv
import io
import logging
import unittest

from sight_queue_ai_export import sight_queue_ai_csv

logger = logging.getLogger(__name__)
QUEUE_ID = '0123456789abcdef0123456789abcdef'
HEADER = ['queue_id', 'object_ref', 'name', 'status', 'summary_state', 'section_count',
          'position', 'topic', 'body', 'score_text', 'review_count_text', 'image_count_display']


def item(name='长白山万达滑雪场', sections=None, score='4.7', count='1.2万条点评', images=8, **overrides):
    base = {
        'object_ref': 'sight-136039',
        'name': name,
        'status': 'saved',
        'summary_state': 'complete',
        'section_count': len(sections) if sections is not None else 0,
        'review_display': {'score_text': score, 'count_text': count},
        'ai_selected_images': {'display_count': images},
        'sections': sections if sections is not None else [],
    }
    base.update(overrides)
    return base


def bundle(*items):
    return {'queue_id': QUEUE_ID, 'items': list(items)}


def export(payload):
    raw = sight_queue_ai_csv(payload)
    rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
    return raw, rows


class FormulaGuardTests(unittest.TestCase):
    def test_every_field_gets_a_guard_prefix(self):
        # /* ===== 步骤1：五个字段同时带前导空白与 =+-@；数据源：合成 bundle；操作：1) 每列都加前缀 ===== */
        logger.info('开始全字段防护用例')
        payload = bundle(item(name='  =HYPERLINK("x")', score=' +4.7', count=' -1.2万条', images=7,
                              sections=[{'topic': ' @位置', 'body': ' - 离雪场很近'}]))
        raw, rows = export(payload)
        self.assertTrue(raw.startswith(b'\xef\xbb\xbf'))
        self.assertEqual(list(rows[0]), HEADER)
        row = rows[0]
        # 1.1 前缀加在最前面，原内容（含前导空白）一字不改。
        self.assertEqual(row['name'], "'  =HYPERLINK(\"x\")")
        self.assertEqual(row['topic'], "' @位置")
        self.assertEqual(row['body'], "' - 离雪场很近")
        self.assertEqual(row['score_text'], "' +4.7")
        self.assertEqual(row['review_count_text'], "' -1.2万条")
        logger.info('全字段防护用例完成')

    def test_all_four_trigger_characters_are_guarded(self):
        # /* ===== 步骤2：四个触发字符逐个确认；数据源：=、+、-、@；操作：1) 都加 ' 前缀 ===== */
        logger.info('开始四字符用例')
        for trigger in ('=', '+', '-', '@'):
            with self.subTest(trigger=trigger):
                payload = bundle(item(name=trigger + '值', sections=[{'topic': trigger + 't', 'body': trigger + 'b'}]))
                _, rows = export(payload)
                self.assertEqual(rows[0]['name'], "'" + trigger + '值')
                self.assertEqual(rows[0]['topic'], "'" + trigger + 't')
                self.assertEqual(rows[0]['body'], "'" + trigger + 'b')
        logger.info('四字符用例完成')

    def test_number_cells_are_not_text_padded(self):
        # /* ===== 步骤3：数值列；数据源：section_count=1、index=1、图片数=8；操作：1) 原样是数字 ===== */
        logger.info('开始数值列用例')
        _, rows = export(bundle(item(sections=[{'topic': '位置', 'body': '离雪场很近'}])))
        self.assertEqual(rows[0]['section_count'], '1')
        self.assertEqual(rows[0]['position'], '1')
        self.assertEqual(rows[0]['image_count_display'], '8')
        logger.info('数值列用例完成')


class StructureTests(unittest.TestCase):
    def test_multiple_sections_keep_order_and_position(self):
        # /* ===== 步骤4：多段；数据源：三段；操作：1) 行顺序与 position 1..3 一致 ===== */
        logger.info('开始多段用例')
        sections = [{'topic': '位置', 'body': '离雪场很近'},
                    {'topic': '设施', 'body': '有雪具租赁'},
                    {'topic': '价格', 'body': '平日更便宜'}]
        _, rows = export(bundle(item(sections=sections)))
        self.assertEqual([row['position'] for row in rows], ['1', '2', '3'])
        self.assertEqual([row['topic'] for row in rows], ['位置', '设施', '价格'])
        self.assertEqual({row['name'] for row in rows}, {'长白山万达滑雪场'})
        self.assertEqual(len({row['queue_id'] for row in rows}), 1)
        logger.info('多段用例完成')

    def test_item_without_sections_still_emits_one_row(self):
        # /* ===== 步骤5：无段落；数据源：sections=[]；操作：1) 仍一行 2) position 为空 ===== */
        logger.info('开始无段落用例')
        _, rows = export(bundle(item(sections=[])))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['position'], '')
        self.assertEqual(rows[0]['topic'], '')
        self.assertEqual(rows[0]['body'], '')
        logger.info('无段落用例完成')

    def test_chinese_quotes_commas_and_newlines_survive(self):
        # /* ===== 步骤6：特殊字符；数据源：引号/逗号/换行/中文；操作：1) 回读一致 ===== */
        logger.info('开始特殊字符用例')
        body = '第一行，"引号" 与, 逗号\n第二行'
        _, rows = export(bundle(item(name='长白山"万达",滑雪场', sections=[{'topic': '正文', 'body': body}])))
        self.assertEqual(rows[0]['name'], '长白山"万达",滑雪场')
        self.assertEqual(rows[0]['body'], body)
        self.assertEqual(rows[0]['topic'], '正文')
        logger.info('特殊字符用例完成')

    def test_missing_optional_fields_become_empty_cells(self):
        # /* ===== 步骤7：缺字段；数据源：没有 review_display / ai_selected_images；操作：1) 留空 ===== */
        logger.info('开始缺字段用例')
        bare = {'object_ref': 'sight-1', 'name': '某景点', 'status': 'saved'}
        raw = sight_queue_ai_csv({'queue_id': QUEUE_ID, 'items': [bare]})
        rows = list(csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))))
        self.assertEqual(rows[0]['score_text'], '')
        self.assertEqual(rows[0]['review_count_text'], '')
        self.assertEqual(rows[0]['image_count_display'], '')
        self.assertEqual(rows[0]['position'], '')
        logger.info('缺字段用例完成')

    def test_input_bundle_is_not_modified(self):
        # /* ===== 步骤8：入参不变；数据源：带公式的字符串；操作：1) 导出后原对象仍是原值 ===== */
        logger.info('开始入参不变用例')
        section = {'topic': '=位置', 'body': '  @正文'}
        payload = bundle(item(name='  =名称', sections=[section]))
        before = (payload['items'][0]['name'], section['topic'], section['body'])
        sight_queue_ai_csv(payload)
        self.assertEqual((payload['items'][0]['name'], section['topic'], section['body']), before)
        logger.info('入参不变用例完成')


if __name__ == '__main__':
    unittest.main()