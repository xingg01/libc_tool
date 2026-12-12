# Documentation index · 文档索引

[English README](../README.md) · [中文 README](../README_CN.md)

Detailed reference for `libc_tool`. Each page is written in English; the Chinese column gives the
same topic so a reader can pick the entry point. 详细说明为英文，中文列给出对应主题，便于对照查找。

| Document · 文档 | Topic · 主题 |
|---|---|
| [architecture.md](architecture.md) | Python package layout, native core, fallback, state locations · Python 包结构、原生 core、回退行为、状态位置 |
| [installation.md](installation.md) | install paths, system packages, libc-database, environment variables, mirrors · 安装方式、系统依赖、数据库、环境变量、镜像源 |
| [libc-detection.md](libc-detection.md) | ELF signals, index cache, match order, ranking, architectures · ELF 信号、索引缓存、匹配顺序、排序、架构 |
| [runtime-dependencies.md](runtime-dependencies.md) | runtime vs debug libc, download chain, `DT_NEEDED`, ABI checks, package integrity · runtime 与 debug libc、下载链路、依赖解析、ABI 校验、包完整性 |
| [patching.md](patching.md) | `rpath` vs `replace-needed`, patch artifacts, restore checks, isolation · patch 两种模式、产物、restore 校验、隔离机制 |
| [docker-deployment.md](docker-deployment.md) | templates, bundle layout, ports, lifecycle, labels · 模板、bundle 布局、端口、生命周期、标签 |
| [remote-debugging.md](remote-debugging.md) | gdbserver, `debug.gdb`, `debug.sh`, source-level debugging · gdbserver、调试脚本、源码级调试 |
| [cli-reference.md](cli-reference.md) | every command, flag, default, and side effect · 每条命令的参数、默认值与副作用 |
| [library-usage.md](library-usage.md) | `LibcSearcher` and `LeakReader` inside an exploit script · 在 exp 脚本中使用离线识别接口 |

## Related · 相关

| Link · 链接 | Contents · 内容 |
|---|---|
| [README.md](../README.md) | English overview, install, quick start, full command table · 英文总览、安装、快速开始、命令表 |
| [README_CN.md](../README_CN.md) | 同一个文档的中文版 · the same document in Chinese |
