"""libctool: docker / cli."""

import json
import os
import shutil
import subprocess

from ..core.paths import (
    DOCKER_MANAGED_CONTAINER_PREFIX,
    DOCKER_MANAGED_LABEL,
    normalize_portable_relpath,
)
from .bundle import remove_docker_deploy_dir
from .labels import (
    is_managed_docker_image_name,
    normalize_docker_image_display_name,
)
from .select import build_grouped_image_target
from ..ui.args import shell_join_args


def docker_compose_program():
    docker_path = shutil.which('docker')
    if docker_path:
        try:
            result = subprocess.run(
                [docker_path, 'compose', 'version'],
                capture_output=True,
                text=True,
                check=False,
                timeout=10,
            )
        except Exception:
            result = None
        if result is not None and result.returncode == 0:
            return [docker_path, 'compose']
    docker_compose_path = shutil.which('docker-compose')
    if docker_compose_path:
        return [docker_compose_path]
    raise RuntimeError("未找到 docker compose 或 docker-compose")

def docker_program():
    docker_path = shutil.which('docker')
    if docker_path:
        return docker_path
    raise RuntimeError("未找到 docker")

def run_docker_cli(command, cwd=None, timeout=30):
    try:
        result = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
    except Exception as e:
        raise RuntimeError(f"{shell_join_args(command)} 执行失败: {e}") from e
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or '').strip()
        if detail:
            raise RuntimeError(
                f"{shell_join_args(command)} 失败 (exit={result.returncode}): {detail}"
            )
        raise RuntimeError(f"{shell_join_args(command)} 失败 (exit={result.returncode})")
    return result.stdout


def docker_deploy_dir_from_labels(labels):
    labels = labels or {}
    working_dir = labels.get('com.docker.compose.project.working_dir')
    if working_dir:
        return os.path.abspath(working_dir)
    config_files = labels.get('com.docker.compose.project.config_files')
    if config_files:
        first = config_files.split(',', 1)[0].strip()
        if first:
            return os.path.dirname(os.path.abspath(first))
    deploy_dir = labels.get('libc_tool.deploy_dir')
    if deploy_dir:
        return os.path.abspath(deploy_dir)
    return None

def docker_label_path(labels, deploy_dir, rel_key, legacy_key):
    labels = labels or {}
    rel_value = normalize_portable_relpath(labels.get(rel_key) or '')
    if rel_value and deploy_dir:
        return os.path.abspath(os.path.join(deploy_dir, rel_value))
    host_value = str(labels.get(legacy_key) or '').strip()
    if host_value:
        return os.path.abspath(host_value)
    return ''

def docker_host_port_map(container_info):
    port_map = {}
    ports = ((container_info.get('NetworkSettings') or {}).get('Ports') or {})
    for container_port, bindings in ports.items():
        if not bindings:
            continue
        values = []
        for binding in bindings:
            host_port = (binding or {}).get('HostPort')
            if host_port:
                values.append(str(host_port))
        if values:
            port_map[container_port] = ",".join(values)
    return port_map


def order_image_items_for_removal(image_items):
    by_id = {
        item.get('image_id'): item
        for item in image_items
        if item.get('image_id')
    }
    depth_cache = {}

    def depth_for(image_id, seen=None):
        if not image_id:
            return 0
        if image_id in depth_cache:
            return depth_cache[image_id]
        seen = set(seen or ())
        if image_id in seen:
            return 0
        seen.add(image_id)
        item = by_id.get(image_id) or {}
        parent_id = item.get('parent_id') or ''
        depth = 0
        if parent_id in by_id:
            depth = depth_for(parent_id, seen) + 1
        depth_cache[image_id] = depth
        return depth

    return sorted(
        image_items,
        key=lambda item: (
            -depth_for(item.get('image_id') or ''),
            item.get('image_id') or '',
        ),
    )

def remove_image_refs(image_items):
    docker_path = docker_program()
    errors = []
    removed_ids = []
    for item in order_image_items_for_removal(image_items):
        image_ref = item.get('image_name') or item.get('image_id')
        if not image_ref:
            continue
        try:
            run_docker_cli([docker_path, 'image', 'rm', image_ref], timeout=60)
            removed_ids.append(item.get('image_id') or image_ref)
            continue
        except RuntimeError:
            pass
        try:
            run_docker_cli([docker_path, 'image', 'rm', '-f', image_ref], timeout=60)
            removed_ids.append(item.get('image_id') or image_ref)
        except RuntimeError as e:
            errors.append(str(e))
    return {
        'removed_ids': removed_ids,
        'errors': errors,
    }

