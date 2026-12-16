"""打包版的默认数据目录必须与开始菜单快捷方式一致（%LOCALAPPDATA%\\CtripCollector\\data）。

旧实现按 exe 所在目录推，直接双击 exe 时数据落到 versions\\<版本>\\data，
与快捷方式看到的目录不同，卸载还会跟着版本目录一起删掉。
"""
import logging
import unittest

from app import default_output_dir

logger = logging.getLogger(__name__)


class DefaultOutputTests(unittest.TestCase):
    def test_source_run_uses_repo_data(self):
        # /* ===== 步骤1：源码运行；数据源：构造参数；操作：1) 返回 <项目>/data ===== */
        logger.info('开始源码默认目录用例')
        result = default_output_dir(frozen=False, home=r'D:\repo')
        self.assertEqual(str(result), r'D:\repo\data')
        logger.info('源码默认目录用例完成')

    def test_packaged_run_uses_localappdata(self):
        # /* ===== 步骤2：打包运行；操作：1) 与快捷方式同一条路径 ===== */
        logger.info('开始打包默认目录用例')
        result = default_output_dir(frozen=True, home=r'C:\Program\versions\0.71.0',
                                    localappdata=r'C:\Users\u\AppData\Local')
        self.assertEqual(str(result), r'C:\Users\u\AppData\Local\CtripCollector\data')
        logger.info('打包默认目录用例完成')

    def test_packaged_without_localappdata_falls_back(self):
        # /* ===== 步骤3：环境变量缺失时回退到 exe 目录，不抛异常 ===== */
        logger.info('开始回退用例')
        result = default_output_dir(frozen=True, home=r'C:\Program', localappdata='')
        self.assertEqual(str(result), r'C:\Program\data')
        logger.info('回退用例完成')

    def test_matches_installer_shortcut(self):
        # /* ===== 步骤4：与安装脚本里快捷方式的 --output 保持同一口径 ===== */
        logger.info('开始安装脚本一致性用例')
        from pathlib import Path
        script = (Path(__file__).resolve().parent.parent / 'installer' / 'CtripCollector.iss').read_text(encoding='utf-8')
        self.assertIn('--output ""{localappdata}\\CtripCollector\\data""', script)
        logger.info('安装脚本一致性用例完成')


if __name__ == '__main__':
    unittest.main()