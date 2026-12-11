"""libctool: ui / selector."""

import importlib.util
import os
import sys

from ..compat import (
    log,
    text,
)
from ..core.output import stdout_style


_PROMPT_TOOLKIT_UNAVAILABLE = object()

def prompt_input(message, marker='> '):
    if message:
        if not message.endswith('\n'):
            message += '\n'
        sys.stdout.write(stdout_style(message, "bold", "blue"))
    sys.stdout.write(stdout_style(marker, "bold", "cyan"))
    sys.stdout.flush()
    line = sys.stdin.readline()
    if line == '':
        raise EOFError
    return line.rstrip('\r\n')

def prompt_toolkit_selector_available():
    if os.environ.get('LIBC_TOOL_DISABLE_TUI') == '1':
        return False
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    if os.environ.get("TERM", "").lower() == "dumb":
        return False
    return importlib.util.find_spec('prompt_toolkit') is not None

def truncate_ui_text(text, max_length=96):
    text = str(text or '').replace('\n', ' ').strip()
    if len(text) <= max_length:
        return text
    if max_length <= 3:
        return text[:max_length]
    return text[:max_length - 3] + '...'

def tui_style(text, fg=None, bg=None, bold=False, dim=False, italic=False, reverse=False):
    codes = []
    if bold:
        codes.append('1')
    if dim:
        codes.append('2')
    if italic:
        codes.append('3')
    if reverse:
        codes.append('7')
    if fg is not None:
        codes.append(f'38;5;{fg}')
    if bg is not None:
        codes.append(f'48;5;{bg}')
    if not codes:
        return str(text)
    return f"\x1b[{';'.join(codes)}m{text}\x1b[0m"

def tui_kv(label, value, label_color=110, value_color=252, bold_value=False, dim_value=False):
    return (
        f"{tui_style(str(label) + ':', fg=label_color, bold=True)} "
        f"{tui_style(value, fg=value_color, bold=bold_value, dim=dim_value)}"
    )

def render_tui_text_line(line, indent="  ", plain_color=251):
    line = str(line or '')
    if not line:
        return ''
    if '\x1b[' in line:
        return f"{indent}{line}"
    return f"{indent}{tui_style(line, fg=plain_color)}"

def selector_window_bounds(total_count, selected_index, window_size):
    if total_count <= window_size:
        return 0, total_count
    half = window_size // 2
    start = max(0, selected_index - half)
    end = start + window_size
    if end > total_count:
        end = total_count
        start = end - window_size
    return start, end

