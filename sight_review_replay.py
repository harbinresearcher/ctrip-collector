"""Reparse stored Android review evidence without modifying the review database."""
import csv
import json
import logging
import re
import uuid
from threading import Event
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree as ET

from core import APP, hotel_review_tail, parse_reviews
from mobile_review_fields import RESTAURANT_CARD_FIELDS, SHOPPING_CARD_FIELDS, SIGHT_COUNT_FIELDS
from mobile_review_recovery import review_database

logger = logging.getLogger(__name__)
from mobile_scoped_store import MOBILE_REVIEW_RUN_ID
from runner import restaurant_review_screen, shopping_review_screen, sight_screen_title
from workbench_result_files import open_output_file


SOURCE = 'android_sight_review_evidence_replay'
APP_REPLAY_SOURCE = 'android_review_evidence_replay'
EVIDENCE = re.compile(r'raw/(' + MOBILE_REVIEW_RUN_ID.pattern + r')/([0-9]{5,6}\.xml)')
MAX_BYTES = 8 * 1024 * 1024
MAX_REPORT_BYTES = 128 * 1024
FIELDS = ('travel_type', 'visit_duration', 'verified_purchase_visible', *SIGHT_COUNT_FIELDS, 'visit_activities_display')
APP_FIELDS = {
    'hotel': ('room_type', 'travel_type', 'hotel_reply', 'helpful_count_display', 'media_tiles_visible'),
    'sight': (*FIELDS, 'media_tiles_visible', 'full_text_entry_observed'),
    'restaurant': (*RESTAURANT_CARD_FIELDS, 'helpful_count_display', 'thread_comment_count_display', 'photo_count_display',
                   'media_tiles_visible', 'full_text_entry_observed'),
    'shopping': ('verified_purchase_visible', *SHOPPING_CARD_FIELDS, 'media_tiles_visible'),
}
APP_REPLAY_KINDS = tuple(APP_FIELDS)
ALL_APP_FIELDS = tuple(dict.fromkeys(field for fields in APP_FIELDS.values() for field in fields))
CARD_READERS = {'restaurant': restaurant_review_screen, 'shopping': shopping_review_screen}
RECORD_COLUMNS = ('object_id', 'place', 'review_key', 'date', 'rating', 'content')
COLUMNS = ('record_source', *RECORD_COLUMNS, *FIELDS, 'evidence_status', 'evidence_sources')
APP_COLUMNS = ('record_source', 'kind', *RECORD_COLUMNS, *ALL_APP_FIELDS, 'evidence_status', 'evidence_sources',
               'field_evidence_sources', 'archive_fold')
HOTEL_CARD_ANCHOR = 'htl_x_htlcmtlist_list_card_exposure'


def read_screen(folder, source, opened, kind='sight', *, previous=None):
    match = EVIDENCE.fullmatch(source)
    if not match:
        return 'unavailable_evidence', None, {}, None
    raw = folder / 'raw'
    run = raw / match[1]
    if not run.is_dir() or run.resolve() != run or raw.is_junction() or run.is_junction():
        return 'unavailable_evidence', None, {}, None
    try:
        with open_output_file(run, run / match[2]) as stream:
            evidence = stream.read(MAX_BYTES + 1)
    except (OSError, ValueError):
        return 'unavailable_evidence', None, {}, None
    opened.add(source)
    if len(evidence) > MAX_BYTES:
        return 'invalid_evidence', None, {}, None
    try:
        xml = evidence.decode('utf-8-sig')
        root = ET.fromstring(xml)
        if kind == 'hotel':
            if not any(node.get('package') == APP
                       and node.get('resource-id', '').rsplit(':', 1)[-1] == HOTEL_CARD_ANCHOR
                       for node in root.iter('node')):
                return 'title_mismatch', None, {}, None
            title = None  # Hotel review pages only support archive-run binding.
        elif kind in CARD_READERS:
            title, scroll, _ = CARD_READERS[kind](root)
            if scroll is not None:
                xml = ET.tostring(scroll, encoding='unicode')
        else:
            title = sight_screen_title(root)
        if kind != 'hotel' and (not title or '…' in title or '...' in title):
            return 'title_mismatch', None, {}, None
        matches = defaultdict(list)
        rows = parse_reviews(xml, kind)
        if previous is not None:
            return 'matched', title, {}, hotel_review_tail(root, previous, rows)
        for row in rows:
            fields = dict(row['card_fields'], _fold=bool(row['has_expand']))
            if kind == 'shopping' and row['has_expand']:
                fields['full_text_entry_observed'] = True
            matches[row['author'], row['date'], row['content']].append(fields)
        unique = {key: items[0] for key, items in matches.items() if len(items) == 1}
        return 'matched', title, unique, rows if kind == 'hotel' else None
    except (ValueError, ET.ParseError):
        return 'invalid_evidence', None, {}, None


