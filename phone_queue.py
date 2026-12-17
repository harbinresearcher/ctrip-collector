"""手机侧缺口队列：只读对账与手机库，列出下一步该在手机上采哪个对象。

只读：不连接设备、不访问网络。对象清单、链接与网页通道的被拦状态来自
coverage_audit.write_coverage_audit 的落盘对账；手机侧已采数来自 reviews.sqlite3 的
reviews_scoped；手机侧目标数来自手机报告里「全部」筛选的精确计数。拿不到目标就是
未知，不拿已采数冒充目标。

网页通道的 channel_capped 不等于手机侧采尽：网页到顶时手机正是剩下的通道，
所以本队列保留手机侧缺口。当日停滞、明确暂无评分或要求人工验证的对象单独提示，
以后可以再次检查。
"""
import logging
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from android_coverage import local_file
from coverage_audit import (KINDS, OBJECT_KEY, blocked_today, confirmed_phone_no_review_entry,
                            phone_all_label, phone_comparison_total, read_evidence, write_coverage_audit)

logger = logging.getLogger(__name__)


def command_prefix():
    # /* ===== 步骤0：命令前缀；数据源：运行形态；操作：1) 打包版指向安装的 exe 2) 源码版用 python ===== */
    # 0.1 安装包里没有 python 与 app.py：直接给 `python app.py …`，用户复制过去根本跑不了。
    if getattr(sys, 'frozen', False):
        return f'"{sys.executable}"'
    return 'python app.py'


def quoted_path(value):
    # 0.2 数据目录常见于 %LOCALAPPDATA%\CtripCollector\data，可能带空格；不加引号会被拆成两个参数。
    return f'"{value}"'


# 旧到顶推断和停滞都只表示需要复核。当天避免重复打开同一列表。
UNVERIFIED_STOPS = {'stalled_unverified', 'source_capped'}
BLOCKED_REASONS = {'requires_manual_action'}
IDENTITY = re.compile(r'[1-9][0-9]{0,19}')
# 单个对象单轮最多建议补采的条数，与 --drive / --collect-gaps 的口径一致。
DEFAULT_LIMIT = 200
DEFAULT_MAX_OBJECTS = 10


def phone_review_counts(folder):
    # /* ===== 步骤1：统计手机库已采数；数据源：reviews.sqlite3 的 reviews_scoped；操作：1) 只读打开 2) 按对象分组 ===== */
    counts, state = {}, 'missing'
    database = Path(folder) / 'reviews.sqlite3'
    # 1.1 缺失、无表、不可读三种状态分开；读不到不能当成「已采 0 条」照常输出。
    if not local_file(database):
        return counts, state
    try:
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
            db.execute('BEGIN')
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='reviews_scoped'").fetchone():
                return counts, 'no_table'
            for kind, identity, amount in db.execute(
                    'SELECT kind,object_id,COUNT(*) FROM reviews_scoped GROUP BY kind,object_id'):
                identity = str(identity)
                if kind in KINDS and IDENTITY.fullmatch(identity):
                    counts[f'{kind}-{identity}'] = amount
    except sqlite3.Error:
        return {}, 'unreadable'
    return counts, 'read'


def report_target(data):
    total = phone_comparison_total(data)
    return total if total is not None else phone_all_label(data)


def phone_evidence(folder):
    # /* ===== 步骤3：读手机报告；数据源：report-*.json；操作：1) 取最近一次停止原因 2) 取最近可用的全部计数 ===== */
    evidence = {}
    for path in sorted(Path(folder).glob('report-*.json')):
        try:
            data = read_evidence(path)
            kind, identity = data.get('kind'), data.get('object_id')
            if kind not in KINDS or identity is None:
                continue
            identity = str(identity)
            if not IDENTITY.fullmatch(identity):
                continue
            mtime = path.stat().st_mtime
        except (OSError, ValueError, TypeError):
            continue
        order = (mtime, path.name)
        key = f'{kind}-{identity}'
        record = evidence.setdefault(key, {'target': None, 'target_order': None, 'reason': None,
                                           'mtime': None, 'latest_order': None, 'place': None})
        # 3.1 最近一次报告的停止原因决定今天还能不能采；目标数取最近一次带「全部」计数的报告。
        if record['latest_order'] is None or order > record['latest_order']:
            reason = data.get('reason')
            record.update(latest_order=order, mtime=mtime,
                          reason=reason if isinstance(reason, str) else None,
                          no_review_entry=confirmed_phone_no_review_entry(data))
        target = report_target(data)
        if target is not None and (record['target_order'] is None or order > record['target_order']):
            record.update(target=target, target_order=order)
        place = data.get('place')
        if record['place'] is None and isinstance(place, str) and place.strip():
            record['place'] = place.strip()
    return evidence