def try_prompt_toolkit_selector(
    title,
    subtitle,
    entries,
    detail_title='详情',
    context_lines=None,
    multi=False,
):
    if not entries:
        return None
    if not prompt_toolkit_selector_available():
        return _PROMPT_TOOLKIT_UNAVAILABLE
    try:
        from prompt_toolkit.application import Application
        from prompt_toolkit.formatted_text import ANSI
        from prompt_toolkit.key_binding import KeyBindings
        from prompt_toolkit.layout import Layout
        from prompt_toolkit.layout.containers import Window
        from prompt_toolkit.layout.controls import FormattedTextControl
    except Exception as e:
        log.debug(f"prompt_toolkit 不可用，回退到文本选择: {e}")
        return _PROMPT_TOOLKIT_UNAVAILABLE

    state = {
        'selected_index': 0,
        'result_index': None,
        'result_indices': None,
        'selected_indices': {0} if multi else set(),
    }
    max_visible_items = 10

    def render_text():
        selected_index = state['selected_index']
        selected_entry = entries[selected_index]
        start, end = selector_window_bounds(len(entries), selected_index, max_visible_items)
        lines = [
            tui_style(title, fg=183, bold=True),
            "",
            tui_style(subtitle, fg=245),
            "",
        ]
        if context_lines:
            lines.append(tui_style("ELF 信息", fg=81, bold=True))
            for context_line in context_lines:
                lines.append(render_tui_text_line(context_line))
            lines.append("")
        if start > 0:
            lines.append(tui_style("  ...", dim=True))
        for index in range(start, end):
            item = entries[index]
            selected = index == selected_index
            label = truncate_ui_text(item.get('label', ''), max_length=110)
            prefix = "❯" if selected else " "
            if multi:
                marker = "[x]" if index in state['selected_indices'] else "[ ]"
                line_text = f"{prefix} {marker} {label}"
                if selected:
                    line = tui_style(line_text, fg=255, bold=True, italic=True, reverse=True)
                else:
                    line = tui_style(line_text, fg=251, italic=True)
            else:
                if selected:
                    line = tui_style(f"{prefix} {label}", fg=255, bold=True, italic=True, reverse=True)
                else:
                    line = f"{prefix} {tui_style(label, fg=251, italic=True)}"
            lines.append(line)
        if end < len(entries):
            lines.append(tui_style("  ...", dim=True))
        if multi:
            footer = (
                f"{selected_index + 1}/{len(entries)} | "
                f"已选 {len(state['selected_indices'])} 项 | "
                "Space 勾选/取消 | Enter 确认 | q 取消"
            )
        else:
            footer = f"{selected_index + 1}/{len(entries)} | Enter 确认 | q 取消"
        lines.extend([
            "",
            tui_style(footer, dim=True),
            "",
            tui_style(detail_title, fg=120, bold=True),
        ])
        for detail_line in selected_entry.get('detail_lines', ()):
            lines.append(render_tui_text_line(detail_line))
        return ANSI("\n".join(lines))

    body = Window(
        content=FormattedTextControl(render_text, focusable=True),
        always_hide_cursor=True,
    )
    kb = KeyBindings()

    @kb.add('up')
    @kb.add('k')
    def _move_up(event):
        state['selected_index'] = (state['selected_index'] - 1) % len(entries)
        event.app.invalidate()

    @kb.add('down')
    @kb.add('j')
    def _move_down(event):
        state['selected_index'] = (state['selected_index'] + 1) % len(entries)
        event.app.invalidate()

    @kb.add('pageup')
    def _page_up(event):
        state['selected_index'] = max(0, state['selected_index'] - max_visible_items)
        event.app.invalidate()

    @kb.add('pagedown')
    def _page_down(event):
        state['selected_index'] = min(len(entries) - 1, state['selected_index'] + max_visible_items)
        event.app.invalidate()

    @kb.add('home')
    def _go_home(event):
        state['selected_index'] = 0
        event.app.invalidate()

    @kb.add('end')
    def _go_end(event):
        state['selected_index'] = len(entries) - 1
        event.app.invalidate()

    if multi:
        @kb.add('space')
        def _toggle_selection(event):
            selected_index = state['selected_index']
            if selected_index in state['selected_indices']:
                state['selected_indices'].remove(selected_index)
            else:
                state['selected_indices'].add(selected_index)
            event.app.invalidate()

    @kb.add('enter')
    def _accept(event):
        if multi:
            state['result_indices'] = sorted(state['selected_indices'])
        else:
            state['result_index'] = state['selected_index']
        event.app.exit()

    @kb.add('q')
    @kb.add('escape')
    @kb.add('c-c')
    def _cancel(event):
        event.app.exit()

    try:
        app = Application(
            layout=Layout(body, focused_element=body),
            key_bindings=kb,
            full_screen=True,
            mouse_support=True,
        )
        app.run()
    except Exception as e:
        log.debug(f"prompt_toolkit 选择器执行失败，回退到文本选择: {e}")
        return _PROMPT_TOOLKIT_UNAVAILABLE

    if multi:
        if state['result_indices'] is None:
            return None
        return [entries[index].get('value') for index in state['result_indices']]
    if state['result_index'] is None:
        return None
    return entries[state['result_index']].get('value')
