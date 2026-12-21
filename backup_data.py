"""把输出目录备份成可迁移的副本：SQLite 用 VACUUM INTO，其余证据文件原样复制。"""
import hashlib
import json
import logging
import re
import shutil
import sqlite3
from pathlib import Path

logger = logging.getLogger(__name__)

DATABASES = ('reviews.sqlite3', 'network.sqlite3', 'batch.sqlite3')
# 数据库的 WAL/SHM/回滚日志是运行期副作用文件：备份时数据库用 VACUUM INTO 另存快照，
# 把这些文件一起拷过去没有意义，还会让 --verify-backup 的摘要随采集过程漂移。
DB_SIDECAR_SUFFIXES = ('-wal', '-shm', '-journal')


def path_problem(name):
    # /* ===== 步骤0.6：清单条目必须是目录内的 POSIX 相对路径；数据源：清单键；操作：1) 先判范围再打开 ===== */
    # 0.6.1 全部检查都发生在打开文件或连库之前：越界条目一个字节都不读。
    if not isinstance(name, str) or not name.strip():
        return '不是有效的相对路径'
    if '\x00' in name:
        return '包含空字符'
    if '\\' in name:
        return '使用了反斜杠'
    if re.match(r'^[A-Za-z]:', name):
        return '包含盘符'
    if name.startswith('/'):
        return '是绝对路径'
    if any(part in ('', '.', '..') for part in name.split('/')):
        return '包含空段或上级跳转'
    return None


def stays_inside(folder, candidate):
    # /* ===== 步骤0.7：解析后是否仍在备份目录内；数据源：候选路径；操作：1) 两边都 resolve 2) 判断包含关系 ===== */
    # 0.7.1 基准目录也要 resolve：CI 的临时目录可能经 8.3 短名或符号链接访问，
    #       未解析的基准与已解析的候选不是同一写法，包含判断会假阴性。
    # 0.7.2 链接可能指向目录外，循环链接会让 resolve 抛 OSError/RuntimeError：一律按「不在目录内」处理。
    try:
        base = Path(folder).resolve()
        return Path(candidate).resolve().is_relative_to(base)
    except (OSError, RuntimeError):
        return False


