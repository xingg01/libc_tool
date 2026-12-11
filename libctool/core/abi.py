"""libctool: core / abi."""

import os
import re

from .elf import (
    elf_has_dynamic_section,
    is_elf_file,
)
from .proc import (
    cached_file_analysis,
    run_rust_core,
)
from .runtime import get_directory_entry_names
from .soname import get_requested_shared_libraries
from .tables import (
    ABI_VERSION_PREFIXES_BY_SONAME,
    ABI_VERSION_TOKEN_RE,
    GLIBC_RUNTIME_PREFIXES,
)


def abi_version_prefixes_for_soname(soname):
    return ABI_VERSION_PREFIXES_BY_SONAME.get(soname, ())

def abi_version_sort_key(token):
    prefix, _sep, version = str(token).partition('_')
    parts = []
    for part in re.findall(r'\d+|[A-Za-z]+|[^A-Za-z\d]+', version):
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return prefix, tuple(parts)

def extract_abi_version_tokens(text_value, prefixes=None):
    prefixes = tuple(prefixes or ())
    core_output = run_rust_core(['extract-abi-tokens'] + list(prefixes), text_value or '')
    if core_output is not None:
        return {line.strip() for line in core_output.splitlines() if line.strip()}
    tokens = set(ABI_VERSION_TOKEN_RE.findall(text_value or ''))
    if prefixes:
        tokens = {token for token in tokens if token.startswith(prefixes)}
    return tokens

def parse_version_needs_by_file(readelf_version_output):
    needs = {}
    current_file = None
    for line in (readelf_version_output or '').splitlines():
        file_match = re.search(r'\bFile:\s+(\S+)', line)
        if file_match:
            current_file = file_match.group(1)
            needs.setdefault(current_file, set())
        if not current_file:
            continue
        for token in extract_abi_version_tokens(line):
            needs.setdefault(current_file, set()).add(token)
    return needs

def get_required_abi_versions_by_soname(elf_path):
    if not elf_path or not os.path.exists(elf_path):
        return {}
    analysis = cached_file_analysis(elf_path)
    needs_by_file = parse_version_needs_by_file(analysis.get('readelf_version', ''))
    result = {}
    fallback_text = "\n".join((
        analysis.get('readelf_version', ''),
        analysis.get('objdump_t', ''),
    ))
    for soname, prefixes in ABI_VERSION_PREFIXES_BY_SONAME.items():
        required = set()
        for needed_file, tokens in needs_by_file.items():
            if needed_file == soname:
                required.update(token for token in tokens if token.startswith(prefixes))
        if not required:
            required.update(extract_abi_version_tokens(fallback_text, prefixes=prefixes))
        if required:
            result[soname] = required
    return result

def get_required_abi_versions_for_soname(elf_path, soname):
    prefixes = abi_version_prefixes_for_soname(soname)
    if not prefixes:
        return set()
    return set(get_required_abi_versions_by_soname(elf_path).get(soname, set()))

def get_provided_abi_versions(library_path, soname=None):
    prefixes = abi_version_prefixes_for_soname(soname) if soname else None
    if not library_path or not os.path.exists(library_path):
        return set()
    analysis = cached_file_analysis(library_path)
    text_value = "\n".join((
        analysis.get('readelf_version', ''),
        analysis.get('strings', ''),
        analysis.get('objdump_t', ''),
    ))
    return extract_abi_version_tokens(text_value, prefixes=prefixes)

def get_required_versions_from_needed_file(elf_path, needed_file, prefixes=None):
    if not elf_path or not os.path.exists(elf_path):
        return set()
    needs_by_file = parse_version_needs_by_file(
        cached_file_analysis(elf_path).get('readelf_version', '')
    )
    return extract_abi_version_tokens(
        "\n".join(sorted(needs_by_file.get(needed_file, set()))),
        prefixes=prefixes,
    )

def get_required_libc_runtime_versions(library_path):
    return get_required_versions_from_needed_file(
        library_path,
        'libc.so.6',
        prefixes=GLIBC_RUNTIME_PREFIXES,
    )

def get_provided_libc_runtime_versions(libc_path):
    if not libc_path or not os.path.exists(libc_path):
        return set()
    analysis = cached_file_analysis(libc_path)
    provided = set()
    provided.update(extract_abi_version_tokens(
        analysis.get('strings', ''),
        prefixes=GLIBC_RUNTIME_PREFIXES,
    ))
    provided.update(extract_abi_version_tokens(
        analysis.get('readelf_version', ''),
        prefixes=GLIBC_RUNTIME_PREFIXES,
    ))
    provided.update(extract_abi_version_tokens(
        analysis.get('objdump_t', ''),
        prefixes=GLIBC_RUNTIME_PREFIXES,
    ))
    return provided

