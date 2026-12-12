# Remote debugging

[Docs index](README.md) · [English README](../README.md) · [中文 README](../README_CN.md)

`libc-tool docker --gdbserver` adds an in-container gdbserver and two host-side files:
`debug.gdb` with the runtime paths already configured, and `debug.sh`, a wrapper that starts GDB
with that script. The debug port is published on host loopback only; the challenge still listens on
the normal service port.

```bash
libc-tool docker -y --gdbserver --port 10001 --gdb-port 1234 ./pwn
nc 127.0.0.1 10001        # keep this connection open
./.libc_tool_docker_pwn/debug.sh
```

`--gdb-port` has no effect without `--gdbserver`. Ports are checked before generation; if either is
occupied, a free port is chosen (or offered interactively) and the generated files use it.

## Connection flow

With gdbserver enabled, the socat Dockerfile uses `max-children=1`, so at most one service
connection is handled at a time. That connection triggers `run_pwn.sh`, which:

1. runs `prepare_gdb_target.sh` when configured;
2. starts `gdbserver --once --no-disable-randomization` on `0.0.0.0:<gdb-port>`;
3. listens for a GDB client on the debug port.

The challenge process is therefore started by the **service port**, not by GDB. Connect to the
service port first and keep the socket open; then run `debug.sh`. If no service client is connected,
there is no gdbserver to attach to. Because gdbserver runs with `--once`, a later session needs a
new service connection.

`debug.sh` is a thin wrapper:

```bash
script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export LIBC_TOOL_DEPLOY_DIR="$script_dir"
exec gdb -q -x "$script_dir/debug.gdb" "$@"
```

A host `gdb` installation is required; the tool does not provide one. `LIBC_TOOL_DEPLOY_DIR`
overrides the directory used to resolve the bundle paths when `debug.gdb` is loaded manually.

## Retry behaviour

The generated `debug.gdb` contains a `libc_tool_remote` command and calls it once at load. It
attempts `target remote 127.0.0.1:<gdb-port>` every 0.25 seconds until the wait budget expires.
The budget is read from `LIBC_TOOL_GDB_WAIT` (seconds, default `10`, clamped to `0`-`300`;
invalid values fall back to `10`). GDB's own connection settings are lowered to
`set tcp connect-timeout 1` and `set remotetimeout 5`, so a missing gdbserver fails fast instead of
hanging.

When the budget runs out, GDB prints a hint to keep one client connected to
`127.0.0.1:<service-port>` and run `libc_tool_remote` again. The command stays defined, so after
starting the service connection you can retry from the GDB prompt without reloading the script:

```gdb
libc_tool_remote
```

## What `debug.gdb` sets

`debug.gdb` runs entirely on the host. Paths below are relative to the deploy directory
(`$LIBC_TOOL_DEPLOY_DIR`): `bundle/challenge`, `bundle/runtime`, and the bundled ELF.

| Setting | Value |
|---|---|
| `set sysroot` | `bundle/` (the common parent of `challenge/` and `runtime/`) |
| `set solib-search-path` | `bundle/runtime:bundle/challenge` |
| `set debug-file-directory` | `bundle/runtime/debug` when it exists, else `bundle/runtime` |
| `directory` | `bundle/challenge`, plus the glibc source directory when `--src`/`--src-dir` was used |
| `set substitute-path /challenge` | `bundle/challenge` |
| `set substitute-path /runtime` | `bundle/runtime` |
| `set substitute-path /tmp/libc_tool_runtime_extra` | `bundle/runtime` |
| `file` | the ELF inside `bundle/challenge` |
| `sharedlibrary` | re-run automatically on every stop event |
| `set remote exec-file` | `/tmp/libc_tool_exec_<elf name>` when gdbserver is enabled |

Other defaults are `set pagination off`, `set confirm off`, `set breakpoint pending on`,
`set auto-solib-add on`, `set print thread-events off`, `set disable-randomization off` (see
below), `set follow-fork-mode parent`, and `set detach-on-fork on`. Without `--gdbserver` the same
file is generated without `target remote`, and a comment suggests regenerating with the flag.

