#!/usr/bin/env python3
"""Copy the text parts of deploy_pwn_template/ into libctool/templates/.

The wheel ships templates so `pip install libctool` can generate a Docker
deployment without a source checkout. The prebuilt x86-64 binaries under
bin/ and glibc/ (24 MB) stay in the repository: they are what the xinetd and
ynetd templates run, and they are not portable across architectures.

Run this after editing deploy_pwn_template/; `--check` reports drift without
writing, which is what CI uses.
"""
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
SOURCE = ROOT / 'deploy_pwn_template'
TARGET = ROOT / 'libctool' / 'templates'
SKIP_DIRS = {'bin', 'glibc'}


def is_binary(path):
    """Templates also ship prebuilt ELF samples; those do not belong in a wheel."""
    with open(path, 'rb') as handle:
        return handle.read(4) == b'\x7fELF'


def iter_sources():
    for path in sorted(SOURCE.rglob('*')):
        if not path.is_file():
            continue
        relative = path.relative_to(SOURCE)
        if SKIP_DIRS & set(relative.parts[:-1]):
            continue
        if is_binary(path):
            continue
        yield path, relative


def main(argv):
    check = '--check' in argv
    if not SOURCE.is_dir():
        print(f'no template directory: {SOURCE}', file=sys.stderr)
        return 1

    drift = []
    expected = set()
    for source, relative in iter_sources():
        expected.add(relative)
        target = TARGET / relative
        if not target.is_file() or target.read_bytes() != source.read_bytes():
            drift.append(relative)
            if not check:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)

    if TARGET.is_dir():
        for path in sorted(TARGET.rglob('*')):
            if path.is_file() and path.relative_to(TARGET) not in expected:
                drift.append(path.relative_to(TARGET))
                if not check:
                    path.unlink()

    if check:
        if drift:
            print('templates out of sync (run tools/sync_templates.py):')
            for item in drift:
                print(f'  {item}')
            return 1
        print(f'templates in sync ({len(expected)} files)')
        return 0
    print(f'synced {len(expected)} files, {len(drift)} changed')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
