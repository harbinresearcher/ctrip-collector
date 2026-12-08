"""把输出目录备份成可迁移的副本：SQLite 用 VACUUM INTO，其余证据文件原样复制。"""
import hashlib
import json
import logging
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

DATABASES = ('reviews.sqlite3', 'network.sqlite3', 'batch.sqlite3')


def file_sha256(path):
    # /* ===== 步骤1：算文件摘要；数据源：单个文件；操作：1) 分块读 2) 返回十六进制 ===== */
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def table_counts(path):
    # /* ===== 步骤2：数每个表的行数；数据源：备份后的数据库；操作：1) 逐表 count 2) 汇总 ===== */
    connection = sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)
    try:
        names = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {name: connection.execute(f'SELECT COUNT(*) FROM "{name}"').fetchone()[0] for name in names}
    finally:
        connection.close()


def backup_output(source, destination):
    # /* ===== 步骤3：备份整个输出目录；数据源：输出目录；操作：1) 建目标 2) 数据库 VACUUM INTO 3) 复制其余文件 4) 写清单 ===== */
    logger.info('开始备份输出目录')
    source = Path(source).resolve()
    destination = Path(destination).resolve()
    if not source.is_dir():
        raise ValueError(f'输出目录不存在：{source}')
    if destination == source or source in destination.parents:
        # 3.1 备份到源目录里面会把备份自己再备份一遍，直接拒绝。
        raise ValueError('备份目录不能是输出目录本身或它的子目录')
    if destination.exists() and any(destination.iterdir()):
        raise ValueError(f'备份目录已存在且不为空：{destination}')
    destination.mkdir(parents=True, exist_ok=True)
    manifest = {'source': str(source), 'destination': str(destination), 'databases': {}, 'files': {}}
    for path in sorted(source.iterdir()):
        if not path.is_file():
            continue
        target = destination / path.name
        if path.name in DATABASES:
            # 3.2 数据库一律用 VACUUM INTO：直接复制可能拷到半个事务。
            connection = sqlite3.connect(str(path))
            try:
                connection.execute('VACUUM INTO ?', (str(target),))
            finally:
                connection.close()
            manifest['databases'][path.name] = table_counts(target)
        else:
            target.write_bytes(path.read_bytes())
        manifest['files'][path.name] = {'bytes': target.stat().st_size, 'sha256': file_sha256(target)}
    (destination / 'backup-manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    logger.info('备份输出目录完成')
    return manifest


def verify_backup(destination):
    # /* ===== 步骤4：按清单核对备份；数据源：备份目录；操作：1) 逐个文件对摘要 2) 逐个表对行数 ===== */
    destination = Path(destination).resolve()
    manifest_path = destination / 'backup-manifest.json'
    if not manifest_path.is_file():
        raise ValueError(f'备份目录没有清单：{destination}')
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    problems = []
    for name, expected in (manifest.get('files') or {}).items():
        path = destination / name
        if not path.is_file():
            problems.append(f'{name}: 缺失')
        elif file_sha256(path) != expected.get('sha256'):
            problems.append(f'{name}: 摘要不符')
        elif path.stat().st_size != expected.get('bytes'):
            problems.append(f'{name}: 大小不符')
    for name, expected in (manifest.get('databases') or {}).items():
        path = destination / name
        if not path.is_file():
            problems.append(f'{name}: 缺失')
            continue
        actual = table_counts(path)
        if actual != expected:
            problems.append(f'{name}: 行数不符 {actual} != {expected}')
    return {'ok': not problems, 'problems': problems, 'files': len(manifest.get('files') or {}),
            'databases': len(manifest.get('databases') or {})}