"""libctool: docker / template."""

import os

from ..core.abi import find_library_artifact
from ..core.distro import (
    infer_debian_release_from_libc,
    infer_ubuntu_release_from_libc,
)
from ..core.paths import (
    DOCKER_TEMPLATE_ROOT,
    LOCAL_DOCKER_TEMPLATE_ROOT,
)
from ..core.version import normalize_debian_release
from ..ui.args import safe_name_fragment


def docker_template_root():
    local_root = os.path.abspath(LOCAL_DOCKER_TEMPLATE_ROOT)
    if os.path.isdir(local_root):
        return local_root
    return os.path.abspath(DOCKER_TEMPLATE_ROOT)

def docker_template_deploy_dir(template_name):
    return os.path.join(docker_template_root(), template_name, 'deploy')

def resolve_docker_template(template_name):
    deploy_dir = docker_template_deploy_dir(template_name)
    if not os.path.isdir(deploy_dir):
        raise RuntimeError(f"Docker 模板不存在: {deploy_dir}")
    return deploy_dir

def docker_template_profile(template_name):
    deploy_dir = resolve_docker_template(template_name)
    name = str(template_name or '').strip()
    lowered = name.lower()
    if 'xinetd' in lowered:
        launcher = 'xinetd'
    elif 'ynetd' in lowered:
        launcher = 'ynetd'
    elif 'nsjail' in lowered:
        launcher = 'nsjail'
    elif lowered == 'red.pwn.jail':
        launcher = 'red-jail'
    else:
        launcher = 'socat'
    profile = {
        'name': name,
        'deploy_dir': deploy_dir,
        'launcher': launcher,
        'base_family': 'alpine' if lowered.startswith('alpine+') else 'debian',
        'chroot': '+chroot' in lowered,
        'privileged': launcher == 'nsjail',
        'assets': {},
    }
    for asset_name in ('ctf.xinetd', 'nsjail.cfg', 'start.sh'):
        asset_path = os.path.join(deploy_dir, asset_name)
        if os.path.isfile(asset_path):
            profile['assets'][asset_name] = asset_path
    for binary_name in ('xinetd', 'ynetd'):
        asset_path = os.path.join(deploy_dir, 'bin', binary_name)
        if os.path.isfile(asset_path):
            profile['assets'][binary_name] = asset_path
    if launcher == 'ynetd' and 'ynetd' not in profile['assets']:
        raise RuntimeError(f"模板缺少 ynetd 运行文件: {os.path.join(deploy_dir, 'bin', 'ynetd')}")
    if launcher == 'nsjail' and 'nsjail.cfg' not in profile['assets']:
        raise RuntimeError(f"模板缺少 nsjail.cfg: {deploy_dir}")
    return profile

def default_docker_deploy_dir(elf_path):
    elf_dir = os.path.dirname(os.path.abspath(elf_path))
    elf_name = safe_name_fragment(os.path.basename(elf_path))
    return os.path.join(elf_dir, f'.libc_tool_docker_{elf_name}')

def docker_base_image_for_runtime(runtime_dir, libc_candidate=None, override=None):
    if override:
        return override
    runtime_libc = find_library_artifact(runtime_dir, 'libc.so.6', require_dynamic=True)
    runtime_ubuntu_release = None
    if runtime_libc:
        runtime_ubuntu_release = infer_ubuntu_release_from_libc(runtime_libc)
    if libc_candidate:
        distro = libc_candidate.get('package_distro')
        release = libc_candidate.get('package_release')
        if distro == 'ubuntu' and release:
            return f'ubuntu:{release}'
        if runtime_ubuntu_release:
            return f'ubuntu:{runtime_ubuntu_release}'
        if distro == 'debian':
            codename = normalize_debian_release(release)
            if codename and codename not in {'sid', 'testing'}:
                return f'debian:{codename}'
            return 'debian:stable'
    if runtime_libc:
        if runtime_ubuntu_release:
            return f'ubuntu:{runtime_ubuntu_release}'
        debian_release = normalize_debian_release(infer_debian_release_from_libc(runtime_libc))
        if debian_release and debian_release not in {'sid', 'testing'}:
            return f'debian:{debian_release}'
    return 'ubuntu:20.04'
