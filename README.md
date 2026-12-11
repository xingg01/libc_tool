# libc_tool

`libc_tool` 是个给 PWN / 本地调试用的工具

- 给 ELF 找可能匹配的 `libc`
- 从已有 `libc.so` 下载整套运行库
- 按目标程序的 `DT_NEEDED` 补缺的共享库
- 按 `soname` 或 Debian/Ubuntu 包名补额外依赖
- 自动校验 `libstdc++.so.6` / `libgcc_s.so.1` 的 ABI 版本需求

## 安装

```bash
pip install .            # 或 pip install -e .  开发用
libc-tool --help
```

`pip install` 会一并装好 `pwntools`（`find`/`download`/`patch`/`rebuild-index` 都需要它）。
`.deb` 里的 `data.tar.zst` 需要额外装 `zstandard`：

```bash
pip install .[zstd]
```

安装包自带 Docker 部署模板的文本部分，所以 `docker --template` 开箱可用。
`bin/` 和 `glibc/` 下的预编译二进制（xinetd/ynetd/patchelf，24 MB，仅 x86-64）
不随 wheel 发布：需要 ynetd/xinetd 模板时用源码树，或在
`LIBC_TOOL_TEMPLATE_ROOT` 指向一份完整模板。

原生 core（`libc_tool_core`）也不在 wheel 里，属于可选加速，缺失时自动回退纯 Python。
需要加速就在源码树里 `cd cpp && mcpp build --release`。

不用 pip 也可以直接跑：

```bash
python3 -m libctool <command>
./bin/libc_tool <command>
```

### 一键安装（含 libc-database）

源码树里提供 `install.sh`，一条命令装完系统工具、Python 包和 libc-database：

```bash
bash install.sh
```

它会做这些事：

- 用系统包管理器装 `readelf`、`patchelf`、`eu-unstrip`、`wget`、`perl`、`zstd`
- 在 `~/.local/share/libc-tool/venv` 建 venv 并安装本包（含 `zstandard` extra）
- 把入口软链到 `~/.local/bin/libc-tool`
- 装好 libc-database（见下）

原生 core 默认不构建。想同时构建 C++23 core：

```bash
bash install.sh --with-core
```

`--with-core` 走 mcpp 构建，需要网络和编译器，耗时更长。

libc-database **默认就会安装**：从 `https://github.com/niklasb/libc-database`
经 `https://gh-proxy.com/` 代理克隆到 `~/CtfTools/libc-database`，然后执行
`./get ubuntu` 同步 libc。`get ubuntu` 本身会刷几百行日志，安装脚本会把它
的详细输出重定向到 `~/.cache/libctool/dbsync.log`，终端只显示一个进度条，
失败时再回看日志。

常用开关：

```bash
bash install.sh --without-db                 # 不装 libc-database
bash install.sh --no-db-proxy                # 直连 GitHub，不走 gh-proxy
bash install.sh --db-proxy https://gh-proxy.com/   # 换一个 GitHub 代理
bash install.sh --db-categories "ubuntu kali"      # 换同步的发行版分类
bash install.sh --db ~/CtfTools/libc-database/db   # 指定数据库路径
bash install.sh --skip-system-deps           # 不调用包管理器
bash install.sh --venv ~/venvs/libc-tool     # 换 venv 位置
bash install.sh --system                     # 装进当前解释器，不建 venv
bash install.sh --prefix ~/.local            # 命令行入口软链位置
bash install.sh --no-zstd                    # 不装 zstandard
bash install.sh --rebuild-index              # 装完重建 libc 索引
```

在 Arch 上，脚本会把 `/etc/pacman.conf` 的 `ParallelDownloads` 改成 `1`，并给
`pacman` 加 `--disable-download-timeout`，避免慢速或代理网络下大包下载超时。

## 容器测试

`tests/container/run_matrix.sh` 在多个发行版的容器里跑一遍安装脚本，再验证装出来的东西：

```bash
bash tests/container/run_matrix.sh
```

默认镜像：

- `ubuntu:26.04`、`ubuntu:24.04`
- `debian:latest`
- `fedora:latest`
- `archlinux:latest`
- `kalilinux/kali-rolling`