def skip_reason(obj, phone):
    # /* ===== 步骤4：判断是否不进待办；数据源：对账被拦状态与手机报告；操作：1) 当天被拦优先 2) 手机侧采尽 3) 人工验证仅当天 ===== */
    if obj.get('blocked'):
        status = obj.get('blocked_status') or '未知状态'
        return {'reason': 'blocked',
                'detail': f'网页通道今天被平台拦截（{status}）：今天停跑，明天再试，不换 IP 或账号重试'}
    report_reason = phone.get('reason')
    if not blocked_today(phone):
        return None
    if report_reason in UNVERIFIED_STOPS:
        return {'reason': 'stalled_unverified',
                'detail': '本日手机列表未继续取得点评，缺口保留，可在下一轮核对页面后续采。'}
    if phone.get('no_review_entry'):
        return {'reason': 'no_review_entry',
                'detail': '本日手机详情页显示「暂无评分」。之后可以重新核对。'}
    # 4.1 手机侧要求人工验证/登录也是「被拦」，但只挡当天，隔天重新进队列。
    if report_reason in BLOCKED_REASONS:
        return {'reason': 'blocked',
                'detail': f'手机侧要求人工验证或登录（{report_reason}）：今天停跑，明天再试'}
    return None


def build_identity_queue(folder, audit, max_objects=None):
    # /* ===== 步骤6：身份补核验队列；数据源：对账的 phone_identity；操作：1) 挑出最近报告没有身份字段的对象 2) 给出重扫命令 ===== */
    # 6.1 这些对象的采数可能已经到位，但「采的是哪个对象」没有页面证据；
    #     重扫一次详情页就能补上名称/编号核对，与缺口大小无关，所以不按 missing 过滤。
    queue = []
    for obj in audit['objects']:
        key = obj.get('object_key')
        if not isinstance(key, str) or not OBJECT_KEY.fullmatch(key):
            continue
        if not obj.get('latest_phone_reason'):
            continue
        identity = obj.get('phone_identity') or {}
        if identity.get('verification'):
            continue
        # 6.2 同目录已有该对象的详情页快照时，身份有旁证，不必为此重扫；
        #     它们在对账里单列 identity_snapshot_title_only。
        if identity.get('snapshot_title_only'):
            continue
        queue.append({'object_key': key, 'place': obj.get('name'), 'kind': obj.get('kind'),
                      'url': obj.get('url'), 'latest_reason': obj.get('latest_phone_reason'),
                      'phone_collected': obj.get('phone_collected'), 'target': obj.get('target'),
                      'command': f'{command_prefix()} --phone-target --auto-open --object-ref {key} '
                                 f'--output {quoted_path(folder)}'})
    queue.sort(key=lambda entry: (entry['latest_reason'] or '', entry['object_key']))
    # 6.3 先记总数再截断：`needs_reverify` 是「一共要重扫几个」，
    #     不能因为加了 --max-objects 就跟着变小，否则使用者会以为只剩这么快。
    total_needs_reverify = len(queue)
    queue = queue[:max_objects] if max_objects else queue
    report = {'scope': 'identity_reverify_queue_readonly', 'output': str(folder),
              'max_objects': max_objects, 'queue': queue,
              'summary': {'objects': len(audit['objects']), 'needs_reverify': total_needs_reverify,
                          'returned': len(queue)},
              'limitations': ['不连接设备、不访问网络；只读对账结果。',
                              '队列含义是「最近一份手机报告没有记录身份证据」，不是「身份核验失败」。']}
    logger.info('身份补核验队列完成：%d 个待重扫', len(queue))
    return report


def queue_order(entry):
    # never_collected 在前；其余按手机缺口降序，未知缺口排在有数缺口之后；
    # 缺手机目标时退到网页缺口（web_missing）降序；最后按对象键升序保证可复现。
    return (0 if entry['reason'] == 'never_collected' else 1,
            0 if entry['missing'] is not None else 1,
            -(entry['missing'] or 0),
            -(entry.get('web_missing') or 0),
            entry['object_key'])


