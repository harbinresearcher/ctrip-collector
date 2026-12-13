"""版本号必须一致：AGENTS.md / README.md / docs/DEPLOYMENT.md。"""
import logging
import re
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


def version_in(name, pattern):
    text = (ROOT / name).read_text(encoding='utf-8')
    match = re.search(pattern, text)
    return match.group(1) if match else None


class VersionConsistencyTests(unittest.TestCase):
    def test_docs_agree_on_version(self):
        # /* ===== 步骤1：三处版本号；数据源：文档；操作：1) 必须完全一致 ===== */
        logger.info('开始版本号一致性测试')
        versions = {
            'AGENTS.md': version_in('AGENTS.md', r'当前版本 `([0-9]+\.[0-9]+\.[0-9]+)`'),
            'README.md': version_in('README.md', r'当前版本 \*\*([0-9]+\.[0-9]+\.[0-9]+)\*\*'),
            'DEPLOYMENT.md': version_in('docs/DEPLOYMENT.md',
                                        r"installerVersion\s*=\s*'([0-9]+\.[0-9]+\.[0-9]+)'"),
        }
        # 1.1 版本号对不上时，按文档打包出来的安装程序版本是错的。
        self.assertTrue(all(versions.values()), f'有文档没找到版本号：{versions}')
        self.assertEqual(len(set(versions.values())), 1, f'版本号不一致：{versions}')
        logger.info('版本号一致性测试完成：%s', versions['README.md'])


if __name__ == '__main__':
    unittest.main()