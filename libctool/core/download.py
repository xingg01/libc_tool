"""libctool: core / download."""

import hashlib
import os
import re

from ..compat import (
    libcdb,
    log,
)
from .abi import (
    describe_library_abi_status,
    find_library_artifact,
    get_missing_needed_libraries,
    get_required_abi_versions_by_soname,
    library_satisfies_abi_requirements,
    library_satisfies_runtime_libc,
    summarize_abi_versions,
)
from .cache import (
    download_timeout_seconds,
    ensure_pwntools_cache_dir,
)
from .distro import (
    format_download_context,
    get_debian_glibc_package_version,
    get_ubuntu_glibc_package_version,
    infer_debian_release_from_libc,
    infer_download_context_from_candidate,
    infer_download_context_from_libc,
    infer_ubuntu_release_from_libc,
)
from .elf import (
    elf_has_dynamic_section,
    find_libc_debug_symbol_file_in_dir,
    find_unstripped_libc_in_dir,
    is_shared_object_artifact,
)
from .output import (
    die,
    stderr_hash,
    stderr_name,
    stderr_number,
    stderr_path,
    stderr_style,
    stderr_version,
)
from .proc import (
    cached_file_analysis,
    call_with_timeout,
)
from .repo import (
    find_libc_source_package_url,
    find_local_libc_database_url,
    find_matching_debian_libc_package_url,
    find_matching_ubuntu_libc_package_url,
    find_repository_package_url,
    iter_repository_package_urls,
    normalize_repository_package_url,
    remember_package_metadata,
)
from .runtime import (
    copy_runtime_libc,
    extract_glibc_source_tree,
    copy_shared_object_artifacts,
    download_and_extract_deb_package,
    download_and_extract_libc_package_with_debug,
    fetch_debug_package_for_libc_package,
    try_unstrip_libc_tree,
    unstrip_libc_tree_with_debug_package,
)
from .soname import (
    guess_package_names_from_soname_with_hints,
    normalize_package_name_list,
    normalize_soname_list,
)


def download_matching_libc_package(libc_path, distro):
    if distro == 'ubuntu':
        package_url = find_matching_ubuntu_libc_package_url(libc_path)
        release = infer_ubuntu_release_from_libc(libc_path)
    else:
        package_url = find_matching_debian_libc_package_url(libc_path)
        release = infer_debian_release_from_libc(libc_path)
    if not package_url:
        return None
    cache_key = hashlib.sha256(f'libc:{package_url}'.encode()).hexdigest()[:16]
    extracted_dir = download_and_extract_libc_package_with_debug(
        package_url,
        cache_key,
        distro=distro,
        release=release,
    )
    if not extracted_dir:
        return None
    try_unstrip_libc_tree(extracted_dir)
    return extracted_dir

def download_local_libc_database_package(libc_path):
    package_url = find_local_libc_database_url(libc_path)
    if not package_url:
        return None
    cache_key = hashlib.sha256(f'local-url:{package_url}'.encode()).hexdigest()[:16]
    distro = 'debian' if '+deb' in package_url else ('ubuntu' if 'ubuntu' in package_url else None)
    extracted_dir = download_and_extract_libc_package_with_debug(
        package_url,
        cache_key,
        distro=distro,
        release=infer_debian_release_from_libc(libc_path) if distro == 'debian' else infer_ubuntu_release_from_libc(libc_path),
    )
    if not extracted_dir:
        return None
    try_unstrip_libc_tree(extracted_dir)
    log.success(f'已通过本地 libc-database URL 下载 libc: {stderr_path(extracted_dir)}')
    return extracted_dir

def try_unstrip_cached_libc_dir_from_local_url(libc_path, libc_dir):
    if find_unstripped_libc_in_dir(libc_dir):
        return libc_dir
    package_url = find_local_libc_database_url(libc_path)
    if not package_url:
        return None
    distro = 'debian' if '+deb' in package_url else ('ubuntu' if 'ubuntu' in package_url else None)
    cache_key = hashlib.sha256(f'cached-local-url:{package_url}'.encode()).hexdigest()[:16]
    log.info(f"缓存 libc 未带符号，尝试通过本地 URL 补 debug 包: {stderr_path(package_url)}")
    debug_url, debug_dir = fetch_debug_package_for_libc_package(
        package_url,
        cache_key,
        distro=distro,
        release=infer_debian_release_from_libc(libc_path) if distro == 'debian' else infer_ubuntu_release_from_libc(libc_path),
    )
    if debug_dir and unstrip_libc_tree_with_debug_package(libc_dir, debug_dir):
        return libc_dir
    if debug_url:
        log.warning(f"缓存 libc debug 合并失败: {stderr_path(debug_url)}")

    refreshed_dir = download_and_extract_libc_package_with_debug(
        package_url,
        cache_key,
        distro=distro,
        release=infer_debian_release_from_libc(libc_path) if distro == 'debian' else infer_ubuntu_release_from_libc(libc_path),
    )
    if refreshed_dir and find_unstripped_libc_in_dir(refreshed_dir):
        return refreshed_dir
    return None

