"""libctool: core / paths."""

import os

from ..compat import text


def _package_root():
    """Directory holding the installed package (site-packages/libctool)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _source_root():
    """Repository root when running from a checkout, else the package root.

    An installed copy lives in site-packages, where the parent of the package
    is not a checkout; the two cases are distinguished by the package being a
    direct child of the candidate.
    """
    package_dir = _package_root()
    candidate = os.path.dirname(package_dir)
    if os.path.basename(package_dir) == 'libctool':
        return candidate
    return package_dir


# Repository root of a checkout, or site-packages for an installed package.
# Used for the native core and the bundled templates, both of which are
# optional and looked up with a fallback.
PROJECT_ROOT = _source_root()

# Templates shipped inside the wheel (if any) live here.
PACKAGE_TEMPLATE_ROOT = os.path.join(_package_root(), 'templates')

def configured_path(env_name, default_path):
    value = os.environ.get(env_name)
    if value:
        return os.path.abspath(os.path.expanduser(value))
    return os.path.abspath(os.path.expanduser(default_path))

def discover_libc_database_path():
    configured = os.environ.get('LIBC_TOOL_DB_PATH')
    if configured:
        return configured_path('LIBC_TOOL_DB_PATH', configured)
    candidates = [
        os.path.join(PROJECT_ROOT, '..', 'libc-database', 'db'),
        os.path.expanduser('~/CtfTools/libc-database/db'),
    ]
    for candidate in candidates:
        if os.path.isdir(candidate):
            return os.path.abspath(candidate)
    return os.path.abspath(os.path.expanduser('~/CtfTools/libc-database/db'))

LIBC_DB_PATH = discover_libc_database_path()

LIBC_INDEX_CACHE = configured_path(
    'LIBC_TOOL_INDEX_CACHE',
    os.path.join(LIBC_DB_PATH, '.index_cache.json'),
)

DOCKER_TEMPLATE_ROOT = configured_path(
    'LIBC_TOOL_TEMPLATE_ROOT',
    os.path.expanduser('~/CTF/deploy_pwn_template'),
)

def _local_template_root():
    """First existing template directory, or the checkout path as a default.

    Order: the repository's deploy_pwn_template (source checkouts, full
    templates), then the copy bundled in the package (wheel installs).
    """
    # Source checkout first: it carries the full templates including the
    # xinetd/ynetd binaries.  The bundled copy is text-only and serves
    # installed wheels.
    for candidate in (
        os.path.join(PROJECT_ROOT, 'deploy_pwn_template'),
        PACKAGE_TEMPLATE_ROOT,
    ):
        if os.path.isdir(candidate):
            return candidate
    return os.path.join(PROJECT_ROOT, 'deploy_pwn_template')


LOCAL_DOCKER_TEMPLATE_ROOT = _local_template_root()

DOCKER_BUNDLE_DIRNAME = 'bundle'

DOCKER_BUNDLE_CHALLENGE_DIRNAME = 'challenge'

DOCKER_BUNDLE_RUNTIME_DIRNAME = 'runtime'

CACHE_SCHEMA_VERSION = 6

INDEX_BUILD_MAX_WORKERS = 8

FILE_ANALYSIS_CACHE = {}

ELF_FAST_INFO_CACHE = {}

PACKAGE_METADATA_CACHE = {}

PACKAGE_CACHE_MARKER = '.libc_tool_complete.json'

PATCH_BACKUP_SUFFIX = '.bak'

PATCH_MANIFEST_SUFFIX = '.libc_tool.patch.json'

PATCH_RUNTIME_SUFFIX = '.libc_tool_patched'

PATCH_RUNTIME_BACKUP_SUFFIX = '.libc_tool_runtime_backup'

PATCH_SCHEMA_VERSION = 2

DOCKER_MANAGED_LABEL = 'libc_tool.managed'

DOCKER_MANAGED_CONTAINER_PREFIX = 'libc-tool-'

DOCKER_MANAGED_IMAGE_PREFIX = 'libc_tool_docker_'

DOCKER_DEPLOY_MARKER = '.libc_tool_deploy.json'

def normalize_portable_relpath(path):
    text = str(path or '').strip().replace('\\', '/')
    return text.strip('/')
