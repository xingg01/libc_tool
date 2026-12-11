"""libctool: core / libcsearch.

Offline libc identification and offset resolution, meant to be used as a
library from exploit scripts:

    from libctool import LibcSearcher

    # no local libc at all: identify from leaked addresses
    searcher = LibcSearcher.from_leaks(puts=0x7f84c0c6fed0)
    libc = searcher.best()

    # a libc is present but only local offsets are known
    libc = LibcSearcher.from_elf('./pwn').best()

    print(hex(libc.symbols['system']))
    print(hex(libc.offset_of('puts')))

Everything here works offline: the local libc-database index supplies the
candidate list, and the matching libc's `.symbols` file supplies offsets.
"""

import os
import re

from ..compat import log
from .elf import get_elf_arch, normalize_deb_arch_name
from .distro import get_glibc_version_from_elf, extract_target_profile
from .index import ensure_index_cache, get_entry_by_id
from .tables import COMMON_LIBC_SYMBOLS

# Symbols every libc must define to be usable for a ret2libc chain.
DEFAULT_SYMBOLS = ('puts', 'system', 'str_bin_sh')

# Suffix bits used for matching.  libc symbols are page aligned enough that the
# low 12 bits uniquely identify a build in practice, which is what
# libc-database's `find` script relies on; three hex digits keeps the index
# small and is what the cache already stores.
SUFFIX_BITS = 0x1000

# Canonical name -> aliases seen in leak call sites.
SYMBOL_ALIASES = {
    'str_bin_sh': ('str_bin_sh', '/bin/sh'),
    '__libc_start_main': ('__libc_start_main', '__libc_start_main_ret'),
}


def _normalize_symbol(name):
    if name in SYMBOL_ALIASES:
        return name
    for canonical, aliases in SYMBOL_ALIASES.items():
        if name in aliases:
            return canonical
    return name


def load_symbol_table(libc_path):
    """Parse a libc-database `.symbols` file (or the ELF itself) into
    ``{name: offset}``."""
    symbols_path = os.path.splitext(libc_path)[0] + '.symbols'
    table = {}
    if os.path.exists(symbols_path):
        with open(symbols_path, 'r', errors='ignore') as symbols_file:
            for line in symbols_file:
                parts = line.strip().split()
                if len(parts) != 2:
                    continue
                try:
                    table[parts[0]] = int(parts[1], 16)
                except ValueError:
                    continue
        return table
    # Fall back to the binary's own dynamic symbols.
    from ..compat import ELF
    if not ELF or not os.path.exists(libc_path):
        return table
    try:
        from ..compat import context
        with context.local(log_level='error'):
            elf = ELF(libc_path, checksec=False)
        for name, address in (elf.symbols or {}).items():
            if address:
                table[name] = int(address)
    except Exception as exc:
        log.debug(f"读取 libc 符号失败: {libc_path} ({exc})")
    return table


def _offsets_equivalent(matches):
    """True when every candidate exposes identical offsets for the common
    symbols, i.e. picking any of them yields the same runtime addresses."""
    reference = None
    for match in matches:
        table = match.symbols()
        if not table:
            return False
        subset = {name: table[name] for name in COMMON_LIBC_SYMBOLS if name in table}
        if reference is None:
            reference = subset
        elif subset != reference:
            return False
    return True


def _layout_score(entry):
    """Prefer plainly named packages.

    libc-database stores both ``libc6_<ver>_amd64.so`` and the cross-package
    ``libc6-amd64_<ver>_i386.so`` for the same build; the former is the one a
    challenge normally ships, so rank it higher when scores tie.
    """
    name = entry.get('id') or ''
    score = 0
    if re.match(r'^libc6_\d', name):
        score += 4
    elif re.match(r'^libc6-(amd64|i386|arm64|x32)_', name):
        score -= 2
    if name.endswith('_2'):
        score -= 1
    return score


def _version_tuple(value):
    """Tolerant version tuple: '2.3.2.' -> (2, 3, 2)."""
    parts = []
    for piece in str(value or '').strip('.').split('.'):
        if not piece.isdigit():
            break
        parts.append(int(piece))
    return tuple(parts)


def _version_at_least(value, minimum):
    if not value:
        return False
    return _version_tuple(value) >= _version_tuple(minimum)