def download_matching_deb_libc_package(libc_path):
    extracted_dir = download_local_libc_database_package(libc_path)
    if extracted_dir:
        return extracted_dir

    candidates = []
    if get_ubuntu_glibc_package_version(libc_path):
        candidates.append(('Ubuntu', 'ubuntu'))
    if get_debian_glibc_package_version(libc_path):
        candidates.append(('Debian', 'debian'))
    if not candidates:
        candidates = [('Ubuntu', 'ubuntu'), ('Debian', 'debian')]

    for distro, distro_key in candidates:
        extracted_dir = download_matching_libc_package(libc_path, distro_key)
        if extracted_dir:
            log.success(f'已通过 {distro} 仓库索引回退下载 libc: {stderr_path(extracted_dir)}')
            return extracted_dir
    if not find_local_libc_database_url(libc_path):
        log.warning("无法通过本地 URL 或 Ubuntu/Debian 仓库索引回退下载 libc")
    return None

def download_candidate_libc_package(candidate):
    if not candidate:
        return None
    package_url = normalize_repository_package_url(candidate.get('package_url'))
    if not package_url:
        return None
    remember_package_metadata(package_url, candidate)
    cache_key = hashlib.sha256(f'candidate:{package_url}'.encode()).hexdigest()[:16]
    distro = candidate.get('package_distro')
    release = candidate.get('package_release')
    extracted_dir = download_and_extract_libc_package_with_debug(
        package_url,
        cache_key,
        distro=distro,
        release=release,
    )
    if not extracted_dir:
        return None
    try_unstrip_libc_tree(extracted_dir)
    log.success(f'已通过索引元数据下载 libc: {stderr_path(extracted_dir)}')
    return extracted_dir

def download_extra_packages(download_context, target_dir, extra_packages=None):
    packages = normalize_package_name_list(extra_packages)
    if not packages or not download_context:
        return []
    distro, release, arch = download_context

    copied = []
    log.info(
        f"检查额外包: 目标 {stderr_version(format_download_context(distro, release, arch))}, "
        f"指定 {stderr_number(len(packages))} 个"
    )
    for package_name in packages:
        package_url = find_repository_package_url([package_name], distro, release, arch)
        if not package_url:
            log.warning(f"未找到额外包 {stderr_name(package_name)}")
            continue
        cache_key = hashlib.sha256(f'pkg:{package_url}'.encode()).hexdigest()[:16]
        extracted_dir = download_and_extract_deb_package(package_url, cache_key)
        if not extracted_dir:
            continue
        copied_now = copy_shared_object_artifacts(extracted_dir, target_dir, require_dynamic=True)
        if copied_now:
            copied.extend(copied_now)
            copied_targets = ", ".join(stderr_path(path) for path in copied_now)
            log.success(f"拉取额外包 {stderr_name(package_name)} 来自 {stderr_path(package_url)} -> {copied_targets}")
        else:
            log.info(f"额外包 {stderr_name(package_name)} 未新增共享库文件")
    return copied

