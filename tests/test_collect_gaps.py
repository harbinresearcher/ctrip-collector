import io
import json
import logging
import re
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import Mock, patch

from gap_collect import collect_gaps, idle_reason, run_concurrently

logger = logging.getLogger(__name__)


def object_snapshot(root, identity, total, url=None, kind='sight'):
    # 快照默认带对象链接；传空字符串表示快照里没有链接。
    if url is None:
        url = f'https://you.ctrip.com/sight/a1/{identity}.html'
    data = {'kind': kind, 'resource_id': identity, 'name': f'景点{identity}', 'display_total': total}
    if url:
        data['url'] = url
    (Path(root) / f'{kind}-{identity}-object.json').write_text(json.dumps(data), encoding='utf-8')


def discovery_report(root, name, **fields):
    report = {'objects': [], 'pages': 1, 'listing_total': None, 'complete': False,
              'reason': 'page_budget_reached', 'error': '', 'links_file': ''}
    report.update(fields)
    (Path(root) / name).write_text(json.dumps(report), encoding='utf-8')


def add_rows(root, key, amount):
    with closing(sqlite3.connect(Path(root) / 'network.sqlite3')) as db:
        db.execute('CREATE TABLE IF NOT EXISTS network_reviews (object_key TEXT, comment_id TEXT, data TEXT, fetched_at TEXT)')
        existing = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?', (key,)).fetchone()[0]
        db.executemany('INSERT INTO network_reviews VALUES(?,?,?,?)',
                       [(key, str(existing + index), '{}', 't') for index in range(amount)])
        db.commit()


def collector_writing(amount, seen):
    # 模拟一次成功的网络采集：只写本地库和导出文件，不访问网络。
    # max_new 是每日额度给出的「本次最多新增多少条」，与读取目标 limit 相互独立。
    def collector(url, output, limit, stop, emit, *, max_new=None):
        key = 'sight-' + re.search(r'/(\d+)\.html$', url).group(1)
        rows = min(amount, limit)
        if max_new is not None:
            rows = min(rows, max_new)
        add_rows(output, key, rows)
        paths = {}
        for suffix in ('csv', 'jsonl'):
            path = Path(output) / f'{key}.{suffix}'
            path.write_text('export', encoding='utf-8')
            paths[suffix] = str(path)
        seen.append(url)
        return dict(paths, object_key=key, reason='target_reached', count=rows, new_count=rows,
                    error='', export_error='', complete=False)
    return collector


RESTAURANT_URL = 'https://you.ctrip.com/food/city1/9.html'


def insert_ids(root, key, ids):
    # 直接按指定 comment_id 落库，用来构造「旧记录已经存在」的场景。
    with closing(sqlite3.connect(Path(root) / 'network.sqlite3')) as db:
        # 14.1 与真实表结构一致（主键为对象 + 评论 ID），否则重复插入会把计数做假。
        db.execute('CREATE TABLE IF NOT EXISTS network_reviews (object_key TEXT, comment_id TEXT, '
                   'data TEXT NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(object_key,comment_id))')
        db.executemany('INSERT OR IGNORE INTO network_reviews VALUES(?,?,?,?)',
                       [(key, str(identity), json.dumps({'commentId': identity}), 't')
                        for identity in ids])
        db.commit()


def restaurant_collector(ids, page_size=10, total=100):
    # 真实入库边界：collector 内部的 collect_network 决定写多少条，额度上限由 max_new 传进来。
    from network import collect_network

    pages = [list(ids)[index:index + page_size] for index in range(0, len(ids), page_size)]

    def fetch(index):
        items = pages[index - 1] if index - 1 < len(pages) else []
        return {'code': 200, 'result': {'items': [{'commentId': identity} for identity in items],
                                        'totalCount': total}}

    def collector(url, output, limit, stop, emit, *, max_new=None):
        target = dict(kind='restaurant', resource_id=9, resource_type=12, poi_id=108786,
                      name='餐厅', display_total=total, url=RESTAURANT_URL)
        return collect_network(target, output, limit, stop, emit, fetch=fetch, delay=0,
                               max_new=max_new)
    return collector


