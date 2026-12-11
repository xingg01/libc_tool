"""libctool: core / distro."""

import os
import re

from ..compat import log
from .elf import (
    get_elf_arch,
    normalize_deb_arch_name,
)
from .proc import cached_file_analysis
from .tables import (
    DEBIAN_GLIBC_MAP,
    UBUNTU_GLIBC_MAP,
)
from .version import (
    add_debian_release_hints,
    extract_glibc_versions,
    glibc_versions_compatible,
    normalize_debian_release,
    normalize_ubuntu_release_hint,
    parse_debian_gcc_release,
    version_tuple,
)


def get_glibc_release_from_libc(libc_path):
    """Upstream glibc release of this libc binary, e.g. "2.43".

    Comes from the binary's own version string, so it is independent of which
    distro package shipped it.
    """
    strings_output = cached_file_analysis(libc_path).get('strings', '')
    match = re.search(
        r'GNU C Library[^\n]*?release version (\d+\.\d+)',
        strings_output,
    )
    if match:
        return match.group(1)
    match = re.search(r'glibc (\d+\.\d+)', strings_output)
    if match:
        return match.group(1)
    match = re.search(r'\bGLIBC_(\d+\.\d+)\b', strings_output)
    if match:
        return match.group(1)
    return None


def get_ubuntu_glibc_package_version(libc_path):
    strings_output = cached_file_analysis(libc_path).get('strings', '')
    match = re.search(r"GNU C Library \(Ubuntu E?GLIBC ([^)]+)\)", strings_output)
    if match:
        return match.group(1)
    return None

def get_debian_glibc_package_version(libc_path):
    strings_output = cached_file_analysis(libc_path).get('strings', '')
    match = re.search(r"GNU C Library \(Debian GLIBC ([^)]+)\)", strings_output)
    if match:
        return match.group(1)
    return None

def infer_ubuntu_release_from_libc(libc_path):
    pkg_ver = get_ubuntu_glibc_package_version(libc_path)
    if pkg_ver:
        glibc_ver = pkg_ver.split('-', 1)[0]
        for ubuntu_ver, mapped_glibc in UBUNTU_GLIBC_MAP.items():
            if mapped_glibc == glibc_ver:
                return ubuntu_ver
    versions = get_glibc_version_from_elf(libc_path)
    for ver in versions:
        if ver.startswith('ubuntu_') and 'inferred' not in ver:
            return ver.replace('ubuntu_', '')
    for ver in versions:
        if ver.startswith('likely_glibc_'):
            target_glibc = ver.replace('likely_glibc_', '')
            for ubuntu_ver, mapped_glibc in UBUNTU_GLIBC_MAP.items():
                if mapped_glibc == target_glibc:
                    return ubuntu_ver
    return None

def infer_debian_release_from_libc(libc_path):
    pkg_ver = get_debian_glibc_package_version(libc_path)
    if pkg_ver:
        debian_suffix_match = re.search(r'\+deb(\d+)u\d+', pkg_ver)
        if debian_suffix_match:
            return debian_suffix_match.group(1)
        glibc_ver = pkg_ver.split('-', 1)[0]
        for debian_release, mapped_glibc in DEBIAN_GLIBC_MAP.items():
            if debian_release.isdigit() and mapped_glibc == glibc_ver:
                return debian_release
    versions = get_glibc_version_from_elf(libc_path)
    for ver in versions:
        if ver.startswith('debian_') and 'inferred' not in ver:
            return ver.replace('debian_', '')
    for ver in versions:
        if ver.startswith('likely_glibc_'):
            target_glibc = ver.replace('likely_glibc_', '')
            for debian_release, mapped_glibc in DEBIAN_GLIBC_MAP.items():
                if mapped_glibc == target_glibc:
                    return debian_release
    return None

def distro_from_package_version(package_version):
    text_value = str(package_version or '').lower()
    if 'ubuntu' in text_value:
        return 'ubuntu'
    if '+deb' in text_value:
        return 'debian'
    return None

