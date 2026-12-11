"""libctool: commands / cmd_clear_cache."""

from ..compat import log
from ..core.cache import (
    clear_libc_tool_cache,
    format_bytes,
)
from ..core.output import (
    stderr_number,
    stderr_path,
)


def run_clear_cache_command(_args, _parser):
    result = clear_libc_tool_cache()
    for path, size in result['removed']:
        log.success(f"已清理缓存: {stderr_path(path)} ({stderr_number(format_bytes(size))})")
    if not result['removed']:
        log.info("没有可清理的缓存")
    else:
        log.success(f"缓存清理完成，释放 {stderr_number(format_bytes(result['bytes']))}")
