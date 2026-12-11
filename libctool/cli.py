"""libctool: cli."""

import argparse
import sys

from .commands.cmd_clear_cache import run_clear_cache_command
from .commands.cmd_core_info import run_core_info_command
from .commands.cmd_docker import run_docker_command
from .commands.cmd_doctor import run_doctor_command
from .commands.cmd_download import run_download_command
from .commands.cmd_find import run_find_command
from .commands.cmd_patch import run_patch_command
from .commands.cmd_rebuild_index import run_rebuild_index_command
from .commands.cmd_restore import run_restore_command
from .compat import (  # noqa: F401  (PWN_IMPORT_ERROR re-exported)
    PWN_IMPORT_ERROR,
    PwnlibException,
    log,
)
from .core.output import stderr_choice


ORIGINAL_ARGV = sys.argv[1:]

def add_dependency_args(parser):
    parser.add_argument('--extra-needed', action='append', default=None, help='手动追加要检查/补全的共享库 soname，可重复指定')
    parser.add_argument('--extra-package', action='append', default=None, help='手动追加要下载的 Debian/Ubuntu 包名，可重复指定')
    parser.add_argument('--package-hint', action='append', default=None, help='手动指定 soname 到 Debian/Ubuntu 包名候选映射，例如 libssl.so.1.1=libssl1.1')

def add_candidate_args(parser):
    parser.add_argument('--all-variants', action='store_true', help='显示并可选择所有 libc 子版本，不按家族合并')
    parser.add_argument('--candidate-limit', type=int, default=20, help='候选 libc 显示/可选上限，默认 20，传 0 表示不限制')
    parser.add_argument('--yes', '-y', action='store_true', help='自动选择推荐候选并确认后续提示，同时精简终端输出')

def add_patch_behavior_args(parser):
    parser.add_argument('--patch-mode', choices=('rpath', 'replace-needed'), default='rpath', help='patch 模式，默认 rpath')
    parser.add_argument('--no-verify', action='store_true', help='patch 后不执行 loader --list 验证')
    parser.add_argument(
        '--in-place-runtime',
        action='store_true',
        help='显式允许直接修改 --dir/--libc 同目录中的共享库；默认使用隔离运行库副本',
    )

def supported_cli_commands():
    return [
        'find',
        'download',
        'patch',
        'docker',
        'restore',
        'doctor',
        'rebuild-index',
        'clear-cache',
        'core-info',
    ]

def supported_cli_command_aliases():
    return {
        'f': 'find',
        'dl': 'download',
        'dlo': 'download',
        'pt': 'patch',
        'p': 'patch',
        'dk': 'docker',
        'rs': 'restore',
        'r': 'restore',
        'dr': 'doctor',
        'do': 'doctor',
        'reb': 'rebuild-index',
        'ri': 'rebuild-index',
        'cc': 'clear-cache',
        'ci': 'core-info',
    }

def resolve_cli_command_prefix(argv):
    argv = list(argv or ())
    if not argv:
        return argv
    head = argv[0]
    if not head or head.startswith('-'):
        return argv
    commands = supported_cli_commands()
    aliases = supported_cli_command_aliases()
    if head in commands:
        return argv
    if head in aliases:
        resolved = list(argv)
        resolved[0] = aliases[head]
        return resolved
    matches = [command for command in commands if command.startswith(head)]
    if len(matches) == 1:
        resolved = list(argv)
        resolved[0] = matches[0]
        return resolved
    if not matches:
        return argv
    log.failure(
        "命令前缀有歧义: "
        + f"{stderr_choice(head)} -> "
        + ", ".join(stderr_choice(item) for item in matches)
    )
    sys.exit(1)