def download_missing_dependencies(download_context, elf_path, target_dir, missing=None, extra_needed=None, package_hints=None):
    if not elf_path and not extra_needed:
        return []
    missing = list(missing if missing is not None else get_missing_needed_libraries(elf_path, target_dir, extra_needed=extra_needed))
    if not missing or not download_context:
        return []
    distro, release, arch = download_context

    copied = []
    log.info(
        f"检查额外依赖: 目标 {stderr_version(format_download_context(distro, release, arch))}, "
        f"缺失 {stderr_number(len(missing))} 个"
    )
    required_versions_by_soname = get_required_abi_versions_by_soname(elf_path)
    runtime_libc_path = find_library_artifact(target_dir, 'libc.so.6', require_dynamic=True)
    for soname in missing:
        package_names = guess_package_names_from_soname_with_hints(soname, package_hints=package_hints)
        if not package_names:
            log.warning(f"无法推断 {stderr_name(soname)} 对应的 Debian/Ubuntu 包")
            continue
        required_versions = required_versions_by_soname.get(soname, set())
        if required_versions:
            log.info(
                f"{stderr_name(soname)} 需要 ABI 版本: "
                f"{stderr_version(summarize_abi_versions(required_versions))}"
            )

        attempted = False
        satisfied = False
        for package_url in iter_repository_package_urls(package_names, distro, release, arch):
            attempted = True
            cache_key = hashlib.sha256(package_url.encode()).hexdigest()[:16]
            extracted_dir = download_and_extract_deb_package(package_url, cache_key)
            if not extracted_dir:
                continue
            candidate_lib = find_library_artifact(extracted_dir, soname, require_dynamic=True)
            status = library_satisfies_abi_requirements(
                candidate_lib,
                soname,
                required_versions=required_versions,
            )
            if not status['ok']:
                log.info(
                    f"跳过 {stderr_name(soname)} 候选包 {stderr_path(package_url)}: "
                    f"{describe_library_abi_status(status)}"
                )
                continue
            runtime_status = library_satisfies_runtime_libc(candidate_lib, runtime_libc_path)
            if not runtime_status['ok']:
                log.info(
                    f"跳过 {stderr_name(soname)} 候选包 {stderr_path(package_url)}: "
                    f"{describe_library_abi_status(runtime_status)}"
                )
                continue
            copied_now = copy_shared_object_artifacts(
                extracted_dir,
                target_dir,
                wanted_names={soname},
                overwrite=True,
                require_dynamic=True,
            )
            if copied_now:
                copied.extend(copied_now)
                copied_targets = ", ".join(stderr_path(path) for path in copied_now)
                log.success(f"补全依赖 {stderr_name(soname)} 来自 {stderr_path(package_url)} -> {copied_targets}")
            else:
                log.warning(f"已下载 {stderr_name(soname)} 对应包，但未复制目标库文件")
            satisfied = True
            break
        if not attempted:
            log.warning(f"未找到 {stderr_name(soname)} 的 Debian/Ubuntu 包（候选: {', '.join(package_names)}）")
        elif not satisfied:
            log.warning(f"未找到满足版本要求的 {stderr_name(soname)} 包（候选: {', '.join(package_names)}）")
    return copied

