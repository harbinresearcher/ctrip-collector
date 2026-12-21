"""持久批量任务；达到条数目标与全量完成分开记录。"""
from contextlib import closing
import hashlib
import http.client
import json
import logging
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Event

from network import blocked_status, canonical_url

logger = logging.getLogger(__name__)


def export_hashes(result, output):
    # /* ===== 步骤1：核验导出；数据源：采集结果；操作：1) 限定输出目录 2) 计算文件摘要 ===== */
    logger.info('开始核验批任务导出')
    hashes = {}
    for kind in ('csv', 'jsonl'):
        path = Path(result[kind]).resolve()
        if path.parent != output:
            raise ValueError('导出文件不在任务输出目录')
        with path.open('rb') as stream:
            hashes[path.name] = hashlib.file_digest(stream, 'sha256').hexdigest()
    logger.info('批任务导出核验完成')
    return hashes


def verified_target(result, hashes, output, limit):
    # /* ===== 步骤2：核对重启证据；数据源：数据库和文件；操作：1) 核对条数 2) 核对导出摘要 ===== */
    logger.info('开始核对批任务完成证据')
    valid = False
    # 2.1 旧餐饮网络结果不能证明已检查升级后的网页通道。
    if (result.get('object_key', '').startswith('restaurant-')
            and result.get('source_method') in {'public_comment_api', 'public_restaurant_poi_api'}
            and result.get('restaurant_request_revision') != 2):
        logger.info('餐饮请求已升级，需要重新核验')
        return False
    try:
        if result.get('reason') == 'target_reached' and not result.get('error') and not result.get('export_error'):
            database = output / 'network.sqlite3'
            with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
                count = db.execute('SELECT COUNT(*) FROM network_reviews WHERE object_key=?',
                                   (result['object_key'],)).fetchone()[0]
            valid = count >= limit and bool(hashes) and export_hashes(result, output) == hashes
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError):
        valid = False
    logger.info('批任务完成证据核对结束：%s', valid)
    return valid


def collect_batch(urls, output, limit, collector, stop=None, emit=None, *, refresh=False, max_new=None):
    # /* ===== 步骤3：建立持久任务；数据源：用户清单；操作：1) 去重 2) 按目标条数隔离状态 ===== */
    logger.info('开始批量任务')
    if limit < 1:
        raise ValueError('目标条数必须大于零')
    if max_new is not None and (type(max_new) is not int or max_new < 1):
        raise ValueError('允许新增条数必须是正整数')
    if type(refresh) is not bool:
        raise ValueError('刷新选项必须为布尔值')
    urls = list(dict.fromkeys(canonical_url(url) for url in urls))
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    stop, emit = stop or Event(), emit or logger.info
    report = {'total': len(urls), 'processed': 0, 'skipped': 0, 'failed': 0, 'reason': 'queue_exhausted',
              'complete': False, 'results': [], 'reused_results': [], 'error': '', 'refresh_requested': refresh,
              'task_database': str(output / 'batch.sqlite3')}
    with closing(sqlite3.connect(output / 'batch.sqlite3', timeout=30)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS tasks (url TEXT, target INTEGER, status TEXT, result TEXT, hashes TEXT, updated_at TEXT, PRIMARY KEY(url,target))')
        db.commit()
        # 3.1 逐对象提交；崩溃留下的running任务下次重试，复用评论库去重。
        for url in urls:
            if stop.is_set():
                report['reason'] = 'cancelled'
                break
            row = db.execute('SELECT result,hashes FROM tasks WHERE url=? AND target=? AND status=?',
                             (url, limit, 'target_reached')).fetchone()
            saved = json.loads(row[0]) if row and not refresh else None
            if saved and verified_target(saved, json.loads(row[1]), output, limit):
                report['skipped'] += 1
                report['reused_results'].append(saved)
                emit('已核验已有数据，跳过：' + url)
                continue
            now = datetime.now(timezone.utc).isoformat()
            with db:
                db.execute('INSERT OR REPLACE INTO tasks VALUES (?,?,?,?,?,?)', (url, limit, 'running', '{}', '{}', now))
            result = None
            for attempt in (1, 2):
                try:
                    # 3.1.1 显式刷新跳过旧完成证据，并传递刷新语义给底层采集器。
                    # 3.1.1 刷新与新增上限都只是转发给底层采集器，目标条数 limit 保持不变。
                    options = {}
                    if refresh:
                        options['refresh'] = True
                    if max_new is not None:
                        options['max_new'] = max_new
                    result = (collector(url, output, limit, stop, emit, **options) if options
                              else collector(url, output, limit, stop, emit))
                    break
                except Exception as exc:
                    # 3.1.2 读取阶段被拦（如 432）由 blocked_status 判定；瞬时读取错误
                    #       （IncompleteRead / 连接重置 / 超时）先重试一次再记失败。
                    signal = blocked_status(exc)
                    if signal is None and attempt == 1 and isinstance(
                            exc, (http.client.IncompleteRead, TimeoutError, ConnectionResetError, OSError)):
                        emit('读取失败，重试一次：' + str(exc)[:120])
                        continue
                    result = {'reason': 'error', 'error': f'{type(exc).__name__}: {exc}',
                              'export_error': '', 'complete': False}
                    if signal is not None:
                        result['blocked'], result['blocked_status'] = True, str(signal)
                    break
            hashes = {}
            # 3.2 仅在成功导出后允许下次跳过；摘要失败保留错误并停止后续请求。
            if result.get('reason') == 'target_reached' and not result.get('error') and not result.get('export_error'):
                try:
                    hashes = export_hashes(result, output)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    result['export_error'] = str(exc)
            with db:
                db.execute('UPDATE tasks SET status=?,result=?,hashes=?,updated_at=? WHERE url=? AND target=?',
                           (result['reason'], json.dumps(result, ensure_ascii=False), json.dumps(hashes),
                            datetime.now(timezone.utc).isoformat(), url, limit))
            report['processed'] += 1
            report['results'].append(result)
            if result.get('reason') == 'error' or result.get('error') or result.get('export_error'):
                # 3.3.1 单对象失败只记一笔，继续下一个对象（真机实测：IncompleteRead
                #       曾让 62 个对象白白没跑）；只有被平台拦住或用户取消才停整轮。
                report['failed'] += 1
                report['error'] = result.get('error') or result.get('export_error') or '采集失败'
                if result.get('blocked'):
                    report['reason'] = 'blocked'
                    break
                continue
            if result.get('reason') == 'cancelled':
                report['reason'] = 'cancelled'
                break
    # 3.2.5 有失败但不是被拦/取消时，整轮标 partial：让调用方看到「跑完了但不全」，
    #       而不是 queue_exhausted（后者会被读成「都采到了」）。
    if report['failed'] and report['reason'] == 'queue_exhausted':
        report['reason'] = 'partial'
    # 3.3 本次清单执行结束不证明平台数据完整。
    # 3.4 报告原子写入；写不进去时已处理结果仍随返回值交给调用方。
    report_path = output / 'batch-report.json'
    temporary = report_path.with_name(report_path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(report_path)
    except OSError as exc:
        report['export_error'] = str(exc)
        logger.warning('批任务报告写入失败，结果仍返回：%s', exc)
    finally:
        temporary.unlink(missing_ok=True)
    logger.info('批量任务结束：%s', report['reason'])
    return report
