"""libctool: core / proc."""

import glob
import importlib.util
import json
import os
import shutil
import subprocess
import threading

from ..compat import log
from .paths import (
    ELF_FAST_INFO_CACHE,
    FILE_ANALYSIS_CACHE,
    PROJECT_ROOT,
)


def call_with_timeout(func, timeout, *args, **kwargs):
    """Run func in a daemon thread; abandon it if it blocks past timeout.

    Blocking network calls (libcdb downloads) have no usable timeout of their
    own, so a stuck socket would otherwise hang the whole command.
    """
    outcome = {}

    def runner():
        try:
            outcome['value'] = func(*args, **kwargs)
        except BaseException as e:  # re-raised in the caller
            outcome['error'] = e

    worker = threading.Thread(target=runner, daemon=True)
    worker.start()
    worker.join(timeout)
    if worker.is_alive():
        raise TimeoutError(f"{getattr(func, '__name__', 'operation')} timed out after {timeout}s")
    if 'error' in outcome:
        raise outcome['error']
    return outcome.get('value')

def readelf_env():
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    return env

def run_rust_core(args, input_text, timeout=10):
    core_path = find_rust_core_binary()
    if not core_path:
        return None
    try:
        result = subprocess.run(
            [core_path] + list(args),
            input=input_text or '',
            capture_output=True,
            text=True,
            timeout=timeout,
            env=readelf_env(),
        )
    except Exception as e:
        log.debug(f"原生 core 执行失败: {e}")
        return None
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        log.debug(f"原生 core 返回失败: {detail}")
        return None
    return result.stdout

def find_rust_core_binary():
    candidates = []
    env_path = os.environ.get("LIBC_TOOL_CORE")
    if env_path:
        candidates.append(env_path)
    # This file lives at <repo>/libctool/core/proc.py, so climb three levels to
    # the repository root; PROJECT_ROOT already does exactly that.
    candidates.extend([
        os.path.join(PROJECT_ROOT, 'libc_tool_core'),
        # mcpp output (current build system)
        os.path.join(PROJECT_ROOT, 'cpp', 'target', 'release', 'libc_tool_core'),
        os.path.join(os.getcwd(), 'cpp', 'target', 'release', 'libc_tool_core'),
    ])
    # mcpp uses a <target>-<hash> directory; glob keeps this stable across
    # toolchain changes without hardcoding the hash.
    for pattern in (
        os.path.join(PROJECT_ROOT, 'cpp', 'target', '*', '*', 'bin', 'libc_tool_core'),
        os.path.join(os.getcwd(), 'cpp', 'target', '*', '*', 'bin', 'libc_tool_core'),
    ):
        # mcpp writes dev and release into sibling hash directories whose names
        # say nothing about the profile, and a dev build is ~60x slower here.
        # result.json states the profile, so rank on that rather than guessing.
        matches = glob.glob(pattern)
        matches.sort(key=_mcpp_release_first)
        candidates.extend(matches)
    path_candidate = shutil.which('libc_tool_core')
    if path_candidate:
        candidates.append(path_candidate)
    for candidate in candidates:
        if candidate and os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _mcpp_release_first(core_path):
    """Sort key for mcpp build directories: release before dev/unknown."""
    build_dir = os.path.dirname(os.path.dirname(os.path.dirname(core_path)))
    profile = ''
    try:
        with open(os.path.join(build_dir, 'result.json'), 'r', encoding='utf-8') as handle:
            profile = str((json.load(handle).get('data') or {})
                          .get('configuration', {}).get('profile', ''))
    except (OSError, ValueError, AttributeError):
        profile = ''
    return (0 if profile == 'release' else 1, core_path)


def inspect_elf_fast(elf_path):
    abs_path = os.path.abspath(elf_path)
    try:
        stat_result = os.stat(abs_path)
    except OSError:
        return None
    cache_key = (abs_path, stat_result.st_mtime_ns, stat_result.st_size)
    cached = ELF_FAST_INFO_CACHE.get(cache_key)
    if cached is not None:
        return cached
    core_output = run_rust_core(['inspect-elf', abs_path], '', timeout=5)
    if core_output is None:
        return None
    try:
        info = json.loads(core_output)
    except json.JSONDecodeError as e:
        log.debug(f"原生 core ELF JSON 解析失败: {e}")
        return None
    if not isinstance(info, dict):
        return None
    info.setdefault('build_id', None)
    info.setdefault('arch', 'unknown')
    info.setdefault('has_dynamic', False)
    info.setdefault('has_debug', False)
    info.setdefault('needed', [])
    ELF_FAST_INFO_CACHE[cache_key] = info
    return info

def module_check(name):
    try:
        spec = importlib.util.find_spec(name)
    except Exception:
        spec = None
    if spec is None:
        return False, None
    return True, spec.origin

def command_check(name):
    path = shutil.which(name)
    return bool(path), path

def require_command(name, feature=None):
    ok, path = command_check(name)
    if ok:
        return path
    feature_text = f" for {feature}" if feature else ""
    raise RuntimeError(f"missing required command{feature_text}: {name}")


def cached_file_analysis(file_path):
    abs_path = os.path.abspath(file_path)
    try:
        stat_result = os.stat(abs_path)
    except OSError:
        return {
            'strings': '',
            'objdump_t': '',
            'comment': '',
            'readelf_hn': '',
            'readelf_version': '',
        }
    cache_key = (abs_path, stat_result.st_mtime_ns, stat_result.st_size)
    cached = FILE_ANALYSIS_CACHE.get(cache_key)
    if cached is not None:
        return cached

    analysis = {
        'strings': '',
        'objdump_t': '',
        'comment': '',
        'readelf_hn': '',
        'readelf_version': '',
    }
    commands = (
        ('strings', ['strings', abs_path], None, 20),
        ('objdump_t', ['objdump', '-T', abs_path], None, 15),
        ('comment', ['readelf', '-p', '.comment', abs_path], readelf_env(), 10),
        ('readelf_hn', ['readelf', '-h', '-n', abs_path], readelf_env(), 10),
        ('readelf_version', ['readelf', '--version-info', abs_path], readelf_env(), 10),
    )
    for field, command, env, timeout in commands:
        try:
            analysis[field] = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                env=env,
            ).stdout
        except Exception:
            analysis[field] = ''
    FILE_ANALYSIS_CACHE[cache_key] = analysis
    return analysis
