"""libctool: core / elf."""

import hashlib
import os
import re
import subprocess

from ..compat import (
    ELF,
    context,
    log,
)
from .proc import (
    cached_file_analysis,
    inspect_elf_fast,
    readelf_env,
)


def is_elf_file(file_path):
    try:
        with open(file_path, 'rb') as f:
            magic = f.read(4)
            return magic == b'\x7fELF'
    except OSError:
        return False

def is_libc_family_name(name):
    basename = os.path.basename(name).lower()
    return (
        basename.startswith("libc")
        or basename in {"ld.so", "ld-linux.so.2", "ld-linux-x86-64.so.2"}
        or re.fullmatch(r"ld-\d+(?:\.\d+)*\.so", basename) is not None
    )

def is_shared_object_artifact(name):
    basename = os.path.basename(name)
    return (
        re.search(r"\.so(?:\.[^/]+)*$", basename) is not None
        or basename.startswith("ld-linux")
        or re.fullmatch(r"ld-\d+(?:\.\d+)*\.so", basename) is not None
    )

def elf_has_dynamic_section(elf_path):
    fast_info = inspect_elf_fast(elf_path)
    if fast_info is not None:
        return bool(fast_info.get('has_dynamic'))
    try:
        result = subprocess.run(
            ['readelf', '-d', elf_path],
            capture_output=True,
            text=True,
            timeout=10,
            env=readelf_env(),
        )
    except Exception:
        return False
    output = (result.stdout or '') + (result.stderr or '')
    return result.returncode == 0 and 'There is no dynamic section' not in output

def elf_has_debug_symbols(elf_path):
    fast_info = inspect_elf_fast(elf_path)
    if fast_info is not None:
        return bool(fast_info.get('has_debug'))
    try:
        result = subprocess.run(
            ['readelf', '-S', elf_path],
            capture_output=True,
            text=True,
            timeout=10,
            env=readelf_env(),
        )
    except Exception:
        return False
    if result.returncode != 0:
        return False
    return any(name in result.stdout for name in ('.debug_info', '.symtab'))

def sha1_of_file(file_path):
    h = hashlib.sha1()
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()

def sha256_of_file(file_path):
    h = hashlib.sha256()
    with open(file_path, 'rb') as f:
        for chunk in iter(lambda: f.read(8192), b''):
            h.update(chunk)
    return h.hexdigest()

def sha256_of_path(path):
    if os.path.islink(path):
        return hashlib.sha256(os.readlink(path).encode()).hexdigest()
    return sha256_of_file(path)

def get_elf_arch(elf_path):
    _build_id, arch = inspect_elf_metadata(elf_path)
    return arch

def build_id_from_elf(elf_path):
    build_id, _arch = inspect_elf_metadata(elf_path)
    return build_id

def should_try_build_id_match(elf_path):
    return is_libc_family_name(elf_path)

def get_program_interpreter(elf_path):
    if not elf_path or not os.path.exists(elf_path) or not is_elf_file(elf_path):
        return None
    try:
        result = subprocess.run(
            ['readelf', '-l', elf_path],
            capture_output=True,
            text=True,
            check=False,
            env=readelf_env(),
        )
    except Exception:
        return None
    output = (result.stdout or '') + (result.stderr or '')
    match = re.search(r'Requesting program interpreter:\s*([^\]]+)', output)
    if not match:
        return None
    return match.group(1).strip()

def get_dynamic_search_paths(elf_path):
    result = {
        'rpath': None,
        'runpath': None,
        'effective': None,
    }
    if not elf_path or not os.path.exists(elf_path) or not is_elf_file(elf_path):
        return result
    try:
        proc = subprocess.run(
            ['readelf', '-d', elf_path],
            capture_output=True,
            text=True,
            check=False,
            env=readelf_env(),
        )
    except Exception:
        return result
    output = (proc.stdout or '') + (proc.stderr or '')
    runpath_match = re.search(r'\(RUNPATH\).*Library runpath: \[(.*?)\]', output)
    rpath_match = re.search(r'\(RPATH\).*Library rpath: \[(.*?)\]', output)
    if rpath_match:
        result['rpath'] = rpath_match.group(1)
    if runpath_match:
        result['runpath'] = runpath_match.group(1)
    result['effective'] = result['runpath'] or result['rpath']
    return result

def is_same_elf_build_id(left_path, right_path):
    if not left_path or not right_path:
        return False
    if not os.path.exists(left_path) or not os.path.exists(right_path):
        return False
    if not is_elf_file(left_path) or not is_elf_file(right_path):
        return False
    left_build_id, _left_arch = inspect_elf_metadata(left_path)
    right_build_id, _right_arch = inspect_elf_metadata(right_path)
    return bool(left_build_id and right_build_id and left_build_id == right_build_id)