class GapCollectTests(unittest.TestCase):
    def test_no_gap_does_not_collect(self):
        # /* ===== 步骤1：核对无缺口；数据源：完整对象；操作：1) 不调用采集 2) 前后 summary 一致 ===== */
        logger.info('开始无缺口不动手测试')
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 1, 2)
            add_rows(folder, 'sight-1', 2)
            collector = Mock(side_effect=AssertionError('无缺口时不该采集'))
            report = collect_gaps(folder, 5, collector=collector)
            collector.assert_not_called()
            self.assertEqual(report['reason'], 'no_gap')
            self.assertEqual((report['selected'], report['processed']), ([], []))
            self.assertEqual(report['before'], report['after'])
            self.assertEqual(report['before']['missing'], 0)
        logger.info('无缺口不动手测试完成')

    def test_candidates_are_sorted_by_missing_and_limited(self):
        # /* ===== 步骤2：核对排序限量；数据源：三个缺口对象；操作：1) 按缺口降序 2) 只处理 gap-limit 个 ===== */
        logger.info('开始缺口排序与限量测试')
        with TemporaryDirectory() as folder:
            for identity, total in ((1, 100), (2, 50), (3, 20)):
                object_snapshot(folder, identity, total)
            seen = []
            report = collect_gaps(folder, 3, gap_limit=2, collector=collector_writing(3, seen))
            self.assertEqual(report['reason'], 'gap_processed')
            # 2.1 缺口 100 和 50 优先，20 那个不处理；顺序稳定。
            self.assertEqual(report['selected'], ['sight-1', 'sight-2'])
            self.assertEqual([item['object_key'] for item in report['processed']], ['sight-1', 'sight-2'])
            self.assertEqual(seen, ['https://you.ctrip.com/sight/a1/1.html',
                                    'https://you.ctrip.com/sight/a1/2.html'])
            self.assertEqual([item['before_missing'] for item in report['processed']], [100, 50])
            self.assertEqual([item['after_collected'] for item in report['processed']], [3, 3])
            self.assertEqual(report['after']['missing'], 170 - 6)
        logger.info('缺口排序与限量测试完成')

    def test_objects_without_url_or_known_target_are_skipped_with_reason(self):
        # /* ===== 步骤3：核对跳过原因；数据源：缺链接与未知目标；操作：1) 不采集 2) 报 gap_url_missing / target_unknown_only ===== */
        logger.info('开始缺链接与未知目标跳过测试')
        with TemporaryDirectory() as folder:
            root = Path(folder)
            discovery_report(root, 'discovery-sight-2-20261126T000000000000Z.json', listing_total=50,
                             objects=[{'kind': 'sight', 'resource_id': 7, 'name': '缺链接', 'comment_count': 10},
                                      {'kind': 'sight', 'resource_id': 8, 'name': '未知目标',
                                       'url': 'https://you.ctrip.com/sight/a1/8.html'}])
            collector = Mock(side_effect=AssertionError('没有可采对象时不该采集'))
            report = collect_gaps(folder, 5, collector=collector)
            collector.assert_not_called()
            self.assertEqual(report['reason'], 'gap_url_missing')
            self.assertEqual(report['processed'], [])
            # 3.1 目标未知的对象仍不计入目标，也不需要续采。
            self.assertEqual(report['before']['unknown_target'], 1)
        with TemporaryDirectory() as folder:
            discovery_report(Path(folder), 'discovery-sight-2-20261126T000000000000Z.json', listing_total=50,
                             objects=[{'kind': 'sight', 'resource_id': 8, 'name': '未知目标',
                                       'url': 'https://you.ctrip.com/sight/a1/8.html'}])
            report = collect_gaps(folder, 5, collector=collector)
            self.assertEqual(report['reason'], 'target_unknown_only')
            self.assertEqual(report['processed'], [])
        with TemporaryDirectory() as folder:
            # 3.2 酒店走专用浏览器并等人工登录，自动续采不拉起它。
            (Path(folder) / 'hotel-5-object.json').write_text(json.dumps(
                {'kind': 'hotel', 'resource_id': 5, 'name': '测试酒店', 'display_total': 8,
                 'url': 'https://hotels.ctrip.com/hotels/5.html'}), encoding='utf-8')
            report = collect_gaps(folder, 5, collector=collector)
            self.assertEqual(report['reason'], 'hotel_object_only')
            self.assertEqual(report['processed'], [])
        # 3.3 没有对象与只有未知目标要分开说。
        self.assertEqual(idle_reason([]), 'no_objects')
        logger.info('缺链接与未知目标跳过测试完成')

    def test_collection_failure_keeps_reason_and_is_not_success(self):
        # /* ===== 步骤4：核对采集失败；数据源：模拟接口错误；操作：1) 保留 reason/error 2) 缺口不变 ===== */
        logger.info('开始采集失败保留原因测试')
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 5, 10)
            collector = Mock(side_effect=RuntimeError('verification required'))
            report = collect_gaps(folder, 5, collector=collector)
            item = report['processed'][0]
            self.assertEqual(item['object_key'], 'sight-5')
            self.assertEqual(item['reason'], 'error')
            self.assertIn('verification required', item['error'])
            self.assertEqual(item['export_error'], '')
            self.assertEqual(item['after_collected'], 0)
            self.assertEqual((item['before_missing'], item['after_missing']), (10, 10))
            self.assertEqual(report['after']['missing'], report['before']['missing'])
            self.assertFalse(report['after']['complete'])
        logger.info('采集失败保留原因测试完成')

    def test_collection_shrinks_missing(self):
        # /* ===== 步骤5：核对缺口下降；数据源：模拟成功采集；操作：1) 重新对账 2) after.missing 小于 before.missing ===== */
        logger.info('开始缺口下降测试')
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 6, 10)
            report = collect_gaps(folder, 5, collector=collector_writing(4, []))
            self.assertLess(report['after']['missing'], report['before']['missing'])
            self.assertEqual((report['before']['missing'], report['after']['missing']), (10, 6))
            self.assertEqual((report['before']['collected'], report['after']['collected']), (0, 4))
            item = report['processed'][0]
            self.assertEqual((item['before_missing'], item['after_collected'], item['reason']),
                             (10, 4, 'target_reached'))
            self.assertFalse(report['after']['complete'])
        logger.info('缺口下降测试完成')

    def test_cli_collect_gaps_uses_existing_collection_entry(self):
        # /* ===== 步骤6：核对命令入口；数据源：本地目录；操作：1) 传入 limit/gap-limit 2) 走既有采集入口 ===== */
        logger.info('开始缺口续采命令测试')
        import app
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 9, 3)
            seen = []
            with patch('sys.argv', ['app.py', '--collect-gaps', '--output', folder,
                                    '--limit', '2', '--gap-limit', '1']), \
                    patch('app.collect_url', side_effect=collector_writing(2, seen)), \
                    patch('sys.stdout', new_callable=io.StringIO) as stdout:
                app.main()
                result = json.loads(stdout.getvalue())
            self.assertEqual(result['reason'], 'gap_processed')
            self.assertEqual(result['selected'], ['sight-9'])
            self.assertEqual((result['before']['missing'], result['after']['missing']), (3, 1))
            self.assertEqual(result['processed'][0]['reason'], 'target_reached')
            self.assertEqual(len(seen), 1)
            self.assertFalse(result['after']['complete'])
        logger.info('缺口续采命令测试完成')

    def test_cli_without_collectable_gap_returns_zero(self):
        # /* ===== 步骤7：核对空跑；数据源：已完整对象；操作：1) 输出 no_gap 2) 不抛错、不采集 ===== */
        logger.info('开始无缺口命令测试')
        import app
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 2, 1)
            add_rows(folder, 'sight-2', 1)
            with patch('sys.argv', ['app.py', '--collect-gaps', '--output', folder, '--limit', '5']), \
                    patch('app.collect_url', side_effect=AssertionError('无缺口时不该采集')), \
                    patch('sys.stdout', new_callable=io.StringIO) as stdout:
                app.main()
                result = json.loads(stdout.getvalue())
            self.assertEqual(result['reason'], 'no_gap')
            self.assertEqual(result['processed'], [])
            self.assertEqual(result['before'], result['after'])
        logger.info('无缺口命令测试完成')

    def test_limit_means_collect_that_many_more(self):
        # /* ===== 步骤7：核对 limit 语义；数据源：已有 30 条的对象；操作：1) 目标=已有+追加 2) 缺口下降 ===== */
        logger.info('开始 limit 追加语义测试')
        seen = []
        with TemporaryDirectory() as folder:
            # 7.0 平台总数 1099，已有 30 条，本次要求再补 10 条 —— 目标必须是 40 而不是 10。
            object_snapshot(folder, 9, 1099)
            add_rows(folder, 'sight-9', 30)
            report = collect_gaps(folder, 10, collector=collector_writing(10, seen))
            self.assertEqual(seen, ['https://you.ctrip.com/sight/a1/9.html'])
            processed = report['processed'][0]
            self.assertEqual(processed['requested_add'], 10)
            self.assertEqual(processed['target_used'], 40)
            self.assertEqual((processed['before_missing'], processed['after_collected'],
                              processed['after_missing']), (1069, 40, 1059))
            self.assertEqual(report['after']['missing'], report['before']['missing'] - 10)

    def test_target_never_exceeds_the_platform_total(self):
        # /* ===== 步骤8：核对上限；数据源：缺口小于追加量；操作：1) 目标封顶 2) 不越采 ===== */
        logger.info('开始目标封顶测试')
        seen = []
        with TemporaryDirectory() as folder:
            # 8.0 平台总数 35、已有 30 条，缺口 5：追加 10 条时目标只能是 35。
            object_snapshot(folder, 8, 35)
            add_rows(folder, 'sight-8', 30)
            report = collect_gaps(folder, 10, collector=collector_writing(10, seen))
            self.assertEqual(report['processed'][0]['target_used'], 35)
            self.assertEqual(report['processed'][0]['after_missing'], 0)


