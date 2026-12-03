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