def read_legacy_hotel_report(folder, run_id):
    try:
        with open_output_file(folder, folder / f'report-{run_id}.json') as stream:
            evidence = stream.read(MAX_REPORT_BYTES + 1)
        if len(evidence) <= MAX_REPORT_BYTES:
            report = json.loads(evidence)
            if (isinstance(report, dict) and report.get('run_id') == run_id and report.get('kind') == 'hotel'
                    and isinstance(report.get('place'), str) and type(report.get('screens')) is int):
                return report['place'], report['screens']
    except (OSError, ValueError, RecursionError):
        pass
    return None


def hotel_archive_binding(db, existing, source_kind, row, source, legacy_report):
    run_id, filename = EVIDENCE.fullmatch(source).groups()
    screen_index = int(filename.removesuffix('.xml'))
    key, place, object_id, *_, scope = row
    if source_kind == 'legacy':
        report = legacy_report(run_id)
        return report is not None and report[0] == place and screen_index < report[1]
    if not {'mobile_review_runs', 'mobile_review_run_items'} <= existing:
        return False
    first = db.execute('''SELECT item.first_source FROM mobile_review_runs AS run
                         JOIN mobile_review_run_items AS item USING (run_id)
                         WHERE run.run_id=? AND run.kind='hotel' AND run.scope=? AND run.object_id=?
                           AND run.place=? AND item.review_key=?''', (run_id, scope, object_id, place, key)).fetchone()
    first_source = EVIDENCE.fullmatch(first[0].replace('\\', '/')) if first and isinstance(first[0], str) else None
    return (first_source is not None and first_source[1] == run_id
            and int(first_source[2].removesuffix('.xml')) <= screen_index)


def adjacent_hotel_fields(folder, opened, db, existing, source_kind, source, previous, binding):
    run_id, filename = EVIDENCE.fullmatch(source).groups()
    index = int(filename[:-4]) + 1
    adjacent = f'raw/{run_id}/{index:05d}.xml'
    if index > 999999 or not binding(adjacent):
        return None
    # 旧版报告有屏数上限。新版还需证明相邻页被本次任务实际保存过。
    if source_kind == 'scoped':
        paths = (adjacent, adjacent.replace('/', '\\'))
        linked = db.execute('SELECT 1 FROM mobile_review_run_items WHERE run_id=? AND first_source IN (?,?) LIMIT 1',
                            (run_id, *paths)).fetchone()
        if not linked and 'reviews_scoped_observations' in existing:
            linked = db.execute("""SELECT 1 FROM mobile_review_run_items i
                JOIN reviews_scoped_observations o ON o.review_key=i.review_key
                WHERE i.run_id=? AND o.source IN (?,?) LIMIT 1""", (run_id, *paths)).fetchone()
        if not linked:
            return None
    _, _, _, tail = read_screen(folder, adjacent, opened, 'hotel', previous=previous)
    if tail:
        return adjacent, tail['card_fields']
    return None