def write_phone_queue(folder, max_objects=DEFAULT_MAX_OBJECTS, reverify_identity=False):
    if type(max_objects) is not int or max_objects < 1:
        raise ValueError('对象上限必须是正整数')
    folder = Path(folder).resolve()
    # 5.0 对账只读落盘证据；它本身会把本次汇总追加到 audit-history.jsonl。
    return build_phone_queue(folder, write_coverage_audit(folder), max_objects,
                             reverify_identity=reverify_identity)


def build_phone_queue(folder, audit, max_objects=None, reverify_identity=False):
    """Rank App review gaps from an existing audit and local evidence."""
    if reverify_identity:
        return build_identity_queue(folder, audit, max_objects)
    logger.info('开始生成手机侧缺口队列')
    counts, database_state = phone_review_counts(folder)
    evidence = phone_evidence(folder)
    queue, skipped = [], []
    considered = never_collected = target_unknown = with_phone_gap = 0
    for obj in audit['objects']:
        key = obj.get('object_key')
        # 5.1 旧表 mobile: 类型的键没有对象编号，无法生成 --object-ref 命令，不混进待办。
        if not isinstance(key, str) or not OBJECT_KEY.fullmatch(key):
            continue
        considered += 1
        phone = evidence.get(key, {})
        collected = counts.get(key, 0)
        target = phone.get('target')
        missing = max(target - collected, 0) if target is not None else None
        if collected == 0:
            never_collected += 1
        if target is None:
            target_unknown += 1
        if missing is not None and missing > 0:
            with_phone_gap += 1
        row = {'object_key': key, 'place': obj.get('name') or phone.get('place'),
               'kind': obj.get('kind'), 'url': obj.get('url'), 'target': target,
               'target_unknown': target is None, 'phone_collected': collected, 'missing': missing,
               # 5.1.1 手机目标还没拿到时，用网页缺口排优先级：先把最大的对象打开，
               #       否则城市级 86 个对象只能按对象键排，最该采的排在中间。
               'web_missing': obj.get('missing') if isinstance(obj.get('missing'), int) else None}
        # 5.2 手机侧没有缺口（已知目标且已采满）不占待办位置，也不算采尽或被拦。
        if missing == 0:
            continue
        skip = skip_reason(obj, phone)
        if skip:
            skipped.append({**row, **skip})
            continue
        if collected == 0:
            reason = 'never_collected'
        elif target is None:
            reason = 'target_unknown'
        else:
            reason = 'partial'
        suggested = DEFAULT_LIMIT if missing is None else min(missing, DEFAULT_LIMIT)
        # 5.3 --collect 的 --limit 是本次累计目标：已有 N 条时再补 M 条要传 N+M，否则会空跑。
        command = (f'{command_prefix()} --collect --object-ref {key} --limit {collected + suggested} '
                   f'--output {quoted_path(folder)}')
        queue.append({**row, 'reason': reason, 'limit_suggestion': suggested,
                      'limit_note': '目标未知，先按 200 条试采；采完重新对账' if missing is None else None,
                      'command': command})
    queue.sort(key=queue_order)
    queue = queue[:max_objects]
    summary = {'objects': considered, 'with_phone_gap': with_phone_gap,
               'never_collected': never_collected, 'target_unknown': target_unknown,
               'skipped': len(skipped)}
    report = {'scope': 'phone_gap_queue_readonly', 'output': str(folder), 'max_objects': max_objects,
              'phone_database': database_state, 'queue': queue, 'skipped': skipped, 'summary': summary,
              'limitations': ['不连接设备、不访问网络；只读对账与已被手机采集落库的数据。',
                              '手机侧目标来自手机报告里「全部」筛选的精确计数；4.3w 这类近似计数按目标未知处理。',
                              '--collect 的 --limit 是本次累计目标，command 里已换算成「已采 + 建议追加」。',
                              '手机停滞和历史到顶推断保留缺口，当天单独列出，之后可重新入队。']}
    logger.info('手机侧缺口队列完成：%d 个对象，%d 个待办，%d 个跳过',
                considered, len(queue), len(skipped))
    return report
