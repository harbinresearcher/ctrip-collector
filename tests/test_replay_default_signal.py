"""离线重读入口：不传停止信号/输出回调时不该抛 AttributeError。"""
import logging
import sqlite3
import tempfile
import unittest
from pathlib import Path

from sight_review_replay import replay_app_reviews, replay_sight_reviews

logger = logging.getLogger(__name__)


class ReplayDefaultSignalTests(unittest.TestCase):
    def _folder(self, tmp):
        # 目录里要有本地点评库，否则会先报「数据库不可用」。
        sqlite3.connect(str(Path(tmp) / 'reviews.sqlite3')).close()
        return Path(tmp)

    def test_app_replay_without_stop_or_emit(self):
        # /* ===== 步骤1：不传 stop/emit 直接调用；数据源：空库目录；操作：1) 只报「没有可重读」 ===== */
        logger.info('开始重读默认信号测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp)
            # 1.1 原实现 `stop.is_set()` 抛 'NoneType' object has no attribute 'is_set'，
            #     根本走不到「没有可重读的已保存点评」这条正常提示。
            with self.assertRaises(ValueError) as caught:
                replay_app_reviews(folder, None, None, kinds=('sight',))
            self.assertNotIsInstance(caught.exception, AttributeError)
            self.assertIn('没有可重读', str(caught.exception))
        logger.info('重读默认信号测试完成')

    def test_legacy_replay_without_stop_or_emit(self):
        # /* ===== 步骤2：旧口径入口同样适用 ===== */
        logger.info('开始旧口径重读测试')
        with tempfile.TemporaryDirectory() as tmp:
            folder = self._folder(tmp)
            with self.assertRaises(ValueError) as caught:
                replay_sight_reviews(folder, None, None)
            self.assertNotIsInstance(caught.exception, AttributeError)
        logger.info('旧口径重读测试完成')


if __name__ == '__main__':
    unittest.main()