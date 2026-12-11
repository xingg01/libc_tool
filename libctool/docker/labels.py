"""libctool: docker / labels."""

from ..core.paths import (
    DOCKER_MANAGED_IMAGE_PREFIX,
    DOCKER_MANAGED_LABEL,
    normalize_portable_relpath,
)

def docker_resource_labels(config):
    labels = [(DOCKER_MANAGED_LABEL, '1')]
    if config.get('bundle_name'):
        labels.append(('libc_tool.bundle_name', config['bundle_name']))
    for label_key, config_key in (
        ('libc_tool.host_port', 'host_port'),
        ('libc_tool.gdb_port', 'gdb_port'),
        ('libc_tool.template', 'template_name'),
        ('libc_tool.base_image', 'base_image'),
    ):
        value = config.get(config_key, '')
        if label_key == 'libc_tool.gdb_port' and not config.get('enable_gdbserver'):
            value = ''
        labels.append((label_key, str(value or '')))
    for rel_label, legacy_label, rel_key, host_key in (
        ('libc_tool.elf_rel', 'libc_tool.elf_host', 'elf_path_rel', 'elf_path_host'),
        ('libc_tool.challenge_dir_rel', 'libc_tool.challenge_dir_host', 'challenge_dir_rel', 'challenge_dir_host'),
        ('libc_tool.runtime_dir_rel', 'libc_tool.runtime_dir_host', 'runtime_dir_rel', 'runtime_dir_host'),
    ):
        rel_value = normalize_portable_relpath(config.get(rel_key, ''))
        host_value = str(config.get(host_key, '') or '').strip()
        if rel_value:
            labels.append((rel_label, rel_value))
        elif host_value:
            labels.append((legacy_label, host_value))
    return labels

def normalize_docker_image_display_name(image_name):
    image_name = str(image_name or '').strip()
    if not image_name:
        return '<none>'
    if image_name.endswith(':latest'):
        return image_name[:-len(':latest')]
    return image_name

def docker_repo_name(image_name):
    image_name = str(image_name or '').strip()
    if not image_name:
        return ''
    if ':' in image_name:
        return image_name.rsplit(':', 1)[0]
    return image_name

def is_managed_docker_image_name(image_name):
    return docker_repo_name(image_name).startswith(DOCKER_MANAGED_IMAGE_PREFIX)
