"""首次使用前的环境自检与一键补齐；命令行与桌面共用这一份判断。"""
import importlib.util
import logging
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

logger = logging.getLogger(__name__)

PACKAGES = (('playwright', 'playwright'), ('uiautomator2', 'uiautomator2'),
            ('PIL', 'Pillow'), ('PySide6', 'PySide6-Essentials'))
PLATFORM_TOOLS_URL = 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip'
MIN_FREE_BYTES = 2 * 1024 * 1024 * 1024
STATE_TEXT = {'ok': '正常', 'missing': '缺失', 'warn': '需注意', 'unknown': '未检查'}


def entry(ident, title, required, state, detail, fix=None):
    return {'id': ident, 'title': title, 'required': required, 'state': state,
            'detail': detail, 'fix': fix}


def local_app_folder():
    base = Path(os.environ.get('LOCALAPPDATA') or Path.home())
    return base / 'CtripCollector'


def _run(command, timeout=25):
    """执行外部命令；测试里替换成假实现，避免真的起进程。"""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                encoding='utf-8', errors='replace')
    except (OSError, subprocess.SubprocessError) as exc:
        return 127, '', str(exc)
    return result.returncode, result.stdout or '', result.stderr or ''


def _download(url, target):
    with urllib.request.urlopen(url, timeout=60) as response, open(target, 'wb') as handle:
        shutil.copyfileobj(response, handle)


# /* ===== 步骤1：逐个探测依赖；数据源：本机环境；操作：1) 只读检查，不安装 2) 每项给结论与修复方式 ===== */

def probe_packages():
    missing = []
    for module, package in PACKAGES:
        if importlib.util.find_spec(module) is None:
            missing.append(package)
    if missing:
        return entry('packages', '运行库', True, 'missing',
                     '缺少：' + '、'.join(missing), 'pip')
    return entry('packages', '运行库', True, 'ok',
                 '、'.join(package for _, package in PACKAGES) + ' 已安装')


def probe_python():
    version = platform.python_version()
    major, minor = sys.version_info[:2]
    if (major, minor) < (3, 10):
        return entry('python', 'Python', True, 'missing', f'当前 {version}，需要 3.10 及以上',
                     'python')
    return entry('python', 'Python', True, 'ok', f'{version}（{platform.machine()}）')


def probe_adb(explicit=None, runner=None):
    run = runner or _run
    candidates = [explicit, shutil.which('adb'), local_app_folder() / 'platform-tools' / 'adb.exe']
    for candidate in candidates:
        if not candidate:
            continue
        path = Path(candidate)
        if path.is_dir():
            path = path / 'adb.exe'
        if not path.is_file():
            continue
        code, out, _ = run([str(path), 'version'])
        if code == 0 and 'Android Debug Bridge' in out:
            item = entry('adb', 'ADB', True, 'ok', f'{path}（{out.splitlines()[0].strip()}）')
            item['path'] = str(path)
            return item
    return entry('adb', 'ADB', True, 'missing',
                 '没找到可用的 adb；网页采集不受影响，App 采集需要它', 'adb')


def probe_browser(runner=None):
    run = runner or _run
    for folder in ('Microsoft\\Edge\\Application\\msedge.exe',
                   'Google\\Chrome\\Application\\chrome.exe'):
        for root in (os.environ.get('PROGRAMFILES', ''), os.environ.get('PROGRAMFILES(X86)', ''),
                     os.environ.get('LOCALAPPDATA', '')):
            if not root:
                continue
            path = Path(root) / folder
            if path.is_file():
                return entry('browser', '浏览器', False, 'ok', str(path))
    return entry('browser', '浏览器', False, 'warn',
                 '没找到 Edge 或 Chrome；酒店网页任务需要其中之一', None)


def probe_ocr(runner=None):
    run = runner or _run
    script = ("$ErrorActionPreference='Stop';"
              "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
              "[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime] | Out-Null;"
              "$langs=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages;"
              "$langs | ForEach-Object { $_.LanguageTag }")
    code, out, _ = run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script])
    if code != 0:
        return entry('ocr', '截图文字识别', False, 'warn', '无法查询 Windows OCR 语言包', None)
    tags = [line.strip() for line in out.splitlines() if line.strip()]
    if any(tag.lower().startswith(('zh-hans', 'zh-cn')) for tag in tags):
        return entry('ocr', '截图文字识别', False, 'ok', '已安装中文语言包')
    detail = '没有中文字包；截图识别会退化为英文' if tags else '系统没有任何 OCR 语言包'
    return entry('ocr', '截图文字识别', False, 'warn', detail, None)