def release_from_package_version(package_version):
    package_version = str(package_version or '')
    distro = distro_from_package_version(package_version)
    if distro == 'ubuntu':
        glibc_ver = package_version.split('-', 1)[0]
        for ubuntu_ver, mapped_glibc in UBUNTU_GLIBC_MAP.items():
            if mapped_glibc == glibc_ver:
                return ubuntu_ver
        return None
    if distro == 'debian':
        debian_suffix_match = re.search(r'\+deb(\d+)u\d+', package_version)
        if debian_suffix_match:
            return debian_suffix_match.group(1)
        glibc_ver = package_version.split('-', 1)[0]
        for debian_release, mapped_glibc in DEBIAN_GLIBC_MAP.items():
            if debian_release.isdigit() and mapped_glibc == glibc_ver:
                return debian_release
    return None


def extract_target_profile(version_info):
    version_info = set(version_info or ())
    # Two different signals, deliberately kept apart:
    #   likely_glibc_*   -> the runtime the binary was built against (target)
    #   required_glibc_* -> the minimum symbol version it needs (lower bound)
    # The bound must never be used as the target: a binary needing GLIBC_2.38
    # still runs on a 2.43 system and must match that system's libc.
    target_glibc = None
    glibc_source = ''
    for ver in version_info:
        if ver.startswith('likely_glibc_'):
            target_glibc = ver.replace('likely_glibc_', '')
            glibc_source = 'GCC 推断'
            break
    if not target_glibc:
        for ver in version_info:
            if ver.startswith('required_glibc_'):
                target_glibc = ver.replace('required_glibc_', '')
                glibc_source = '符号版本下限'
                break
    if not target_glibc:
        for ver in version_info:
            if ver.startswith('max_glibc_'):
                target_glibc = ver.replace('max_glibc_', '')
                glibc_source = '符号版本下限'
                break

    required_glibc_min = None
    for ver in version_info:
        if ver.startswith('required_glibc_'):
            required_glibc_min = ver.replace('required_glibc_', '')
            break
    if not required_glibc_min:
        for ver in version_info:
            if ver.startswith('max_glibc_'):
                required_glibc_min = ver.replace('max_glibc_', '')
                break

    target_ubuntu = None
    target_ubuntu_source = ''
    for ver in sorted(version_info):
        if ver.startswith('ubuntu_') and 'inferred' not in ver:
            target_ubuntu = ver.replace('ubuntu_', '')
            target_ubuntu_source = 'ELF 字符串'
            break
    if not target_ubuntu:
        for ver in sorted(version_info):
            if ver.startswith('ubuntu_') and 'inferred' in ver:
                match = re.search(r'ubuntu_([0-9.]+)', ver)
                if match:
                    target_ubuntu = match.group(1)
                    infer_match = re.search(r'\(([^)]+)\)', ver)
                    target_ubuntu_source = infer_match.group(1) if infer_match else '推断'
                    break

    target_debian = None
    target_debian_source = ''
    for ver in sorted(version_info):
        if ver.startswith('debian_') and 'inferred' not in ver:
            target_debian = ver.replace('debian_', '')
            target_debian_source = 'ELF 字符串'
            break
    if not target_debian:
        for ver in sorted(version_info):
            if ver.startswith('debian_') and 'inferred' in ver:
                match = re.search(r'debian_([A-Za-z0-9.]+)', ver)
                if match:
                    target_debian = match.group(1)
                    infer_match = re.search(r'\(([^)]+)\)', ver)
                    target_debian_source = infer_match.group(1) if infer_match else '推断'
                    break

    ubuntu_release = normalize_ubuntu_release_hint(target_ubuntu)
    debian_release = normalize_debian_release(target_debian) if target_debian else None
    ubuntu_expected_glibc = UBUNTU_GLIBC_MAP.get(ubuntu_release) if ubuntu_release else None
    debian_expected_glibc = DEBIAN_GLIBC_MAP.get(debian_release) if debian_release else None
    ubuntu_conflict = bool(
        target_ubuntu and target_glibc and ubuntu_expected_glibc
        and not glibc_versions_compatible(target_glibc, ubuntu_expected_glibc)
    )
    debian_conflict = bool(
        target_debian and target_glibc and debian_expected_glibc
        and not glibc_versions_compatible(target_glibc, debian_expected_glibc)
    )

    distro_display = 'unknown'
    distro_source = ''
    distro_warning = ''
    if target_debian:
        distro_display = f"Debian {target_debian}"
        distro_source = target_debian_source
        if debian_conflict:
            distro_warning = (
                f"Debian {target_debian} 预期 GLIBC {debian_expected_glibc}，"
                f"与当前 GLIBC {target_glibc} 不一致，已忽略发行版加权"
            )
    elif target_ubuntu:
        distro_display = f"Ubuntu {target_ubuntu}"
        distro_source = target_ubuntu_source
        if ubuntu_conflict:
            distro_warning = (
                f"Ubuntu {target_ubuntu} 预期 GLIBC {ubuntu_expected_glibc}，"
                f"与当前 GLIBC {target_glibc} 不一致，已忽略发行版加权"
            )

    return {
        'target_glibc': target_glibc,
        'target_glibc_source': glibc_source,
        'required_glibc_min': required_glibc_min,
        'target_ubuntu': target_ubuntu,
        'target_ubuntu_release': ubuntu_release,
        'target_ubuntu_source': target_ubuntu_source,
        'target_ubuntu_expected_glibc': ubuntu_expected_glibc,
        'target_ubuntu_conflict': ubuntu_conflict,
        'target_debian': target_debian,
        'target_debian_release': debian_release,
        'target_debian_source': target_debian_source,
        'target_debian_expected_glibc': debian_expected_glibc,
        'target_debian_conflict': debian_conflict,
        'effective_target_ubuntu': target_ubuntu if target_ubuntu and not ubuntu_conflict else None,
        'effective_target_debian': target_debian if target_debian and not debian_conflict else None,
        'distro_display': distro_display,
        'distro_source': distro_source,
        'distro_warning': distro_warning,
    }

