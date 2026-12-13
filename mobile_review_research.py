"""Build a research ZIP for one committed App review run."""

import csv
import io
import json
import re
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZipFile

from hotel_quote_export import csv_cell
from mobile_expansion import checked_expansion_counts
from mobile_review_attachments import add_review_attachments
from mobile_review_context import COUNT, FILTERS, RATING_DIMENSIONS, RESTAURANT_FILTERS, SHOPPING_FILTERS, hotel_topic
from mobile_review_fields import SHOPPING_RATING_FIELDS, SHOPPING_SCORE_VALUE
from mobile_review_recovery import has_run_tables, review_database
from mobile_scoped_store import MOBILE_REVIEW_RUN_ID, write_review_csv
from object_identity import OBJECT_KINDS, positive_identity
from research_zip import artifact_info, json_bytes
from sight_queue_research import SAMPLE_COLUMNS, display_coverage, unknown_coverage
from workbench_result_files import open_output_file


MAX_REVIEW_CSV_BYTES = 64 * 1024 * 1024
MAX_REPORT_BYTES = 8 * 1024 * 1024
MAX_RUN_ITEMS = 100000
SPOOL_BYTES = 4 * 1024 * 1024


class ReviewCsvTooLarge(ValueError):
    pass


class ReviewCsvWriter:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        data = text.encode('utf-8')
        if self.stream.tell() + len(data) > MAX_REVIEW_CSV_BYTES:
            raise ReviewCsvTooLarge
        self.stream.write(data)
        return len(text)


def open_mobile_review_research(output, run_id):
    if not isinstance(run_id, str) or not MOBILE_REVIEW_RUN_ID.fullmatch(run_id):
        raise ValueError('无效的点评任务编号')
    output = Path(output).resolve()
    try:
        database = review_database(output)
    except FileNotFoundError as exc:
        raise LookupError('没有已保存的 App 点评任务') from exc

    with SpooledTemporaryFile(max_size=SPOOL_BYTES) as sample:
        with database as db:
            db.execute('BEGIN')
            if not has_run_tables(db):
                raise LookupError('没有已保存的 App 点评任务')
            run = db.execute('''SELECT kind,scope,object_id,place,started_at,final_reason
                                FROM mobile_review_runs WHERE run_id=?''', (run_id,)).fetchone()
            if not run:
                raise LookupError('找不到这次点评任务')
            kind, scope, object_id, place, started_at, stop_reason = run
            if (kind not in OBJECT_KINDS or positive_identity(object_id) != object_id
                    or scope != f'declared:ctrip:{kind}:{object_id}'):
                raise ValueError('点评任务对象信息无效')
            members, available = _run_members(db, run_id, kind, scope, object_id)
            manifest = {'schema_version': 1, 'scope': 'saved_app_review_run', 'source': 'ctrip_android_ui',
                        'run_id': run_id, 'kind': kind, 'object_id': object_id, 'place': place,
                        'started_at': started_at, 'stop_reason': stop_reason,
                        'status': 'finalized' if stop_reason else 'unfinalized', 'complete': False,
                        'reviews': {'rows_observed': len(members), 'rows_in_storage': len(available),
                                    'rows_in_csv': 0}}
            report = _add_report_context(output, manifest)
            _stage_sample(output, db, manifest, scope, sample, members, available)
        exported = members if manifest['reviews'].get('source') == 'original_sample_csv' else available
        return _review_archive(output, manifest, sample, report, members, exported)


def _review_archive(output, manifest, sample, report, members, exported):
    stream = SpooledTemporaryFile(max_size=SPOOL_BYTES)
    try:
        with ZipFile(stream, 'w') as archive:
            if manifest['reviews']['rows_in_csv']:
                # The sample is staged independently before the database snapshot closes.
                sample.seek(0)
                manifest['reviews'].update(artifact_info('reviews.csv', sample, archive))
            if report is not None:
                _add_overview_table(archive, manifest, report)
                add_review_attachments(output, archive, manifest, report, members, exported)
            with io.BytesIO(json_bytes(manifest)) as metadata:
                artifact_info('manifest.json', metadata, archive)
        stream.seek(0)
        return stream
    except BaseException:
        stream.close()
        raise