def inspect_elf_metadata(elf_path):
    build_id = None
    arch = "unknown"
    fast_info = inspect_elf_fast(elf_path)
    if fast_info is not None:
        build_id = fast_info.get('build_id')
        arch = normalize_arch_name(fast_info.get('arch', 'unknown'))
        if arch != "unknown":
            return build_id, arch
    try:
        output = cached_file_analysis(elf_path).get('readelf_hn', '')
        match = re.search(r'Build ID:\s*([a-f0-9]+)', output)
        build_id = match.group(1).lower() if match else None
        arch = parse_arch_from_readelf_output(output)
    except Exception as e:
        log.debug(f"readelf 元数据解析失败: {e}")

    if arch != "unknown":
        return build_id, arch

    if ELF is None:
        return build_id, arch

    try:
        with context.local(log_level='error'):
            elf = ELF(elf_path, checksec=False)
        arch = normalize_arch_name(elf.arch)
    except Exception as e:
        log.debug(f"pwnlib ELF 解析失败: {e}")
    return build_id, arch

def parse_arch_from_readelf_output(output):
    class_match = re.search(r'Class:\s+(ELF32|ELF64)', output)
    machine_match = re.search(r'Machine:\s+(.+)', output)
    elf_class = class_match.group(1) if class_match else ""
    machine = machine_match.group(1).strip().lower() if machine_match else ""
    if "advanced micro devices x86-64" in machine or "x86-64" in machine:
        if elf_class == "ELF32":
            return "x32"
        return "amd64"
    if "intel 80386" in machine or "i386" in machine or "i686" in machine:
        return 'i386'
    if "aarch64" in machine:
        return "aarch64"
    if "arm" in machine:
        return "arm"
    return "unknown"

def normalize_arch_name(arch):
    if arch in ('i386', 'i686'):
        return 'i386'
    if arch in ('amd64', 'x86_64'):
        return 'amd64'
    return arch or 'unknown'

def normalize_deb_arch_name(arch):
    arch = normalize_arch_name(arch)
    if arch == 'aarch64':
        return 'arm64'
    return arch

def parse_filename_id(filename):
    base = filename.replace('.so', '')
    version = None
    arch = None

    ver_match = re.search(r'_(\d+\.\d+(?:\.\d+)?)', base)
    if ver_match:
        version = ver_match.group(1)

    for arch_name in ['amd64', 'i386', 'x32', 'arm', 'aarch64', 'armhf', 'armel']:
        if base.endswith(arch_name) or base.endswith(arch_name + '_2'):
            arch = arch_name
            break

    return version, arch

def find_libc_files_in_tree(root_dir):
    candidates = []
    for root, _dirs, files in os.walk(root_dir):
        for file_name in sorted(files):
            if file_name == 'libc.so.6' or re.fullmatch(r'libc-\d+(?:\.\d+)*\.so', file_name):
                candidate = os.path.join(root, file_name)
                if os.path.isfile(candidate):
                    candidates.append(candidate)
    return candidates

def find_debug_files_in_tree(root_dir):
    candidates = []
    for root, _dirs, files in os.walk(root_dir):
        for file_name in sorted(files):
            candidate = os.path.join(root, file_name)
            if not os.path.isfile(candidate):
                continue
            if file_name.endswith('.debug') or is_elf_file(candidate):
                candidates.append(candidate)
    return candidates

def runtime_tree_fingerprint(root_dir):
    root_dir = os.path.abspath(root_dir)
    digest = hashlib.sha256()
    if not os.path.isdir(root_dir):
        return None
    for current_root, dirs, files in os.walk(root_dir, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not os.path.islink(os.path.join(current_root, name)))
        for file_name in sorted(files):
            file_path = os.path.join(current_root, file_name)
            relative = os.path.relpath(file_path, root_dir).replace(os.sep, '/')
            digest.update(relative.encode())
            digest.update(b'\0')
            if os.path.isfile(file_path) or os.path.islink(file_path):
                digest.update(sha256_of_path(file_path).encode())
            else:
                digest.update(b'<non-regular>')
            digest.update(b'\0')
    return digest.hexdigest()

def find_unstripped_libc_in_dir(target_dir):
    for libc_file in sorted(find_libc_files_in_tree(target_dir)):
        if elf_has_debug_symbols(libc_file):
            return libc_file
    return None

def find_libc_debug_symbol_file_in_dir(target_dir):
    for libc_file in sorted(find_libc_files_in_tree(target_dir)):
        debug_file = libc_file + '.debug'
        if os.path.exists(debug_file) and elf_has_debug_symbols(debug_file):
            return debug_file
    return None

def files_share_identity(path_a, path_b):
    if not path_a or not path_b:
        return False
    try:
        return os.path.samefile(path_a, path_b)
    except OSError:
        return os.path.abspath(path_a) == os.path.abspath(path_b)