class QuotaRefundSchedulingTests(unittest.TestCase):
    def test_network_collector_caps_new_rows_to_remaining_quota(self):
        # /* ===== 步骤14：真实 collect_network 入库边界；数据源：餐饮 POI 目标；操作：1) 串行 2) 并发 ===== */
        logger.info('开始真实采集额度测试')
        for workers in (1, 2):
            with self.subTest(workers=workers), TemporaryDirectory() as folder:
                # 14.0 已有 3 条旧记录，额度只剩 2 条：最终只能有 5 条，不能写到 8 条。
                object_snapshot(folder, 9, 100, url=RESTAURANT_URL, kind='restaurant')
                insert_ids(folder, 'restaurant-9', ['1', '2', '3'])
                report = collect_gaps(folder, 5, collector=restaurant_collector(range(101, 111)),
                                      workers=workers, quota_remaining=2)
                processed = report['processed'][0]
                self.assertEqual(processed['requested_add'], 2)
                self.assertEqual(processed['after_collected'], 5)
                self.assertEqual(report['after']['collected'] - report['before']['collected'], 2)
                with closing(sqlite3.connect(Path(folder) / 'network.sqlite3')) as db:
                    key = 'restaurant-9'
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?',
                                                (key,)).fetchone()[0], 5)
        logger.info('真实采集额度测试完成')

    def test_old_ids_are_still_read_before_new_ones(self):
        # /* ===== 步骤15：新旧 ID 混合；数据源：第一页含 3 条旧记录 + 新记录；操作：1) 旧记录仍在 2) 只多 2 条 ===== */
        logger.info('开始新旧混合测试')
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 9, 100, url=RESTAURANT_URL, kind='restaurant')
            insert_ids(folder, 'restaurant-9', ['1', '2', '3'])
            # 15.1 响应里先给已有 ID，再给新 ID：不能因为「读到旧记录」就判定空跑，
            #      也不能一次把 10 条新记录全写进去。
            report = collect_gaps(folder, 5, collector=restaurant_collector([1, 2, 3] + list(range(101, 111))),
                                  quota_remaining=2)
            self.assertEqual(report['after']['collected'] - report['before']['collected'], 2)
            with closing(sqlite3.connect(Path(folder) / 'network.sqlite3')) as db:
                key = 'restaurant-9'
                ids = [row[0] for row in db.execute(
                    'SELECT comment_id FROM network_reviews WHERE object_key=? ORDER BY CAST(comment_id AS INTEGER)',
                    (key,))]
            self.assertEqual(ids, ['1', '2', '3', '101', '102'])
        logger.info('新旧混合测试完成')

    def test_serial_path_respects_daily_quota(self):
        # /* ===== 步骤12：串行也受每日额度约束；数据源：额度 2、--limit 5；操作：1) 只补 2 条 ===== */
        logger.info('开始串行额度测试')
        seen = []

        def collector(url, output, target, stop, emit, *, max_new=None):
            # 12.0 与真实采集一致：第三个参数是「对象总目标」，实际只补 目标 - 已有 条。
            key = 'sight-' + re.search(r'/(\d+)\.html$', url).group(1)
            with closing(sqlite3.connect(Path(output) / 'network.sqlite3')) as db:
                existing = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?',
                                      (key,)).fetchone()[0]
            rows = max(0, target - existing)
            # 12.0.1 真实采集按「允许新增量」卡入库边界；额度只剩 2 条时最多只写 2 条新记录。
            if max_new is not None:
                rows = min(rows, max_new)
            add_rows(output, key, rows)
            seen.append((url, target, rows))
            return {'object_key': key, 'reason': 'target_reached', 'count': existing + rows,
                    'new_count': rows, 'error': '', 'export_error': '', 'complete': False}

        with TemporaryDirectory() as folder:
            # 12.1 平台总数 100、已有 3 条；额度只剩 2 条时这次最多再新增 2 条。
            object_snapshot(folder, 12, 100)
            add_rows(folder, 'sight-12', 3)
            report = collect_gaps(folder, 5, collector=collector, quota_remaining=2)
            processed = report['processed'][0]
            self.assertEqual(seen[0][1], 5)
            self.assertEqual(processed['requested_add'], 2)
            self.assertEqual(processed['after_collected'], 5)
            self.assertEqual(report['after']['collected'] - report['before']['collected'], 2)
        logger.info('串行额度测试完成')

    def test_serial_path_stops_when_quota_already_used_up(self):
        # /* ===== 步骤13：额度为 0；数据源：有缺口的对象；操作：1) 一个请求都不发 ===== */
        logger.info('开始串行零额度测试')
        collector = Mock(side_effect=AssertionError('额度为 0 时不该采集'))
        with TemporaryDirectory() as folder:
            object_snapshot(folder, 13, 100)
            report = collect_gaps(folder, 5, collector=collector, quota_remaining=0)
            collector.assert_not_called()
            self.assertEqual(report['processed'], [])
        logger.info('串行零额度测试完成')

    def test_refund_after_exhaustion_still_runs_queued_objects(self):
        # /* ===== 步骤9：额度被占满后退回；数据源：4 个对象、额度 1；操作：1) 排队对象不能被取消 ===== */
        logger.info('开始退款后继续调度测试')
        selected = [{'object_key': f'sight-{index}', 'target': 100, 'collected': 0,
                     'missing': 1, 'url': f'https://you.ctrip.com/sight/a1/{index}.html'}
                    for index in range(1, 5)]
        started = []

        def run_object(obj, add):
            started.append(obj['object_key'])
            # 9.1 每个对象都没拿到新数据，额度全部按实测新增退回，所以后面的对象仍然可以跑。
            return add, {'reason': 'ok', 'new_count': 0}

        runs, halted = run_concurrently(selected, 1, 2, Event(), lambda text: None,
                                        run_object, 1)
        # 9.2 旧实现额度耗尽时清空队列：第二个对象起全部丢失，只跑 sight-1。
        self.assertEqual(sorted(started), ['sight-1', 'sight-2', 'sight-3', 'sight-4'])
        self.assertEqual([row[0]['object_key'] for row in runs],
                         ['sight-1', 'sight-2', 'sight-3', 'sight-4'])
        self.assertIsNone(halted)
        logger.info('退款后继续调度测试完成')

    def test_exhausted_quota_without_refund_still_stops(self):
        # /* ===== 步骤10：额度用尽且没有退款；数据源：3 个对象、额度 1；操作：1) 只跑 1 个 2) 有提示 ===== */
        logger.info('开始额度真耗尽测试')
        selected = [{'object_key': f'sight-{index}', 'target': 100, 'collected': 0,
                     'missing': 3, 'url': f'https://you.ctrip.com/sight/a1/{index}.html'}
                    for index in range(1, 4)]
        started = []
        messages = []

        def run_object(obj, add):
            started.append(obj['object_key'])
            return add, {'reason': 'ok', 'new_count': add}

        runs, _ = run_concurrently(selected, 3, 1, Event(), messages.append, run_object, 1)
        self.assertEqual(started, ['sight-1'])
        self.assertEqual(len(runs), 1)
        self.assertTrue(any('配额到点' in message for message in messages), messages)
        logger.info('额度真耗尽测试完成')

    def test_keyboard_interrupt_reaches_running_workers(self):
        # /* ===== 步骤11：主线程中断；数据源：在途对象；操作：1) 先置停止位 2) 工作线程能观察到 ===== */
        logger.info('开始中断信号测试')
        selected = [{'object_key': 'sight-1', 'target': 100, 'collected': 0, 'missing': 3,
                     'url': 'https://you.ctrip.com/sight/a1/1.html'}]
        stop = Event()
        observed = []

        def run_object(obj, add):
            # 11.1 模拟一个还在翻页的采集：只有收到停止信号才会立刻结束。
            observed.append(stop.wait(5))
            return add, {'reason': 'stopped', 'new_count': 0}

        def interrupted_wait(pending, **kwargs):
            raise KeyboardInterrupt

        with patch('gap_collect.wait', side_effect=interrupted_wait):
            with self.assertRaises(KeyboardInterrupt):
                run_concurrently(selected, 3, 1, stop, lambda text: None, run_object, None)
        # 11.2 旧实现不置位：工作线程要等满 5 秒超时才结束，这里会是 [False]。
        self.assertEqual(observed, [True])
        self.assertTrue(stop.is_set())
        logger.info('中断信号测试完成')
