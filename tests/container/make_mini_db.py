#!/usr/bin/env python3
"""Build a one-entry libc-database from the host's own libc.

The container matrix cannot download a 900 MB libc-database per image, and it
should not: matching a binary against the libc that the container itself was
built with is the smallest meaningful check (the SHA1 path must hit exactly).

usage: make_mini_db.py <db_dir> <libc_path>
"""
import os
import re
import shutil
import subprocess
import sys


def glibc_version(libc_path):
    output = subprocess.run(
        ['readelf', '--version-info', libc_path],
        capture_output=True, text=True, check=True, env={**os.environ, 'LC_ALL': 'C'},
    ).stdout
    found = {
        tuple(int(part) for part in match.split('.'))
        for match in re.findall(r'GLIBC_(\d+\.\d+)', output)
    }
    if not found:
        raise SystemExit(f'no GLIBC_ versions in {libc_path}')
    return '.'.join(str(part) for part in max(found))


def symbols(libc_path):
    # libc-database's format is "name address"; the index only keeps the last
    # three hex digits of the address, so zero padding does not matter.
    output = subprocess.run(
        ['nm', '-D', '--defined-only', libc_path],
        capture_output=True, text=True, check=True, env={**os.environ, 'LC_ALL': 'C'},
    ).stdout
    seen = set()
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        address, name = parts[0], parts[2]
        if name.startswith('GLIBC_') or not re.fullmatch(r'[0-9a-fA-F]+', address):
            continue
        # nm appends the provider version ("system@@GLIBC_2.2.5"); libc-database
        # stores the bare name and the matcher looks symbols up by that name.
        name = name.split('@', 1)[0]
        if not name or name in seen:
            continue
        seen.add(name)
        yield name, address.lower()


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    db_dir, libc_path = argv
    arch = 'amd64'
    version = glibc_version(libc_path)
    entry = f'libc6_{version}_{arch}'

    os.makedirs(db_dir, exist_ok=True)
    for stale in os.listdir(db_dir):
        os.unlink(os.path.join(db_dir, stale))

    shutil.copy2(libc_path, os.path.join(db_dir, entry + '.so'))
    with open(os.path.join(db_dir, entry + '.symbols'), 'w', encoding='utf-8') as handle:
        for name, address in symbols(libc_path):
            handle.write(f'{name} {address:0>16}\n')
    with open(os.path.join(db_dir, entry + '.info'), 'w', encoding='utf-8') as handle:
        handle.write('container-glibc\n')
    print(entry)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