def reconcile_row(row, sources, screen, stop, *, fields_to_replay=FIELDS, accept_archive=None, continuation=None, fold_checks=None):
    _, place, _, author, date, _, content, *_ = row
    fields, field_sources, matched_sources = {}, {}, []
    errors = set()
    for source in dict.fromkeys(path.replace('\\', '/') for path in sources if isinstance(path, str)):
        if stop.is_set():
            break
        status, title, matches, hotel_rows = screen(source)
        if status != 'matched':
            errors.add(status)
            continue
        if accept_archive is not None and not accept_archive(source):
            errors.add('archive_binding_missing')
            continue
        if accept_archive is None and title != place:
            errors.add('title_mismatch')
            continue
        matched = matches.get((author, date, content))
        if matched is None:
            errors.add('review_not_matched')
            continue
        if fold_checks is not None:
            fold_checks[source] = matched['_fold']
        matched_sources.append(source)
        for field in fields_to_replay:
            if field in matched and field not in fields:
                fields[field] = matched[field]
                field_sources[field] = source
        if (continuation and hotel_rows and not stop.is_set()
                and len(content.strip()) >= 32 and not hotel_rows[-1]['has_expand']
                and hotel_rows[-1]['content'] == content and 'hotel_reply' not in fields):
            extra = continuation(source, hotel_rows)
            if extra:
                adjacent, values = extra
                matched_sources.append(adjacent)
                for field in ('hotel_reply', 'helpful_count_display'):
                    if field in values and field not in fields:
                        fields[field] = values[field]
                        field_sources[field] = adjacent
        if len(fields) == len(fields_to_replay) and fold_checks is None:
            break
    if matched_sources:
        status = 'matched_archive_run' if accept_archive is not None else 'matched'
        return status, fields, matched_sources, field_sources
    status = next((reason for reason in ('review_not_matched', 'archive_binding_missing', 'title_mismatch', 'invalid_evidence')
                   if reason in errors), 'unavailable_evidence')
    return status, fields, matched_sources, field_sources


def csv_cell(value):
    if isinstance(value, str) and value.lstrip().startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def replay_sight_reviews(output, stop, emit):
    return replay_reviews(output, stop, emit, ('sight',), legacy_sight=True)


def replay_app_reviews(output, stop, emit, *, kinds):
    if (not isinstance(kinds, (tuple, list)) or not kinds
            or any(not isinstance(kind, str) or kind not in APP_FIELDS for kind in kinds)
            or len(set(kinds)) != len(kinds)):
        raise ValueError('请选择有效且不重复的 App 点评类型')
    return replay_reviews(output, stop, emit, tuple(kinds), legacy_sight=False)


