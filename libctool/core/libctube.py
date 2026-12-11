"""libctool: core / libctube.

pwntools integration for :mod:`libctool.core.libcsearch`.

The point is to remove the manual glue from an exploit:

    io = process('./pwn')
    io.recvuntil(b'puts: ')
    leaked = int(io.recvline(), 16)

    libc = LeakReader(io).leak('puts', leaked).identify()   # or read from the tube
    print(hex(libc.offset_of('system')))
    io.sendline(p64(libc.base_from('puts', leaked) + libc.offset_of('system')))

Everything degrades gracefully: without pwntools the helpers accept raw bytes
and ints, and a ``tube`` argument is only used for ``recv`` calls.
"""

import re

from .libcsearch import LibcSearcher, _normalize_symbol

# Matches 0x-prefixed hex, or bare hex long enough to be an address.
_HEX_PATTERN = re.compile(rb'0x[0-9a-fA-F]+|\b[0-9a-fA-F]{8,}\b')


def parse_address(data):
    """Extract one address from ``bytes``/``str``/``int``.

    Accepts what a leak usually looks like: ``b'0x7f5e2c48eb40'``, a bare hex
    string, the raw 8 leaked bytes, or an int already.
    """
    if data is None:
        raise ValueError('no leaked data given')
    if isinstance(data, int):
        return data
    if isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
        matches = _HEX_PATTERN.findall(raw)
        if matches:
            return int(matches[0], 16)
        # raw little-endian pointer, e.g. p64 output or recv(8)
        if len(raw) in (4, 8):
            return int.from_bytes(raw, 'little')
        raise ValueError(f'无法从数据中解析地址: {raw!r}')
    if isinstance(data, str):
        return parse_address(data.encode())
    raise TypeError(f'不支持的地址类型: {type(data)!r}')


def read_leak(tube, until=None, line=True, size=8, timeout=None):
    """Read one leaked address from a pwntools tube.

    ``until``  -- value passed to ``recvuntil`` first (the prompt before it)
    ``line``   -- read a line (default) or ``size`` raw bytes
    """
    if tube is None:
        raise ValueError('需要 pwntools tube 或直接传入地址')
    # pwntools rejects timeout=None outright, so only pass it when we have one.
    extra = {} if timeout is None else {'timeout': timeout}
    if until is not None:
        tube.recvuntil(until, **extra)
    if line:
        data = tube.recvline(**extra)
    else:
        data = tube.recvn(size, **extra)
    if not data:
        raise ValueError('tube 没有读到数据')
    return parse_address(data)


class LeakReader(object):
    """Collect leaked symbol addresses, then identify the libc and resolve.

    Each ``leak`` call either takes an explicit address or reads it from the
    attached tube::

        reader = LeakReader(io)
        reader.leak('puts')                      # recvline after current output
        reader.leak('system', until=b'system: ') # recvuntil then recvline
        libc = reader.identify()

    ``leak`` accepts ``int``/``bytes``/``str`` directly, so the object is also
    usable without pwntools.
    """

    def __init__(self, tube=None, elf_path=None, arch=None, index=None):
        self.tube = tube
        self.elf_path = elf_path
        self.arch = arch
        self.index = index
        self.leaks = {}
        self._match = None
        self._match_key = None

    # -- collecting -------------------------------------------------------
    def leak(self, symbol, address=None, until=None, line=True, size=8, timeout=None):
        """Record ``symbol``'s leaked address, reading from the tube if needed."""
        if address is None:
            address = read_leak(
                self.tube, until=until, line=line, size=size, timeout=timeout,
            )
        elif isinstance(address, (bytes, bytearray, str)):
            address = parse_address(address)
        self.leaks[_normalize_symbol(symbol)] = int(address)
        return self

    def leaked(self, **leaks):
        """Record several addresses at once."""
        for symbol, address in leaks.items():
            self.leak(symbol, address)
        return self

    # -- resolving --------------------------------------------------------
    def searcher(self):
        if self.elf_path:
            searcher = LibcSearcher.from_elf(self.elf_path, index=self.index)
            searcher.conditions.update(self.leaks)
            return searcher
        return LibcSearcher(
            conditions=self.leaks,
            arch=self.arch,
            index=self.index,
        )

    def candidates(self, limit=0):
        return self.searcher().candidates(limit=limit)

    def identify(self, strict=False):
        """Best ``LibcMatch`` for the collected leaks, or None.

        The result is cached for the current set of leaks so repeated calls
        (``base()``, ``system()``, ``bin_sh()``) search only once.
        """
        key = (tuple(sorted(self.leaks.items())), strict, self.elf_path, self.arch)
        if self._match_key == key:
            return self._match
        match = self.searcher().best(strict=strict)
        self._match = match
        self._match_key = key
        return match

    def base(self, symbol=None, address=None):
        """libc base address, derived from a leaked symbol."""
        libc = self.identify()
        if libc is None:
            return None
        if symbol is None:
            # use whichever recorded leak the libc knows
            for name, value in self.leaks.items():
                if libc.offset_of(name) is not None:
                    symbol, address = name, value
                    break
        if symbol is None:
            return None
        if address is None:
            address = self.leaks.get(_normalize_symbol(symbol))
        if address is None:
            raise KeyError(f'没有 {symbol} 的泄露地址')
        return libc.base_from(symbol, address)

    def addresses(self, *symbols):
        """Absolute addresses of ``symbols`` given the resolved base."""
        libc = self.identify()
        if libc is None:
            return {}
        base = self.base()
        if base is None:
            return {}
        result = {}
        for symbol in symbols:
            offset = libc.offset_of(symbol)
            result[symbol] = None if offset is None else base + offset
        return result

    def system(self):
        """Absolute address of ``system``."""
        return self.addresses('system').get('system')

    def bin_sh(self):
        """Absolute address of ``/bin/sh``."""
        return self.addresses('str_bin_sh').get('str_bin_sh')


def leak_and_identify(tube, symbols, elf_path=None, arch=None, index=None, strict=False):
    """Read addresses for ``symbols`` from ``tube`` and identify the libc.

    ``symbols`` is a sequence of names or ``(name, prompt_bytes)`` pairs; each
    prompt is ``recvuntil``ed before the address is read.
    """
    reader = LeakReader(tube, elf_path=elf_path, arch=arch, index=index)
    for item in symbols:
        if isinstance(item, (tuple, list)):
            name, prompt = item[0], item[1]
            reader.leak(name, until=prompt)
        else:
            reader.leak(item)
    return reader.identify(strict=strict)