def build_cli_parser():
    import argparse

    parser = argparse.ArgumentParser(
        description='自动查找、下载和设置 libc',
        epilog='使用 `libc_tool <command> --help` 查看二级命令的详细选项。',
    )
    subparsers = parser.add_subparsers(dest='command', metavar='command')

    find_parser = subparsers.add_parser('find', help='查找 ELF 的候选 libc')
    find_parser.add_argument('elf', help='目标 ELF 路径')
    add_candidate_args(find_parser)
    find_parser.set_defaults(command_func=run_find_command)

    download_parser = subparsers.add_parser('download', help='下载 libc 运行库或根据 ELF 自动匹配后下载')
    download_parser.add_argument('file', help='libc 文件路径；如果传入 ELF，会先匹配候选 libc 再下载')
    download_parser.add_argument('--elf', dest='elf', default=None, help='显式指定要补全依赖的目标 ELF')
    download_parser.add_argument('--output-dir', default=None, help='指定下载输出目录，默认使用输入文件所在目录下的 libc_dir')
    download_parser.add_argument('--src', action='store_true', help='额外下载匹配的 glibc 源码包用于源码级调试（约 22MB 下载）')
    download_parser.add_argument('--src-dir', default=None, help='直接使用已有 glibc 源码目录；默认路径为目标题目同目录下的 glibc-src')
    download_parser.add_argument('--src-force', action='store_true', help='--src 时即使源码目录已存在也重新解包')
    add_dependency_args(download_parser)
    add_candidate_args(download_parser)
    download_parser.set_defaults(command_func=run_download_command)

    patch_parser = subparsers.add_parser('patch', help='patch 目标 ELF，可自动匹配/下载，或直接使用现有运行库')
    patch_parser.add_argument('elf', help='目标 ELF 路径')
    patch_parser.add_argument('--libc', default=None, help='显式指定 libc.so.6 文件；若同目录已有完整运行库则直接 patch，否则回退到下载')
    patch_parser.add_argument('--dir', default=None, help='直接使用已有运行库目录 patch，不触发下载')
    patch_parser.add_argument('--output-dir', default=None, help='指定下载输出目录，默认使用目标 ELF 同目录下的 libc_dir')
    add_dependency_args(patch_parser)
    add_candidate_args(patch_parser)
    add_patch_behavior_args(patch_parser)
    patch_parser.set_defaults(command_func=run_patch_command)

    docker_parser = subparsers.add_parser('docker', help='为目标 ELF 生成/启动 Docker 调试环境，或管理 libc_tool 创建的 Docker 资源')
    docker_parser.add_argument('elf', nargs='?', help='目标 ELF 路径；在 --down/--destroy 模式下可省略')
    docker_parser.add_argument('--libc', default=None, help='显式指定 libc.so.6 文件；若同目录已有完整运行库则直接使用，否则回退到下载')
    docker_parser.add_argument('--dir', default=None, help='直接使用已有运行库目录生成 Docker 环境，不触发下载')
    docker_parser.add_argument('--prefer-local', action='store_true', help='优先使用目标 ELF 同目录中可验证的本地 libc.so.6，而不是索引自动匹配')
    docker_parser.add_argument('--output-dir', default=None, help='指定自动下载运行库输出目录，默认使用目标 ELF 同目录下的 libc_dir')
    docker_parser.add_argument('--challenge-dir', default=None, help='挂载到容器内 /challenge 的宿主机目录，默认使用目标 ELF 所在目录')
    docker_parser.add_argument('--deploy-dir', default=None, help='生成 Docker 部署文件的目录，默认使用目标 ELF 同目录下的隐藏目录')
    docker_parser.add_argument('--template', default='ubuntu+socat', help='参考的 deploy 模板名称，默认 ubuntu+socat')
    docker_parser.add_argument('--base-image', default=None, help='显式指定容器基础镜像，例如 ubuntu:22.04')
    docker_parser.add_argument('--container-name', default=None, help='显式指定容器名，默认自动生成')
    docker_parser.add_argument('--port', type=int, default=10001, help='宿主机映射端口，默认 10001')
    docker_parser.add_argument('--gdbserver', action='store_true', help='额外启用 gdbserver 远程调试端口')
    docker_parser.add_argument('--gdb-port', type=int, default=1234, help='宿主机映射的 gdbserver 端口，默认 1234')
    docker_parser.add_argument('--flag', default='flag{this_is_a_real_flag}', help='容器内默认 flag 内容')
    docker_parser.add_argument('--enable-pow', action='store_true', help='启用模板中的 sha256 proof-of-work')
    docker_parser.add_argument('--timeout', type=int, default=300, help='题目进程最大运行秒数，默认 300')
    docker_parser.add_argument('--generate-only', action='store_true', help='只生成 Docker 部署目录，不启动容器')
    docker_parser.add_argument('--no-build', action='store_true', help='启动时不附带 --build')
    docker_parser.add_argument('--down', action='store_true', help='停止并移除该 ELF 对应的 Docker 环境，同时删除生成的部署目录')
    docker_parser.add_argument('--destroy', action='store_true', help='销毁 Docker 环境并删除镜像和部署目录；未提供 ELF/--deploy-dir 时支持交互批量选择')
    docker_parser.add_argument('--src', action='store_true', help='下载匹配的 glibc 源码包用于源码级调试（默认关闭，约 22MB 下载）')
    docker_parser.add_argument('--src-dir', default=None, help='直接使用已有 glibc 源码目录；默认路径为目标题目同目录下的 glibc-src')
    docker_parser.add_argument('--src-force', action='store_true', help='--src 时即使源码目录已存在也重新解包')
    add_dependency_args(docker_parser)
    add_candidate_args(docker_parser)
    docker_parser.set_defaults(command_func=run_docker_command)

    restore_parser = subparsers.add_parser('restore', help='从 .bak 恢复被 patch 的 ELF')
    restore_parser.add_argument('elf', help='目标 ELF 路径')
    restore_parser.set_defaults(command_func=run_restore_command)

    doctor_parser = subparsers.add_parser('doctor', help='执行环境自检')
    doctor_parser.set_defaults(command_func=run_doctor_command)

    rebuild_parser = subparsers.add_parser('rebuild-index', help='重建 libc 索引缓存')
    rebuild_parser.set_defaults(command_func=run_rebuild_index_command)

    clear_parser = subparsers.add_parser('clear-cache', help='清理 libc_tool/pwntools 下载缓存和 libc 索引缓存')
    clear_parser.set_defaults(command_func=run_clear_cache_command)

    core_parser = subparsers.add_parser('core-info', help='显示原生 core（C++23 模块）加速后端状态')
    core_parser.set_defaults(command_func=run_core_info_command)

    return parser

def main():
    parser = build_cli_parser()
    if not ORIGINAL_ARGV:
        parser.print_help()
        return
    argv = resolve_cli_command_prefix(ORIGINAL_ARGV)
    args = parser.parse_args(argv)
    command_func = getattr(args, 'command_func', None)
    if command_func is None:
        parser.print_help()
        return
    try:
        command_func(args, parser)
    except PwnlibException:
        # Any stray pwntools log.error()/log.critical() call must not surface
        # as a traceback to the user.
        sys.exit(1)
    except KeyboardInterrupt:
        log.info("已中断")
        sys.exit(130)