参数：

```bash
bash tests/container/run_matrix.sh --with-core   # 顺带构建原生 core
bash tests/container/run_matrix.sh --with-db     # 顺带跑 libc-database 同步
bash tests/container/run_matrix.sh --keep        # 保留容器以便排查
bash tests/container/run_matrix.sh --jobs 4      # 并发跑 4 个镜像
bash tests/container/run_matrix.sh --list        # 只打印默认镜像列表
```

每个镜像里都会执行安装脚本，然后检查 `--help`、离线 doctor（`LIBC_TOOL_DOCTOR_OFFLINE=1`）、
core 状态、用镜像自带 libc 建一个迷你 libc 数据库后跑 `find`，以及 `docker --generate-only`。

## 依赖

- Python 3
- `pwntools`
- `patchelf`（执行 `patch` 时需要）
- `unix_ar` 或系统 `ar`；`data.tar.zst` 还需要 `zstandard`
- `eu-unstrip`（来自 `elfutils`，用于把 `libc6-dbg` / `libc6-dbgsym` 合并成未 strip 的 libc）
- `readelf`、`objdump`、`strings`
- 可选：`docker compose` 或 `docker-compose`，用于一键启动容器调试环境
- 可选：[mcpp](https://github.com/mcpp-community/mcpp)（C++23 模块构建工具），用于构建 `libc_tool_core`
检查：

```bash
python3 -m libctool doctor
```

`doctor` 的 8 个网络探测并发执行（最多 3 个），每个探测有 20s 硬上限，
整体耗时不再取决于最慢的主机。只想看本地环境、不联网时：

```bash
LIBC_TOOL_DOCTOR_OFFLINE=1 python3 -m libctool doctor
```

## 代码结构

代码按 pwncli 的主命令-子命令架构拆分为包 `libctool/`，命令行入口是 `bin/libc_tool`：

```
pyproject.toml          pip 打包配置（console script: libc-tool）
tools/sync_templates.py 把模板文本同步进 libctool/templates/（CI 校验）
bin/libc_tool           命令行入口（也可用 python3 -m libctool）
cpp/                    原生 core（C++23 模块，mcpp 构建）
    src/{cli,elf,index,packages,abi,digest,json}.cppm
libctool/
    compat.py           pwntools 桥接（未安装 pwntools 时提供降级实现）
    cli.py              主命令解析、前缀补全、子命令分发
    commands/           每个子命令一个模块
        cmd_find.py         find
        cmd_download.py     download
        cmd_patch.py        patch
        cmd_docker.py       docker（含 --down/--destroy）
        cmd_restore.py      restore
        cmd_doctor.py       doctor
        cmd_rebuild_index.py / cmd_clear_cache.py / cmd_core_info.py
    core/               无副作用的逻辑层
        paths tables version elf abi soname distro repo index match
        runtime download patch cache proc output doctor
    ui/                 终端交互层
        args selector libc_select
    docker/             部署层
        template labels render bundle cli ports select
```

新增子命令：在 `libctool/commands/` 下加 `cmd_<name>.py`，定义 `run_<name>_command(args, parser)`，
再在 `libctool/cli.py` 的 `build_cli_parser()` 里注册即可；命令别名和唯一前缀补全由 `cli.py` 统一处理。

包对外重新导出全部公共接口，`import libctool` 的命名空间与拆分前的单文件模块一致。

## 原生 Core（C++23 模块）

`libc_tool_core` 是可选的原生加速后端，用
[mcpp](https://github.com/mcpp-community/mcpp) 以 C++23 模块构建（`import std;`）。
它承担四类纯计算工作：

- ELF 基础解析：build-id、架构、`DT_NEEDED`、是否有 `.dynamic`、是否有 debug section
- `libc-database` 索引构建：sha1、build-id、架构、版本、常用符号 suffix 索引
- `GLIBCXX_*` / `CXXABI_*` / `GCC_*` / `GLIBC_*` / `GLIBC_ABI_*` token 提取
- Debian/Ubuntu `Packages` control entries 扫描和候选包 URL 排序

源码在 `cpp/`：

```
cpp/mcpp.toml
cpp/src/main.cpp          入口
cpp/src/cli.cppm          参数分发 + 四个子命令
cpp/src/elf.cppm          ELF 解析
cpp/src/index.cppm        索引构建（多线程）
cpp/src/packages.cppm     Packages 解析与过滤
cpp/src/abi.cppm          ABI token 提取
cpp/src/digest.cppm       SHA-1
cpp/src/json.cppm         JSON 输出
```

构建：

```bash
cd cpp && mcpp build --release
```

索引构建是 CPU 密集型（要读完 865 MiB 的 libc 并逐个算 SHA-1），因此做了三点优化：

- 每个 worker 只读一次文件，解析与哈希复用同一份缓冲
- 按 worker 复用读缓冲，避免 686 次大块分配
- worker 数按 CPU 核数（上限 32），该路径基本线性扩展

在 14 核机器上建全部 686 个 libc 的索引约 **0.38s**（USER 时间 5.1s）。
注意 `mcpp build` 默认是 dev profile（`-O0`），会导致该操作慢约 **60 倍**，
所以务必带 `--release`。

首次需要安装 mcpp：

```bash
curl -fsSL https://raw.githubusercontent.com/openxlings/xlings/main/tools/other/quick_install.sh | bash
xlings install mcpp -y
```

Python 会按以下顺序查找 core：

- 环境变量 `LIBC_TOOL_CORE`
- 仓库根目录下的 `libc_tool_core`
- `cpp/target/*/*/bin/libc_tool_core`（mcpp 输出）
- `PATH` 中的 `libc_tool_core`

查看是否启用：

```bash
python3 -m libctool core-info
```

如果找不到原生 core，工具自动回退到纯 Python 实现，行为一致。

重建索引时如果原生 core 可用，会优先走它：

```bash
python3 -m libctool rebuild-index
```

## libc-database

这个脚本依赖本地 `libc-database`。官方仓库：

- `https://github.com/niklasb/libc-database`


```bash
git clone https://github.com/niklasb/libc-database.git ./libc-database
cd ./libc-database
./get ubuntu
```

如果要把本地 `libc-database` 也填充 Debian 条目：

```bash
./get debian
```

脚本下载回退和依赖补全会优先使用 `libc` 字符串里的发行版信息，Ubuntu 使用 `archive.ubuntu.com` / `security.ubuntu.com`，Debian 使用 `deb.debian.org` / `security.debian.org` / `archive.debian.org`。需要换源时可设置：

```bash
export PWN_DEBIAN_ARCHIVE_URL=https://deb.debian.org/debian
export PWN_DEBIAN_SECURITY_URL=https://security.debian.org/debian-security
export PWN_DEBIAN_OLD_RELEASES_URL=https://archive.debian.org/debian
export PWN_DEBIAN_OLD_SECURITY_URL=https://archive.debian.org/debian-security
export PWN_DEBIAN_DEBUG_URL=https://deb.debian.org/debian-debug
export PWN_DEBIAN_OLD_DEBUG_URL=https://archive.debian.org/debian-debug
export PWN_UBUNTU_DDEBS_URL=https://ddebs.ubuntu.com
```

数据库和缓存路径支持环境变量，默认会自动发现仓库旁边或 `~/CtfTools` 下的数据库：

```bash
export LIBC_TOOL_DB_PATH=/path/to/libc-database/db
export LIBC_TOOL_INDEX_CACHE=/path/to/libc-database/db/.index_cache.json
export LIBC_TOOL_CORE=/path/to/libc_tool_core
export LIBC_TOOL_CACHE_DIR=/path/to/libc_tool-cache
export LIBC_TOOL_TEMPLATE_ROOT=/path/to/deploy_pwn_template
```

所有路径会在读取时转换为绝对路径。

下载主链路（`libc.rip` / 仓库）有整体超时保护，默认 120s，超时后自动回退到
Ubuntu/Debian 仓库索引：

```bash
export LIBC_TOOL_DOWNLOAD_TIMEOUT=300
```

## 匹配排序

查 ELF 时会综合多种信号排序候选 libc。目标 GLIBC 优先取编译环境推断值
（`.comment` 里的 GCC 版本），因为它代表“二进制实际运行的那套 glibc”；
`GLIBC_x.y` 符号版本只作为下限，低于该下限的 libc 会在排序前直接被排除，
因为它在运行时一定缺符号。

- hash / build-id / 符号地址
- 目标架构
- Ubuntu / Debian 发行版
- GLIBC 版本

默认只显示前 20 个候选。查看所有子版本或取消数量限制：

```bash
python3 -m libctool find --all-variants --candidate-limit 0 ./pwn
```

## 常用命令

查匹配：

```bash
python3 -m libctool find ./pwn
```

二级命令支持两种简写：

- 固定别名：长期稳定，推荐优先使用
- 唯一前缀：当前能唯一命中时可直接调用

固定别名：

```bash
python3 -m libctool f ./pwn
python3 -m libctool dl ./libc.so
python3 -m libctool pt -y ./pwn
python3 -m libctool rs ./pwn
python3 -m libctool do
python3 -m libctool reb
python3 -m libctool cc
python3 -m libctool ci
```

唯一前缀示例：

```bash
python3 -m libctool pat -y ./pwn
python3 -m libctool cle
python3 -m libctool cor
```

如果你只有一个 ELF，想自动选择推荐 libc 并继续后续下载流程，可以加 `-y`：

```bash
python3 -m libctool download -y ./pwn
```

在交互终端里，如果不加 `-y`，`libc_tool` 会自动启用基于 Python `prompt_toolkit` 的 TUI 选择器：

- 选择候选 `libc`
- 在 `libc` 选择界面顶部显示当前 ELF 的路径、架构、目标 GLIBC、发行版推断和候选数量，并带颜色高亮
- 选择 `docker --destroy` 要销毁的容器/镜像

如果你更喜欢旧的编号输入模式，可以临时关闭：

```bash
LIBC_TOOL_DISABLE_TUI=1 python3 -m libctool patch ./pwn
```

如果你只有一个 ELF，并且希望自动完成“匹配 libc -> 下载运行库 -> patch ELF”，可以直接：

```bash
python3 -m libctool patch -y ./pwn
```

如果你希望直接为目标 ELF 起一个容器调试环境，并把题目目录和运行库目录映射到容器里，可以直接：

```bash
python3 -m libctool docker -y ./pwn
```

默认行为：

- 自动匹配并准备运行库
- 根据匹配到的 `libc/ld` 推断尽量匹配的 Ubuntu 基础镜像版本
- 在目标 ELF 同目录下生成一套部署目录；模板来自 `--template` 指定的仓库模板，仓库内没有模板时才回退到 `LIBC_TOOL_TEMPLATE_ROOT`
- 生成的部署目录会自带 `bundle/challenge` 和 `bundle/runtime`，`docker-compose.yaml` 使用相对路径挂载；整个目录可直接复制到别的 Linux 上继续 `docker compose up -d --build`
- 默认把宿主机 `10001` 端口映射到容器内 `1337`
- 把部署目录里的 `./bundle/challenge` 挂载到容器内 `/challenge`
- 把部署目录里的 `./bundle/runtime` 挂载到容器内 `/runtime`
- 容器内直接执行目标 ELF，不再显式调用自定义 `ld-linux ... --library-path ...`
- `/runtime` 主要作为额外共享库来源，容器会把非 glibc 核心库整理到单独目录；运行库路径只在目标题目进程启动时通过 `LIBC_TOOL_LIBRARY_PATH` 转换为 `LD_LIBRARY_PATH`，不会污染 `socat`、`gdbserver` 或容器内其它工具

模板会影响生成的监听器和相关资产：默认 `ubuntu+socat` 使用 socat，`xinetd` 模板生成并复制 `ctf.xinetd`，`ynetd` 模板复制模板中的 `bin/ynetd`。例如：

```bash
python3 -m libctool docker --template ubuntu+xinetd+chroot -y --generate-only ./pwn
python3 -m libctool docker --template alpine+ynetd+chroot+patchelf2 -y --generate-only ./pwn
```

只生成部署文件、不立即启动容器：

```bash
python3 -m libctool docker -y --generate-only ./pwn
```

直接使用本地现成运行库目录：

```bash
python3 -m libctool docker --dir ./libc_dir ./pwn
```

如果目标 ELF 同目录已经有题目提供的 `libc.so.6` 和 loader，可以让 Docker 优先使用这套本地运行库：

```bash
python3 -m libctool docker --prefer-local -y ./pwn
```

`--prefer-local` 只会接受通过目标 ABI、loader 和依赖检查的本地运行库。未指定该选项时，自动模式仍按 ELF 信息从 libc 索引选择候选；如果发现可用的本地版本，会提示使用 `--prefer-local`。例如本地 libc 显示 `Ubuntu GLIBC 2.43`，而 ELF 推断目标环境为 `GLIBC 2.39`，两者分别表示“手头运行库版本”和“自动推断的目标环境”，不会被混为同一个候选。

### 源码级调试（可选）

默认关闭。开启后工具会从 Ubuntu/Debian 仓库索引取与 libc 匹配的
`glibc-source` 包（约 22 MB），只保留 `usr/src/glibc/`，解出上游源码树
（约 300 MB），并把 `directory` / `set substitute-path` 写进生成的 `debug.gdb`：

```bash
python3 -m libctool docker -y --src ./pwn
```

源码目录默认放在目标题目同目录的 `glibc-src`，也可以自己指定：

```bash
python3 -m libctool docker -y --src --src-dir ./my-glibc-src ./pwn
```

同样能力也在 `download` 子命令上，适合只想先备好运行库和源码、稍后再起容器：

```bash
# 下载运行库 + 源码
python3 -m libctool download -y --src ./pwn

# 只准备源码目录：不联网、不下载 libc
python3 -m libctool download --src-dir ./glibc-src ./pwn
```

两个子命令共用同一套实现（`core.download.resolve_source_dir`），`--src` / `--src-dir` /
`--src-force` 语义完全一致。

已经有源码树时不重复下载，直接让 GDB 指向它：

```bash
python3 -m libctool docker -y --src-dir /path/to/glibc-2.31 ./pwn
```

强制重新下载并解包：

```bash
python3 -m libctool docker -y --src --src-force ./pwn
```

源码目录只用于宿主机上的 GDB，不会复制进 Docker 部署目录。生成完成时会打印可直接粘贴到
GDB 的设置命令，例如：

```
directory /path/to/glibc-src
```

注意两点：

- 版本一致性优先于“有源码就更好”。如果源码包的 GLIBC 与 libc 自身版本不一致，工具会
  跳过下载，因为配错源码会让 GDB 显示错误的行号，比没有源码更糟。
- 符号（`.debug`）与源码是两件事：`debug-file-directory` 指向 `bundle/runtime/debug`，
  那里放 `libc6-dbg` 解出的 `.build-id/` 结构；只有符号到位，`list` 才有行号可用。

如果你需要容器内额外开启 `gdbserver` 远程调试端口：

```bash
python3 -m libctool docker -y --gdbserver --gdb-port 1234 ./pwn
```

此时：

- 服务端口仍然走 `--port`，默认 `10001`
- `gdbserver` 会额外映射一个仅绑定到 `127.0.0.1` 的宿主机端口，默认 `1234`
- 部署目录里会自动生成 `debug.gdb` 和便携启动脚本 `debug.sh`
- 宿主机可直接：

```bash
./.libc_tool_docker_pwn/debug.sh
```

如果当前部署开启了 `--gdbserver`，`debug.gdb` 里会自动带上：

- 相对部署目录自动推导出的 ELF 路径
- 运行库搜索路径和 `/challenge`、`/runtime` 的路径映射
- `target remote 127.0.0.1:<gdb-port>`

`debug.sh` 会在短时间内重试 GDB 连接，失败的连接状态会先清理，适合服务端口和 gdbserver 端口存在启动竞态；等待时间可通过 `LIBC_TOOL_GDB_WAIT=30` 调整。生成的 GDB 脚本默认跟随父进程并自动脱离 fork/vfork 子进程，shell 执行 `cat`、`system` 等命令时不会被调试器挂住。需要专门调试子进程时，可在 GDB 中手动执行 `set detach-on-fork off` 和 `set schedule-multiple on`。socat 调试监听器保持常驻，但同时只允许一个题目客户端/调试会话，断开后可以重新连接，不会因为一次 GDB 断开而重启整个容器。

无特权容器无法调用 `personality(ADDR_NO_RANDOMIZE)`，生成的 gdbserver 会显式使用 `--no-disable-randomization`，因此不会再打印 `Error disabling address space randomization`；调试时保留题目真实的 ASLR 行为。

如果目标 ELF 的 `PT_INTERP` 是相对路径（例如 `libc_dir/ld-linux-x86-64.so.2`），准备脚本会在容器运行目录和复制后的目标目录建立对应的 loader 链接，避免 gdbserver 启动时出现 `env: ... No such file or directory`。

注意：容器里的题目进程仍然是由服务端口触发的，所以通常要先让 `exp` 或 `nc 127.0.0.1 <port>` 连上服务端口，再执行 `./debug.sh`。

如果默认宿主机端口已经被别的题目容器占用：

- 交互终端下会自动弹出 TUI，让你选择新的服务端口或 `gdbserver` 端口
- `-y` 模式下会自动挑选附近的空闲端口继续启动
- 也仍然可以手动显式传 `--port` / `--gdb-port`

停止并清理该 ELF 对应的容器环境和生成目录：

```bash
python3 -m libctool docker --down ./pwn
```

如果你还希望把该 ELF 对应的 Docker 镜像也一起删除，可以使用：

```bash
python3 -m libctool docker ./pwn --destroy
```

这会等价执行该部署目录下的：

```bash
docker compose down --rmi all --remove-orphans
```

`docker --destroy` 未指定 ELF 时会进入批量选择：TUI 中使用 Space 勾选/取消、Enter 确认；无 TUI 时可输入 `0,2`、`1-3` 或 `all`。使用 `-y` 会直接销毁发现的全部 libc_tool Docker 资源。

如果没有记住对应的 ELF 或部署目录，也可以直接：

```bash
python3 -m libctool docker --destroy
```

命令会列出由 `libc_tool` 创建的容器和未使用镜像，交互选择后再销毁。

仓库里也提供了一个可直接运行的本地 smoke 测试目录：

```bash
make -C tests/docker_smoke smoke
```

或：

```bash
bash tests/docker_smoke/run_smoke.sh
```

这个测试会：

- 现场编译一个最小 ELF
- 自动从宿主机提取当前 ELF 使用的 `libc.so.6` 和 `ld-linux-x86-64.so.2`
- 分别验证普通 `docker --generate-only` 和 `--gdbserver` 生成结果
- 默认把中间产物放到 `/tmp`，不污染仓库；如需保留，执行时加 `KEEP=1`

自动匹配到候选 libc 后，后续下载/patch 会优先使用索引缓存里保存的包元数据，不要求 `LIBC_DB_PATH` 下对应的原始 `.so` 仍然存在；也就是说，匹配阶段和自动下载阶段都可以主要依赖索引表完成。

直接下载某个 `libc` 的运行库：

```bash
python3 -m libctool download ./libc.so
```

`download` 会尽量下载并合并未 strip 的 libc：先拿 `libc6` 包，再找对应的 `libc6-dbg` / `libc6-dbgsym` 或 debuginfod 符号。若最终输出目录中没有带 `.symtab` / `.debug_info` 的 libc，会返回失败，而不是静默接受 stripped libc。

Debian/Ubuntu `Packages` 索引中的 `SHA256` 和 `Size` 会随候选 URL 保存。下载前校验包完整性，缓存目录只有在完成标记匹配时才会复用；没有索引元数据的本地 `.url` 回退源会明确提示仅进行内容哈希记录。

下载运行库并补程序依赖：

```bash
python3 -m libctool download --elf ./pwn ./libc.so
```

如果目标 ELF 依赖 C++ 运行库，工具会从 ELF 的 version need 中提取并校验：

- `libstdc++.so.6`: `GLIBCXX_*`、`CXXABI_*`
- `libgcc_s.so.1`: `GCC_*`

目录里已有同名库但 ABI 或运行时 libc 版本不满足时，会继续尝试其他 Debian/Ubuntu 包，避免混入宿主机过新的 `libstdc++.so.6` / `libgcc_s.so.1`。

补一个额外库：

```bash
python3 -m libctool download --elf ./pwn --extra-needed libstdc++.so.6 ./libc.so
```

按包名补 Debian/Ubuntu 包：

```bash
python3 -m libctool download --extra-package libseccomp2 ./libc.so
```

手动指定 soname 到包名映射：

```bash
python3 -m libctool download --elf ./pwn --package-hint libssl.so.1.1=libssl1.1 ./libc.so
```

默认输出到输入文件同目录下的 `libc_dir`，也可以自己指定：

```bash
python3 -m libctool download --output-dir ./my_libs --elf ./pwn ./libc.so
```

下载完成后直接 patch 目标 ELF：

```bash
python3 -m libctool patch ./pwn --libc ./libc.so
```

如果你本地已经有准备好的 `libc_dir`，不想再下载 libc，可以直接 patch：

```bash
python3 -m libctool patch --dir ./libc_dir ./pwn
```

如果你本地已经有 `libc.so.6`，并且它同目录下还有对应的 `ld-linux-x86-64.so.2` 以及目标 ELF 需要的其他运行库，也可以直接给 `--libc`，工具会优先尝试“本地直接 patch”，不够完整时才回退到下载流程：

```bash
python3 -m libctool patch -y --libc ./libc.so.6 ./pwn
```

默认 patch 模式是 `rpath`。如果你确实需要把主程序的 `DT_NEEDED` 绑定到 `libc_dir` 内的绝对路径，可以显式改成：

```bash
python3 -m libctool patch --libc ./libc.so --patch-mode replace-needed ./pwn
```

patch 时会：

- 为目标 ELF 生成 `./pwn.bak`
- 默认把运行库复制到 `./libc_dir.libc_tool_patched`，只修改隔离副本，不改动原始运行库目录
- 生成 `./pwn.libc_tool.patch.json`，记录原始/patch 后 ELF 哈希、运行库路径和受管理文件
- 默认用目标 loader 执行 `--list` 做一次依赖解析验证

只有明确指定下面的选项时才会原地修改运行库；此模式仍会创建运行库备份并由 `restore` 校验后回滚：

```bash
python3 -m libctool patch ./pwn --dir ./libc_dir --in-place-runtime
```

恢复原始 ELF：

```bash
python3 -m libctool restore ./pwn
```

重建 libc 索引缓存：

```bash
python3 -m libctool rebuild-index
```

清理缓存：

```bash
python3 -m libctool clear-cache
```

`clear-cache` 只清理工具缓存，不删除题目目录里的 `libc_dir`。清理范围包括：

- pwntools cache 下的 `libc_tool_extra_libs`
- `libc_tool_repo_index`（仓库索引响应缓存）
- `libcdb_libs`
- `libcdb_dbg`
- `libcdb`
- `LIBC_INDEX_CACHE`

## 作为库使用：离线识别 libc

`libctool` 可以像 LibcSearcher 一样在 exp 脚本里离线使用，不需要联网、不需要命令行、
也不需要手里有 libc 文件。匹配依托本地 `libc-database` 索引，偏移来自对应 libc 的
`.symbols`。

三种情况：

```python
from libctool import LibcSearcher, search_libc

# 1. 只有远程泄露地址，没有 libc
libc = LibcSearcher.from_leaks(arch='amd64', puts=0x7f5e2c48eb40).best()
print(hex(libc.offset_of('system')))
print(hex(libc.offset_of('str_bin_sh')))
base = libc.base_from('puts', 0x7f5e2c48eb40)

# 2. 有题目 ELF，没有 libc：按二进制自己的 GLIBC 版本需求缩小范围
libc = LibcSearcher.from_elf('./pwn').best()

# 3. 两者都有：最准
libc = search_libc('./pwn', puts=0x7f5e2c48eb40)
```

定位基址与任意符号偏移：

```python
base, resolved = libc.resolve({'puts': 0x7f5e2c48eb40})
print(hex(base), hex(base + libc.offset_of('system')))
```

需要注意的两点：

- **只给一个泄露符号时，同一偏移可能命中多个构建。** `best()` 默认选分数最高的并警告；
  `best(strict=True)` 在有多个候选时返回 `None`。如果这些候选的符号偏移完全一致
  （同一 libc 的不同打包），工具会提示“共享相同符号偏移”，任选其一结果相同。
- 想进一步排除候选，可以追加泄露符号：

```python
matches = LibcSearcher.from_leaks(puts=leaked).confirm(system=leaked_system)
```

`candidates(limit=...)`（候选列表）、`confirm`（追加条件）、`distinguish`（按单个符号验证）都只读本地索引，
不产生任何网络请求。

### 直接接 pwntools 的 tube

`LeakReader` 可以直接从 tube 读泄露地址，省掉手写 `recvuntil` + `int()`：

```python
from pwn import *
from libctool import LeakReader

io = process('./pwn')
reader = LeakReader(io, arch='amd64')
reader.leak('puts', until=b'puts: ')      # recvuntil(b'puts: ') 再 recvline
reader.leak('system', until=b'system: ')

print(hex(reader.base()))     # libc 基址
print(hex(reader.system()))   # system 的运行时地址
print(hex(reader.bin_sh()))   # "/bin/sh" 的运行时地址

io.sendline(p64(reader.system()))
```

也可以显式传入地址（不需要 tube），或一次传入多个：

```python
reader = LeakReader(arch='amd64').leaked(puts=0x7f5e2c48eb40, system=0x7f5e2c45c560)
libc = reader.identify()
base = reader.base()
```

读取形态：

| 写法 | 行为 |
|---|---|
| `leak('puts')` | 直接 `recvline` 并从文本里提取地址 |
| `leak('puts', until=b'puts: ')` | 先 `recvuntil`，再 `recvline` |
| `leak('puts', line=False, size=8)` | 读 8 个原始字节，按小端解析（`p64` 输出） |
| `leak('puts', 0x7f...)` | 直接用给定地址，不读 tube |

一次性收集多个符号：

```python
from libctool import leak_and_identify
libc = leak_and_identify(io, [('puts', b'puts: '), ('system', b'system: ')], arch='amd64')
```

没有安装 pwntools 时，`LeakReader` 仍可用，只是不能从 tube 读取，必须显式传地址。
识别结果按当前泄露集合缓存，`base()` / `system()` / `bin_sh()` 只搜索一次。

## 仓库索引缓存

`Packages.gz` 这类仓库索引响应会缓存在本地，避免同一次操作里跨多个 pocket /
组件反复下载几 MB 的索引。默认 6 小时后过期，过期后重新拉取并覆盖：

```bash
export LIBC_TOOL_INDEX_TTL=86400   # 秒；0 表示每次都用缓存直到网络失败
```

网络失败时会退回使用已过期的缓存，而不是直接报错。这些下载不再走 pwntools 的进度条，
输出不会和工具自己的日志交错。

## Debug 和运行库

debug 包里的 libc 可能是 debug-only ELF，没有 `.dynamic`，不能直接作为运行时 `libc.so.6`。工具现在会：

- 要求运行时 `libc.so.6` 必须有 `.dynamic`
- debug-only 文件另存为 `*.debug`
- 优先用 `eu-unstrip` 把 debug 符号合并到可运行 libc
- 已合并 debug 符号的 libc 不会再被源 libc 覆盖
- 即使 debug 符号获取失败，也会继续补齐 `DT_NEEDED` 依赖

本地运行旧 libc 程序时推荐用 loader 直接验证依赖解析：

```bash
./libc_dir/ld-linux-x86-64.so.2 --library-path ./libc_dir:. --list ./pwn
```

patch:

```bash
patchelf --set-interpreter "$PWD/libc_dir/ld-linux-x86-64.so.2" ./pwn
patchelf --force-rpath --set-rpath '$ORIGIN/libc_dir:$ORIGIN' ./pwn
```

如果使用 `patch`，工具会自动做上面的 interpreter/RPATH 处理；仍建议在 patch 后自己再跑一次：

```bash
./libc_dir/ld-linux-x86-64.so.2 --library-path ./libc_dir:. --list ./pwn
```