def download_and_setup_libc(libc_path, elf_path=None, target_dir=None, extra_needed=None, package_hints=None, extra_packages=None, libc_candidate=None):
    ensure_pwntools_cache_dir()
    libc_dir = None
    primary_error = None
    local_libc_available = bool(libc_path and os.path.exists(libc_path))
    if local_libc_available:
        timeout = download_timeout_seconds()
        log.info(
            f"开始下载运行库: {stderr_name(os.path.basename(libc_path))}"
            f"（libc.rip/仓库，超时 {stderr_number(timeout)}s）"
        )
        try:
            libc_dir = call_with_timeout(
                libcdb.download_libraries,
                timeout,
                libc_path,
            )
        except TimeoutError:
            primary_error = f"下载超过 {timeout}s 未完成"
            log.warning(f'主下载链路超时，准备回退到 Ubuntu/Debian 仓库索引: {primary_error}')
        except Exception as e:
            primary_error = e
            log.warning(f'主下载链路失败，准备回退到 Ubuntu/Debian 仓库索引: {e}')
    if libc_dir is None or not os.path.exists(libc_dir):
        fallback_dir = None
        if libc_candidate:
            fallback_dir = download_candidate_libc_package(libc_candidate)
        if not fallback_dir and local_libc_available:
            fallback_dir = download_matching_deb_libc_package(libc_path)
        if fallback_dir:
            libc_dir = fallback_dir
        else:
            if primary_error is not None:
                log.failure(f'libc 库下载失败: {primary_error}')
            else:
                if libc_candidate and libc_candidate.get('package_url'):
                    log.failure('libc 库下载失败，请检查网络、仓库镜像或索引元数据有效性')
                else:
                    log.failure('libc 库下载失败，请检查网络、仓库镜像或 libc 文件有效性')
            return None
    libc_dir = libc_dir.decode() if isinstance(libc_dir, bytes) else libc_dir
    if local_libc_available and not find_unstripped_libc_in_dir(libc_dir):
        unstripped_dir = try_unstrip_cached_libc_dir_from_local_url(libc_path, libc_dir)
        if unstripped_dir:
            libc_dir = unstripped_dir
    target_dir = os.path.abspath(target_dir or (os.getcwd() + '/libc_dir'))
    os.makedirs(target_dir, exist_ok=True)
    has_artifacts = False
    for root, _dirs, files in os.walk(libc_dir):
        if any(is_shared_object_artifact(name) for name in files):
            has_artifacts = True
            break
    if not has_artifacts:
        log.failure('下载的 libc 目录为空')
        return None
    copied_files = copy_shared_object_artifacts(
        libc_dir,
        target_dir,
        overwrite=bool(find_unstripped_libc_in_dir(libc_dir)),
        require_dynamic=True,
    )
    if local_libc_available:
        copied_files.extend(copy_runtime_libc(libc_path, target_dir, overwrite=False))
    log.info(f"libc 下载目录 : {stderr_path(libc_dir)}")
    log.info(f"libc 输出目录 : {stderr_path(target_dir)}")
    if copied_files:
        log.info(f"本次新增文件 : {stderr_number(len(copied_files))} 个")
    else:
        log.info("目标目录已存在下载的 libc 文件，本次没有新增复制")
    runtime_libc = os.path.join(target_dir, 'libc.so.6')
    if not os.path.exists(runtime_libc) or not elf_has_dynamic_section(runtime_libc):
        log.failure(f"运行时 libc 不可加载: {stderr_path(runtime_libc)}")
        return None
    unstripped_libc = find_unstripped_libc_in_dir(target_dir)
    debug_symbol_file = find_libc_debug_symbol_file_in_dir(target_dir)
    if unstripped_libc:
        log.success(f"未 strip libc : {stderr_path(unstripped_libc)}")
    elif debug_symbol_file:
        log.success(f"libc debug 符号 : {stderr_path(debug_symbol_file)}")
    else:
        log.warning("未能获得带符号的 libc；普通 libc6 包通常是 stripped，需要可用的 libc6-dbg/libc6-dbgsym 或 debuginfod")
    download_context = infer_download_context_from_candidate(libc_candidate)
    if not download_context and libc_path:
        download_context = infer_download_context_from_libc(libc_path)
    extra_package_copied = []
    if extra_packages:
        log.info(
            "手动追加包 : " +
            ", ".join(stderr_name(name) for name in normalize_package_name_list(extra_packages))
        )
        extra_package_copied = download_extra_packages(
            download_context,
            target_dir,
            extra_packages=extra_packages,
        )
    if elf_path or extra_needed:
        if elf_path:
            log.info(f"目标 ELF : {stderr_path(elf_path)}")
        if extra_needed:
            log.info(
                "手动追加依赖 : " +
                ", ".join(stderr_name(name) for name in normalize_soname_list(extra_needed))
            )
        missing_before = get_missing_needed_libraries(elf_path, target_dir, extra_needed=extra_needed)
        if missing_before:
            log.info(
                "额外依赖缺失 : " +
                ", ".join(stderr_name(name) for name in missing_before)
            )
        else:
            log.info("额外依赖检查 : 目标目录中已存在所需库")
        missing_after_packages = get_missing_needed_libraries(elf_path, target_dir, extra_needed=extra_needed)
        extra_copied = download_missing_dependencies(
            download_context,
            elf_path,
            target_dir,
            missing=missing_after_packages,
            extra_needed=extra_needed,
            package_hints=package_hints,
        )
        still_missing = get_missing_needed_libraries(elf_path, target_dir, extra_needed=extra_needed)
        if still_missing:
            log.warning(
                "额外依赖仍缺失: " +
                ", ".join(stderr_name(name) for name in still_missing)
            )
        elif missing_before:
            if extra_copied:
                log.success(f"额外依赖已补全: {stderr_path(target_dir)}")
            else:
                log.success(f"额外依赖已就绪: {stderr_path(target_dir)}")
        else:
            log.success(f"额外依赖已存在: {stderr_path(target_dir)}")
    elif extra_package_copied:
        log.success(f"额外包已补充: {stderr_path(target_dir)}")

    with open(libc_path, 'rb') as f:
        log.info(f"源 libc sha256 : {stderr_hash(hashlib.sha256(f.read()).hexdigest())}")
    src_strings = cached_file_analysis(libc_path).get('strings', '')
    for line in src_strings.splitlines():
        if 'GNU C Library' in line:
            log.info(f"源 libc string : {stderr_style(line.strip(), 'yellow')}")
            break

    libc_files = []
    for root, dirs, filenames in os.walk(target_dir):
        for fname in filenames:
            fpath = os.path.join(root, fname)
            if fname == 'libc.so.6' or re.search(r'libc-\d+\.\d+\.so$', fname):
                libc_files.append(fpath)

    for fpath in sorted(libc_files):
        with open(fpath, 'rb') as f:
            log.info(
                f"匹配 libc sha256 ({stderr_name(os.path.basename(fpath))}) : "
                f"{stderr_hash(hashlib.sha256(f.read()).hexdigest())}"
            )
        matched_strings = cached_file_analysis(fpath).get('strings', '')
        for line in matched_strings.splitlines():
            if 'GNU C Library' in line:
                log.info(
                    f"匹配 libc string ({stderr_name(os.path.basename(fpath))}) : "
                    f"{stderr_style(line.strip(), 'yellow')}"
                )
                break

    return target_dir