Before gdbserver starts, `prepare_gdb_target.sh` copies the challenge ELF to
`/tmp/libc_tool_exec_<name>`, creates the interpreter symlink the ELF expects, and copies non-core
libraries into `/tmp/libc_tool_runtime_extra`. Core libraries stay on `/runtime`, so the container
runs the unpatched ELF with `LD_LIBRARY_PATH=/tmp/libc_tool_runtime_extra:/runtime:/challenge`.
This is why the remote exec file and the extra substitute-path exist.

## gdbserver flags and ASLR

gdbserver is started as:

```bash
gdbserver --once --no-disable-randomization 0.0.0.0:<gdb-port> <target>
```

- `--once` serves one debug session. When GDB detaches or disconnects, gdbserver exits; the next
  attempt needs a new service connection.
- `--no-disable-randomization` keeps ASLR on. Unprivileged containers cannot call
  `personality(ADDR_NO_RANDOMIZE)`, so trying to disable randomization would fail or print a
  warning. The generated `debug.gdb` matches this with `set disable-randomization off`.

ASLR remains active, so the libc base is randomized per run. Use symbol breakpoints or leak the
base at runtime; addresses recorded from a previous connection will not hold.

A `TIMEOUT` value (default `300` seconds) wraps gdbserver in `timeout`, so a debug session is
bounded like a normal connection.

## Fork behaviour

The defaults follow the parent process and detach the child, which suits shell-based launchers that
fork helpers. Change them from the GDB prompt when a challenge forks the interesting process:

```gdb
set follow-fork-mode child
set detach-on-fork off
catch fork
```

These commands are not persisted by `debug.gdb`; add them on the command line with
`debug.sh -ex 'set follow-fork-mode child'` or edit the generated file.

## Source-level debugging

Symbols alone give function names and backtraces. To step through glibc source, add `--src` (or
point at an existing tree with `--src-dir`):

```bash
libc-tool docker -y --gdbserver --src ./pwn
libc-tool docker -y --gdbserver --src-dir ~/glibc-2.35 ./pwn
```

`--src` downloads the `glibc-source` package matching the selected libc, about 22 MB to download
and about 300 MB unpacked. The default destination is `<elf dir>/glibc-src`; when the ELF directory is
also the challenge directory, that tree is inside the challenge copy, so it is copied into the
bundle as well. `--src-dir` uses a tree in place and requires it to exist. `--src-force` re-unpacks
over an existing destination.

The version check matters. The source package's upstream GLIBC version (the part before the Debian
revision) is compared with the GLIBC release embedded in the libc. On a mismatch the tool prints a
warning and skips the source download instead of showing source lines that do not match the binary.
A failed lookup or download also leaves `source_dir` empty; the deployment is still generated, just
without sources.

The command prints the `directory <source_dir>` line it added, and `debug.gdb` receives the quoted
form plus a substitute-path mapping:

```gdb
directory "<source_dir>"
set substitute-path "/build/glibc" "<source_dir>"
```

The second command maps glibc's embedded build path onto the unpacked tree so `list` resolves the
file behind an address. `--src` works only for glibc; it needs a usable libc, which comes from the
candidate, `--libc`, or `runtime/libc.so.6` of the selected runtime directory.

Sources and symbols are independent:

- **Symbols** come from the runtime's `debug/` directory, populated by `libc6-dbg`, `libc6-dbgsym`,
  or debuginfod during runtime download. `debug-file-directory` points there and supplies function
  names, types, and line tables.
- **Source** is the glibc source tree referenced by those line tables. It is optional, large, and
  only affects whether GDB can display the corresponding text.

Neither mechanism changes the challenge ELF, the bundled loader, or the container command.

## Limitations

- Debugging needs gdb installed on the host and `docker compose` for the deployment.
- gdbserver is reachable only through the loopback-published port; there is no remote host
  exposure.
- Source-level debugging applies to glibc only, and only when a matching source package exists for
  the libc's distribution and release.
- ASLR cannot be disabled in the unprivileged container; breakpoints and base-independent
  reasoning are required.