def collect_libc_tool_docker_targets():
    docker_path = docker_program()
    container_targets = []
    used_image_ids = set()

    raw_container_ids = list(dict.fromkeys(
        run_docker_cli([docker_path, 'ps', '-aq'], timeout=20).split()
    ))
    if raw_container_ids:
        container_items = json.loads(
            run_docker_cli([docker_path, 'inspect'] + raw_container_ids, timeout=60)
        )
        for item in container_items:
            name = str(item.get('Name') or '').lstrip('/')
            labels = ((item.get('Config') or {}).get('Labels') or {})
            managed = (
                labels.get(DOCKER_MANAGED_LABEL) == '1'
                or name.startswith(DOCKER_MANAGED_CONTAINER_PREFIX)
            )
            if not managed:
                continue
            ports = docker_host_port_map(item)
            image_name = (item.get('Config') or {}).get('Image') or ''
            image_id = item.get('Image') or ''
            if image_id:
                used_image_ids.add(image_id)
            deploy_dir = docker_deploy_dir_from_labels(labels)
            container_targets.append({
                'kind': 'deployment',
                'display_name': name or image_name or (item.get('Id') or '')[:12],
                'container_id': item.get('Id') or '',
                'container_name': name,
                'image_id': image_id,
                'image_name': image_name,
                'status': ((item.get('State') or {}).get('Status') or '').strip(),
                'deploy_dir': deploy_dir,
                'bundle_name': labels.get('libc_tool.bundle_name') or '',
                'elf_path': docker_label_path(labels, deploy_dir, 'libc_tool.elf_rel', 'libc_tool.elf_host'),
                'challenge_dir': docker_label_path(labels, deploy_dir, 'libc_tool.challenge_dir_rel', 'libc_tool.challenge_dir_host'),
                'runtime_dir': docker_label_path(labels, deploy_dir, 'libc_tool.runtime_dir_rel', 'libc_tool.runtime_dir_host'),
                'host_port': labels.get('libc_tool.host_port') or ports.get('1337/tcp') or '',
                'gdb_port': labels.get('libc_tool.gdb_port') or ports.get('1234/tcp') or '',
            })

    raw_image_targets = []
    raw_image_ids = list(dict.fromkeys(
        run_docker_cli([docker_path, 'image', 'ls', '-aq'], timeout=20).split()
    ))
    if raw_image_ids:
        image_items = json.loads(
            run_docker_cli([docker_path, 'image', 'inspect'] + raw_image_ids, timeout=60)
        )
        for item in image_items:
            labels = ((item.get('Config') or {}).get('Labels') or {})
            repo_tags = [tag for tag in (item.get('RepoTags') or []) if tag and tag != '<none>:<none>']
            managed_repo_tags = [tag for tag in repo_tags if is_managed_docker_image_name(tag)]
            managed = labels.get(DOCKER_MANAGED_LABEL) == '1' or bool(managed_repo_tags)
            if not managed:
                continue
            image_id = item.get('Id') or ''
            if image_id in used_image_ids:
                continue
            deploy_dir = docker_deploy_dir_from_labels(labels)
            raw_image_targets.append({
                'kind': 'image',
                'display_name': normalize_docker_image_display_name(
                    managed_repo_tags[0] if managed_repo_tags else (repo_tags[0] if repo_tags else image_id[:19])
                ),
                'container_id': '',
                'container_name': '',
                'image_id': image_id,
                'parent_id': item.get('Parent') or '',
                'image_name': managed_repo_tags[0] if managed_repo_tags else (repo_tags[0] if repo_tags else ''),
                'status': 'unused',
                'deploy_dir': deploy_dir,
                'bundle_name': labels.get('libc_tool.bundle_name') or '',
                'elf_path': docker_label_path(labels, deploy_dir, 'libc_tool.elf_rel', 'libc_tool.elf_host'),
                'challenge_dir': docker_label_path(labels, deploy_dir, 'libc_tool.challenge_dir_rel', 'libc_tool.challenge_dir_host'),
                'runtime_dir': docker_label_path(labels, deploy_dir, 'libc_tool.runtime_dir_rel', 'libc_tool.runtime_dir_host'),
                'host_port': labels.get('libc_tool.host_port') or '',
                'gdb_port': labels.get('libc_tool.gdb_port') or '',
            })

    grouped_image_targets = []
    image_groups = {}
    for item in raw_image_targets:
        group_key = (
            item.get('deploy_dir')
            or item.get('bundle_name')
            or item.get('image_name')
            or item.get('image_id')
            or item.get('display_name')
        )
        image_groups.setdefault(group_key, []).append(item)
    for group_items in image_groups.values():
        grouped_image_targets.append(build_grouped_image_target(group_items))

    container_targets.sort(key=lambda item: item['display_name'])
    grouped_image_targets.sort(key=lambda item: item['display_name'])
    return container_targets + grouped_image_targets


