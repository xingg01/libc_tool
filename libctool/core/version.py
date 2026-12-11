"""libctool: core / version."""

import re

from ..compat import text
from .elf import normalize_arch_name
from .tables import (
    DEBIAN_CODENAME_MAP,
    DEBIAN_GCC_RELEASE_MAP,
    DEBIAN_GLIBC_MAP,
    MATCH_TYPE_RANK,
)


def version_tuple(v):
    return tuple(map(int, v.split('.')))

def version_sort_key(value):
    if not value or value == 'unknown':
        return ()
    match = re.match(r'(\d+(?:\.\d+)*)', str(value))
    if not match:
        return ()
    return version_tuple(match.group(1))

def safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def extract_glibc_versions(text):
    return sorted(
        set(re.findall(r'GLIBC_([0-9]+(?:\.[0-9]+)+)', text)),
        key=version_tuple
    )

def glibc_versions_compatible(lhs, rhs):
    left = str(lhs or '').strip()
    right = str(rhs or '').strip()
    if not left or not right:
        return True
    return (
        left == right
        or left.startswith(right + '.')
        or right.startswith(left + '.')
    )

def natural_sort_key(value):
    parts = re.findall(r'\d+|[A-Za-z]+|[^A-Za-z\d]+', value)
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in parts
    )

def parse_debian_gcc_release(comment_text):
    debian_versions = []
    for match in re.finditer(r'GCC:\s+\(Debian\s+([0-9]+(?:\.[0-9]+)+)-[^)]*\)\s+([0-9]+(?:\.[0-9]+)+)', comment_text):
        debian_versions.extend(group for group in match.groups() if group)
    for gcc_version in debian_versions:
        release = DEBIAN_GCC_RELEASE_MAP.get(gcc_version)
        if release:
            return release, gcc_version
    for gcc_version in debian_versions:
        gcc_tuple = version_tuple(gcc_version)
        for min_version, release in (
            ("14.2.0", "13"),
            ("12.2.0", "12"),
            ("10.2.0", "11"),
            ("8.3.0", "10"),
            ("6.3.0", "9"),
            ("4.8.0", "8"),
            ("4.4.0", "7"),
        ):
            if gcc_tuple >= version_tuple(min_version):
                return release, gcc_version
    return None, None

def add_debian_release_hints(versions, release, gcc_version=None):
    if not release:
        return
    versions.add(f"debian_{release}" + (f" (inferred from GCC {gcc_version})" if gcc_version else ""))
    glibc_version = DEBIAN_GLIBC_MAP.get(release)
    if glibc_version:
        versions.add(f"likely_glibc_{glibc_version}")

def normalize_ubuntu_release_hint(release):
    release = str(release or '').strip()
    if not release:
        return None
    aliases = {
        "26.04": "26.04",
        "25.10": "25.10",
        "25.04": "25.04",
        "24.10": "24.10",
        "24.04.2": "24.04",
        "24.04": "24.04",
        "23.10": "23.10",
        "23.04": "23.04",
        "22.10": "22.10",
        "22.04.5": "22.04",
        "22.04.4": "22.04",
        "22.04.3": "22.04",
        "22.04": "22.04",
        "22.04-HWE": "22.04",
        "21.10": "21.10",
        "21.04": "21.04",
        "20.10": "20.10",
        "20.04.5": "20.04",
        "20.04.4": "20.04",
        "20.04.3": "20.04",
        "20.04": "20.04",
        "19.10": "19.10",
        "19.04": "19.04",
        "18.04.5": "18.04",
        "18.04.4": "18.04",
        "18.04.3": "18.04",
        "18.04": "18.04",
        "18.04-HWE": "18.04",
        "17.10": "17.10",
        "17.04": "17.04",
        "16.04.5": "16.04",
        "16.04.4": "16.04",
        "16.04": "16.04",
        "16.04-old": "16.04",
        "15.10": "15.10",
        "15.04": "15.04",
        "14.04.5": "14.04",
        "14.04.4": "14.04",
        "14.04": "14.04",
    }
    if release in aliases:
        return aliases[release]
    match = re.match(r'^([0-9]{2}\.[0-9]{2})', release)
    if match:
        return match.group(1)
    return release

def normalize_debian_release(release):
    if not release:
        return None
    return DEBIAN_CODENAME_MAP.get(str(release).strip().lower())

def extract_release_tag(name):
    match = re.search(r'_(\d+\.\d+(?:\.\d+)?)-([^_]+)', name)
    return match.group(2) if match else ""

def extract_numbered_variant(name):
    stem = name[:-3] if name.endswith('.so') else name
    match = re.search(r'_(\d+)$', stem)
    return int(match.group(1)) if match else 0

def primary_variant_score(name):
    return 1 if extract_numbered_variant(name) == 0 else 0