def check_library_libc_runtime_compatibility(library_path, runtime_libc_path):
    if not library_path or not os.path.exists(library_path):
        return {
            'ok': False,
            'reason': 'missing',
            'required': set(),
            'provided': set(),
            'missing': set(),
        }
    if not runtime_libc_path or not os.path.exists(runtime_libc_path):
        return {
            'ok': False,
            'reason': 'runtime_libc_missing',
            'required': set(),
            'provided': set(),
            'missing': set(),
        }
    required = get_required_libc_runtime_versions(library_path)
    if not required:
        return {
            'ok': True,
            'reason': 'no_runtime_version_requirement',
            'required': required,
            'provided': set(),
            'missing': set(),
        }
    provided = get_provided_libc_runtime_versions(runtime_libc_path)
    missing = required - provided
    return {
        'ok': not missing,
        'reason': 'ok' if not missing else 'missing_runtime_versions',
        'required': required,
        'provided': provided,
        'missing': missing,
    }

def summarize_abi_versions(tokens, limit=4):
    ordered = sorted(tokens or (), key=abi_version_sort_key)
    if not ordered:
        return '-'
    if len(ordered) <= limit:
        return ', '.join(ordered)
    head = ', '.join(ordered[:limit])
    return f"{head}, ... ({len(ordered)} 个)"

def find_library_artifact(root_dir, soname, require_dynamic=False):
    if not root_dir or not soname or not os.path.isdir(root_dir):
        return None
    candidates = []
    for root, dirs, files in os.walk(root_dir):
        dirs[:] = [name for name in dirs if not name.startswith('.libc_tool_docker_')]
        for file_name in sorted(files):
            if file_name == soname:
                priority = 0
            elif file_name.startswith(soname + '.'):
                priority = 1
            else:
                continue
            candidate = os.path.join(root, file_name)
            if not os.path.isfile(candidate):
                continue
            if require_dynamic and is_elf_file(candidate) and not elf_has_dynamic_section(candidate):
                continue
            candidates.append((priority, len(file_name), candidate))
    if not candidates:
        return None
    candidates.sort()
    return candidates[0][2]

def check_library_abi_satisfaction(library_path, soname, required_versions=None):
    required = set(required_versions or ())
    if not library_path or not os.path.exists(library_path):
        return {
            'ok': False,
            'reason': 'missing',
            'required': required,
            'provided': set(),
            'missing': required,
        }
    if is_elf_file(library_path) and not elf_has_dynamic_section(library_path):
        return {
            'ok': False,
            'reason': 'no_dynamic_section',
            'required': required,
            'provided': set(),
            'missing': required,
        }
    if not required:
        return {
            'ok': True,
            'reason': 'no_version_requirement',
            'required': required,
            'provided': set(),
            'missing': set(),
        }
    provided = get_provided_abi_versions(library_path, soname=soname)
    missing = required - provided
    return {
        'ok': not missing,
        'reason': 'ok' if not missing else 'missing_versions',
        'required': required,
        'provided': provided,
        'missing': missing,
    }

def library_satisfies_abi_requirements(library_path, soname, elf_path=None, required_versions=None):
    if required_versions is None:
        required_versions = get_required_abi_versions_for_soname(elf_path, soname)
    return check_library_abi_satisfaction(library_path, soname, required_versions=required_versions)

def library_satisfies_runtime_libc(library_path, runtime_libc_path):
    return check_library_libc_runtime_compatibility(library_path, runtime_libc_path)

def get_missing_needed_libraries(elf_path, target_dir, extra_needed=None):
    missing = []
    present_names = get_directory_entry_names(target_dir)
    required_versions_by_soname = get_required_abi_versions_by_soname(elf_path)
    runtime_libc_path = find_library_artifact(target_dir, 'libc.so.6', require_dynamic=True)
    for soname in get_requested_shared_libraries(elf_path, extra_needed=extra_needed):
        if soname == 'libc.so.6':
            continue
        if soname in present_names:
            library_path = find_library_artifact(target_dir, soname)
            status = library_satisfies_abi_requirements(
                library_path,
                soname,
                required_versions=required_versions_by_soname.get(soname, set()),
            )
            if status['ok']:
                runtime_status = library_satisfies_runtime_libc(library_path, runtime_libc_path)
                if runtime_status['ok']:
                    continue
            missing.append(soname)
            continue
        missing.append(soname)
    return missing

def describe_library_abi_status(status):
    reason = status.get('reason')
    if reason == 'missing':
        return '未找到目标库文件'
    if reason == 'no_dynamic_section':
        return '目标库没有 dynamic section'
    if reason == 'missing_versions':
        return f"缺少版本: {summarize_abi_versions(status.get('missing', set()))}"
    if reason == 'runtime_libc_missing':
        return '目标运行时 libc 不存在'
    if reason == 'missing_runtime_versions':
        return f"依赖的 libc 版本不存在: {summarize_abi_versions(status.get('missing', set()))}"
    return reason or '未知原因'