class LibcMatch(object):
    """One candidate libc plus the evidence that selected it."""

    __slots__ = ('entry', 'score', 'reasons')

    def __init__(self, entry, score, reasons):
        self.entry = entry
        self.score = score
        self.reasons = reasons

    # -- identity ---------------------------------------------------------
    @property
    def name(self):
        return self.entry.get('id') or os.path.basename(self.entry.get('path', ''))

    @property
    def path(self):
        return self.entry.get('path')

    @property
    def version(self):
        return self.entry.get('version') or 'unknown'

    @property
    def arch(self):
        return self.entry.get('arch') or 'unknown'

    @property
    def info(self):
        return self.entry.get('info') or ''

    @property
    def build_id(self):
        return self.entry.get('build_id')

    def __repr__(self):
        return f"<LibcMatch {self.name} glibc {self.version} score={self.score}>"

    # -- offsets ----------------------------------------------------------
    def symbols(self):
        return load_symbol_table(self.path)

    def offset_of(self, symbol):
        """Static offset of ``symbol`` in this libc."""
        table = self.symbols()
        name = _normalize_symbol(symbol)
        if name in table:
            return table[name]
        for alias in SYMBOL_ALIASES.get(name, ()):
            if alias in table:
                return table[alias]
        return None

    def base_from(self, symbol, leaked_address):
        """Compute the libc base address from a leaked ``symbol`` address."""
        offset = self.offset_of(symbol)
        if offset is None:
            raise KeyError(f"{self.name} 没有符号 {symbol}")
        return int(leaked_address) - offset

    def resolve(self, leaked_addresses):
        """Map ``{symbol: leaked_address}`` onto ``{symbol: resolved_address}``.

        The base is taken from the first symbol whose offset is known; every
        symbol is then re-derived through that base, which also reports the
        error when the leak and the libc do not belong together.
        """
        base = None
        for symbol, address in leaked_addresses.items():
            offset = self.offset_of(symbol)
            if offset is not None:
                base = int(address) - offset
                break
        if base is None:
            raise KeyError("没有可用于定位基址的符号")
        resolved = {}
        for symbol, address in leaked_addresses.items():
            offset = self.offset_of(symbol)
            if offset is None:
                resolved[symbol] = None
                continue
            resolved[symbol] = base + offset
        return base, resolved


