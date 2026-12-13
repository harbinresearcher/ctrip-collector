"""采集产物不能被误提交：.gitignore 必须覆盖常见的落盘文件名。"""
import fnmatch
import logging
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent

SAMPLES = (
    'report-20261213T000000-aaaaaa.json',
    'discovery-sight-abc.json',
    'sight-110142-object.json',
    'hotel-110142-object.json',
    'sight-booking-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json',
    'sight-booking-batch-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json',
    'sight-booking-batch-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.csv',
    'sight-photo-gallery-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.pending.sqlite3',
    'app-screenshot-ocr-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json',
    'app-review-replay-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.csv',
    'audit-history.jsonl',
    'audit-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json',
    'coverage-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.json',
    'reviews.sqlite3',
    'network.sqlite3',
    'workbench-runs.sqlite3',
    'drive-state.json',
    'sight-native-media-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.zip',
    'hotel-review-bundle-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.zip',
    'raw/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/00001.xml',
    'media/aaaa.png',
)


def patterns():
    lines = []
    for raw in (ROOT / '.gitignore').read_text(encoding='utf-8').splitlines():
        line = raw.strip()
        if line and not line.startswith('#'):
            lines.append(line)
    return lines


def ignored(name):
    for pattern in patterns():
        if pattern.endswith('/'):
            if name.startswith(pattern) or f'/{pattern}' in f'/{name}':
                return True
        elif '/' in pattern:
            if fnmatch.fnmatch(name, pattern):
                return True
        elif fnmatch.fnmatch(name.rsplit('/', 1)[-1], pattern):
            return True
    return False


class IgnoreArtifactsTests(unittest.TestCase):
    def test_collected_artifacts_are_ignored(self):
        # /* ===== 步骤1：逐个产物名核对；数据源：.gitignore；操作：1) 必须被某条规则覆盖 ===== */
        logger.info('开始采集产物忽略规则测试')
        missing = [name for name in SAMPLES if not ignored(name)]
        # 1.1 落盘产物进仓库等于把抓到的内容提交上去。
        self.assertEqual(missing, [], f'.gitignore 未覆盖：{missing}')
        logger.info('采集产物忽略规则测试完成')

    def test_source_files_are_not_ignored(self):
        # /* ===== 步骤2：源码不能被误伤 ===== */
        logger.info('开始源码未误伤测试')
        for name in ('app.py', 'core.py', 'workbench_server.py', 'tests/test_core.py',
                     'tests/fixtures/hotel-comments.xml', 'README.md'):
            with self.subTest(name=name):
                self.assertFalse(ignored(name), name)
        logger.info('源码未误伤测试完成')


if __name__ == '__main__':
    unittest.main()