def destroy_libc_tool_docker_target(target):
    deploy_dir = target.get('deploy_dir')
    compose_file = os.path.join(deploy_dir, 'docker-compose.yaml') if deploy_dir else None
    if compose_file and os.path.exists(compose_file):
        run_docker_compose_action(
            deploy_dir,
            ['down', '--rmi', 'all', '--remove-orphans'],
        )
        post_targets = collect_libc_tool_docker_targets()
        image_group_targets = [
            item for item in post_targets
            if item.get('kind') == 'image' and item.get('deploy_dir') == deploy_dir
        ]
        removal_errors = []
        removed_ids = []
        for image_target in image_group_targets:
            removal = remove_image_refs(image_target.get('image_items') or ())
            removed_ids.extend(removal.get('removed_ids', ()))
            removal_errors.extend(removal.get('errors', ()))
        deploy_dir_removed = False
        deploy_dir_error = ''
        if deploy_dir and os.path.lexists(deploy_dir):
            try:
                deploy_dir_removed = remove_docker_deploy_dir(
                    deploy_dir,
                    allow_custom=True,
                )
            except RuntimeError as e:
                deploy_dir_error = str(e)
        return {
            'mode': 'compose',
            'deploy_dir': deploy_dir,
            'container_removed': True,
            'image_removed': not removal_errors,
            'image_error': "\n".join(removal_errors),
            'deploy_dir_error': deploy_dir_error,
            'removed_ids': removed_ids,
            'deploy_dir_removed': deploy_dir_removed,
        }

    if target.get('kind') == 'deployment' and target.get('container_id'):
        docker_path = docker_program()
        run_docker_cli([docker_path, 'rm', '-f', target['container_id']], timeout=60)
    image_items = target.get('image_items') or ()
    if image_items:
        removal = remove_image_refs(image_items)
        image_removed = not removal.get('errors')
        image_error = "\n".join(removal.get('errors', ()))
        removed_ids = removal.get('removed_ids', ())
    else:
        image_ref = target.get('image_name') or target.get('image_id')
        if image_ref:
            removal = remove_image_refs([{
                'image_id': target.get('image_id') or image_ref,
                'image_name': target.get('image_name') or '',
                'parent_id': '',
            }])
            image_removed = not removal.get('errors')
            image_error = "\n".join(removal.get('errors', ()))
            removed_ids = removal.get('removed_ids', ())
        else:
            image_removed = True
            image_error = ''
            removed_ids = ()
    deploy_dir_removed = False
    deploy_dir_error = ''
    if deploy_dir and os.path.lexists(deploy_dir):
        try:
            deploy_dir_removed = remove_docker_deploy_dir(
                deploy_dir,
                allow_custom=True,
            )
        except RuntimeError as e:
            deploy_dir_error = str(e)
    return {
        'mode': 'direct',
        'deploy_dir': deploy_dir,
        'container_removed': target.get('kind') == 'image' or bool(target.get('container_id')),
        'image_removed': image_removed,
        'image_error': image_error,
        'deploy_dir_error': deploy_dir_error,
        'removed_ids': removed_ids,
        'deploy_dir_removed': deploy_dir_removed,
    }

def run_docker_compose_action(deploy_dir, compose_args):
    command = docker_compose_program() + list(compose_args)
    result = subprocess.run(
        command,
        cwd=deploy_dir,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"docker compose {' '.join(compose_args)} 失败 (exit={result.returncode})"
        )
