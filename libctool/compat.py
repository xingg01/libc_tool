"""pwntools bridge.

The original single-file script did ``from pwn import *`` and relied on module
globals.  Keeping that indirection in one place lets every other module import
an explicit name, and lets the tool run without pwntools installed.
"""
import sys

PWN_IMPORT_ERROR = None

try:
    from pwn import (
        ELF,
        BytesIO,
        PwnlibException,
        context,
        libcdb,
        log,
        text,
    )
except Exception as _import_error:  # pwntools is optional
    PWN_IMPORT_ERROR = _import_error
    from contextlib import contextmanager

    class PwnlibException(Exception):
        """Stand-in so error handling works without pwntools installed."""

    class _FallbackContext:
        cache_dir = None
        log_level = 'info'

        @contextmanager
        def local(self, **kwargs):
            old_values = {}
            for key, value in kwargs.items():
                old_values[key] = getattr(self, key, None)
                setattr(self, key, value)
            try:
                yield self
            finally:
                for key, value in old_values.items():
                    setattr(self, key, value)

    class _FallbackLog:
        LEVELS = {
            'debug': 10, 'info': 20, 'success': 20, 'warning': 30,
            'warn': 30, 'error': 40, 'failure': 40,
        }
        PREFIXES = {
            'debug': '*', 'info': '*', 'success': '+', 'warning': '!',
            'error': 'x', 'failure': '-',
        }

        def _emit(self, level_name, message):
            current_level = str(getattr(context, 'log_level', 'info') or 'info').lower()
            current_value = self.LEVELS.get(current_level, 20)
            level_value = self.LEVELS.get(level_name, 20)
            if level_value < current_value:
                return
            prefix = self.PREFIXES.get(level_name, '*')
            sys.stderr.write(f"[{prefix}] {message}\n")

        def debug(self, message):
            self._emit('debug', message)

        def info(self, message):
            self._emit('info', message)

        def success(self, message):
            self._emit('success', message)

        def warning(self, message):
            self._emit('warning', message)

        warn = warning

        def error(self, message):
            self._emit('error', message)
            raise PwnlibException(message)

        def failure(self, message):
            self._emit('failure', message)

        def critical(self, message):
            self._emit('error', message)

    class _FallbackText:
        pass

    ELF = None
    libcdb = None
    context = _FallbackContext()
    log = _FallbackLog()
    text = _FallbackText()

    class BytesIO(__import__('io').BytesIO):
        pass


__all__ = [
    'ELF',
    'BytesIO',
    'PWN_IMPORT_ERROR',
    'PwnlibException',
    'context',
    'libcdb',
    'log',
    'text',
]
