"""ZIP 成员写出的 JSON 文本（research_zip.json_bytes）的两个约定。

变异测试发现：允许写 NaN，或去掉行尾换行，全量用例都不会红。
NaN/Infinity 不是合法 JSON，读回去的 `json.loads` 会直接报错；行尾换行是产物里
「每份 JSON 都以换行结束」的约定（diff 友好，追加内容时不会粘行）。
"""
import io
import json
import logging
import unittest
import zipfile

from research_zip import artifact_info, json_bytes

logger = logging.getLogger(__name__)


class JsonBytesTests(unittest.TestCase):
    def test_compact_rules(self):
        # /* ===== 步骤1：基本约定；数据源：中文与嵌套结构；操作：1) 缩进 2) 不转义中文 3) 结尾换行 ===== */
        logger.info('开始基本约定用例')
        data = json_bytes({'名称': '长白山', 'items': [1, 2]})
        self.assertTrue(data.endswith(b'\n'))
        self.assertFalse(data.endswith(b'\n\n'))
        self.assertIn('长白山'.encode('utf-8'), data)          # ensure_ascii=False
        self.assertIn(b'\n  ', data)                          # indent=2
        self.assertEqual(json.loads(data.decode('utf-8')), {'名称': '长白山', 'items': [1, 2]})
        logger.info('基本约定用例完成')

    def test_nan_and_infinity_are_refused(self):
        # /* ===== 步骤2：非法数值；数据源：NaN / Infinity / -Infinity；操作：1) 抛 ValueError ===== */
        logger.info('开始非法数值用例')
        for bad in (float('nan'), float('inf'), float('-inf')):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    json_bytes({'value': bad})
        logger.info('非法数值用例完成')


class ArtifactInfoTests(unittest.TestCase):
    def test_metadata_matches_written_member(self):
        # /* ===== 步骤3：元数据；数据源：含中文的文本流；操作：1) 摘要/字节数正确 2) ZIP 内内容一致 ===== */
        logger.info('开始元数据用例')
        payload = '第一行\n第二行\n'.encode('utf-8')
        stream = io.BytesIO(payload)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            info = artifact_info('notes.txt', stream, archive)
        self.assertEqual(info['file'], 'notes.txt')
        self.assertEqual(info['bytes'], len(payload))
        self.assertEqual(len(info['sha256']), 64)
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            self.assertEqual(archive.read('notes.txt'), payload)
        # 3.1 现有实现是把流从头复制到底，结束后停在该流末尾；调用方若要复用需自行 seek。
        self.assertEqual(stream.tell(), len(payload))
        logger.info('元数据用例完成')


if __name__ == '__main__':
    unittest.main()