def _run_members(db, run_id, kind, scope, object_id):
    members, available = {}, {}
    rows = db.execute('''SELECT item.review_key,item.first_source,review.key IS NOT NULL
                         FROM mobile_review_run_items item
                         LEFT JOIN reviews_scoped review ON review.key=item.review_key AND review.kind=?
                           AND review.scope=? AND review.object_id=?
                         WHERE item.run_id=? ORDER BY item.item_id LIMIT ?''',
                      (kind, scope, object_id, run_id, MAX_RUN_ITEMS + 1))
    for key, source, present in rows:
        if len(members) == MAX_RUN_ITEMS:
            raise ValueError('本次点评任务超出可导出的记录数')
        members[key] = source
        if present:
            available[key] = source
    return members, available


def _add_report_context(output, manifest):
    manifest['sampling_context'] = {}
    manifest['visible_all_count_labels'] = []
    manifest['visible_filter_counts'] = {}
    manifest['report_status'] = 'unavailable'
    manifest['coverage'] = unknown_coverage('run_report_unavailable')
    if manifest['status'] == 'unfinalized':
        manifest['coverage'] = unknown_coverage('run_unfinalized')
        return
    try:
        with open_output_file(output, output / f"report-{manifest['run_id']}.json") as stream:
            evidence = stream.read(MAX_REPORT_BYTES + 1)
        if len(evidence) > MAX_REPORT_BYTES:
            return
        report = json.loads(evidence)
    except (OSError, ValueError, RecursionError):
        return
    keys = ('run_id', 'kind', 'object_id', 'place')
    if (not isinstance(report, dict) or any(report.get(key) != manifest[key] for key in keys)
            or report.get('reason') != manifest['stop_reason']):
        manifest['report_status'] = 'mismatch'
        manifest['coverage'] = unknown_coverage('run_report_mismatch')
        return
    manifest['report_status'] = 'matched'
    context = report.get('sampling_context')
    if isinstance(context, dict):
        manifest['sampling_context'] = {key: context[key] for key in ('selected_filter', 'sort_order')
                                        if isinstance(context.get(key), str)}
        observations = context.get('observations')
        counts = _visible_filter_counts(observations, manifest['kind'])
        manifest['visible_filter_counts'] = counts
        manifest['visible_all_count_labels'] = counts.get('全部', [])
        if manifest['kind'] == 'shopping' and isinstance(observations, list):
            ratings = _shopping_ratings(observations)
            if ratings:
                manifest['sampling_context']['shopping_rating_observations'] = ratings
        if manifest['kind'] == 'hotel' and isinstance(observations, list):
            topics = {}
            for observation in observations:
                if not isinstance(observation, dict):
                    continue
                screen, ratings = observation.get('screen'), observation.get('hotel_ratings')
                if type(screen) is int and screen > 0 and isinstance(ratings, dict):
                    scores = {key: value for key in RATING_DIMENSIONS
                              if isinstance(value := ratings.get(key), str) and re.fullmatch(r'[0-4]\.\d|5\.0', value)}
                    if scores:
                        manifest['sampling_context'].setdefault('hotel_rating_observations', []).append(
                            {'screen': screen, 'scores': scores})
                labels = observation.get('hotel_topics')
                if isinstance(labels, list):
                    for row in labels:
                        if isinstance(row, dict) and (topic := hotel_topic(row.get('text'))):
                            topics[topic['text']] = topic
            if topics:
                manifest['sampling_context']['hotel_topics'] = list(topics.values())
    for key in ('target', 'screens'):
        if type(report.get(key)) is int and report[key] >= 0:
            manifest[key] = report[key]
    if expansion := checked_expansion_counts(report.get('review_expansion')):
        manifest['review_expansion'] = expansion
    if isinstance(report.get('identity_verification'), str):
        manifest['identity_verification'] = report['identity_verification']
    if type(report.get('identity_id_verified')) is bool:
        manifest['identity_id_verified'] = report['identity_id_verified']
    if manifest['kind'] == 'hotel' and isinstance(entry := report.get('hotel_review_entry'), dict):
        count, address, digest = (entry.get(key) for key in
                                  ('matched_display_count', 'detail_address', 'detail_ui_sha256'))
        if (type(count) is int and 1 <= count < 10**12 and isinstance(address, str)
                and 1 <= len(address) <= 160 and address.isprintable()
                and isinstance(digest, str) and re.fullmatch(r'[0-9a-f]{64}', digest)):
            manifest['hotel_review_entry'] = {'matched_display_count': count, 'detail_address': address,
                                              'detail_ui_sha256': digest}
    manifest['coverage'] = display_coverage(report, {**manifest['reviews'], 'stop_reason': manifest['stop_reason']},
                                            manifest['sampling_context'].get('selected_filter'))
    return report


