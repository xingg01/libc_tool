"""libctool: commands / cmd_core_info."""

from ..compat import log
from ..core.output import stderr_path
from ..core.proc import find_rust_core_binary


def run_core_info_command(_args, _parser):
    core_path = find_rust_core_binary()
    if core_path:
        log.success(f"Rust core: {stderr_path(core_path)}")
    else:
        log.warning("Rust core 未找到，将使用纯 Python 回退")
