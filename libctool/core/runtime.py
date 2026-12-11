"""libctool: core / runtime."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import urlsplit

from ..compat import (
    BytesIO,
    libcdb,
    log,
)
from .cache import ensure_pwntools_cache_dir, fetch_url_cached
from .elf import (
    elf_has_debug_symbols,
    elf_has_dynamic_section,
    find_debug_files_in_tree,
    find_libc_files_in_tree,
    is_elf_file,
    is_libc_family_name,
    is_same_elf_build_id,
    is_shared_object_artifact,
    parse_filename_id,
)
from .output import stderr_path
from .paths import PACKAGE_CACHE_MARKER
from .proc import readelf_env
from .repo import (
    iter_matching_debug_package_urls,
    normalize_repository_package_url,
    package_metadata_for_url,
)
from .soname import get_needed_shared_libraries


def find_associated_elf_for_libc(libc_path):
    parent_dir = os.path.dirname(os.path.abspath(libc_path))
    if not parent_dir or not os.path.isdir(parent_dir):
        return None
    candidates = []
    for entry in sorted(os.listdir(parent_dir)):
        entry_path = os.path.join(parent_dir, entry)
        if not os.path.isfile(entry_path):
            continue
        if os.path.abspath(entry_path) == os.path.abspath(libc_path):
            continue
        if is_libc_family_name(entry):
            continue
        if not is_elf_file(entry_path):
            continue
        needed = get_needed_shared_libraries(entry_path)
        if 'libc.so.6' in needed:
            candidates.append(entry_path)
    if len(candidates) == 1:
        log.info(f"自动关联 ELF: {stderr_path(candidates[0])}")
        return candidates[0]
    if len(candidates) > 1:
        preferred = [path for path in candidates if os.access(path, os.X_OK)]
        if len(preferred) == 1:
            log.info(f"自动关联 ELF: {stderr_path(preferred[0])}")
            return preferred[0]
        log.warning("同目录存在多个 ELF，跳过额外依赖自动补全")
    return None

def resolve_reference_elf(input_path):
    if not input_path or not os.path.exists(input_path):
        return None
    if is_elf_file(input_path) and not is_libc_family_name(input_path):
        return input_path
    return find_associated_elf_for_libc(input_path)

def resolve_reference_elf_arg(input_path, explicit_elf=None):
    if explicit_elf:
        return os.path.abspath(explicit_elf)
    return resolve_reference_elf(input_path)

def list_default_libc_candidates(search_dir):
    if not search_dir or not os.path.isdir(search_dir):
        return []
    candidates = []
    for entry in sorted(os.listdir(search_dir)):
        entry_path = os.path.join(search_dir, entry)
        if not os.path.isfile(entry_path):
            continue
        if not is_libc_family_name(entry):
            continue
        if not is_elf_file(entry_path):
            continue
        candidates.append(entry_path)
    return candidates

def choose_default_libc_candidate(candidates):
    if not candidates:
        return None

    versioned = [
        path for path in candidates
        if re.fullmatch(r"libc-\d+(?:\.\d+)*\.so", os.path.basename(path)) is not None
    ]
    if len(versioned) == 1:
        return versioned[0]
    if len(versioned) > 1:
        return None

    canonical = [
        path for path in candidates
        if os.path.basename(path) == 'libc.so.6'
    ]
    if len(canonical) == 1:
        return canonical[0]
    if len(canonical) > 1:
        return None

    libc_named = [
        path for path in candidates
        if os.path.basename(path).startswith('libc')
    ]
    if len(libc_named) == 1:
        return libc_named[0]
    if len(candidates) == 1:
        return candidates[0]
    return None

def get_download_target_dir(input_path, reference_elf=None):
    preferred_path = reference_elf or input_path
    if preferred_path:
        base_dir = os.path.dirname(os.path.abspath(preferred_path))
    else:
        base_dir = os.getcwd()
    return os.path.join(base_dir, 'libc_dir')

def get_directory_entry_names(target_dir):
    try:
        return {entry.name for entry in os.scandir(target_dir)}
    except FileNotFoundError:
        return set()
    except NotADirectoryError:
        return set()

def copy_debug_only_artifact(source_file, target_file):
    debug_target = target_file + '.debug'
    if os.path.exists(debug_target):
        return None
    shutil.copy2(source_file, debug_target)
    return debug_target

def copy_shared_object_artifacts(
    source_dir,
    target_dir,
    wanted_names=None,
    overwrite=False,
    require_dynamic=False,
    exclude_paths=None,
):
    os.makedirs(target_dir, exist_ok=True)
    copied = []
    seen = set()
    wanted = set(wanted_names or ())
    excluded = {
        os.path.abspath(path)
        for path in (exclude_paths or ())
        if path
    }
    for root, dirs, files in os.walk(source_dir):
        dirs[:] = [
            name for name in dirs
            if not any(
                os.path.abspath(os.path.join(root, name)) == excluded_path
                or os.path.abspath(os.path.join(root, name)).startswith(excluded_path + os.sep)
                for excluded_path in excluded
            )
        ]
        for file_name in sorted(files):
            if not is_shared_object_artifact(file_name):
                continue
            if wanted and (
                file_name not in wanted
                and not any(file_name.startswith(name + '.') for name in wanted)
            ):
                continue
            source_file = os.path.join(root, file_name)
            if not os.path.isfile(source_file):
                continue
            target_file = os.path.join(target_dir, file_name)
            if target_file in seen:
                continue
            if require_dynamic and is_elf_file(source_file) and not elf_has_dynamic_section(source_file):
                debug_copy = copy_debug_only_artifact(source_file, target_file)
                if debug_copy:
                    copied.append(debug_copy)
                seen.add(target_file)
                continue
            if os.path.exists(target_file) and not overwrite:
                seen.add(target_file)
                continue
            shutil.copy2(source_file, target_file)
            copied.append(target_file)
            seen.add(target_file)
    return copied

def runtime_libc_target_names(libc_path):
    names = ['libc.so.6']
    basename = os.path.basename(libc_path)
    if re.fullmatch(r'libc-\d+(?:\.\d+)*\.so', basename):
        names.append(basename)
    else:
        file_ver, _file_arch = parse_filename_id(basename)
        if file_ver:
            names.append(f'libc-{file_ver}.so')
    return list(dict.fromkeys(names))

def copy_runtime_libc(libc_path, target_dir, overwrite=False):
    if not libc_path or not os.path.exists(libc_path):
        return []
    if not is_elf_file(libc_path) or not elf_has_dynamic_section(libc_path):
        return []
    copied = []
    for name in runtime_libc_target_names(libc_path):
        target_file = os.path.join(target_dir, name)
        if os.path.exists(target_file) and is_elf_file(target_file) and not elf_has_dynamic_section(target_file):
            copy_debug_only_artifact(target_file, target_file)
        elif os.path.exists(target_file) and not overwrite:
            if is_same_elf_build_id(target_file, libc_path) and elf_has_debug_symbols(target_file):
                continue
        shutil.copy2(libc_path, target_file)
        copied.append(target_file)
    return copied

def safe_member_target_path(dest_root, member_name):
    member_name = str(member_name or '')
    if os.path.isabs(member_name):
        raise ValueError(f"archive path is absolute: {member_name}")
    member_path = os.path.abspath(os.path.join(dest_root, member_name))
    if not member_path.startswith(dest_root + os.sep) and member_path != dest_root:
        raise ValueError(f"archive path escapes target dir: {member_name}")
    return member_path

def sanitize_tar_link_member(member, dest_root):
    if not (member.issym() or member.islnk()):
        return member
    link_name = member.linkname or ''
    if not link_name:
        return member

    member_path = safe_member_target_path(dest_root, member.name)
    if os.path.isabs(link_name):
        target_path = safe_member_target_path(dest_root, link_name.lstrip('/'))
    else:
        target_path = os.path.abspath(os.path.join(os.path.dirname(member_path), link_name))
        if not target_path.startswith(dest_root + os.sep) and target_path != dest_root:
            raise ValueError(f"archive link escapes target dir: {member.name} -> {link_name}")

    if member.issym():
        safe_link_name = os.path.relpath(target_path, os.path.dirname(member_path))
    else:
        safe_link_name = os.path.relpath(target_path, dest_root)
    return member.replace(linkname=safe_link_name)

def safe_extract_tar(tar_obj, dest_dir):
    dest_root = os.path.abspath(dest_dir)
    os.makedirs(dest_root, exist_ok=True)
    members = []
    for member in tar_obj.getmembers():
        if member.isdev() or member.isfifo():
            raise ValueError(f"archive contains unsupported special file: {member.name}")
        safe_member_target_path(dest_root, member.name)
        members.append(sanitize_tar_link_member(member, dest_root))
    try:
        # All member and link targets are checked above.  Keep extraction in a
        # tool-owned directory so a package cannot write outside the cache.
        tar_obj.extractall(dest_dir, members=members, filter='fully_trusted')
    except TypeError:
        tar_obj.extractall(dest_dir, members=members)

def extract_all_from_deb_with_system_tools(cache_dir, package_filename, package_data):
    ar_path = shutil.which('ar')
    if not ar_path:
        raise RuntimeError("missing unix_ar and system ar; install unix_ar or binutils")

    package_tmp = None
    unpack_dir = None
    try:
        fd, package_tmp = tempfile.mkstemp(prefix=package_filename + '.', suffix='.deb')
        with os.fdopen(fd, 'wb') as f:
            f.write(package_data)

        if ar_path:
            unpack_dir = tempfile.mkdtemp(prefix='libc-tool-deb-')
            result = subprocess.run(
                [ar_path, 't', package_tmp],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or '').strip()
                raise RuntimeError(f"ar list failed: {detail}")
            members = [line.strip() for line in result.stdout.splitlines() if line.strip()]
            data_name = next((name for name in members if name.startswith('data.tar')), None)
            if not data_name:
                raise ValueError(f"missing data.tar in {package_filename}")
            result = subprocess.run(
                [ar_path, 'x', package_tmp, data_name],
                cwd=unpack_dir,
                capture_output=True,
                text=True,
                timeout=20,
            )
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or '').strip()
                raise RuntimeError(f"ar extract failed: {detail}")
            tar_path = os.path.join(unpack_dir, data_name)
            from io import BytesIO
            tar_stream = open(tar_path, 'rb')
            try:
                if data_name.endswith(('.zst', '.zstd')):
                    try:
                        import zstandard
                    except ImportError as exc:
                        raise RuntimeError(
                            "data.tar.zst requires the Python zstandard package"
                        ) from exc
                    decompressed = BytesIO()
                    zstandard.ZstdDecompressor().copy_stream(tar_stream, decompressed)
                    tar_stream.close()
                    decompressed.seek(0)
                    tar_stream = decompressed
                with tarfile.open(fileobj=tar_stream, mode='r:*') as tar_obj:
                    safe_extract_tar(tar_obj, cache_dir)
            finally:
                tar_stream.close()
            return

        raise RuntimeError("failed to extract deb: system ar did not produce data.tar")
    finally:
        if unpack_dir:
            shutil.rmtree(unpack_dir, ignore_errors=True)
        if package_tmp and os.path.exists(package_tmp):
            try:
                os.unlink(package_tmp)
            except OSError:
                pass

def extract_all_from_deb(cache_dir, package_filename, package_data):
    try:
        import unix_ar
    except ImportError:
        extract_all_from_deb_with_system_tools(cache_dir, package_filename, package_data)
        return
    from io import BytesIO

    ar_file = unix_ar.open(BytesIO(package_data))
    try:
        data_name = next(
            (info.name.decode() for info in ar_file.infolist() if info.name.startswith(b'data.tar')),
            None,
        )
        if not data_name:
            raise ValueError(f"missing data.tar in {package_filename}")
        tar_stream = ar_file.open(data_name)
        if data_name.endswith(('.zst', '.zstd')):
            import zstandard
            decompressed = BytesIO()
            zstandard.ZstdDecompressor().copy_stream(tar_stream, decompressed)
            decompressed.seek(0)
            tar_stream.close()
            tar_stream = decompressed
        with tarfile.open(fileobj=tar_stream, mode='r:*') as tar_obj:
            safe_extract_tar(tar_obj, cache_dir)
    finally:
        ar_file.close()

def download_and_extract_deb_package(package_url, cache_key):
    package_url = normalize_repository_package_url(package_url)
    if not package_url:
        return None
    cache_root = os.path.join(ensure_pwntools_cache_dir(), 'libc_tool_extra_libs')
    cache_dir = os.path.join(cache_root, cache_key)
    metadata = package_metadata_for_url(package_url)
    marker_path = os.path.join(cache_dir, PACKAGE_CACHE_MARKER)
    if os.path.isdir(cache_dir) and os.path.isfile(marker_path):
        try:
            with open(marker_path, 'r', encoding='utf-8') as marker_file:
                marker = json.load(marker_file)
            expected_sha256 = metadata.get('package_sha256')
            expected_size = metadata.get('package_size')
            marker_matches = (
                marker.get('package_url') == package_url
                and (not expected_sha256 or marker.get('package_sha256') == expected_sha256)
                and (expected_size is None or marker.get('package_size') == expected_size)
                and int(marker.get('extracted_files', 0)) > 0
            )
            if marker_matches:
                return cache_dir
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass
    shutil.rmtree(cache_dir, ignore_errors=True)
    os.makedirs(cache_dir, exist_ok=True)
    try:
        # Package bodies are large and already cached as extracted trees;
        # fetch quietly (allow_cache=False) to avoid pwntools' progress bar.
        package_data = fetch_url_cached(package_url, timeout=20, allow_cache=False)
        if not package_data:
            return None
        package_size = len(package_data)
        expected_size = metadata.get('package_size')
        if expected_size is not None and package_size != expected_size:
            raise ValueError(
                f"package size mismatch: expected {expected_size}, got {package_size}"
            )
        package_sha256 = hashlib.sha256(package_data).hexdigest()
        expected_sha256 = metadata.get('package_sha256')
        if expected_sha256 and package_sha256 != expected_sha256:
            raise ValueError(
                f"package SHA256 mismatch: expected {expected_sha256}, got {package_sha256}"
            )
        if not expected_sha256 or expected_size is None:
            log.warning(
                f"包索引未提供完整性元数据，将仅按下载内容校验: {stderr_path(package_url)}"
            )
        package_filename = metadata.get('package_filename') or os.path.basename(
            urlsplit(package_url).path
        )
        extract_all_from_deb(cache_dir, package_filename, package_data)
        extracted_files = sum(
            1 for root, _dirs, files in os.walk(cache_dir)
            for file_name in files
            if file_name != PACKAGE_CACHE_MARKER
        )
        if extracted_files <= 0:
            raise ValueError("package extraction produced no files")
        marker = {
            'schema_version': 1,
            'package_url': package_url,
            'package_size': package_size,
            'package_sha256': package_sha256,
            'extracted_files': extracted_files,
        }
        marker_tmp = marker_path + '.tmp'
        with open(marker_tmp, 'w', encoding='utf-8') as marker_file:
            json.dump(marker, marker_file, sort_keys=True)
        os.replace(marker_tmp, marker_path)
    except Exception as e:
        shutil.rmtree(cache_dir, ignore_errors=True)
        log.warning(f"下载或解压额外依赖失败: {package_url} ({e})")
        return None
    return cache_dir

def eu_unstrip_with_debug(libc_file, debug_file):
    if not shutil.which('eu-unstrip'):
        log.warning('找不到 eu-unstrip，无法合并 debug 符号；请安装 elfutils')
        return False
    tmp_path = None
    try:
        try:
            fd, tmp_path = tempfile.mkstemp(
                prefix=os.path.basename(libc_file) + '.unstrip.',
                suffix='.so',
                dir=os.path.dirname(libc_file),
            )
            os.close(fd)
            result = subprocess.run(
                ['eu-unstrip', '-o', tmp_path, libc_file, debug_file],
                capture_output=True,
                text=True,
                timeout=30,
                env=readelf_env(),
            )
        except Exception as e:
            log.debug(f"eu-unstrip 执行失败: {e}")
            return False
        if result.returncode != 0:
            detail = (result.stderr or result.stdout or '').strip()
            log.debug(f"eu-unstrip 合并失败: {libc_file} + {debug_file} ({detail})")
            return False
        if not elf_has_debug_symbols(tmp_path):
            return False
        shutil.copystat(libc_file, tmp_path)
        os.replace(tmp_path, libc_file)
        tmp_path = None
        return True
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass

def unstrip_libc_tree_with_debug_package(libc_dir, debug_dir):
    for debug_libc in find_libc_files_in_tree(debug_dir):
        if elf_has_debug_symbols(debug_libc):
            for target_libc in find_libc_files_in_tree(libc_dir):
                if os.path.basename(target_libc) == os.path.basename(debug_libc) or os.path.basename(target_libc) == 'libc.so.6':
                    if elf_has_dynamic_section(debug_libc):
                        shutil.copy2(debug_libc, target_libc)
                        log.success(
                            f"debug 包提供完整未 strip libc: {stderr_path(target_libc)} "
                            f"<- {stderr_path(debug_libc)}"
                        )
                        return True
                    if eu_unstrip_with_debug(target_libc, debug_libc):
                        log.success(
                            f"已合并 debug 符号: {stderr_path(target_libc)} "
                            f"<- {stderr_path(debug_libc)}"
                        )
                        return True
                    debug_copy = copy_debug_only_artifact(debug_libc, target_libc)
                    if debug_copy:
                        log.info(f"debug-only libc 已另存: {stderr_path(debug_copy)}")
    debug_files = find_debug_files_in_tree(debug_dir)
    if not debug_files:
        log.warning("debug 包中未找到可用 debug 文件")
        return False
    for libc_file in find_libc_files_in_tree(libc_dir):
        if elf_has_debug_symbols(libc_file):
            return True
        for debug_file in debug_files:
            if eu_unstrip_with_debug(libc_file, debug_file):
                log.success(
                    f"已合并 debug 符号: {stderr_path(libc_file)} "
                    f"<- {stderr_path(debug_file)}"
                )
                return True
    return False

def fetch_debug_package_for_libc_package(package_url, cache_key, distro=None, release=None):
    attempted_url = None
    attempted_urls = []
    for debug_url in iter_matching_debug_package_urls(package_url, distro=distro, release=release):
        attempted_url = debug_url
        attempted_urls.append(debug_url)
        log.info(f"尝试下载 debug 包: {stderr_path(debug_url)}")
        debug_cache_key = hashlib.sha256(f'debug:{debug_url}'.encode()).hexdigest()[:16]
        debug_dir = download_and_extract_deb_package(debug_url, f'{cache_key}-dbg-{debug_cache_key}')
        if debug_dir:
            return debug_url, debug_dir
    if attempted_urls:
        log.warning(
            "debug 包候选均失败: " +
            ", ".join(stderr_path(url) for url in attempted_urls)
        )
    return attempted_url, None

def download_and_extract_libc_package_with_debug(package_url, cache_key, distro=None, release=None):
    extracted_dir = download_and_extract_deb_package(package_url, cache_key)
    if not extracted_dir:
        return None
    if any(elf_has_debug_symbols(path) for path in find_libc_files_in_tree(extracted_dir)):
        return extracted_dir
    debug_url, debug_dir = fetch_debug_package_for_libc_package(
        package_url,
        cache_key,
        distro=distro,
        release=release,
    )
    if debug_dir and unstrip_libc_tree_with_debug_package(extracted_dir, debug_dir):
        return extracted_dir
    if debug_url:
        log.warning(f"已下载 libc 包，但未能获取或合并未 strip 符号: {stderr_path(debug_url)}")
    else:
        log.warning("已下载 libc 包，但未找到对应 debug 包")
    return extracted_dir

def try_unstrip_libc_tree(libc_dir):
    if not libcdb or not hasattr(libcdb, 'unstrip_libc'):
        return None
    for candidate in find_libc_files_in_tree(libc_dir):
        if not elf_has_dynamic_section(candidate):
            continue
        backup_path = candidate + '.runtime.bak'
        try:
            shutil.copy2(candidate, backup_path)
            if libcdb.unstrip_libc(candidate):
                if elf_has_dynamic_section(candidate):
                    if elf_has_debug_symbols(candidate):
                        return candidate
                else:
                    copy_debug_only_artifact(candidate, candidate)
                    shutil.copy2(backup_path, candidate)
        except Exception as e:
            log.debug(f"libc unstrip 失败: {candidate} ({e})")
            if os.path.exists(backup_path):
                try:
                    shutil.copy2(backup_path, candidate)
                except OSError:
                    pass
        finally:
            if os.path.exists(backup_path):
                try:
                    os.unlink(backup_path)
                except OSError:
                    pass
    return None


def extract_glibc_source_tree(source_deb_dir, dest_dir, emit=None):
    """Extract ``usr/src/glibc/glibc-<x.y>.tar.xz`` from an extracted
    glibc-source package and unpack it into ``dest_dir``.

    Only ``usr/src/glibc`` is kept: the package also carries documentation that
    would otherwise be copied into deployment bundles.  The inner tarball root
    (``glibc-2.43``) is stripped so ``dest_dir`` is the source root that GDB's
    ``directory`` command should point at.
    """
    glibc_source_dir = os.path.join(source_deb_dir, 'usr', 'src', 'glibc')
    if not os.path.isdir(glibc_source_dir):
        raise RuntimeError(f"源码包中缺少 usr/src/glibc: {source_deb_dir}")
    tarballs = sorted(
        name for name in os.listdir(glibc_source_dir)
        if name.startswith('glibc-') and name.endswith('.tar.xz')
    )
    if not tarballs:
        raise RuntimeError(f"源码包中没有 glibc 源码 tar.xz: {glibc_source_dir}")
    tarball = os.path.join(glibc_source_dir, tarballs[0])

    if emit:
        emit(f"解包 glibc 源码: {os.path.basename(tarball)}")

    os.makedirs(dest_dir, exist_ok=True)
    with tarfile.open(tarball, mode='r:xz') as tar_obj:
        members = tar_obj.getmembers()
        # strip the leading `glibc-<ver>/` component so dest_dir is the root
        strip_prefix = None
        for member in members:
            first = member.name.split('/', 1)[0]
            if first:
                strip_prefix = first
                break
        if not strip_prefix:
            raise RuntimeError(f"源码 tar 结构异常: {tarball}")
        rewritten = []
        for member in members:
            parts = member.name.split('/', 1)
            if len(parts) == 1:
                continue  # the root dir itself
            member.name = parts[1]
            if member.issym() or member.islnk():
                link_parts = (member.linkname or '').split('/', 1)
                if len(link_parts) > 1:
                    member.linkname = link_parts[1]
            rewritten.append(member)
        safe_extract_tar_rewritten(tar_obj, dest_dir, rewritten)
    return dest_dir


def safe_extract_tar_rewritten(tar_obj, dest_dir, members):
    """safe_extract_tar for members whose names were already rewritten."""
    dest_root = os.path.abspath(dest_dir)
    os.makedirs(dest_root, exist_ok=True)
    checked = []
    for member in members:
        if member.isdev() or member.isfifo():
            raise ValueError(f"archive contains unsupported special file: {member.name}")
        safe_member_target_path(dest_root, member.name)
        checked.append(sanitize_tar_link_member(member, dest_root))
    try:
        tar_obj.extractall(dest_dir, members=checked, filter='fully_trusted')
    except TypeError:
        tar_obj.extractall(dest_dir, members=checked)
