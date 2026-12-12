# libc detection and matching

[Docs index](README.md) · [English README](../README.md) · [中文 README](../README_CN.md)

`libc-tool find` identifies which libc a target ELF was built against and ranks
the matching entries of a local libc-database checkout. It never executes the
target and never writes to it. This page describes the ELF signals it reads,
the index cache it builds, the match order, and how the target glibc version is
inferred.

## Signals read from the target ELF

Inspection goes through the native core (`inspect-elf`) when it is available,
then falls back to `readelf`, pwntools, or a text scan. The relevant fields:

| Signal | How it is read | Used for |
| --- | --- | --- |
| Build ID | `readelf -h -n` / native core | Exact and prefix lookups |
| Architecture | `readelf -h` (`Class`, `Machine`) | Filtering candidates, package arch |
| `DT_NEEDED` | `readelf -d` / native core | Runtime dependency resolution |
| GCC version | `readelf -p .comment` | Distro and target glibc inference |
| Symbol versions | `objdump -T`, `readelf --version-info` | `GLIBC_x.y` requirement, ABI checks |
| SHA1 | File digest | Exact binary identification |

`.comment` is matched for a line containing `GCC: (`. A plain Ubuntu GCC string
such as `GCC: (Ubuntu 9.3.0-...) 9.3.0` maps to a release through the table in
`libctool/core/distro.py`. Debian strings of the form
`GCC: (Debian 12.2.0-...) 12.2.0` are handled separately through
`parse_debian_gcc_release` and the Debian release tables.

Symbol versions come from the highest `GLIBC_x.y` token in `objdump -T` output.
The tool records `glibc_x.y` for every token and adds `required_glibc_x.y` and
`max_glibc_x.y` for the highest. `likely_glibc_x.y` is produced from the
`.comment` GCC mapping, or from Ubuntu/Debian version strings when no GCC line
is usable.

## The index cache

Reading `db/*.so` with `readelf` on every lookup is too slow, so the first
lookup builds a JSON index.

- Default path: `<LIBC_DB_PATH>/.index_cache.json`.
- Overrides: `LIBC_TOOL_DB_PATH` selects the database, `LIBC_TOOL_INDEX_CACHE`
  selects the cache file.
- Schema: `CACHE_SCHEMA_VERSION = 6` in `libctool/core/paths.py`.
- Top-level keys: `schema_version`, `by_id`, `by_arch`, `by_build_id`,
  `by_build_id_prefix`, `by_sha1`, `by_version`, `by_version_arch`,
  `by_symbol_suffix`, `versions_sorted`, `entries`.
- `by_build_id_prefix` keys on the first 16 hex digits of the build ID.
- `by_symbol_suffix` maps each common symbol to a `last-three-hex-digits -> ids`
  table; the symbol set is `COMMON_LIBC_SYMBOLS` in `libctool/core/tables.py`
  (`__libc_start_main`, `system`, `puts`, `printf`, `__isoc99_scanf`, `read`,
  `write`, `open`, `execve`).
- `versions_sorted` is sorted with `version_tuple`, not lexicographically.

Each `entries` element stores `id`, `path`, `build_id`, `sha1`, `arch`,
`version`, `info`, `package_url`, `package_version`, `package_filename`,
`package_arch`, `package_distro`, `package_release`, and `symbol_suffixes`.
`id` is the file name without `.so`; `version` and `arch` also come from the
file name when ELF inspection says `unknown`.

Freshness compares mtimes: the cache must be at least as new as the newest
`db/*.so`, `db/*.symbols`, `db/*.info`, or `db/*.url`. It is also rejected when
the schema differs, a key is missing, `entries` is not a list, or an entry lacks
`package_url`.

`ensure_index_cache()` rebuilds automatically when the cache is missing,
incompatible, or stale, and prints a one-line notice. `libc-tool rebuild-index`
forces a rebuild and `libc-tool clear-cache` removes the file; the native core
builds the index when present, otherwise a Python thread pool does.

## Match order

`auto_find_libc` in `libctool/core/match.py` tries four strategies in order:

1. **SHA1 exact.** The target file digest is looked up in `by_sha1`. If any
   entry matches, those entries are returned immediately and no ranking runs.
2. **Build ID.** First an exact `by_build_id` lookup, then a prefix lookup in
   `by_build_id_prefix` using the first 16 hex digits. Exact matches score
   5000, prefix matches 3000. Build ID lookup is attempted only when the ELF
   name looks like a libc (`libc*`, `ld.so`, `ld-linux*.so`,
   `ld-<version>.so`); an ordinary challenge binary is matched by symbol
   addresses and versions instead.
3. **Symbol addresses.** For each common symbol, the target's low three hex
   digits are intersected across the per-symbol tables, then filtered by arch
   (`unknown` entries are allowed). Every surviving entry scores 4000. At
   least one symbol with a non-zero address is required.
4. **Version and distro ranking.** `extract_target_profile` infers a target
   glibc and distro; candidates are selected from `by_version_arch` (or from
   `by_arch` when no version bucket matches) and scored as described below.

The non-SHA1 matches are merged per path: reasons and match types are combined,
the highest score wins, and the best of `symbol_count`, `matched_symbol_count`,
`version_match_rank`, `distro_score`, and `arch_score` is kept. The result is
sorted by `libc_candidate_sort_key` (score first, then match-type rank and the
remaining evidence), grouped by variant family unless `--all-variants` is
given, and truncated by `--candidate-limit`.

## Target GLIBC inference

`extract_target_profile` keeps two signals apart on purpose:

- `likely_glibc_*` — inferred from the `.comment` GCC version, or from an
  explicit Ubuntu/Debian version string. This is the distribution release the
  binary was built on, so it is used as the target glibc.
- `required_glibc_*` / `max_glibc_*` — the highest `GLIBC_x.y` symbol version
  the binary actually references. This is a lower bound, not the target.

The bound exists to eliminate candidates that cannot run the binary: an entry
older than the highest required symbol version lacks that symbol at runtime.
Candidates below the bound are dropped before scoring and counted in a notice.
The bound must not be used as the target because a binary that needs
`GLIBC_2.38` still runs on a `2.43` system; the correct match is the newer
system's libc, not the oldest libc that happens to satisfy the symbol. If no
`likely_glibc_*` marker exists, the target falls back to the symbol bound.

Distro inference also reads explicit `Ubuntu x.y` or Debian version
strings from the ELF. When the inferred distro's release maps to a glibc that
is incompatible with the target glibc, the distro weighting is discarded and a
warning is printed; `effective_target_ubuntu` / `effective_target_debian`
become `None`.

## Ranking signals

Version-based candidates start at 100 and accumulate:

| Signal | Score |
| --- | --- |
| Exact `glibc_ver == target` | +200 |
| Candidate version has target as prefix (`2.31.1` vs `2.31`) | +150 |
| Target has candidate version as prefix | +50 |
| Ubuntu release tag found in entry id | +30 |
| Debian `+debN` tag or `debian` in info | +30 |
| Any recorded symbols | +10 |
| Preferred distro package | +4 (exact Debian tag/codename), +2 (matching distro), -2 (opposite distro) |

`preferred_arch_package_score` adds up to 3 when the package name carries the
target Debian arch (`libc6_<ver>_<arch>`, `libc6-<arch>_...`, or a `_<arch>`
suffix). Arch, version-match rank, and distro score are tie-breakers after the
main score, so an exact-version Ubuntu package outranks an unrelated one.

## Variants and limits

Two kinds of duplication are handled separately:

- Identical paths reached by several strategies are merged into one candidate
  with a combined reason such as
  `symbol_address_match (9 symbols), exact_glibc_2.31, ubuntu_preferred`.
- Near-identical database entries are grouped by family. The family name drops
  `.so` and a trailing `_2`, so `libc6_2.31-0ubuntu9_amd64.so` and
  `libc6_2.31-0ubuntu9_amd64_2.so` collapse into one line. The best-ranked
  member represents the group and the output reports `子版本: N 个` (N
  subvariants). `--all-variants` disables grouping and lists every entry.

`--candidate-limit N` caps how many candidates are printed and offered for
selection; the default is 20 and `0` means unlimited. The limit is applied
after grouping. `-y` accepts the first candidate without prompting.

## Architectures

The native core and the `readelf` parser recognize these values:

| Arch | Recognition | Package arch used for repository lookup |
| --- | --- | --- |
| `amd64` | `Machine: ... x86-64` with `Class: ELF64` | `amd64` |
| `x32` | `Machine: ... x86-64` with `Class: ELF32` | `x32` |
| `i386` | `Intel 80386`, `i386`, or `i686` | `i386` |
| `arm` | `Machine:` contains `ARM` | `arm` |
| `aarch64` | `Machine: AArch64` | `arm64` |

`normalize_arch_name` folds `i686` to `i386` and `x86_64` to `amd64`;
`normalize_deb_arch_name` rewrites only `aarch64` to `arm64` for package
lookups. Unknown architectures still match `unknown` entries but get no arch
bonus, and downloads without a known arch skip extra-dependency completion.

## Worked example

Captured on this machine with the repository's own `libc-database` checkout, targeting `/bin/ls`:

```
$ libc-tool find /bin/ls --candidate-limit 1
[*] 分析文件: /bin/ls
[*] 架构: amd64
[+] 检测到版本信息:
[*]   - glibc_2.14
...
[*]   - likely_glibc_2.43
[*]   - max_glibc_2.38
[*]   - required_glibc_2.38
[*]   - ubuntu_26.04 (inferred from GCC 16.2.1)
[*] 目标 GLIBC: 2.43, 目标发行版: Ubuntu 26.04 (inferred from GCC 16.2.1), 目标架构: amd64
[+] 找到 6 个候选 libc（按匹配度排序），当前显示 1 个:
[*] [0] libc6_2.43-2ubuntu2_amd64.so
[*]     匹配度: 312, 原因: potential_match, exact_glibc_2.43, symbols_9, ubuntu_preferred, grouped_variants_2
[*]     GLIBC: 2.43
[*]     信息: ubuntu-glibc
[*]     路径: /.../libc-database/db/libc6_2.43-2ubuntu2_amd64.so
[*]     子版本: 2 个，可使用 --all-variants 查看全部
[*]     >>> 推荐 <<<
```

Reading the output:

- `分析文件` and `架构` report what was inspected.
- The version block lists every marker found. `glibc_2.x` entries are symbol versions; `likely_glibc_2.43`
  comes from the GCC string in `.comment`; `required_glibc_2.38` is the lower bound; `ubuntu_26.04` is
  the distro inferred from the compiler.
- `目标 GLIBC` uses the likely value, not the bound. The bound (2.38) only removes candidates that
  would lack symbols at runtime.
- `找到 6 个候选 ... 当前显示 1 个` says six survived ranking; `--candidate-limit 1` truncated the
  display. `[0]` is the recommendation.
- `匹配度` is the score, `原因` the merged evidence. `grouped_variants_2` means a sibling build was
  folded into this row; `子版本: 2 个` names the count, and `--all-variants` lists the sibling
  separately.

The tool's own log lines are Chinese; this is verbatim output.
