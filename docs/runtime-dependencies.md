# Runtime acquisition and dependency resolution

[Docs index](README.md) · [English README](../README.md) · [中文 README](../README_CN.md)

`libc-tool download` turns a selected libc database entry into a runnable
directory: the runtime libc, its loader, debug symbols when available, and the
`DT_NEEDED` libraries the target ELF needs but the directory does not yet
provide. `patch` and `docker` reuse the same acquisition code. This page covers
the runtime layout, the download chain, dependency resolution, ABI checks, and
package integrity.

## Runtime libc versus debug symbols

A loadable `libc.so.6` must have a `.dynamic` section. `copy_runtime_libc`
rejects files without one, and `copy_shared_object_artifacts` checks the same
condition when copying from a downloaded package tree.

Debug packages sometimes ship a symbol-only ELF that has no `.dynamic`. Such a
file cannot replace the runtime libc. When the copy helper encounters it under
the runtime name, the file is written as `<name>.debug` instead
(`copy_debug_only_artifact`). It can then be merged into the runnable libc.

Merging uses `eu-unstrip`:

```
eu-unstrip -o <tmp> <runtime libc> <debug file>
```

The output must exist, contain `.debug_info` or `.symtab`, and keep the runtime
libc's mode bits; it then replaces the libc atomically. If `eu-unstrip` is not
installed, the merge fails with a warning and the runtime libc remains as it
was. If the debug package instead carries a full unstripped libc that still has
`.dynamic`, that file is copied over the target directly.

An already merged libc is not overwritten by the original source libc. When
`copy_runtime_libc` runs with `overwrite=False` and finds a target with the same
build ID that already has debug symbols, it skips the copy. Other copies are
non-destructive by default; a call intentionally replaces a library only when a
dependency package passed the ABI checks, or when the download tree carries an
unstripped libc and `overwrite=True` is used.

Failure to obtain symbols is not fatal. `download_and_extract_libc_package_with_debug`
returns the extracted package with a warning when no debug package is found or
the merge fails, and `download_and_setup_libc` only warns that the libc is
stripped. Dependency resolution then continues normally, because a stripped
`libc.so.6` is still valid at runtime.

## Download chain

The selected candidate supplies a libc path and, when the index recorded it, a
Debian/Ubuntu package URL. `download_and_setup_libc` proceeds as follows:

1. **pwntools libcdb.** `libcdb.download_libraries(libc_path)` runs under
   `call_with_timeout` with `LIBC_TOOL_DOWNLOAD_TIMEOUT` seconds (default 120).
   A timeout or exception is logged and is not fatal; it moves to the
   fallback.
2. **Stored package metadata.** If the candidate has `package_url`, that `.deb`
   is downloaded directly and its debug package is fetched as well.
3. **Matching local libc.** If no candidate metadata exists, the tool identifies
   the libc file against Ubuntu and Debian repository indexes. A local
   libc-database `.url` file beside the entry is used first; otherwise the
   distribution release is inferred from the libc and the matching
   `libc6`/`libc6-dbg` package is looked up in the package indexes.
4. **Debug symbols.** After the libc package is extracted, the matching
   `libc6-dbg` or `libc6-dbgsym` package is fetched, or pwntools' `unstrip_libc`
   path is used, which can consult debuginfod. The result is merged with
   `eu-unstrip` as described above.

If all libc sources fail, the command exits with a failure; it does not leave a
partial runtime directory. Once a directory is available, shared objects are
copied with the dynamic-section requirement, the input libc is copied under
`libc.so.6` and its versioned name when it is a separate file, and the tool
verifies that `<target>/libc.so.6` exists and has `.dynamic`. The SHA256 and
`GNU C Library` string of the source and copied libc are printed for
verification.

`--output-dir` selects the destination; otherwise it is `libc_dir` next to the
input file or the reference ELF.

## Reference ELF and DT_NEEDED resolution

Dependencies are resolved against a reference ELF. `download --elf` supplies it
explicitly; `patch` and `docker` use their positional target. Without one:

- If the input is an ELF, that file is the reference.
- If the input is a libc, the tool looks in the same directory for an ELF whose
  `DT_NEEDED` includes `libc.so.6`. A single candidate, or a single executable
  among several, is selected automatically. Ambiguity produces a warning and
  extra-dependency completion is skipped.

`get_missing_needed_libraries` walks the reference ELF's `DT_NEEDED` list and
compares it with the names present in the runtime directory. `libc.so.6` is
skipped because it is the runtime itself. For a library that is present, the
tool locates the actual file and validates it; a library is only considered
satisfied when both checks below pass. Otherwise it is reported missing and a
package is downloaded.

For each missing/suspicious soname, `SONAME_PACKAGE_HINTS` and
`--package-hint` map the soname to package names. Built-in hints include:

| SONAME | Package candidates |
| --- | --- |
| `libstdc++.so.6` | `libstdc++6` |
| `libgcc_s.so.1` | `libgcc1`, `libgcc-s1` |
| `libseccomp.so.2` | `libseccomp2` |

Generic names are derived by splitting `<stem>.so.<abi>` into `<stem><abi>`,
`<stem>-<abi>`, and `<stem>`. `--package-hint` accepts `SONAME=PKG1,PKG2`
(repeatable) and prepends its packages to those guesses; it does not replace
them.

`--extra-needed SONAME` adds a soname to the check even when the ELF does not
reference it, for runtimes that load libraries with `dlopen`. `--extra-package
PKG` downloads a named package directly and copies every shared object with a
dynamic section; it does not consult the ELF's sonames, so it is the blunt
instrument for optional plugins.

## ABI validation

A present library must satisfy two independent version checks before it is
accepted.

**ABI version tokens.** `libstdc++.so.6` requirements are the `GLIBCXX_*` and
`CXXABI_*` tokens; `libgcc_s.so.1` requirements are `GCC_*`. They come from
`readelf --version-info` on the reference ELF, per `File:` block, with a
fallback scan of the `readelf` and `objdump` text when the version-info output
is unavailable or incomplete. The native core provides the same token
extraction. A candidate library provides the union of tokens found in its
version-info, strings, and `objdump -T` output.

**Runtime libc compatibility.** A candidate library may also link against
`libc.so.6` symbol versions. The tool extracts its `GLIBC_*` requirements and
compares them with the `GLIBC_*` versions the selected runtime libc provides.
This is what stops a host `libstdc++.so.6` that satisfies every `GLIBCXX_*`
requirement but was built against a newer glibc: its `GLIBC_2.38` import cannot
be satisfied by a 2.31 runtime libc, so the candidate is rejected.

Rejection is per package, not fatal. The downloader logs the reason (missing
versions, no dynamic section, missing runtime libc) and proceeds to the next
package URL/index entry for the same soname. When no candidate remains, it
warns that no package was found or that none satisfied the version
requirements.

## Package integrity and caching

Package metadata is parsed from Debian control entries while searching the
repository indexes: `Filename`, `Package`, `Version`, `Architecture`, `SHA256`,
and `Size`. The SHA256 is normalized to lowercase, `Size` is converted to an
integer, and both are remembered with the package URL for the later download.

Before extraction, the downloaded body is checked against that metadata:

- A size mismatch raises immediately.
- A SHA256 mismatch raises immediately.
- Either failure removes the temporary cache directory, warns, and lets the
  caller try another candidate URL.
- When the index did not supply SHA256 or Size, a warning states that only the
  downloaded content is being verified, and extraction proceeds.

Extraction is guarded against absolute paths, `..` traversal, escaping
symlinks/hardlinks, and device or FIFO members. `.deb` data is extracted with
`unix_ar` when available, otherwise with the system `ar`; `data.tar.zst`
requires the `zstandard` Python package.

Extracted packages are cached under the pwntools cache directory
(`LIBC_TOOL_CACHE_DIR` overrides the root) and marked complete with
`.libc_tool_complete.json`. The marker records `schema_version`, `package_url`,
`package_size`, `package_sha256`, and `extracted_files`. A cache directory is
reused only when the marker's URL matches and, when known, its size and SHA256
match, and it lists more than zero extracted files. Any mismatch deletes the
directory and re-downloads.

Repository index responses have their own cache, valid for
`LIBC_TOOL_INDEX_TTL` seconds (default 6 hours). `libc-tool clear-cache` removes
the tool-owned entries, including extracted package caches and the libc index;
it does not touch a challenge's output `libc_dir`.

## Flags by stage

| Stage | Flags and environment |
| --- | --- |
| Candidate selection | `--all-variants`, `--candidate-limit`, `-y` |
| Reference ELF | `--elf`; otherwise derived from the input path |
| Output directory | `--output-dir` (default `libc_dir`) |
| Download timeout | `LIBC_TOOL_DOWNLOAD_TIMEOUT` (default 120 s) |
| Missing libraries | `--extra-needed`, `--package-hint` |
| Direct package pull | `--extra-package` |
| Repository index cache | `LIBC_TOOL_INDEX_TTL` (default 6 h) |
| Package cache root | `LIBC_TOOL_CACHE_DIR` |
| glibc source tree | `--src`, `--src-dir`, `--src-force` (debugging only) |

`--src` and `--src-dir` do not affect acquisition of the runtime; they add a
glibc source tree for GDB. `--extra-package` is rejected together with
`--dir`/`--prefer-local` in `docker`, where no download is performed.
