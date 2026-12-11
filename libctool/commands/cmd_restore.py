"""libctool: commands / cmd_restore."""

import sys

from ..compat import log
from ..core.output import stderr_path
from ..core.patch import restore_patched_elf
from ..ui.args import require_existing_elf


def run_restore_command(args, _parser):
    target_elf = require_existing_elf(args.elf, '目标 ELF ')
    try:
        restored = restore_patched_elf(target_elf)
    except RuntimeError as e:
        log.failure(str(e))
        sys.exit(1)
    log.success(f"已恢复 ELF: {stderr_path(restored)}")