def probe_output(folder):
    target = Path(folder).resolve()
    if target.exists() and not target.is_dir():
        return entry('output', '输出目录', True, 'missing',
                     f'{target} 是一个文件，不是目录；请换一个目录或删掉该文件', None)
    try:
        target.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target, prefix='.env-check-', delete=True):
            pass
    except OSError as exc:
        return entry('output', '输出目录', True, 'missing', f'{target} 不可写：{exc}', None)
    free = shutil.disk_usage(target).free
    if free < MIN_FREE_BYTES:
        return entry('output', '输出目录', True, 'warn',
                     f'剩余 {free / 1024 ** 3:.1f} GB，建议保留 2 GB 以上')
    return entry('output', '输出目录', True, 'ok', f'{target}（剩余 {free / 1024 ** 3:.1f} GB）')


def probe_device(adb_result, runner=None):
    run = runner or _run
    if adb_result['state'] != 'ok':
        return entry('device', 'Android 设备', False, 'unknown', 'ADB 未就绪，暂未检查')
    executable = adb_result.get('path') or adb_result['detail'].split('（')[0]
    code, out, _ = run([executable, 'devices'])
    if code != 0 or 'List of devices attached' not in out:
        return entry('device', 'Android 设备', False, 'warn', 'adb devices 没有返回设备列表')
    lines = [line for line in out.splitlines() if '\tdevice' in line]
    if lines:
        return entry('device', 'Android 设备', False, 'ok', f'已连接 {len(lines)} 台')
    return entry('device', 'Android 设备', False, 'unknown', '当前没有已连接的设备；需要时再连')


def check_environment(folder, adapter=None, runner=None):
    logger.info('开始检查运行环境')
    adb = probe_adb(adapter, runner)
    checks = [probe_python(), probe_packages(), adb, probe_browser(runner), probe_ocr(runner),
              probe_output(folder), probe_device(adb, runner)]
    missing = [item['id'] for item in checks if item['required'] and item['state'] == 'missing']
    warnings = [item['id'] for item in checks if item['state'] == 'warn']
    report = {'scope': 'environment_check_readonly', 'ready': not missing,
              'missing': missing, 'warnings': warnings,
              'fixable': [item['id'] for item in checks if item['state'] == 'missing' and item['fix']],
              'checks': checks}
    logger.info('环境检查完成：缺失 %d 项，注意 %d 项', len(missing), len(warnings))
    return report


# /* ===== 步骤2：只补缺失项；数据源：检查报告；操作：1) 逐项安装 2) 任何一项失败不中断其它项 ===== */

def install_packages(runner=None, frozen=False):
    if frozen:
        return False, '安装包版本请重新运行安装程序补齐依赖'
    run = runner or _run
    # requirements.txt 相对当前工作目录会失效：从别的目录启动（快捷方式、cd 到别处再运行）
    # 时 pip 直接报「找不到文件」。这里用本模块所在目录的绝对路径。
    script = Path(__file__).resolve().parent / 'requirements.txt'
    code, out, err = run([sys.executable, '-m', 'pip', 'install', '-r', str(script)], timeout=600)
    if code == 0:
        return True, '已安装 requirements.txt'
    tail = (err or out).strip().splitlines()
    return False, 'pip 安装失败：' + (tail[-1] if tail else f'退出码 {code}')


def install_adb(runner=None, downloader=None, folder=None):
    run = runner or _run
    download = downloader or _download
    target = Path(folder or local_app_folder()) / 'platform-tools'
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / 'platform-tools.zip'
            download(PLATFORM_TOOLS_URL, archive)
            with zipfile.ZipFile(archive) as package:
                # 目录里可能已有旧 adb.exe：必须先确认这次的包里确实带了它，
                # 否则会把「上一版留下的可执行文件」当成这次安装成功。
                if not any(name.replace('\\', '/').endswith('adb.exe') for name in package.namelist()):
                    return False, '下载的压缩包里没有 adb.exe，安装未生效'
                package.extractall(target.parent)
    except (OSError, zipfile.BadZipFile) as exc:
        return False, f'下载或解压失败：{exc}'
    executable = target / 'adb.exe'
    if not executable.is_file():
        return False, '下载完成但没找到 adb.exe'
    code, out, _ = run([str(executable), 'version'])
    if code != 0:
        return False, 'adb 无法运行，可能被拦截或缺少依赖'
    return True, str(executable)


def install_missing(report, folder, runner=None, downloader=None, frozen=False, target_folder=None):
    results = []
    for item in report['checks']:
        if item['state'] != 'missing' or not item['fix']:
            continue
        if item['fix'] == 'pip':
            ok, detail = install_packages(runner, frozen)
        elif item['fix'] == 'adb':
            ok, detail = install_adb(runner, downloader, target_folder or local_app_folder())
        else:
            ok, detail = False, '请按提示手动处理'
        results.append({'id': item['id'], 'ok': ok, 'detail': detail})
        logger.info('补齐 %s：%s', item['id'], '成功' if ok else '失败')
    return results


def describe(report):
    lines = []
    for item in report['checks']:
        mark = {'ok': '✓', 'missing': '✗', 'warn': '!', 'unknown': '·'}[item['state']]
        fix = '' if item['state'] != 'missing' or not item['fix'] else '（可自动安装）'
        lines.append(f'{mark} {item["title"]}：{item["detail"]}{fix}')
    return '\n'.join(lines)
