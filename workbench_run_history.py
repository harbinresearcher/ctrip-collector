"""Durable workbench receipts, scoped to one output directory."""

import json
import re
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone

from local_locks import FileLockBusy, exclusive_file_lock
from object_identity import OBJECT_REF
from sight_review_replay import APP_REPLAY_KINDS


ACTIVE = ('running', 'stopping')
HISTORY_LIMIT = 40
RUN_COLUMNS = 'run_id, mode, started_at, finished_at, status, settings'
COUNT_FIELDS = ('limit', 'max_swipes', 'max_pages', 'pages', 'max_regions', 'max_objects',
                'discovery_pages', 'hotel_max_pages', 'restaurant_max_pages', 'shopping_max_pages', 'search_max_pages',
                'field_max_pages', 'field_archive_start')
FLAG_FIELDS = ('refresh', 'auto_open_sight', 'collect_discovered', 'save_ai_summary', 'gap_plan',
               'sight_gallery_to_end', 'open_hotel_reviews', 'save_visible_ai', 'expand_first_ai',
               'field_capture_text', 'expand_reviews', 'reuse_expansions', 'gallery_display_only', 'save_review_thumbnails')


def run_settings(request):
    # Record only bounded task settings. Free-form input, session data and uploaded bytes stay out.
    request = request or {}
    settings = {key: request[key] for key in COUNT_FIELDS if type(request.get(key)) is int}
    settings.update({key: request[key] for key in FLAG_FIELDS if type(request.get(key)) is bool})
    if request.get('kind') in ('hotel', 'sight', 'restaurant', 'shopping'):
        settings['kind'] = request['kind']
    ref = request.get('object_ref')
    if isinstance(ref, str) and OBJECT_REF.fullmatch(ref):
        settings['object_ref'] = ref
    if request.get('mode') in ('app_sight_queue', 'sight_booking_batch'):
        refs = request.get('object_refs')
        if isinstance(refs, list) and 1 <= len(refs) <= 20 and all(
                isinstance(item, str) and OBJECT_REF.fullmatch(item) for item in refs):
            settings['object_refs'] = list(refs)
    if request.get('mode') in ('app_sight_queue', 'app_sight_queue_gallery'):
        queue_id = request.get('queue_id')
        if isinstance(queue_id, str) and re.fullmatch(r'[0-9a-f]{32}', queue_id):
            settings['queue_id'] = queue_id
    if request.get('mode') == 'sight_booking_batch':
        batch_id = request.get('batch_id')
        if isinstance(batch_id, str) and re.fullmatch(r'[0-9a-f]{32}', batch_id):
            settings['batch_id'] = batch_id
    if request.get('mode') == 'app_gallery':
        if type(request.get('gallery_to_end')) is bool:
            settings['gallery_to_end'] = request['gallery_to_end']
        gallery_run = request.get('gallery_resume_run')
        if isinstance(gallery_run, str) and re.fullmatch(r'[0-9a-f]{32}', gallery_run):
            settings['gallery_resume_run'] = gallery_run
    if request.get('mode') == 'app_review_replay':
        kinds = request.get('review_kinds', APP_REPLAY_KINDS)
        if isinstance(kinds, (list, tuple)):
            settings['review_kinds'] = [kind for kind in APP_REPLAY_KINDS if kind in kinds]
    return settings


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