def preferred_arch_package_score(name, target_arch):
    target_arch = normalize_arch_name(target_arch)
    if target_arch == 'unknown':
        return 0
    stem = name[:-3] if name.endswith('.so') else name
    if re.match(rf'^libc6_\d.*_{re.escape(target_arch)}(?:_\d+)?$', stem):
        return 3
    if re.match(rf'^libc6-{re.escape(target_arch)}_\d.*_', stem):
        return 2
    if stem.endswith(f'_{target_arch}') or re.search(rf'_{re.escape(target_arch)}_\d+$', stem):
        return 1
    return 0

def preferred_distro_package_score(name, info, target_ubuntu=None, target_debian=None):
    text_value = f"{name} {info}".lower()
    has_ubuntu = 'ubuntu' in text_value
    has_debian = 'debian' in text_value or '+deb' in text_value

    if target_ubuntu:
        if has_ubuntu:
            return 2
        if has_debian:
            return -2
    if target_debian:
        debian_codename = normalize_debian_release(target_debian)
        debian_version_tag = f"+deb{target_debian}".lower()
        if debian_version_tag in text_value:
            return 4
        if debian_codename and debian_codename in text_value:
            return 4
        if has_debian:
            return 2
        if has_ubuntu:
            return -2
    return 0

def libc_candidate_sort_key(match, target_arch='unknown'):
    name = match.get('name', '')
    return (
        safe_int(match.get('score')),
        match_type_rank(match),
        safe_int(match.get('evidence_count'), 1),
        safe_int(match.get('arch_score'), preferred_arch_package_score(name, target_arch)),
        safe_int(match.get('version_match_rank')),
        safe_int(match.get('distro_score')),
        safe_int(match.get('matched_symbol_count')),
        safe_int(match.get('symbol_count')),
        version_sort_key(match.get('glibc_ver')),
        natural_sort_key(extract_release_tag(name)),
        primary_variant_score(name),
    )

def merge_reason(existing_reason, new_reason):
    merged = []
    seen = set()
    for reason in (existing_reason, new_reason):
        for part in str(reason or '').split(', '):
            part = part.strip()
            if not part or part in seen:
                continue
            merged.append(part)
            seen.add(part)
    return ', '.join(merged)

def merge_match_types(existing, incoming):
    merged = []
    seen = set()
    for match_type in match_types_for(existing) + match_types_for(incoming):
        if match_type in seen:
            continue
        merged.append(match_type)
        seen.add(match_type)
    return merged

def merge_duplicate_matches(matches):
    by_path = {}
    for match in matches:
        path = match.get('path')
        if not path:
            continue
        current = by_path.get(path)
        if current is None:
            current = dict(match)
            current['match_types'] = match_types_for(match)
            current['evidence_count'] = len(current['match_types']) or 1
            by_path[path] = current
            continue

        current['reason'] = merge_reason(current.get('reason'), match.get('reason'))
        current['match_types'] = merge_match_types(current, match)
        current['evidence_count'] = len(current['match_types']) or 1

        if safe_int(match.get('score')) > safe_int(current.get('score')):
            current['score'] = match.get('score')
        if match_type_rank(match) > match_type_rank(current):
            current['match_type'] = match.get('match_type')

        for key in (
            'symbol_count',
            'matched_symbol_count',
            'version_match_rank',
            'distro_score',
            'arch_score',
        ):
            current[key] = max(safe_int(current.get(key)), safe_int(match.get(key)))

        for key in ('glibc_ver', 'arch', 'info', 'name'):
            if not current.get(key) or current.get(key) == 'unknown':
                current[key] = match.get(key, current.get(key))

    return list(by_path.values())

def deduplicate_candidates(matches):
    grouped = {}
    for match in matches:
        family = normalize_candidate_family(match.get('name', ''))
        grouped.setdefault(family, []).append(match)

    deduped = []
    for group in grouped.values():
        best = group[0]
        if len(group) > 1:
            best = dict(best)
            best['variants'] = len(group)
            best['reason'] = best.get('reason', '')
            if best['reason']:
                best['reason'] += f", grouped_variants_{len(group)}"
            else:
                best['reason'] = f"grouped_variants_{len(group)}"
        deduped.append(best)
    return deduped

def truncate_candidates(matches, candidate_limit):
    if candidate_limit is None or candidate_limit <= 0:
        return list(matches)
    return list(matches[:candidate_limit])

def normalize_candidate_family(name):
    stem = name[:-3] if name.endswith('.so') else name
    stem = re.sub(r'_2$', '', stem)
    return stem

def match_types_for(match):
    match_types = match.get('match_types')
    if isinstance(match_types, list):
        return [item for item in match_types if item]
    match_type = match.get('match_type')
    return [match_type] if match_type else []

def match_type_rank(match):
    ranks = [MATCH_TYPE_RANK.get(match_type, 0) for match_type in match_types_for(match)]
    return max(ranks, default=0)

def symbol_count(entry):
    return len(entry.get('symbol_suffixes', {}))