def replay_reviews(output, stop, emit, kinds, *, legacy_sight):
    # 与其它长任务入口保持一致：不传停止信号时自己造一个，
    # 否则直接调用会抛 AttributeError: 'NoneType' object has no attribute 'is_set'。
    stop, emit = stop or Event(), emit or logger.info
    folder = Path(output).resolve()
    identity = uuid.uuid4().hex
    stem = 'sight-review-replay' if legacy_sight else 'app-review-replay'
    export_fields = FIELDS if legacy_sight else ALL_APP_FIELDS
    csv_path = folder / f'{stem}-{identity}.csv'
    report_path = csv_path.with_suffix('.json')
    staged_csv, staged_report = csv_path.with_suffix('.csv.part'), report_path.with_suffix('.json.part')
    statuses, counts, tables_written, rows_by_kind, local_by_kind = (Counter() for _ in range(5))
    fold_counts = Counter()
    opened = set()
    screen = lru_cache(maxsize=16)(lambda kind, source: read_screen(folder, source, opened, kind))
    legacy_report = lru_cache(maxsize=16)(lambda run_id: read_legacy_hotel_report(folder, run_id))
    placeholders = ','.join('?' for _ in kinds)
    try:
        with review_database(folder) as db, staged_csv.open('w', encoding='utf-8-sig', newline='') as target:
            db.execute('BEGIN')
            existing = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            generations = (('reviews_scoped', 'object_id', 'scope', 'scoped'), ('reviews', "''", "''", 'legacy'))
            writer = csv.writer(target)
            writer.writerow(COLUMNS if legacy_sight else APP_COLUMNS)
            for table, object_id, scope, source_kind in generations:
                if table not in existing:
                    continue
                local_by_kind.update(dict(db.execute(f'''SELECT kind,COUNT(*) FROM {table}
                                                        WHERE kind IN ({placeholders}) GROUP BY kind''', kinds)))
                rows = db.execute(f'''SELECT key,place,{object_id},author,date,rating,content,source,kind,{scope}
                                      FROM {table} WHERE kind IN ({placeholders}) ORDER BY rowid''', kinds)
                for row in rows:
                    if stop.is_set():
                        break
                    key, place, object_id, _, date, rating, content, source, kind, _ = row
                    sources = [source]
                    if table == 'reviews_scoped':
                        if 'media_tiles_visible' in APP_FIELDS[kind] and 'reviews_scoped_media' in existing:
                            media = db.execute('SELECT source FROM reviews_scoped_media WHERE review_key=?',
                                               (key,)).fetchone()
                            if media is not None:
                                sources.append(media[0])
                        if 'reviews_scoped_observations' in existing:
                            observed = db.execute('''SELECT source FROM reviews_scoped_observations
                                                     WHERE review_key=? ORDER BY observation_id DESC''', (key,))
                            sources = [item[0] for item in observed] + sources
                    binding = continuation = None
                    if kind == 'hotel':
                        binding = lambda source: hotel_archive_binding(db, existing, source_kind, row, source,
                                                                        legacy_report)
                        continuation = lambda source, previous: adjacent_hotel_fields(
                            folder, opened, db, existing, source_kind, source, previous, binding)
                    fold_checks = None if legacy_sight else {}
                    status, fields, provenance, field_sources = reconcile_row(
                        row, sources, lambda source: screen(kind, source), stop,
                        fields_to_replay=APP_FIELDS[kind], accept_archive=binding, continuation=continuation,
                        fold_checks=fold_checks)
                    if stop.is_set():
                        break
                    prefix = (source_kind,) if legacy_sight else (source_kind, kind)
                    values = (*prefix, object_id, place, key, date, rating, content,
                              *(fields.get(field) for field in export_fields), status, ' | '.join(provenance))
                    if not legacy_sight:
                        # Never call an incomplete set of original screens a negative.
                        verified = all(isinstance(path, str) and path.replace('\\', '/') in fold_checks
                                       for path in sources)
                        fold = 'observed' if any(fold_checks.values()) else 'not_seen' if verified else 'unknown'
                        fold_counts[fold] += 1
                        values += (json.dumps(field_sources) if field_sources else '', fold)
                    writer.writerow([csv_cell(value) for value in values])
                    statuses[status] += 1
                    tables_written[source_kind] += 1
                    rows_by_kind[kind] += 1
                    counts.update(fields.keys())
                    if sum(statuses.values()) % 100 == 0:
                        emit(f'已核对 {sum(statuses.values())} 条已保存点评')
        total = sum(local_by_kind.values())
        if not total:
            name = '景点' if legacy_sight else '所选类型的 App'
            raise ValueError(f'当前目录没有可重读的已保存{name}点评')
        result = {'source_method': SOURCE if legacy_sight else APP_REPLAY_SOURCE,
                  'replay_id': identity, 'csv': str(csv_path), 'report_file': str(report_path),
                  'reason': 'cancelled' if stop.is_set() else 'replayed', 'complete': False,
                  'rows_written': sum(statuses.values()), 'local_reviews': total,
                  'matched_reviews': statuses['matched'] + statuses['matched_archive_run'],
                  'status_counts': dict(statuses), 'record_sources': dict(tables_written),
                  'replayed_field_counts': {field: counts[field] for field in export_fields},
                  'evidence_screens_read': len(opened),
                  'limitations': ['只重新读取已保存点评关联的本地页面。对象编号仍沿用原任务声明。',
                                  '旧版未绑定编号的记录和按编号保存的记录可能重叠。']}
        if not legacy_sight:
            result.update(archive_fold_counts=dict(fold_counts), kinds=list(kinds), rows_by_kind={kind: rows_by_kind[kind] for kind in kinds},
                          local_reviews_by_kind={kind: local_by_kind[kind] for kind in kinds})
            if 'hotel' in kinds:
                result['limitations'].append('酒店点评通过原归档任务声明和点评卡片核对归属，无法核验 App 页标题。')
        staged_report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        staged_csv.replace(csv_path)
        try:
            staged_report.replace(report_path)
        except OSError:
            csv_path.unlink(missing_ok=True)
            raise
    finally:
        staged_csv.unlink(missing_ok=True)
        staged_report.unlink(missing_ok=True)
    emit(f'导出 {result["rows_written"]} 条，{result["matched_reviews"]} 条找到对应页面')
    return result