def _overview_rows(manifest, observations):
    kind = manifest['kind']
    for observation in observations:
        if not isinstance(observation, dict):
            continue
        screen = observation.get('screen')
        if type(screen) is not int or screen < 1:
            continue
        for label, values in _visible_filter_counts([observation], kind).items():
            for value in values:
                yield screen, 'filter', label, value
        topics = observation.get('hotel_topics')
        if kind == 'hotel' and isinstance(topics, list):
            for row in topics:
                if isinstance(row, dict) and (topic := hotel_topic(row.get('text'))):
                    yield screen, 'topic', topic['label'], topic['display_count']
    context = manifest.get('sampling_context')
    # 评分观察块不是对象时（老报告或手改过）不能直接 .get：
    # 那样会抛 AttributeError，整份研究包都导不出来。
    if not isinstance(context, dict):
        return
    # 屏次必须是正整数：老报告里写成字符串 "2" 时，后面的 screen > screens
    # 会抛 TypeError，整份研究包都导不出来。
    for observation in context.get('hotel_rating_observations', []):
        screen = observation.get('screen') if isinstance(observation, dict) else None
        if type(screen) is not int or screen < 1:
            continue
        for label, score in observation['scores'].items():
            yield screen, 'score', label, score
    for observation in context.get('shopping_rating_observations', []):
        screen = observation.get('screen') if isinstance(observation, dict) else None
        if type(screen) is not int or screen < 1:
            continue
        yield screen, 'score', '总评分', observation['overall_score']
        for label, score in observation['rating_dimensions'].items():
            yield screen, 'score', label, score


def _add_overview_table(archive, manifest, report):
    context = report.get('sampling_context')
    observations = context.get('observations') if isinstance(context, dict) else None
    if not isinstance(observations, list):
        return
    identity = (manifest['run_id'], manifest['kind'], manifest['object_id'])
    with SpooledTemporaryFile(max_size=SPOOL_BYTES) as stream:
        stream.write(b'\xef\xbb\xbf')
        writer = csv.writer(ReviewCsvWriter(stream))
        count = 0
        try:
            # 屏次上限同样要收口：`screens` 写成字符串 "3" 时，
            # `screen > screens` 会抛 TypeError，整包导出失败。
            declared = manifest.get('screens')
            if type(declared) is str and declared.isdigit():
                declared = int(declared)
            limit = declared if type(declared) is int else 0
            for screen, metric, label, value in _overview_rows(manifest, observations):
                if screen > limit:
                    continue
                if not count:
                    writer.writerow(('run_id', 'kind', 'object_id', 'screen', 'metric', 'label', 'display_value'))
                # 指标值也要过公式前缀转义：label 一直在转，value 原来直接写，
                # 页面上的 `=...` 文本会变成 Excel 公式。数字保持数字，不能变成空串。
                cell = csv_cell(value) if isinstance(value, str) else value
                writer.writerow((*identity, screen, metric, csv_cell(label), cell))
                count += 1
        except ReviewCsvTooLarge:
            manifest['overview_table'] = {'status': 'size_limit'}
            return
        if count:
            manifest['overview_table'] = {'rows': count, **artifact_info('review-overview.csv', stream, archive)}


