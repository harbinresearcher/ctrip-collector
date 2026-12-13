"""工作台前端引用的接口必须都在服务端实现（防死按钮）。"""
import logging
import re
import unittest
from pathlib import Path

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent


class WorkbenchRouteTests(unittest.TestCase):
    def test_every_ui_route_exists_on_server(self):
        # /* ===== 步骤1：抽出前端引用的接口；数据源：workbench.html；操作：1) 与服务端路径比对 ===== */
        logger.info('开始前端接口比对')
        html = (ROOT / 'workbench.html').read_text(encoding='utf-8')
        server = (ROOT / 'workbench_server.py').read_text(encoding='utf-8')
        referenced = sorted(set(re.findall(r"['\"`](/api/[A-Za-z0-9._-]+)", html)))
        implemented = set(re.findall(r"'(/api/[A-Za-z0-9._-]+)'", server))
        # 1.1 前端写了接口但服务端没有 → 点下去必然 404，用户看到的是死按钮。
        missing = [route for route in referenced if route not in implemented]
        self.assertEqual(missing, [], f'前端引用了未实现的接口：{missing}')
        self.assertGreater(len(referenced), 20, '前端接口数量异常，检查抽取规则')
        logger.info('前端接口比对完成：%s 个', len(referenced))


if __name__ == '__main__':
    unittest.main()