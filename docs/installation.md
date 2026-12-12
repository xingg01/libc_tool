# Installation

[Docs index](README.md) · [English README](../README.md) · [中文 README](../README_CN.md)

`libc_tool` runs on Linux, needs Python 3.9 or newer, and consumes a local
[libc-database](https://github.com/niklasb/libc-database) checkout — no database is bundled. Two paths:

- `pip install .` — wheel install that registers the `libc-tool` console script; system packages and the database are up to you.
- `bash install.sh` — system packages, virtualenv, `pip install`, database sync, optional native core, entry symlink, self-check.

Both install the same `libctool` package and `libc-tool = libctool.cli:main` entry point. A checkout can
also run `./bin/libc_tool <cmd>`; an installed copy can use `python3 -m libctool <cmd>`.

## Requirements

- Python 3.9+ with `pip`; `python3-venv` on Debian/Ubuntu when `install.sh` creates the virtualenv.
- `pwntools>=4.9` (declared in `pyproject.toml`); `find`, `download`, `patch` and `rebuild-index` refuse to run without it.
- `binutils` (`readelf`, `objdump`, `strings`, `ar`), `patchelf`, `elfutils` (`eu-unstrip`) — see
  [External commands](#external-commands).
- Docker with Compose v2 (`docker compose`) or `docker-compose` for `docker`; host `gdb` for remote debugging.

## Install with pip

```sh
python3 -m pip install .            # zstd support is optional
python3 -m pip install ".[zstd]"    # needed for data.tar.zst Debian packages
```

The wheel carries the package and text templates in `libctool/templates/**`; the prebuilt x86-64 helpers in
`deploy_pwn_template/*/deploy/bin` and the `glibc/` trees are not shipped, so the alpine `+patchelf` /
`+patchelf2` templates need a checkout or copied assets.

## Install with install.sh

```sh
bash install.sh --help
bash install.sh
```

Steps: package-manager detection, system packages, Python check, virtualenv, `pip install`, database sync,
optional core build, `libc-tool` symlink, verification (`--help`, `core-info`), optional index rebuild,
summary. Commands run directly as root and through `sudo` otherwise; `--skip-system-deps` skips them.

Downloads do not print to the terminal. Package-manager output and pip output go to
`${XDG_CACHE_HOME:-~/.cache}/libctool/install/*.log`, and one progress line replaces them:

```
  [================      ] 69/73  94% apt install 5s
```

On a terminal the line is redrawn in place; when output is redirected (CI, `tee`), a line is printed
every few seconds while the count changes. The total comes from what each tool can report: apt and
pacman count packages up front with a dry run, dnf, apk and zypper expose an `N/M` counter, and pip
has none, so its bar counts completed downloads. A failed step prints the last lines of its log.

| Flag | Effect |
| --- | --- |
| `--with-core` | Install mcpp if missing, run `mcpp build --release`, copy `libc_tool_core` to `$PREFIX/bin` and next to the installed package. |
| `--without-core` | Do not build the native core (default). |
| `--venv DIR` | Virtualenv location (default `~/.local/share/libc-tool/venv`). |
| `--system` | Install into the current interpreter, no virtualenv. Passes `--break-system-packages` to pip, which PEP 668 distros require. |
| `--prefix DIR` | Directory for the `libc-tool` symlink (default `~/.local`). |
| `--no-zstd` | Do not request the `zstd` extra. |
| `--db DIR` | libc-database `db` path to sync (default `~/CtfTools/libc-database/db`); the repository is its parent. |
| `--without-db` | Do not install or sync libc-database. |
| `--db-categories "C1 C2"` | Categories passed to libc-database's `./get` (default `ubuntu`). |
| `--db-proxy URL` | GitHub proxy prefix for cloning (default `https://gh-proxy.com/`). |
| `--no-db-proxy` | Clone directly from GitHub. |
| `--rebuild-index` | Rebuild the index cache after installing. |
| `--skip-system-deps` | Never call the package manager. |

### System packages

`binutils patchelf elfutils ca-certificates` are installed on every distro; `binutils` supplies
`readelf`, `objdump`, `strings` and `ar`, `elfutils` supplies `eu-unstrip`.

| Package manager | Base Python packages | `--with-core` adds |
| --- | --- | --- |
| apt | `python3 python3-venv python3-pip` | `gcc g++ make` |
| dnf | `python3 python3-pip` | `gcc gcc-c++ make` |
| pacman | `python python-pip` | `gcc make` |
| zypper | `python3 python3-pip` | `gcc g++ make` |
| apk | `python3 py3-pip` | `gcc g++ make musl-dev` |

Unless `--without-db` is given it also installs `wget perl zstd file` (used by libc-database's `get`) and
`git` (also pulled in by `--with-core`). Invocations: apt `apt-get update` + `install -y
--no-install-recommends`; dnf `install -y`; pacman sets `ParallelDownloads = 1` when `/etc/pacman.conf` is
writable, then `-Sy --noconfirm --disable-download-timeout --needed` (no full upgrade); zypper
`--non-interactive install`; apk `add --no-cache`.

## The optional zstd extra

The `zstd` extra is the Python dependency `zstandard`. Debian/Ubuntu `.deb` payloads may be stored as
`data.tar.zst`, and `libctool/core/runtime.py` raises `data.tar.zst requires the Python zstandard package`
when it cannot decompress one. `install.sh` requests `.[zstd]` by default and retries a plain install if
that fails; `--no-zstd` skips it and `doctor` reports the module as an optional warning.

## External commands

| Command | Needed for | Notes |
| --- | --- | --- |
| `readelf` | ELF analysis in `find`, `download`, `patch`, `doctor` | headers, dynamic tags, sections, `--version-info`, `.comment`; missing = `doctor` error |
| `objdump` | ABI/version inference in `find`, `download`, `patch` | `objdump -T` symbol dump; missing = `doctor` error |
| `strings` | GCC/distro and ABI version inference | missing = `doctor` error |
| `patchelf` | `patch`, `restore` | interpreter, rpath and `DT_NEEDED` rewrites; missing = `doctor` warning |
| `eu-unstrip` | `download` | merges a debug file into the runtime libc; without it the debug-only libc is saved as `*.debug` |
| `ar` | `.deb` extraction | only when the Python `unix_ar` module is unavailable |
| `docker compose` / `docker-compose` | `docker` | Compose v2 preferred; not checked by `doctor` |
| `mcpp` | native core build | install time only, via `--with-core` or manually |

## libc-database

`find` reads `db/<id>.so`, `db/<id>.symbols`, `db/<id>.info` and `db/<id>.url`, and writes its index cache
to `<db>/.index_cache.json`; nothing else is modified. `LIBC_TOOL_DB_PATH` points at `db`, not the repository root.

Unless `--without-db` is given, `install.sh` syncs through `python3 -m libctool.core.dbsync`:

1. If `get` is absent, clone with `git clone --depth 1` (default
   `https://gh-proxy.com/https://github.com/niklasb/libc-database.git`; falls back to GitHub directly).
2. Run `bash get <categories>` in the checkout (default `ubuntu`).
3. Redirect `get` output to `~/.cache/libctool/dbsync.log` (honours `XDG_CACHE_HOME`) and show a one-line
   `stderr` progress bar driven by `-> ID: ...` lines; failures print the log path.

A failed sync makes `install.sh` warn and continue. Retry with:

```sh
python3 -m libctool.core.dbsync --repo ~/CtfTools/libc-database --categories ubuntu
```

`dbsync` also accepts `--proxy URL`, `--no-proxy`, `--log PATH`, `--no-progress` and `--no-clone`; the
manual equivalent:

```sh
git clone --depth 1 https://github.com/niklasb/libc-database.git ~/CtfTools/libc-database
cd ~/CtfTools/libc-database
./get ubuntu
./get debian
```

`./get` itself needs `wget`, `perl`, `zstd` and `file`.

## Environment variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `LIBC_TOOL_DB_PATH` | `~/CtfTools/libc-database/db`, or `<checkout>/../libc-database/db` if it exists | libc-database `db` directory |
| `LIBC_TOOL_INDEX_CACHE` | `<LIBC_TOOL_DB_PATH>/.index_cache.json` | index cache file |
| `LIBC_TOOL_CORE` | unset | native core binary; first entry in the lookup order |
| `LIBC_TOOL_CACHE_DIR` | pwntools' cache directory | download cache (packages, repository indexes, libcdb) |
| `LIBC_TOOL_TEMPLATE_ROOT` | `~/CTF/deploy_pwn_template` | template root, used only when no checkout/bundled templates are found |
| `LIBC_TOOL_DEPLOY_DIR` | start directory of the generated `debug.gdb` | deploy directory the generated debug scripts resolve `bundle/` against; `debug.sh` exports its own |
| `LIBC_TOOL_DOWNLOAD_TIMEOUT` | `120` | seconds for the pwntools libc download before the repository fallback |
| `LIBC_TOOL_INDEX_TTL` | `21600` (6 h) | reuse window for cached repository `Packages` indexes; `0` revalidates every time (a network failure still falls back to the cached copy) |
| `LIBC_TOOL_GDB_WAIT` | `10` | seconds `debug.sh` retries the gdbserver connection |
| `LIBC_TOOL_DISABLE_TUI` | unset | `1` disables the `prompt_toolkit` selector, leaving numbered prompts |
| `LIBC_TOOL_DOCTOR_OFFLINE` | unset | any non-empty value (use `1`) skips network probes and downgrades them to warnings |
| `PWN_UBUNTU_ARCHIVE_URL` | `https://archive.ubuntu.com` | Ubuntu archive root |
| `PWN_UBUNTU_SECURITY_URL` | `https://security.ubuntu.com` | Ubuntu security root |
| `PWN_UBUNTU_OLD_RELEASES_URL` | `https://old-releases.ubuntu.com` | Ubuntu EOL root |
| `PWN_UBUNTU_DDEBS_URL` | `https://ddebs.ubuntu.com` | Ubuntu debug-symbol root |
| `PWN_DEBIAN_ARCHIVE_URL` | `https://deb.debian.org/debian` | Debian archive root |
| `PWN_DEBIAN_SECURITY_URL` | `https://security.debian.org/debian-security` | Debian security root |
| `PWN_DEBIAN_OLD_RELEASES_URL` | `https://archive.debian.org/debian` | Debian archive root |
| `PWN_DEBIAN_OLD_SECURITY_URL` | `https://archive.debian.org/debian-security` | Debian archive security root |
| `PWN_DEBIAN_DEBUG_URL` | `https://deb.debian.org/debian-debug` | Debian debug-symbol root |
| `PWN_DEBIAN_OLD_DEBUG_URL` | `https://archive.debian.org/debian-debug` | Debian archive debug-symbol root |

Docker ports are CLI defaults rather than environment variables: `--port` 10001 and `--gdb-port` 1234.

### Mirror overrides

Ubuntu roots get `/ubuntu` appended unless the value already ends with it, so a host root is enough;
Debian roots are used verbatim, so include the full path:

```sh
export PWN_UBUNTU_ARCHIVE_URL=https://mirrors.tuna.tsinghua.edu.cn          # -> .../ubuntu/dists/...
export PWN_UBUNTU_SECURITY_URL=https://mirrors.tuna.tsinghua.edu.cn
export PWN_DEBIAN_ARCHIVE_URL=https://mirrors.tuna.tsinghua.edu.cn/debian
```

## Native core

Optional. The C++23 build (`cpp/src/*.cppm`, binary `libc_tool_core`) accelerates ELF inspection, ABI token
extraction, package index filtering and index cache building; without it the same work runs in pure Python.
Build with `--release`: the dev profile is roughly 60x slower on an index build.

```sh
cd cpp && mcpp build --release
```

If mcpp is missing:

```sh
curl -fsSL https://raw.githubusercontent.com/openxlings/xlings/main/tools/other/quick_install.sh | bash
xlings install mcpp -y
```

`install.sh --with-core` performs the bootstrap and build, then copies the binary to
`$PREFIX/bin/libc_tool_core` and to the installed package directory. The tool finds it automatically;
`libc-tool core-info` prints the resolved path or warns that the Python fallback is active, and
`LIBC_TOOL_CORE` overrides the lookup.

## Post-install check

Run `libc-tool doctor`; it takes no arguments and exits non-zero when a required check fails. It checks
Python and locale, `pwntools` (error when missing), `readelf`/`objdump`/`strings` (required), `patchelf`
(warning), the database directory (required) and index cache (warning), a writable cache directory, and TCP
probes to the Ubuntu/Debian mirrors, `launchpad.net` and `libc.rip` — only `archive.ubuntu.com` is required.

```sh
LIBC_TOOL_DOCTOR_OFFLINE=1 libc-tool doctor
```

Probes are then skipped and reported as warnings, so only local failures remain.

## Troubleshooting

**Missing pwntools.** `find`, `download`, `patch` and `rebuild-index` abort at startup when importing `pwn`
fails; `doctor` reports `python_module:pwn` as an error. Install it into the interpreter that runs the tool,
for example `~/.local/share/libc-tool/venv/bin/python -m pip install 'pwntools>=4.9'`, or rerun `install.sh`.

**No index cache.** The first `find`/`download`/`patch` after a sync builds `<db>/.index_cache.json` and
prints a notice; this is expected. `libc-tool rebuild-index` rebuilds it (with the native core when
present), as does `install.sh --rebuild-index`; `clear-cache` removes the file and is the fix for corruption.

**pacman "Operation too slow" (Arch).** `install.sh` sets `ParallelDownloads = 1` when `/etc/pacman.conf` is
writable and passes `--disable-download-timeout`, because parallel fetches stall behind a rate-limited proxy.

**Database sync failed.** The install continues without a database. Inspect
`~/.cache/libctool/dbsync.log`, fix GitHub access or pass `--db-proxy`, then rerun the printed retry command.

**`--with-core` cannot find the core.** The binary is not where the lookup expects it, or mcpp was not on
`PATH`. Rerun `cd cpp && mcpp build --release`, check `libc-tool core-info`, and set `LIBC_TOOL_CORE` if needed.
