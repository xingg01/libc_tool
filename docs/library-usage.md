# Library usage

[Docs index](README.md) · [English README](../README.md) · [中文 README](../README_CN.md)

The package is importable as a library, which makes it usable inside an exploit script. The
matching path is the same one the CLI uses, so results agree with `libc-tool find`, and it stays
offline: no network, no subprocess for the search itself.

```python
from libctool import LibcSearcher, search_libc
```

## Choosing an entry point

| You have | Use |
|---|---|
| Only leaked runtime addresses | `LibcSearcher.from_leaks(...)` |
| Only the challenge ELF | `LibcSearcher.from_elf(path)` |
| Both | `search_libc(elf_path, **leaks)` |

```python
# Leaked addresses only. Only the low 12 bits of each address matter, so ASLR
# does not change the result.
libc = LibcSearcher.from_leaks(arch='amd64', puts=0x7f5e2c48eb40).best()

# ELF only: the binary's GLIBC version requirement narrows the candidate set.
libc = LibcSearcher.from_elf('./pwn').best()

# Together: the most specific result.
libc = search_libc('./pwn', puts=0x7f5e2c48eb40)
```

`search_libc` returns the chosen `LibcMatch` or `None`. `find_libc(**leaks)` is the same shortcut
without an ELF.

## Offsets and base

A `LibcMatch` carries the matched entry, and `offset_of` reads the symbol table shipped with the
database entry.

```python
libc.offset_of('system')          # static offset, None when the symbol is absent
libc.base_from('puts', 0x7f5e2c48eb40)
libc.resolve({'puts': 0x7f5e2c48eb40})
```

`resolve` derives the base from the first symbol it can find an offset for, then re-derives every
input address through that base. A value that does not line up means the leak and the libc do not
belong together, which is the point of resolving more than one symbol.

```python
base, addresses = libc.resolve({'puts': 0x7f5e2c48eb40, 'read': 0x7f5e2c4c1f10})
print(hex(base + libc.offset_of('system')))
print(hex(base + libc.offset_of('str_bin_sh')))
```

## Ambiguity

One leaked symbol is often not enough: several builds share the same low bits for that symbol.
`best()` reports the ambiguity and picks the highest-scoring candidate. `best(strict=True)` returns
`None` instead of guessing.

```python
libc = LibcSearcher.from_leaks(puts=leaked).best(strict=True)
```

When the remaining candidates have identical symbol offsets (the same build repackaged), the tool
says so and any of them yields the same offsets. Otherwise, add leaks or filter explicitly:

```python
searcher = LibcSearcher.from_leaks(puts=leaked)

searcher.candidates(limit=10)             # ranked list
searcher.confirm(system=leaked_system)    # keep candidates consistent with another leak
searcher.distinguish('read', leaked_read) # keep candidates whose read offset matches
```

All of these read the local index only.

## Reading leaks from a pwntools tube

`LeakReader` wraps a tube and records addresses as they arrive.

```python
from pwn import *
from libctool import LeakReader

io = process('./pwn')

reader = LeakReader(io, arch='amd64')
reader.leak('puts', until=b'puts: ')
reader.leak('system', until=b'system: ')

print(hex(reader.base()))
print(hex(reader.system()))
print(hex(reader.bin_sh()))

io.sendline(p64(reader.system()))
```

`leak` reads one address and returns the reader, so calls chain:

| Call | Reading behaviour |
|---|---|
| `leak('puts')` | `recvline`, then parse the address from the text |
| `leak('puts', until=b'puts: ')` | `recvuntil(prompt)` first, then `recvline` |
| `leak('puts', line=False, size=8)` | `recvn(8)` and parse little-endian |
| `leak('puts', 0x7f...)` | record the given address, read nothing |

Addresses can also be supplied without a tube:

```python
reader = LeakReader(arch='amd64').leaked(puts=0x7f5e2c48eb40, system=0x7f5e2c45c560)
libc = reader.identify()
base = reader.base()
```

`addresses(*symbols)` returns absolute addresses for arbitrary symbols once the base is known.
`identify()` caches the match for the current leak set, so `base()`, `system()`, and `bin_sh()` run
one search between them.

Batch form:

```python
from libctool import leak_and_identify

libc = leak_and_identify(
    io,
    [('puts', b'puts: '), ('system', b'system: ')],
    arch='amd64',
)
```

Each `(name, prompt)` pair is `recvuntil`ed before its address is read.

Without pwntools installed, `LeakReader` still works with explicit addresses; only tube reading is
unavailable.

## Choosing the database

The library uses the same database discovery as the CLI: `LIBC_TOOL_DB_PATH`, otherwise
`<checkout>/../libc-database/db`, otherwise `~/CtfTools/libc-database/db`. Pass `index=` to
`from_leaks` / `from_elf` / `LeakReader` to inject an already-loaded index and skip discovery.

Building the index on first use writes `<db>/.index_cache.json`; see
[libc-detection.md](libc-detection.md#the-index-cache).
