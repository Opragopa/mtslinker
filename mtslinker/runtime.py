"""Portable dependency checks and resource limits for CLI runs."""
import importlib.util
from importlib.metadata import version, PackageNotFoundError
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass


@dataclass
class RuntimeOptions:
    low_resource: bool = False
    threads: int = 0

    @property
    def thread_count(self):
        return self.threads or (2 if self.low_resource else min(os.cpu_count() or 1, 8))


OPTIONS = RuntimeOptions()


def check_environment():
    errors = []
    for module in ('httpx', 'numpy', 'moviepy', 'tqdm'):
        if importlib.util.find_spec(module) is None:
            errors.append(f'Missing Python dependency: {module}. Run: python -m pip install -e .')
    try:
        if int(version('moviepy').split('.')[0]) != 2:
            errors.append('MoviePy 2.x is required. Run: python -m pip install -e .')
    except PackageNotFoundError:
        pass
    for tool in ('ffmpeg', 'ffprobe'):
        executable = shutil.which(tool)
        if not executable:
            errors.append(f'{tool} not found in PATH. Install FFmpeg with ffprobe and reopen the terminal.')
            continue
        try:
            subprocess.run([executable, '-version'], capture_output=True, check=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as error:
            errors.append(f'Cannot run {tool}: {error}')
    return errors


def configure_console():
    # Windows consoles may use a legacy code page; do not let progress/log
    # output fail on a Unicode filename or a progress-bar character.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')


def system_memory():
    """Physical RAM in bytes; None when the OS cannot report it."""
    try:
        if sys.platform == 'win32':
            import ctypes
            class MemoryStatus(ctypes.Structure):
                _fields_ = [('length', ctypes.c_ulong), ('load', ctypes.c_ulong),
                            ('total', ctypes.c_ulonglong), ('available', ctypes.c_ulonglong),
                            ('page_total', ctypes.c_ulonglong), ('page_available', ctypes.c_ulonglong),
                            ('virtual_total', ctypes.c_ulonglong), ('virtual_available', ctypes.c_ulonglong),
                            ('extended', ctypes.c_ulonglong)]
            status = MemoryStatus(); status.length = ctypes.sizeof(status)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return status.total
        elif sys.platform == 'darwin':
            return int(subprocess.check_output(['sysctl', '-n', 'hw.memsize'], timeout=3, stderr=subprocess.DEVNULL))
        else:
            return os.sysconf('SC_PHYS_PAGES') * os.sysconf('SC_PAGE_SIZE')
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        pass
    return None


def system_report():
    import platform
    cpu = os.cpu_count() or 1
    memory = system_memory()
    return {'os': platform.system(), 'arch': platform.machine(), 'cpu': cpu,
            'ram_gib': round(memory / 1024**3, 1) if memory else None,
            'recommended': choose_profile(cpu, memory)}


def choose_profile(cpu, memory):
    if cpu <= 2 or (memory is not None and memory <= 4 * 1024**3):
        return 'low'
    if cpu <= 4 or memory is None or memory <= 8 * 1024**3:
        return 'balanced'
    return 'normal'


def apply_profile(profile='auto', threads=0):
    selected = system_report()['recommended'] if profile == 'auto' else profile
    defaults = {'low': (2, 2), 'balanced': (4, 4), 'normal': (8, 8)}
    workers, cpu_threads = defaults[selected]
    OPTIONS.low_resource = selected == 'low'
    OPTIONS.threads = threads or min(cpu_threads, os.cpu_count() or 1)
    return selected, workers
