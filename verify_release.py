"""只读校验解压后的交付目录：按根目录 SHA256SUMS.json 逐项核对，不改动任何文件。

用法：python verify_release.py <解压后的交付目录>
退出码：0 全部匹配；1 有问题；2 参数用法错误。
"""
import json
import logging
import re
import sys
from pathlib import Path

from package_release import file_sha256

logger = logging.getLogger(__name__)
MANIFEST_NAME = 'SHA256SUMS.json'
# 3.0 摘要只接受 64 位小写十六进制；其它写法一律按格式错误处理。
DIGEST_PATTERN = re.compile(r'[0-9a-f]{64}')


def path_problem(name):
    # /* ===== 步骤1：先判断清单条目是否在目录内；数据源：清单键；操作：1) 只认 POSIX 相对路径 ===== */
    # 1.1 所有检查都在打开文件之前完成：拒绝绝对路径、盘符、反斜杠与上级跳转。
    if not isinstance(name, str) or not name.strip():
        return '不是有效的相对路径'
    # 1.2 空字符会让后面的 resolve / is_file 抛 ValueError（embedded null character），
    #     连着把整次校验打断，所以在这里先挡掉。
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


def error_reason(exc):
    # /* ===== 步骤1.5：把 OSError / ValueError 压成一句原因；数据源：异常；操作：1) 优先 strerror 2) 再 ValueError 文本 ===== */
    # 1.5.1 不拼接 OSError 对象：`str(exc)` 会带出目录绝对路径；ValueError 的文本只描述参数问题，保留可读性。
    reason = getattr(exc, 'strerror', None)
    if reason:
        return reason
    if isinstance(exc, ValueError):
        return str(exc) or '参数无效'
    return type(exc).__name__


def verify_release(folder):
    # /* ===== 步骤2：只读核对；数据源：交付目录与清单；操作：1) 校验清单 2) 逐项比摘要 3) 汇总 ===== */
    logger.info('开始核对交付目录：%s', folder)
    folder = Path(folder).resolve()
    if not folder.is_dir():
        return {'ok': False, 'checked': 0, 'problems': [f'{folder}: 不是目录']}
    manifest_path = folder / MANIFEST_NAME
    # 2.0 清单本身也要先做范围检查：它可能是指向目录外的链接，直接 read_text 就会读到外部文件。
    try:
        manifest_resolved = manifest_path.resolve()
    except (OSError, ValueError) as exc:
        return {'ok': False, 'checked': 0, 'problems': [f'{MANIFEST_NAME} 无法读取（{error_reason(exc)}）']}
    if not manifest_resolved.is_relative_to(folder):
        return {'ok': False, 'checked': 0, 'problems': [f'{MANIFEST_NAME}: 越界（指向目录外）']}
    if not manifest_path.is_file():
        return {'ok': False, 'checked': 0, 'problems': [f'缺少 {MANIFEST_NAME}']}
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        # 2.1 清单读不出来或不是 JSON：直接失败，不当作「没有可核对项」放行。
        return {'ok': False, 'checked': 0, 'problems': [f'{MANIFEST_NAME} 无法解析：{exc}']}
    if not isinstance(manifest, dict):
        return {'ok': False, 'checked': 0, 'problems': [f'{MANIFEST_NAME} 格式不对：应为 JSON 对象']}
    if not manifest:
        return {'ok': False, 'checked': 0, 'problems': ['清单为空，没有可核对的文件']}
    problems = []
    checked = 0
    for name in sorted(manifest):
        expected = manifest[name]
        reason = path_problem(name)
        if reason is not None:
            problems.append(f'{name}: {reason}')
            continue
        if not isinstance(expected, str) or DIGEST_PATTERN.fullmatch(expected) is None:
            problems.append(f'{name}: 摘要格式不对')
            continue
        target = folder.joinpath(*name.split('/'))
        try:
            resolved = target.resolve()
        except (OSError, ValueError) as exc:
            # 2.2 循环链接、非法路径都会在这里抛；记一条继续，不中断整次校验。
            problems.append(f'{name}: 无法读取（{error_reason(exc)}）')
            continue
        # 2.3 链接可能指向目录外：解析后再判断是否仍在交付目录内。
        if not resolved.is_relative_to(folder):
            problems.append(f'{name}: 越界（指向目录外）')
            continue
        try:
            regular = target.is_file()
        except (OSError, ValueError) as exc:
            problems.append(f'{name}: 无法读取（{error_reason(exc)}）')
            continue
        if not regular:
            problems.append(f'{name}: 缺失')
            continue
        try:
            digest = file_sha256(target)
        except OSError as exc:
            problems.append(f'{name}: 无法读取（{error_reason(exc)}）')
            continue
        checked += 1
        if digest != expected:
            problems.append(f'{name}: 摘要不符')
    logger.info('核对完成：已检查 %s 个文件，问题 %s 条', checked, len(problems))
    return {'ok': not problems, 'checked': checked, 'problems': problems}


def main(argv=None):
    arguments = sys.argv[1:] if argv is None else argv
    logging.basicConfig(level=logging.WARNING)
    # 与本仓库其他命令行入口一致：输出固定 UTF-8，重定向到文件时不会因为控制台是 GBK 而乱码；
    # 编不出来的字符按占位符输出，不让校验命令自己抛 UnicodeEncodeError 掩盖结论。
    if hasattr(sys.stdout, 'reconfigure'):
        try:
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        except ValueError:
            pass
    if len(arguments) != 1:
        print('用法：python verify_release.py <解压后的交付目录>')
        return 2
    report = verify_release(arguments[0])
    for problem in report['problems']:
        print(f'[问题] {problem}')
    state = '通过' if report['ok'] else '未通过'
    print(f'{state}：已检查 {report["checked"]} 个文件，问题 {len(report["problems"])} 条')
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