def error_reason(exc):
    # /* ===== 步骤0：把 OSError 压成一句原因；数据源：异常对象；操作：1) 只取 strerror 2) 兜底用类型名 ===== */
    # 0.1 不拼接异常对象本身：`str(exc)` 会带上出错的绝对路径，报告会泄露目录结构甚至用户名。
    return getattr(exc, 'strerror', None) or type(exc).__name__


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
    created = not destination.exists()
    destination.mkdir(parents=True, exist_ok=True)
    manifest = {'source': str(source), 'destination': str(destination), 'databases': {}, 'files': {}}
    # 3.3 先备份数据库：数据库被占用时（例如正在采集）会立刻失败，
    #     不至于先写几百个文件再报错，留下半份备份。
    ordered = sorted(source.iterdir(), key=lambda item: (item.name not in DATABASES, item.name))
    try:
        for path in ordered:
            if not path.is_file():
                continue
            if path.name.endswith(DB_SIDECAR_SUFFIXES):
                continue
            target = destination / path.name
            if path.name in DATABASES:
                # 3.2 数据库一律用 VACUUM INTO：直接复制可能拷到半个事务。
                connection = sqlite3.connect(str(path))
                try:
                    connection.execute('VACUUM INTO ?', (str(target),))
                except sqlite3.Error as exc:
                    # 3.4 采集任务正在写库时是最常见的失败原因：给一句能照做的提示，
                    #     不要把 sqlite 的原文甩给使用者。
                    raise ValueError(
                        f'数据库暂时无法备份（{path.name}）：{exc}。'
                        '请等正在运行的采集任务结束后再备份。') from exc
                finally:
                    connection.close()
                manifest['databases'][path.name] = table_counts(target)
            else:
                target.write_bytes(path.read_bytes())
            manifest['files'][path.name] = {'bytes': target.stat().st_size, 'sha256': file_sha256(target)}
    except BaseException:
        # 3.5 失败时不留半份备份：否则下次会撞上「备份目录已存在且不为空」而无法重试。
        shutil.rmtree(destination, ignore_errors=True) if created else _clear_written(destination, manifest)
        raise
    (destination / 'backup-manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    logger.info('备份输出目录完成')
    return manifest


def _clear_written(destination, manifest):
    # 目标目录是使用者自己建的（原本为空）：只删本次写进去的文件，不动目录本身。
    for name in manifest['files']:
        try:
            (destination / name).unlink()
        except OSError:
            pass


def absent_reason(path):
    # /* ===== 步骤4.0.4：条目不在时的措辞；数据源：目标路径；操作：1) 区分「没有」与「不是普通文件」 ===== */
    # 4.0.4.1 备份里的文件被换成同名目录时，说「缺失」会让人去找一个其实还在的路径。
    try:
        return '不是普通文件' if path.exists() else '缺失'
    except OSError:
        return '缺失'


def verify_backup(destination):
    # /* ===== 步骤4：按清单核对备份；数据源：备份目录；操作：1) 校验清单结构 2) 逐个文件对摘要 3) 逐个表对行数 ===== */
    destination = Path(destination).resolve()
    manifest_path = destination / 'backup-manifest.json'
    # 4.0 清单自己也要先判范围：它可能是指向目录外的链接，直接读就会读到外部文件。
    if not stays_inside(destination, manifest_path):
        raise ValueError('备份清单指向备份目录之外，已停止核对')
    if not manifest_path.is_file():
        raise ValueError(f'备份目录没有清单：{destination}')
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ValueError(f'备份清单无法解析（backup-manifest.json）：{exc}') from exc
    # 4.1 清单结构不对时不能当「没有可核对项」放行：
    #     那样会得到 ok=true，等于告诉使用者「已核对通过」。
    if not isinstance(manifest, dict):
        raise ValueError('备份清单格式不对（backup-manifest.json）：应为 JSON 对象')
    raw_files = manifest.get('files')
    raw_databases = manifest.get('databases')
    files = {} if raw_files is None else raw_files
    databases = {} if raw_databases is None else raw_databases
    # 4.1.1 空数组 `[]` 是假值，不能用 `or {}` 兜：那样会把格式错误当成「没有条目」放行。
    if not isinstance(files, dict) or not isinstance(databases, dict):
        raise ValueError('备份清单格式不对（backup-manifest.json）：files 与 databases 应为 JSON 对象')
    problems = []
    for name, expected in files.items():
        if not isinstance(expected, dict) or not isinstance(expected.get('sha256'), str):
            problems.append(f'{name}: 清单条目缺少摘要')
            continue
        reason = path_problem(name)
        if reason is not None:
            problems.append(f'{name}: {reason}')
            continue
        path = destination.joinpath(*name.split('/'))
        # 4.0.2 解析后仍在备份目录内才允许读取：越界链接不进入摘要计算。
        if not stays_inside(destination, path):
            problems.append(f'{name}: 越界（指向备份目录之外）')
            continue
        # 4.0.1 单个文件读不出来（权限不足、被占用、检查途中被移走）同样不能让整次校验中断：
        #       记一条问题后继续核对剩下的文件。只报相对文件名和系统原因，不输出内容。
        try:
            regular = path.is_file()
        except OSError as exc:
            problems.append(f'{name}: 无法读取（{error_reason(exc)}）')
            continue
        if not regular:
            problems.append(f'{name}: {absent_reason(path)}')
            continue
        try:
            digest = file_sha256(path)
            size = path.stat().st_size
        except OSError as exc:
            problems.append(f'{name}: 无法读取（{error_reason(exc)}）')
            continue
        if digest != expected['sha256']:
            problems.append(f'{name}: 摘要不符')
        elif expected.get('bytes') != size:
            problems.append(f'{name}: 大小不符')
    for name, expected in databases.items():
        if not isinstance(expected, dict):
            problems.append(f'{name}: 清单条目缺少行数')
            continue
        reason = path_problem(name)
        if reason is not None:
            problems.append(f'{name}: {reason}')
            continue
        path = destination.joinpath(*name.split('/'))
        if not stays_inside(destination, path):
            problems.append(f'{name}: 越界（指向备份目录之外）')
            continue
        if not path.is_file():
            problems.append(f'{name}: {absent_reason(path)}')
            continue
        # 4.2 单个库读不出来（损坏、被占用等）不能让整次校验中断：迁移数据时需要一次看到
        #     全部异常，所以记一条问题后继续核对后面的库。这里只报文件名和 sqlite 的原因，
        #     不输出任何数据内容。
        try:
            actual = table_counts(path)
        except (sqlite3.Error, OSError) as exc:
            problems.append(f'{name}: 无法读取（{exc}）')
            continue
        if actual != expected:
            problems.append(f'{name}: 行数不符 {actual} != {expected}')
    return {'ok': not problems, 'problems': problems, 'files': len(files), 'databases': len(databases)}