def _shopping_ratings(observations):
    def valid(value):
        return type(value) in (int, float) and re.fullmatch(SHOPPING_SCORE_VALUE, str(value))

    results = []
    for item in observations:
        if not isinstance(item, dict):
            continue
        screen, overview = item.get('screen'), item.get('shopping_review_overview')
        if type(screen) is not int or screen < 1 or not isinstance(overview, dict):
            continue
        score, dimensions = overview.get('overall_score'), overview.get('rating_dimensions')
        if not valid(score) or not isinstance(dimensions, dict):
            continue
        scores = {label: dimensions[label] for label in SHOPPING_RATING_FIELDS if valid(dimensions.get(label))}
        results.append({'screen': screen, 'overall_score': score, 'rating_dimensions': scores})
    return results


def _visible_filter_counts(observations, kind):
    allowed = {'restaurant': RESTAURANT_FILTERS, 'shopping': SHOPPING_FILTERS}.get(kind, FILTERS)
    labels = {}
    if not isinstance(observations, list):
        return labels
    for observation in observations:
        filters = observation.get('visible_filters') if isinstance(observation, dict) else None
        if not isinstance(filters, list):
            continue
        for entry in filters:
            if not isinstance(entry, dict) or not isinstance(label := entry.get('label'), str) or label not in allowed:
                continue
            count = entry.get('display_count_text', entry.get('display_count'))
            if (isinstance(count, str) and COUNT.fullmatch(count)) or (type(count) is int and count >= 0):
                labels.setdefault(label, {})[str(count)] = None
    return {label: list(values) for label, values in labels.items()}


def _stage_sample(output, db, manifest, scope, sample, members, available):
    info = manifest['reviews']
    info['status'] = 'no_saved_reviews'
    if not members:
        return
    kind, object_id, run_id = (manifest[key] for key in ('kind', 'object_id', 'run_id'))
    original = 'run_unfinalized'
    if manifest['status'] == 'finalized':
        original = _read_original_sample(output, f'{kind}-sample-{run_id}.csv', sample,
                                         kind, scope, object_id, members)
    info['original_sample_status'] = original
    if original == 'matched_membership':
        info.update(status='included', source='original_sample_csv', rows_in_csv=len(members))
        return
    if not available:
        return
    sample.seek(0)
    sample.truncate()
    sample.write(b'\xef\xbb\xbf')
    try:
        write_review_csv(db, kind, scope, ReviewCsvWriter(sample), available)
    except ReviewCsvTooLarge:
        info['status'] = 'bundle_size_limit'
        return
    info.update(status='included', source='recovered_committed_rows', rows_in_csv=len(available))


def _read_original_sample(output, name, sample, kind, scope, object_id, members):
    try:
        with open_output_file(output, output / name) as original:
            while data := original.read(min(65536, MAX_REVIEW_CSV_BYTES - sample.tell() + 1)):
                if sample.tell() + len(data) > MAX_REVIEW_CSV_BYTES:
                    return 'bundle_size_limit'
                sample.write(data)
    except FileNotFoundError:
        return 'missing'
    except (OSError, ValueError):
        return 'unavailable'
    sample.seek(0)
    text = io.TextIOWrapper(sample, encoding='utf-8-sig', newline='')
    try:
        rows = csv.DictReader(text, strict=True)
        columns = rows.fieldnames or []
        if not SAMPLE_COLUMNS.issubset(columns) or len(columns) != len(set(columns)):
            return 'mismatch'
        for number, (row, (key, source)) in enumerate(zip(rows, members.items(), strict=True), 1):
            if (None in row or None in row.values()
                    or (row['key'], row['kind'], row['scope'], row['object_id'],
                        row['run_order'], row['run_first_seen_source'])
                    != (key, kind, scope, object_id, str(number), source)):
                return 'mismatch'
        return 'matched_membership'
    except (csv.Error, ValueError):
        return 'mismatch'
    finally:
        text.detach()
