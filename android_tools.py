"""Read-only checks for the official Windows Android Emulator."""
import os
from pathlib import Path
import re
import subprocess
import sys


def android_sdk_roots():
    roots = [os.environ.get('ANDROID_HOME'), os.environ.get('ANDROID_SDK_ROOT')]
    local_app_data = os.environ.get('LOCALAPPDATA')
    if sys.platform == 'win32' and local_app_data:
        roots.append(Path(local_app_data) / 'Android' / 'Sdk')
    return filter(None, roots)


def find_windows_emulator():
    candidates = [os.environ.get('CTRIP_EMULATOR_PATH')]
    candidates.extend(Path(root) / 'emulator' / 'emulator.exe' for root in android_sdk_roots())
    candidates.extend(Path(root) / 'emulator.exe' for root in os.get_exec_path() if root)
    for candidate in map(Path, filter(None, candidates)):
        if candidate.is_absolute() and candidate.name.lower() == 'emulator.exe' and candidate.is_file():
            return candidate
    return None


def query_emulator(binary, option):
    try:
        return subprocess.run(
            [str(binary), option], capture_output=True, text=True, errors='replace', timeout=4,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def windows_restart_pending():
    # Component servicing may be waiting for an unrelated update.
    if sys.platform != 'win32':
        return False
    import winreg
    key = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending'
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY):
            return True
    except OSError:
        return False


def emulator_readiness():
    profiles = None
    if sys.platform != 'win32':
        return {'state': 'unsupported', 'profiles': profiles}
    binary = find_windows_emulator()
    if binary is None:
        return {'state': 'missing', 'profiles': profiles}

    acceleration = query_emulator(binary, '-accel-check')
    listing = query_emulator(binary, '-list-avds')
    if listing is not None and listing.returncode == 0:
        profiles = len({line.strip() for line in listing.stdout.splitlines() if line.strip()})

    state = 'check_failed'
    if acceleration is not None:
        match = re.search(r'^accel:[ \t]*\r?\n([0-9]+)[ \t]*\r?\n', acceleration.stdout, re.MULTILINE)
        if match and match[1] != '0':
            state = 'acceleration_restart_pending' if windows_restart_pending() else 'acceleration_unavailable'
        elif match and acceleration.returncode == 0 and profiles is not None:
            state = 'ready' if profiles else 'no_profile'
    return {'state': state, 'profiles': profiles}
