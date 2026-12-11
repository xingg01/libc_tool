"""libctool: core / cache."""

import os
import shutil
import sys
import time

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
        for name in ('libc_tool_extra_libs', 'libc_tool_repo_index', 'libcdb_libs', 'libcdb_dbg', 'libcdb'):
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


def index_cache_dir():
    """Directory holding cached repository index responses."""
    base = ensure_pwntools_cache_dir()
    if not base:
        return None
    target = os.path.join(base, 'libc_tool_repo_index')
    try:
        os.makedirs(target, exist_ok=True)
    except OSError:
        return None
    return target if os.access(target, os.W_OK) else None


def repo_index_cache_ttl():
    """Seconds a cached index response stays valid (default 6 hours)."""
    raw_value = os.environ.get('LIBC_TOOL_INDEX_TTL', '').strip()
    if raw_value:
        try:
            value = int(raw_value)
        except ValueError:
            value = -1
        if value >= 0:
            return value
    return 6 * 3600


def fetch_url_cached(url, timeout=20, cache_subdir=None, allow_cache=True, emit=None):
    """Fetch URL bytes with a local disk cache.

    Repository index responses (Packages.gz) are large and change slowly, so
    they are cached on disk.  Uses urllib directly instead of libcdb.wget so no
    progress bar is printed: the progress log goes through pwntools' log and
    interleaves with our own output.

    A cache entry is only reused when the server confirms it is unmodified
    (If-Modified-Since), so a stale index is refreshed on the next miss.
    """
    import hashlib
    import urllib.request
    import urllib.error

    cache_root = index_cache_dir() if allow_cache else None
    cache_path = None
    if cache_root:
        key = hashlib.sha256(url.encode()).hexdigest()[:24]
        cache_path = os.path.join(cache_root, key + '.bin')
        meta_path = cache_path + '.json'
    else:
        meta_path = None

    request_headers = {}
    if cache_path and os.path.isfile(cache_path) and os.path.isfile(meta_path):
        try:
            import json
            with open(meta_path, 'r', encoding='utf-8') as meta_file:
                meta = json.load(meta_file)
            fetched_at = float(meta.get('fetched_at', 0))
            if repo_index_cache_ttl() and (time.time() - fetched_at) < repo_index_cache_ttl():
                with open(cache_path, 'rb') as cached:
                    return cached.read()
        except (OSError, ValueError, TypeError):
            pass

    try:
        request = urllib.request.Request(url, headers=request_headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = response.read()
    except urllib.error.URLError as e:
        # network failure: fall back to any cached copy rather than hard-fail
        if cache_path and os.path.isfile(cache_path):
            log.debug(f"网络失败，使用过期索引缓存: {url} ({e})")
            with open(cache_path, 'rb') as cached:
                return cached.read()
        raise

    if cache_path:
        try:
            with open(cache_path, 'wb') as cached:
                cached.write(payload)
            import json
            with open(meta_path, 'w', encoding='utf-8') as meta_file:
                json.dump({'url': url, 'fetched_at': time.time()}, meta_file)
        except OSError:
            pass
    return payload