def get_glibc_version_from_elf(elf_path):
    if not os.path.exists(elf_path):
        log.failure(f"文件不存在: {elf_path}")
        return set()
    versions = set()
    analysis = cached_file_analysis(elf_path)
    objdump_output = analysis.get('objdump_t', '')
    try:
        glibc_matches = extract_glibc_versions(objdump_output)
        for v in glibc_matches:
            versions.add(f"glibc_{v}")
        if glibc_matches:
            max_ver = glibc_matches[-1]
            versions.add(f"required_glibc_{max_ver}")
            versions.add(f"max_glibc_{max_ver}")
    except Exception as e:
        log.debug(f"objdump GLIBC 分析失败: {e}")
    try:
        comment_output = analysis.get('comment', '')
        gcc_line = ""
        for line in comment_output.splitlines():
            if 'GCC: (' in line:
                gcc_line = line.strip()
                break
        debian_release, debian_gcc_version = parse_debian_gcc_release(comment_output)
        if debian_release:
            add_debian_release_hints(versions, debian_release, debian_gcc_version)
        if gcc_line:
            gcc_ver_match = re.search(r'(\d+)\.(\d+)\.(\d+)', gcc_line)
            if gcc_ver_match and 'Debian' not in gcc_line:
                major = f"{gcc_ver_match.group(1)}.{gcc_ver_match.group(2)}.{gcc_ver_match.group(3)}"
                gcc_ubuntu_exact = {
                    "15.1.0": "26.04",
                    "15.2.0": "25.10",
                    "14.3.0": "25.04",
                    "14.2.0": "24.10",
                    "13.3.0": "24.04.2",
                    "13.2.0": "24.04",
                    "13.1.0": "23.10",
                    "12.3.0": "23.04",
                    "12.2.0": "22.10",
                    "11.5.0": "22.04.5",
                    "11.4.0": "22.04.4",
                    "11.3.0": "22.04.3",
                    "11.2.0": "22.04",
                    "11.1.0": "21.10",
                    "10.5.0": "22.04-HWE",
                    "10.4.0": "20.04.5",
                    "10.3.0": "21.04",
                    "10.2.0": "20.10",
                    "9.5.0":  "20.04.4",
                    "9.4.0":  "20.04.3",
                    "9.3.0":  "20.04",
                    "8.4.0":  "18.04.5",
                    "8.3.0":  "19.04",
                    "7.5.0":  "18.04.4",
                    "7.4.0":  "18.04.3",
                    "7.3.0":  "18.04",
                    "6.5.0":  "18.04-HWE",
                    "6.4.0":  "17.10",
                    "6.3.0":  "17.04",
                    "5.5.0":  "16.04.5",
                    "5.4.0":  "16.04.4",
                    "5.3.0":  "16.04",
                    "4.9.4":  "16.04-old",
                    "4.9.3":  "15.10",
                    "4.9.2":  "15.04",
                    "4.8.5":  "14.04.5",
                    "4.8.4":  "14.04.4",
                    "4.8.2":  "14.04",
                }
                inferred_ubuntu = gcc_ubuntu_exact.get(major)
                if not inferred_ubuntu:
                    gcc_fallback = [
                        (version_tuple("15.1.0"), "26.04"),
                        (version_tuple("14.3.0"), "25.04"),
                        (version_tuple("14.2.0"), "24.10"),
                        (version_tuple("13.2.0"), "24.04"),
                        (version_tuple("12.3.0"), "23.04"),
                        (version_tuple("12.2.0"), "22.10"),
                        (version_tuple("11.2.0"), "22.04"),
                        (version_tuple("11.1.0"), "21.10"),
                        (version_tuple("10.3.0"), "21.04"),
                        (version_tuple("10.2.0"), "20.10"),
                        (version_tuple("9.3.0"),  "20.04"),
                        (version_tuple("8.3.0"),  "19.04"),
                        (version_tuple("7.3.0"),  "18.04"),
                        (version_tuple("6.3.0"),  "17.04"),
                        (version_tuple("5.3.0"),  "16.04"),
                        (version_tuple("4.9.2"),  "15.04"),
                        (version_tuple("4.8.2"),  "14.04"),
                    ]
                    for ver_tuple_val, ubuntu in gcc_fallback:
                        if version_tuple(major) >= ver_tuple_val:
                            inferred_ubuntu = ubuntu
                            break
                if inferred_ubuntu:
                    versions.add(f"ubuntu_{inferred_ubuntu} (inferred from GCC {major})")
                    lts_ver = normalize_ubuntu_release_hint(inferred_ubuntu)
                    if lts_ver in UBUNTU_GLIBC_MAP:
                        versions.add(f"likely_glibc_{UBUNTU_GLIBC_MAP[lts_ver]}")
    except Exception as e:
        log.debug(f"GCC 版本提取失败: {e}")

    if not versions:
        try:
            strings_output = analysis.get('strings', '')
            debian_release, debian_gcc_version = parse_debian_gcc_release(strings_output)
            if debian_release:
                add_debian_release_hints(versions, debian_release, debian_gcc_version)
            ubuntu_matches = re.findall(r'Ubuntu\s+([0-9]{2}\.[0-9]{2})', strings_output, re.I)
            for v in ubuntu_matches:
                versions.add(f"ubuntu_{v}")
                if v in UBUNTU_GLIBC_MAP:
                    versions.add(f"likely_glibc_{UBUNTU_GLIBC_MAP[v]}")
        except Exception as e:
            log.debug(f"OS 版本分析失败: {e}")
    return versions