class WorkbenchRunHistory:
    def __init__(self, output):
        self.path = output / 'workbench-runs.sqlite3'
        self.lock = output / '.workbench-run.lock'

    @contextmanager
    def reserve(self):
        try:
            self.lock.parent.mkdir(parents=True, exist_ok=True)
            with exclusive_file_lock(self.lock):
                yield
        except OSError as exc:
            raise RuntimeError('无法保存工作台运行记录，请检查输出目录。') from exc

    @contextmanager
    def database(self, *, write=False):
        try:
            # 两边都要规范化再比：Windows 上输出目录可能带 8.3 短名（如 RUNNER~1），
            # resolve() 会展开成长名，直接比「解析后的父目录 != 未解析的父目录」会把
            # 正常目录判成越界，工作台于是一个任务都起不来。
            if self.path.resolve().parent != self.path.parent.resolve() or self.path.is_symlink():
                raise RuntimeError('工作台运行记录必须是输出目录中的文件。')
            path = self.path if write else self.path.as_uri() + '?mode=ro'
            with closing(sqlite3.connect(path, uri=not write)) as db, db:
                db.row_factory = sqlite3.Row
                yield db
        except (OSError, sqlite3.Error) as exc:
            # 把真实原因带出来：文件损坏时用户需要知道是哪个库、能不能删，
            # 只说「请检查输出目录」会让人无从下手。
            raise RuntimeError(
                f'无法读取或写入工作台运行记录（{self.path.name}）：{exc}。'
                '确认没有任务在运行后，可以删除该文件重建运行历史，采集数据不受影响。') from exc

    @staticmethod
    def interrupt_active(db):
        db.execute(
            "UPDATE workbench_runs SET status='interrupted', finished_at=? "
            "WHERE status IN ('running', 'stopping')", (utc_now(),),
        )

    def start(self, mode, settings):
        with self.database(write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS workbench_runs (
                run_id INTEGER PRIMARY KEY AUTOINCREMENT, mode TEXT NOT NULL, started_at TEXT NOT NULL,
                finished_at TEXT, status TEXT NOT NULL, settings TEXT NOT NULL, result TEXT
            )''')
            self.interrupt_active(db)
            started_at = utc_now()
            cursor = db.execute(
                'INSERT INTO workbench_runs(mode, started_at, status, settings) VALUES (?, ?, ?, ?)',
                (mode, started_at, 'running', json.dumps(settings, ensure_ascii=False)),
            )
            return {'run_id': cursor.lastrowid, 'mode': mode, 'started_at': started_at,
                    'finished_at': None, 'settings': settings}

    def finish(self, state):
        finished_at = utc_now()
        with self.database(write=True) as db:
            db.execute('UPDATE workbench_runs SET status=?, finished_at=?, result=? WHERE run_id=?',
                       (state['status'], finished_at, json.dumps(state['result'], ensure_ascii=False),
                        state['run_id']))
        return finished_at

    def rows(self, *, run_id=None, latest=False):
        if not self.path.is_file():
            return []
        with self.database() as db:
            if run_id is not None:
                return db.execute(f'SELECT {RUN_COLUMNS}, result FROM workbench_runs WHERE run_id=?',
                                  (run_id,)).fetchall()
            columns = f'{RUN_COLUMNS}, result' if latest else RUN_COLUMNS
            limit = 1 if latest else HISTORY_LIMIT
            return db.execute(f'SELECT {columns} FROM workbench_runs ORDER BY run_id DESC LIMIT ?',
                              (limit,)).fetchall()

    def observe(self, *, run_id=None, latest=False):
        rows = self.rows(run_id=run_id, latest=latest)
        if rows and rows[0]['status'] in ACTIVE:
            try:
                with self.reserve():
                    with self.database(write=True) as db:
                        self.interrupt_active(db)
            except FileLockBusy:
                return rows
            rows = self.rows(run_id=run_id, latest=latest)
        return rows

    def recent(self):
        return [self.decode(row) for row in self.observe()]

    def read(self, run_id=None):
        rows = self.observe(run_id=run_id, latest=run_id is None)
        return self.decode(rows[0]) if rows else None

    @staticmethod
    def decode(row):
        state = dict(row)
        try:
            state['settings'] = json.loads(state['settings'])
            if state.get('result') is not None:
                state['result'] = json.loads(state['result'])
        except (TypeError, ValueError) as exc:
            raise RuntimeError('工作台运行记录损坏，请检查输出目录。') from exc
        if 'result' not in state:
            return state
        # Live logs and exception strings may contain transient details. Keep result and terminal reason.
        state['messages'] = []
        state['stop_requested'] = False
        state['error'] = {
            'error': '这次任务未成功完成，请检查已保存的结果。',
            'interrupted': '上次任务因工作台退出而中断，可从支持断点恢复的入口继续。',
        }.get(state['status'], '')
        return state
