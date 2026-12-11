"""libctool: core / cache."""

import os
import shutil
import sys

from ..compat import (
    context,
    log,
)
from .output import stderr_path
from .paths import LIBC_INDEX_CACHE


def ensure_pwntools_cache_dir():
    configured_cache = os.environ.get('LIBC_TOOL_CACHE_DIR')
    if configured_cache:
        cache_dir = os.path.abspath(os.path.expanduser(configured_cache))
        try:
            os.makedirs(cache_dir, exist_ok=True)
        except OSError:
            return None
        if os.access(cache_dir, os.W_OK):
            context.cache_dir = cache_dir
            return cache_dir
    if context.cache_dir:
        return context.cache_dir
    cache_bases = [
        os.environ.get("XDG_CACHE_HOME"),
        '/tmp',
        os.path.join(os.getcwd(), '.cache'),
        os.path.join(os.path.expanduser("~"), ".cache"),
    ]
    cache_suffix = f".pwntools-cache-{sys.version_info.major}.{sys.version_info.minor}"
    for base in cache_bases:
        if not base:
            continue
        cache_dir = os.path.join(base, cache_suffix)
        try:
            os.makedirs(cache_dir, exist_ok=True)
        except OSError:
            continue
        if not os.access(cache_dir, os.W_OK):
            continue
        context.cache_dir = cache_dir
        if context.cache_dir:
            return context.cache_dir
    return None

def libc_tool_cache_targets():
    targets = []
    cache_dir = ensure_pwntools_cache_dir()
    if cache_dir:
        for name in ('libc_tool_extra_libs', 'libcdb_libs', 'libcdb_dbg', 'libcdb'):
            targets.append(os.path.join(cache_dir, name))
    targets.append(LIBC_INDEX_CACHE)
    return list(dict.fromkeys(targets))

def path_size(path):
    if not os.path.exists(path):
        return 0
    if os.path.isfile(path) or os.path.islink(path):
        try:
            return os.path.getsize(path)
        except OSError:
            return 0
    total = 0
    for root, _dirs, files in os.walk(path):
        for file_name in files:
            file_path = os.path.join(root, file_name)
            try:
                total += os.path.getsize(file_path)
            except OSError:
                pass
    return total

def format_bytes(size):
    value = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if value < 1024 or unit == 'GB':
            if unit == 'B':
                return f"{int(value)}{unit}"
            return f"{value:.2f}{unit}"
        value /= 1024
    return f"{value:.2f}GB"

def clear_libc_tool_cache():
    removed = []
    skipped = []
    total_size = 0
    for target in libc_tool_cache_targets():
        if not os.path.exists(target):
            skipped.append(target)
            continue
        size = path_size(target)
        try:
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            else:
                os.unlink(target)
        except OSError as e:
            log.warning(f"清理缓存失败: {stderr_path(target)} ({e})")
            continue
        total_size += size
        removed.append((target, size))
    return {
        'removed': removed,
        'skipped': skipped,
        'bytes': total_size,
    }

def download_timeout_seconds():
    raw_value = os.environ.get('LIBC_TOOL_DOWNLOAD_TIMEOUT', '').strip()
    if raw_value:
        try:
            value = int(raw_value)
        except ValueError:
            value = 0
        if value > 0:
            return value
    return 120
