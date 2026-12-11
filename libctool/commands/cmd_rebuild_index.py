"""libctool: commands / cmd_rebuild_index."""

import sys

from ..compat import log
from ..core.index import rebuild_index_cache
from ..ui.args import ensure_pwntools_loaded


def run_rebuild_index_command(_args, _parser):
    ensure_pwntools_loaded()
    log.info("重建索引缓存...")
    if not rebuild_index_cache(force=True, quiet=False):
        sys.exit(1)
    log.success("索引缓存已重建")