def format_download_context(distro, release, arch):
    label = 'Ubuntu' if distro == 'ubuntu' else 'Debian'
    release_text = release or 'auto'
    return f"{label} {release_text}, 架构 {arch}"

def infer_download_context_from_libc(libc_path):
    arch = normalize_deb_arch_name(get_elf_arch(libc_path))
    if arch == 'unknown':
        log.warning("无法识别 libc 架构，跳过额外依赖补全")
        return None
    if get_ubuntu_glibc_package_version(libc_path):
        ubuntu_release = infer_ubuntu_release_from_libc(libc_path)
        return 'ubuntu', ubuntu_release, arch
    if get_debian_glibc_package_version(libc_path):
        debian_release = infer_debian_release_from_libc(libc_path)
        return 'debian', debian_release, arch
    ubuntu_release = infer_ubuntu_release_from_libc(libc_path)
    debian_release = infer_debian_release_from_libc(libc_path)
    if ubuntu_release:
        return 'ubuntu', ubuntu_release, arch
    if debian_release:
        return 'debian', debian_release, arch
    log.warning("无法推断目标 Ubuntu/Debian 版本，跳过额外依赖补全")
    return None

def infer_download_context_from_candidate(candidate):
    if candidate is None:
        return None
    arch = normalize_deb_arch_name(candidate.get('package_arch') or candidate.get('arch'))
    if arch == 'unknown':
        log.warning("无法识别 libc 架构，跳过额外依赖补全")
        return None
    distro = candidate.get('package_distro')
    release = candidate.get('package_release')
    if distro:
        return distro, release, arch
    libc_path = candidate.get('path')
    if libc_path and os.path.exists(libc_path):
        return infer_download_context_from_libc(libc_path)
    log.warning("无法推断目标 Ubuntu/Debian 版本，跳过额外依赖补全")
    return None