def download_libc_source(libc_path, dest_dir, force=False):
    """Fetch the glibc-source package matching ``libc_path`` and unpack the
    source tree into ``dest_dir``.

    Returns ``dest_dir`` on success, ``None`` on failure.  Kept opt-in: the
    source tarball is ~22 MB and the unpacked tree ~300 MB.
    """
    dest_dir = os.path.abspath(dest_dir)
    if os.path.isdir(dest_dir) and os.listdir(dest_dir) and not force:
        log.info(f"源码目录已存在，跳过下载: {stderr_path(dest_dir)}")
        return dest_dir

    package_url = find_libc_source_package_url(libc_path)
    if not package_url:
        return None
    log.info(f"glibc 源码包: {stderr_path(package_url)}")

    cache_key = hashlib.sha256(f'source:{package_url}'.encode()).hexdigest()[:16]
    extracted_dir = download_and_extract_deb_package(package_url, cache_key)
    if not extracted_dir:
        log.failure(f"glibc 源码包下载失败: {stderr_path(package_url)}")
        return None

    try:
        if force and os.path.isdir(dest_dir):
            import shutil
            shutil.rmtree(dest_dir)
        extract_glibc_source_tree(extracted_dir, dest_dir, emit=log.info)
    except Exception as e:
        log.failure(f"glibc 源码解包失败: {e}")
        return None
    log.success(f"glibc 源码已就绪: {stderr_path(dest_dir)}")
    return dest_dir


def gdb_source_commands(source_dir, substitute_from=None):
    """The GDB commands that make ``source_dir`` usable for source debugging.

    Printed for the user and consumed by the generated debug.gdb, so both stay
    in sync from one definition.
    """
    source_dir = os.path.abspath(source_dir)
    commands = [f'directory {source_dir}']
    if substitute_from:
        commands.append(f'set substitute-path {substitute_from} {source_dir}')
    return commands


def resolve_source_dir(
    target_elf,
    libc_path=None,
    runtime_dir=None,
    source_dir=None,
    enable_download=False,
    force=False,
):
    """Resolve a glibc source tree for source-level debugging.

    ``source_dir`` given      -> use it as-is (must exist)
    ``enable_download``       -> fetch the matching glibc-source package into
                                 ``source_dir`` or ``<elf dir>/glibc-src``
    neither                   -> return None (feature off)

    Returns the source root, or None when the feature is off or unavailable.
    """
    if not enable_download and not source_dir:
        return None
    if source_dir:
        resolved = os.path.abspath(source_dir)
        if not os.path.isdir(resolved):
            die(f"源码目录不存在: {stderr_path(resolved)}")
        log.info(f"使用已有 glibc 源码目录: {stderr_path(resolved)}")
        return resolved

    base = os.path.dirname(os.path.abspath(target_elf)) if target_elf else os.getcwd()
    destination = os.path.join(base, 'glibc-src')
    candidate = libc_path
    if not candidate and runtime_dir:
        candidate = os.path.join(runtime_dir, 'libc.so.6')
    if not candidate or not os.path.isfile(candidate):
        die(f"下载源码需要可用的 libc: {stderr_path(candidate or '<none>')}")
    return download_libc_source(candidate, destination, force=force)
