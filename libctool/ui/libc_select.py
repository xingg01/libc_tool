"""libctool: ui / libc_select."""

import os
import sys

from ..compat import log
from ..core.distro import (
    extract_target_profile,
    get_glibc_version_from_elf,
)
from ..core.elf import inspect_elf_metadata
from ..core.match import auto_find_libc
from ..core.output import (
    stderr_name,
    stderr_number,
    stdout_heading,
)
from .args import cli_auto_yes
from .selector import (
    _PROMPT_TOOLKIT_UNAVAILABLE,
    prompt_input,
    prompt_toolkit_selector_available,
    truncate_ui_text,
    try_prompt_toolkit_selector,
    tui_kv,
)


def build_elf_selector_context_lines(elf_path, matches):
    build_id, arch = inspect_elf_metadata(elf_path)
    profile = extract_target_profile(get_glibc_version_from_elf(elf_path))
    context_lines = [
        tui_kv('ELF', os.path.basename(elf_path), value_color=255, bold_value=True),
        tui_kv('路径', truncate_ui_text(elf_path, max_length=110), value_color=250),
        tui_kv('架构', arch or 'unknown', value_color=229, bold_value=True),
        tui_kv('GLIBC', profile['target_glibc'] or 'unknown', value_color=213, bold_value=True),
        tui_kv('发行版', profile['distro_display'], value_color=222, bold_value=(profile['distro_display'] != 'unknown')),
        tui_kv('来源', profile['distro_source'] or 'unknown', value_color=186, dim_value=(profile['distro_source'] == '')),
        tui_kv('候选数', len(matches), value_color=226, bold_value=True),
    ]
    if build_id:
        context_lines.append(
            tui_kv('Build ID', truncate_ui_text(build_id, max_length=40), value_color=150)
        )
    if profile['distro_warning']:
        context_lines.append(
            tui_kv('状态', profile['distro_warning'], label_color=203, value_color=203, bold_value=True)
        )
    return context_lines

def build_libc_selector_entries(matches):
    entries = []
    for index, match in enumerate(matches):
        reason = match.get('reason', match.get('match_type', ''))
        label = (
            f"[{index}] {match.get('name', '<unknown>')} | "
            f"GLIBC {match.get('glibc_ver', 'unknown')} | "
            f"score {match.get('score', 'N/A')}"
        )
        detail_lines = [
            tui_kv('名称', match.get('name', '<unknown>'), value_color=255, bold_value=True),
            tui_kv('GLIBC', match.get('glibc_ver', 'unknown'), value_color=213, bold_value=True),
            tui_kv('架构', match.get('arch', 'unknown'), value_color=229),
            tui_kv('匹配度', match.get('score', 'N/A'), value_color=226, bold_value=True),
            tui_kv('原因', reason, value_color=186),
        ]
        if match.get('info'):
            detail_lines.append(tui_kv('信息', match['info'], value_color=250))
        if match.get('variants', 1) > 1:
            detail_lines.append(tui_kv('子版本', f"{match['variants']} 个", value_color=222, bold_value=True))
        detail_lines.append(tui_kv('路径', match.get('path', ''), value_color=250))
        entries.append({
            'label': label,
            'detail_lines': detail_lines,
            'value': match,
        })
    return entries

def show_libc_candidates_for_selection(matches):
    sys.stdout.write(stdout_heading("libc 候选\n"))
    for index, match in enumerate(matches):
        sys.stdout.write(
            f"[{index}] {match.get('name', '<unknown>')} "
            f"(GLIBC {match.get('glibc_ver', 'unknown')}, score={match.get('score', 'N/A')})\n"
        )
        if match.get('info'):
            sys.stdout.write(f"    info: {match['info']}\n")
        sys.stdout.write(f"    path: {match.get('path', '')}\n")

def choose_libc_candidate_for_elf(elf_path, args):
    quiet_yes = cli_auto_yes(args)
    prefer_tui = (not quiet_yes) and prompt_toolkit_selector_available()
    matches = auto_find_libc(
        elf_path,
        candidate_limit=args.candidate_limit,
        group_variants=not args.all_variants,
        quiet=prefer_tui or quiet_yes,
    )
    if not matches:
        sys.exit(1)

    selected_match = matches[0]
    if quiet_yes:
        return selected_match

    tui_selected = try_prompt_toolkit_selector(
        '选择 libc 候选',
        (
            '上下键选择候选 libc，Enter 确认，q 取消。'
            if len(matches) > 1 else
            '找到 1 个候选 libc，按 Enter 确认，或按 q 取消。'
        ),
        build_libc_selector_entries(matches),
        detail_title='libc 详情',
        context_lines=build_elf_selector_context_lines(elf_path, matches),
    )
    if tui_selected is not _PROMPT_TOOLKIT_UNAVAILABLE:
        if tui_selected is None:
            return None
        return tui_selected

    if prefer_tui:
        show_libc_candidates_for_selection(matches)

    try:
        if len(matches) > 1:
            choice = prompt_input(
                f"\n请选择要使用的 libc (0-{len(matches)-1})，默认 0，输入 q 退出。"
            ).strip()
        else:
            choice = prompt_input(
                f"\n找到 1 个匹配: {selected_match['name']}。回车确认，或输入 q 退出。"
            ).strip()

        if choice and choice.lower() == 'q':
            log.info("已取消操作")
            return None

        if choice and len(matches) > 1:
            idx = int(choice)
            if 0 <= idx < len(matches):
                selected_match = matches[idx]
            else:
                log.warning(f"索引 {stderr_number(idx)} 超出范围，使用默认推荐")
    except ValueError:
        log.warning("无效输入，使用默认推荐")
    except EOFError:
        log.info("已取消操作")
        return None

    log.info(f"已选择 libc: {stderr_name(selected_match['name'])}")
    return selected_match