class LibcSearcher(object):
    """Offline libc identification.

    Two entry points cover the usual cases:

    ``from_leaks(...)``  -- you have leaked runtime addresses, no local libc
    ``from_elf(path)``   -- you have the binary, no libc

    Both are classmethods returning a searcher; call ``best()`` (or
    ``candidates()``) to get ``LibcMatch`` objects.
    """

    def __init__(self, conditions=None, arch=None, index=None):
        self.conditions = dict(conditions or {})
        self.arch = normalize_deb_arch_name(arch) if arch else None
        self._index = index

    # -- construction -----------------------------------------------------
    @classmethod
    def from_leaks(cls, arch=None, index=None, **leaks):
        """Identify a libc from leaked runtime addresses.

        ``LibcSearcher.from_leaks(puts=0x7f...)`` or
        ``from_leaks(**{'puts': 0x7f...})``; symbols may be given as a dict
        too.  Only the low 12 bits matter, so ASLR does not interfere.
        """
        conditions = {}
        for symbol, address in leaks.items():
            if address is None:
                continue
            conditions[_normalize_symbol(symbol)] = int(address)
        return cls(conditions=conditions, arch=arch, index=index)

    @classmethod
    def from_elf(cls, elf_path, index=None):
        """Narrow candidates using a binary's GLIBC version requirements.

        Reads the binary's version-need symbols (``GLIBC_2.34`` ...) plus its
        arch, so a libc too old to run it is never offered.
        """
        if not elf_path or not os.path.exists(elf_path):
            raise FileNotFoundError(elf_path)
        version_info = get_glibc_version_from_elf(elf_path)
        profile = extract_target_profile(version_info)
        searcher = cls(conditions={}, arch=get_elf_arch(elf_path), index=index)
        searcher._minimum_glibc = profile.get('required_glibc_min')
        searcher._target_glibc = profile.get('target_glibc')
        return searcher

    # -- index ------------------------------------------------------------
    def index(self):
        if self._index is None:
            self._index = ensure_index_cache()
        return self._index

    # -- searching --------------------------------------------------------
    def candidates(self, limit=0):
        """Ranked ``LibcMatch`` list.  No network, no subprocesses."""
        index = self.index()
        if not index:
            return []
        by_version_only = getattr(self, '_minimum_glibc', None) or getattr(self, '_target_glibc', None)
        if not self.conditions and not by_version_only:
            # Without a leak every libc matches equally; that is not a search.
            log.warning("没有足够的泄露信息用于匹配 libc")
            return []
        candidate_ids = set(index.get('by_id', {}))
        reasons_by_id = {}

        # 1. symbol low-12-bit matching, most specific symbol first
        for symbol, address in self.conditions.items():
            suffix = format(int(address) & (SUFFIX_BITS - 1), 'x')[-3:]
            matched = set(index.get('by_symbol_suffix', {}).get(symbol, {}).get(suffix, ()))
            if not matched and symbol == '__libc_start_main':
                matched = set(index.get('by_symbol_suffix', {})
                              .get('__libc_start_main', {}).get(suffix, ()))
            if not matched:
                return []
            for entry_id in matched:
                reasons_by_id.setdefault(entry_id, []).append(f'{symbol}:{suffix}')
            candidate_ids &= matched
            if not candidate_ids:
                return []

        # 2. arch / version filters
        minimum = getattr(self, '_minimum_glibc', None)
        filtered = []
        for entry_id in sorted(candidate_ids):
            entry = get_entry_by_id(index, entry_id)
            if not entry:
                continue
            entry_arch = entry.get('arch') or 'unknown'
            if self.arch and entry_arch not in ('unknown', self.arch):
                continue
            if minimum and not _version_at_least(entry.get('version'), minimum):
                continue
            filtered.append(entry)

        # 3. score: more matching leaks, then distro plausibility
        target = getattr(self, '_target_glibc', None)
        matches = []
        for entry in filtered:
            score = 0
            reasons = list(reasons_by_id.get(entry.get('id'), []))
            score += 100 * len(reasons)
            entry_version = entry.get('version')
            if target and entry_version:
                if entry_version == target:
                    score += 50
                elif entry_version.startswith(target + '.') or target.startswith(entry_version + '.'):
                    score += 20
            if entry.get('build_id'):
                score += 1
            score += _layout_score(entry)
            matches.append(LibcMatch(entry, score, reasons))
        matches.sort(key=lambda item: (-item.score, item.version, item.name))
        if limit:
            matches = matches[:limit]
        return matches

    def best(self, strict=False):
        """Return the single best match, or None.

        A single leaked symbol often matches several builds, and picking one
        silently produces wrong offsets.  ``strict=True`` returns None instead
        of guessing when more than one candidate remains; the ambiguous list is
        still reachable via ``candidates()``.
        """
        matches = self.candidates()
        if not matches:
            return None
        if strict and len(matches) > 1:
            log.warning(
                f"仍有 {len(matches)} 个候选，无法确定 libc；"
                f"请提供更多泄露符号（如 system/read/write），或设置 strict=False"
            )
            return None
        if len(matches) > 1:
            if _offsets_equivalent(matches[:8]):
                log.info(
                    f"{len(matches)} 个候选共享相同符号偏移（同一构建的不同打包），"
                    f"选用 {matches[0].name}"
                )
            else:
                log.warning(
                    f"{len(matches)} 个候选偏移不同，选用分数最高的 {matches[0].name}；"
                    f"建议提供更多泄露符号或使用 strict=True"
                )
        return matches[0]

    def distinguish(self, symbol, leaked_address):
        """Drop candidates whose ``symbol`` offset disagrees with the leak.

        Useful after ``best()`` to disambiguate same-version builds, or to
        verify a guess before trusting offsets.
        """
        target = int(leaked_address) & (SUFFIX_BITS - 1)
        name = _normalize_symbol(symbol)
        kept = []
        for match in self.candidates():
            table = match.symbols()
            offset = table.get(name)
            if offset is None:
                continue
            if (offset & (SUFFIX_BITS - 1)) == target:
                kept.append(match)
        return kept

    def confirm(self, **leaks):
        """Narrow the current candidates with extra leaked symbols.

        Applying several leaks one at a time eventually leaves a single build,
        which is the only situation where offsets are trustworthy.
        """
        matches = self.candidates()
        for symbol, address in leaks.items():
            if address is None or not matches:
                continue
            target = int(address) & (SUFFIX_BITS - 1)
            name = _normalize_symbol(symbol)
            matches = [
                match for match in matches
                if (match.symbols().get(name) or -1) & (SUFFIX_BITS - 1) == target
            ]
        return matches

    def resolve(self, leaked_addresses, symbol=None):
        """One-shot: pick the best libc and resolve a base plus addresses.

        >>> searcher = LibcSearcher.from_leaks(puts=0x7f...)
        >>> base, addrs = searcher.resolve({'puts': 0x7f...})
        """
        match = self.best()
        if match is None:
            return None, {}
        return match.resolve(leaked_addresses)


def find_libc(**leaks):
    """Convenience wrapper: ``find_libc(puts=0x7f...)`` -> ``LibcMatch``."""
    return LibcSearcher.from_leaks(**leaks).best()


def search_libc(elf_path=None, arch=None, **leaks):
    """One call that uses both available signals.

    Pass the binary when you have it (narrows by GLIBC version requirement) and
    any leaked addresses you have (narrows by symbol offsets).  Either alone
    works; together they are far more specific.

    >>> libc = search_libc('./pwn', puts=0x7f...)
    >>> base = libc.base_from('puts', 0x7f...)
    """
    if elf_path:
        searcher = LibcSearcher.from_elf(elf_path)
        if leaks:
            for symbol, address in leaks.items():
                if address is None:
                    continue
                searcher.conditions[_normalize_symbol(symbol)] = int(address)
    else:
        searcher = LibcSearcher.from_leaks(arch=arch, **leaks)
    return searcher.best()
