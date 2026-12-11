"""libctool: docker / render."""

import os
import shlex

from ..core.paths import normalize_portable_relpath
from .labels import docker_resource_labels
from .template import docker_template_profile


def yaml_quote(value):
    text_value = str(value)
    return '"' + text_value.replace('\\', '\\\\').replace('"', '\\"') + '"'

def relative_container_path(root_path, file_path, container_root):
    rel_path = os.path.relpath(os.path.abspath(file_path), os.path.abspath(root_path))
    rel_path = rel_path.replace(os.sep, '/')
    return container_root if rel_path == '.' else f"{container_root}/{rel_path}"

def docker_exec_target_path(elf_container_path):
    return f"/tmp/libc_tool_exec_{os.path.basename(elf_container_path)}"

def render_docker_run_script():
    return """#!/bin/bash
set -e

if [ ! -z "$ENABLE_POW" ]
then
    if [ "$ENABLE_POW" == "1" ]
    then
        echo "=================proof-of-work================="
        echo ""
        rand_str=$(head -c 27 /dev/urandom | base64)
        hash_value=$(echo -n "$rand_str" | sha256sum - | cut -c 1-64)
        frontend=$(echo "$rand_str" | cut -c -4 )
        backend=$(echo "$rand_str" | cut -c 5- )
        prompt="sha256(XXXX + \\"${backend}\\") == ${hash_value}"
        echo $prompt
        echo -n "Gime me XXXX: "

        read -t 300 -r input_hash

        if [ "$input_hash" != "$frontend" ]
        then
            echo "Proof of work failed!"
            exit 2
        fi
    fi
fi

unset ENABLE_POW

if [ ! -z "$FLAG" ]
then
    if [ "$(cat /home/ctf/flag)" != "$FLAG" ]
    then
        echo $FLAG > /home/ctf/flag
        chmod 644 /home/ctf/flag
    fi
fi

unset FLAG

launch_script=${LIBC_TOOL_LAUNCH_SCRIPT:-/run_challenge.sh}
gdbserver_enabled=${LIBC_TOOL_GDBSERVER:-0}
gdb_port=${LIBC_TOOL_GDB_PORT:-1234}
gdb_prepare=${LIBC_TOOL_GDB_PREPARE:-}
gdb_target=${LIBC_TOOL_GDB_TARGET:-}
runtime_library_path=${LIBC_TOOL_LIBRARY_PATH:-}
# Unprivileged containers cannot call personality(ADDR_NO_RANDOMIZE); keep ASLR enabled.
gdbserver_options=(--once --no-disable-randomization)

if [ ! -x "$launch_script" ]
then
    echo "launch script not found: $launch_script" >&2
    exit 2
fi

if [ "$gdbserver_enabled" = "1" ]
then
    if [ ! -z "$gdb_prepare" ]
    then
        if [ ! -x "$gdb_prepare" ]
        then
            echo "gdb prepare script not found: $gdb_prepare" >&2
            exit 2
        fi
        "$gdb_prepare"
    fi
    if [ ! -z "$gdb_target" ]
    then
        if [ ! -x "$gdb_target" ]
        then
            echo "gdb target not found: $gdb_target" >&2
            exit 2
        fi
        if [ ! -z "$runtime_library_path" ]
        then
            exec runuser -u ctf --pty -- timeout "${TIMEOUT:-300}" \
                gdbserver "${gdbserver_options[@]}" --wrapper env "LD_LIBRARY_PATH=${runtime_library_path}" -- \
                "0.0.0.0:${gdb_port}" "$gdb_target"
        fi
        exec runuser -u ctf --pty -- timeout "${TIMEOUT:-300}" \
            gdbserver "${gdbserver_options[@]}" "0.0.0.0:${gdb_port}" "$gdb_target"
    fi
    exec runuser -u ctf --pty -- timeout "${TIMEOUT:-300}" \
        gdbserver "${gdbserver_options[@]}" "0.0.0.0:${gdb_port}" "$launch_script"
fi

exec runuser -u ctf --pty -- timeout "${TIMEOUT:-300}" "$launch_script"
"""

def render_docker_challenge_script(challenge_dir, command):
    return f"""#!/bin/bash
set -e

challenge_dir={shlex.quote(challenge_dir)}
prepare_script=/prepare_gdb_target.sh
runtime_library_path=${{LIBC_TOOL_LIBRARY_PATH:-}}

if [ ! -d "$challenge_dir" ]
then
    echo "challenge dir not found: $challenge_dir" >&2
    exit 2
fi

if [ -x "$prepare_script" ]
then
    "$prepare_script"
fi

cd "$challenge_dir"
if [ ! -z "$runtime_library_path" ]
then
    export LD_LIBRARY_PATH="$runtime_library_path"
else
    unset LD_LIBRARY_PATH
fi
{command}
"""

def render_docker_gdb_prepare_script(
    runtime_root,
    elf_container_path,
    exec_target_path,
    interpreter_path='',
    runtime_loader_path='',
):
    return f"""#!/bin/bash
set -e

runtime_root={shlex.quote(runtime_root)}
overlay_dir=${{LIBC_TOOL_RUNTIME_OVERLAY:-/tmp/libc_tool_runtime_extra}}
elf_source={shlex.quote(elf_container_path)}
exec_target={shlex.quote(exec_target_path)}
interpreter_path={shlex.quote(interpreter_path)}
runtime_loader_path={shlex.quote(runtime_loader_path)}

mkdir -p "$overlay_dir"
find "$overlay_dir" -mindepth 1 -maxdepth 1 -exec rm -rf {{}} +

cp -f "$elf_source" "$exec_target"
chmod 755 "$exec_target"

if [ ! -z "$interpreter_path" ] && [ ! -z "$runtime_loader_path" ]
then
    target_dir=$(dirname "$exec_target")
    for base_dir in "$(pwd)" "$target_dir"
    do
        interpreter_link="$base_dir/$interpreter_path"
        mkdir -p "$(dirname "$interpreter_link")"
        if [ -e "$interpreter_link" ] || [ -L "$interpreter_link" ]
        then
            continue
        fi
        ln -s "$runtime_loader_path" "$interpreter_link"
    done
fi

if [ ! -d "$runtime_root" ]
then
    exit 0
fi

find "$runtime_root" \\( -type f -o -type l \\) -print0 | while IFS= read -r -d '' lib_path
do
    base=$(basename "$lib_path")
    case "$base" in
        ld.so|ld-linux*|libc.so*|libpthread.so*|libm.so*|libdl.so*|librt.so*|libutil.so*|libnsl.so*|libresolv.so*|libanl.so*|libBrokenLocale.so*|libthread_db.so*|libSegFault.so*|libmemusage.so*|libpcprofile.so*|libcrypt.so*)
            continue
            ;;
    esac
    cp -Lf "$lib_path" "$overlay_dir/$base"
done
"""

def gdb_quote_string(value):
    return '"' + str(value).replace('\\', '\\\\').replace('"', '\\"') + '"'

def render_docker_gdb_script(
    elf_bundle_rel,
    runtime_bundle_rel,
    challenge_bundle_rel,
    enable_gdbserver=False,
    gdb_port=1234,
    host_port=None,
    remote_host='127.0.0.1',
    remote_exec_file='/tmp/libc_tool_exec_pwn',
    source_dir=None,
):
    lines = [
        "# generated by libc_tool docker",
        "set pagination off",
        "set confirm off",
        "set breakpoint pending on",
        "set auto-solib-add on",
        "set disable-randomization off",
        "set follow-fork-mode parent",
        "# Keep command shells usable when they fork or vfork helper processes.",
        "set detach-on-fork on",
        "set print thread-events off",
        "set tcp connect-timeout 1",
        "set remotetimeout 5",
        "python",
        "import os",
        "import gdb",
        "",
        "def _libc_tool_gdb_quote(value):",
        "    return '\"' + str(value).replace('\\\\', '\\\\\\\\').replace('\"', '\\\\\"') + '\"'",
        "",
        "def _libc_tool_run(command):",
        "    try:",
        "        gdb.execute(command)",
        "    except gdb.error as exc:",
        "        gdb.write(f\"libc_tool: {exc}\\n\", gdb.STDERR)",
        "",
        "deploy_dir = os.path.realpath(os.environ.get('LIBC_TOOL_DEPLOY_DIR') or os.getcwd())",
        f"challenge_dir = os.path.join(deploy_dir, {normalize_portable_relpath(challenge_bundle_rel)!r})",
        f"runtime_dir = os.path.join(deploy_dir, {normalize_portable_relpath(runtime_bundle_rel)!r})",
        f"elf_path = os.path.join(deploy_dir, {normalize_portable_relpath(elf_bundle_rel)!r})",
        "bundle_dir = os.path.commonpath([challenge_dir, runtime_dir])",
        "solib_search_paths = ':'.join([runtime_dir, challenge_dir])",
        "_libc_tool_run(f'set sysroot {bundle_dir}')",
        "_libc_tool_run(f'set solib-search-path {solib_search_paths}')",
        # libc6-dbg unpacks to <prefix>/usr/lib/debug/.build-id/.., so the
        # debug directory must be that `debug` root, not the runtime dir.
        "debug_file_dir = os.path.join(runtime_dir, 'debug')",
        "if not os.path.isdir(debug_file_dir):",
        "    debug_file_dir = runtime_dir",
        "_libc_tool_run(f'set debug-file-directory {debug_file_dir}')",
        "_libc_tool_run(f'directory {_libc_tool_gdb_quote(challenge_dir)}')",
        "_libc_tool_run(f'set substitute-path {_libc_tool_gdb_quote(\"/challenge\")} {_libc_tool_gdb_quote(challenge_dir)}')",
        "_libc_tool_run(f'set substitute-path {_libc_tool_gdb_quote(\"/runtime\")} {_libc_tool_gdb_quote(runtime_dir)}')",
        "_libc_tool_run(f'set substitute-path {_libc_tool_gdb_quote(\"/tmp/libc_tool_runtime_extra\")} {_libc_tool_gdb_quote(runtime_dir)}')",
        "_libc_tool_run(f'file {_libc_tool_gdb_quote(elf_path)}')",
        "def _libc_tool_refresh_shared_libraries(_event=None):",
        "    try:",
        "        gdb.execute('sharedlibrary', to_string=True)",
        "    except gdb.error:",
        "        pass",
        "",
        "try:",
        "    gdb.events.stop.connect(_libc_tool_refresh_shared_libraries)",
        "except AttributeError:",
        "    pass",
        "end",
    ]
    if source_dir:
        # debug.gdb runs on the host, so this is a host path, not a bundle path.
        lines.extend([
            f"source_dir = {str(source_dir)!r}",
            "if os.path.isdir(source_dir):",
            "    _libc_tool_run(f'directory {_libc_tool_gdb_quote(source_dir)}')",
            # glibc embeds its build directory; map it onto the source tree so
            # `list` resolves the file behind an address.
            "    _libc_tool_run(f'set substitute-path /build/glibc {_libc_tool_gdb_quote(source_dir)}')",
        ])
    if enable_gdbserver:
        remote_target = f"{remote_host}:{int(gdb_port)}"
        if host_port:
            retry_message = (
                f"libc_tool: gdbserver is not ready. "
                f"keep one client connected to 127.0.0.1:{int(host_port)}, "
                f"then run libc_tool_remote.\n"
            )
        else:
            retry_message = "libc_tool: gdbserver is not ready. Run libc_tool_remote later.\n"
        lines.extend([
            f"set remote exec-file {gdb_quote_string(remote_exec_file)}",
            "python",
            "import os",
            "import time",
            "import gdb",
            "",
            "def _libc_tool_remote_wait_seconds():",
            "    try:",
            "        value = float(os.environ.get('LIBC_TOOL_GDB_WAIT', '10'))",
            "    except (TypeError, ValueError):",
            "        value = 10.0",
            "    return max(0.0, min(value, 300.0))",
            "",
            "def _libc_tool_disconnect_remote():",
            "    try:",
            "        gdb.execute('disconnect', to_string=True)",
            "    except gdb.error:",
            "        pass",
            "",
            "def _libc_tool_connect_remote():",
            "    deadline = time.monotonic() + _libc_tool_remote_wait_seconds()",
            "    last_error = None",
            "    while True:",
            "        try:",
            f"            gdb.execute({('target remote ' + remote_target)!r})",
            "            _libc_tool_refresh_shared_libraries()",
            "            return True",
            "        except gdb.error as exc:",
            "            last_error = exc",
            "            _libc_tool_disconnect_remote()",
            "            if time.monotonic() >= deadline:",
            f"                gdb.write({retry_message!r}, gdb.STDERR)",
            "                if last_error:",
            "                    gdb.write(f'libc_tool: {last_error}\\n', gdb.STDERR)",
            "                return False",
            "            time.sleep(0.25)",
            "end",
            "define libc_tool_remote",
            "  python _libc_tool_connect_remote()",
            "end",
            "document libc_tool_remote",
            f"Wait for and connect to libc_tool gdbserver at {remote_target}.",
            "end",
            "python",
            "_libc_tool_connect_remote()",
            "end",
        ])
    else:
        lines.append("# regenerate with --gdbserver if you want target remote preconfigured")
    lines.append("")
    return "\n".join(lines)

def render_docker_gdb_wrapper():
    return """#!/bin/bash
set -e

script_dir="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
export LIBC_TOOL_DEPLOY_DIR="$script_dir"

exec gdb -q -x "$script_dir/debug.gdb" "$@"
"""

def render_dockerfile(base_image, template_name, enable_gdbserver=False, template_profile=None):
    template_profile = template_profile or docker_template_profile(template_name)
    launcher = template_profile.get('launcher', 'socat')
    if launcher != 'socat':
        header = f"# generated by libc_tool docker, based on {template_name}\n"
        alpine = base_image.startswith('alpine:')
        if launcher == 'nsjail':
            return header + f"""FROM {base_image}

USER root

COPY ./flag /chroot/home/ctf/flag
COPY ./run_pwn.sh /run_pwn.sh
COPY ./nsjail.cfg /nsjail.cfg
COPY ./start.sh /start.sh

RUN chmod 644 /chroot/home/ctf/flag && \\
    chmod 755 /run_pwn.sh /start.sh

EXPOSE 1337

CMD [\"/start.sh\"]
"""
        if launcher == 'red-jail':
            return header + f"""FROM {base_image}

COPY ./bundle/challenge /srv/app
COPY ./flag /srv/app/flag
COPY ./run_pwn.sh /srv/app/run_pwn.sh

RUN chmod 755 /srv/app/run_pwn.sh
"""
        packages = ['bash', 'coreutils']
        if alpine:
            packages.append('shadow')
        else:
            packages.append('util-linux')
        if launcher == 'xinetd':
            packages.append('xinetd')
        if enable_gdbserver:
            packages.append('gdbserver')
        package_text = ' '.join(packages)
        if alpine:
            install = (
                f"RUN apk add --no-cache {package_text} && \\\n"
                "    if ! id -u ctf >/dev/null 2>&1; then adduser -D -s /bin/sh ctf; fi"
            )
        else:
            install = (
                f"RUN apt-get update && \\\n"
                f"    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends {package_text} && \\\n"
                "    rm -rf /var/lib/apt/lists/* && \\\n"
                "    if ! id -u ctf >/dev/null 2>&1; then useradd -m -s /bin/sh ctf; fi"
            )
        asset_lines = []
        if launcher == 'xinetd':
            asset_lines.append('COPY ./ctf.xinetd /etc/ctf.xinetd')
            if 'xinetd' in template_profile.get('assets', {}):
                asset_lines.append('COPY ./bin/xinetd /usr/sbin/xinetd')
        elif launcher == 'ynetd':
            asset_lines.append('COPY ./bin/ynetd /usr/local/bin/ynetd')
        asset_text = '\n'.join(asset_lines)
        if launcher == 'xinetd':
            command = 'xinetd -f /etc/ctf.xinetd -pidfile /run/xinetd.pid -limit 1000 -reuse; sleep infinity'
        else:
            command = '/usr/local/bin/ynetd -p 1337 -lp 500 -se y /run_pwn.sh'
        return header + f"""FROM {base_image}

USER root

{install}

WORKDIR /home/ctf

COPY ./flag ./flag
COPY ./run_pwn.sh /
COPY ./run_challenge.sh /
COPY ./prepare_gdb_target.sh /
{asset_text}

RUN chmod 644 ./flag && \\
    chmod 755 /run_pwn.sh /run_challenge.sh /prepare_gdb_target.sh && \\
    chmod 755 /usr/sbin/xinetd /usr/local/bin/ynetd 2>/dev/null || true && \\
    chown -R root:root .

EXPOSE 1337

CMD {command}
"""
    header = f"# generated by libc_tool docker, based on {template_name}\n"
    alpine_packages = "socat bash util-linux coreutils shadow"
    debian_packages = "socat bash util-linux coreutils"
    if enable_gdbserver:
        alpine_packages += " gdbserver"
        debian_packages += " gdbserver"
    socat_listen = (
        "tcp-l:1337,reuseaddr,fork,max-children=1"
        if enable_gdbserver
        else "tcp-l:1337,reuseaddr,fork"
    )
    socat_exec = "exec:/run_pwn.sh"
    if base_image.startswith('alpine:'):
        return header + f"""FROM {base_image}

USER root

RUN apk update && \\
    apk add --no-cache {alpine_packages} && \\
    if ! id -u ctf >/dev/null 2>&1; then adduser -D -s /bin/sh ctf; fi

WORKDIR /home/ctf

COPY ./flag ./flag
COPY ./run_pwn.sh /
COPY ./run_challenge.sh /
COPY ./prepare_gdb_target.sh /

RUN chmod 644 ./flag && \\
    chmod 755 /run_pwn.sh && \\
    chmod 755 /run_challenge.sh && \\
    chmod 755 /prepare_gdb_target.sh && \\
    chown -R root:root .

EXPOSE 1337

CMD socat {socat_listen} {socat_exec}
"""
    return header + f"""FROM {base_image}

USER root

RUN apt-get update && \\
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends {debian_packages} && \\
    rm -rf /var/lib/apt/lists/* && \\
    if ! id -u ctf >/dev/null 2>&1; then useradd -m -s /bin/sh ctf; fi

WORKDIR /home/ctf

COPY ./flag ./flag
COPY ./run_pwn.sh /
COPY ./run_challenge.sh /
COPY ./prepare_gdb_target.sh /

RUN chmod 644 ./flag && \\
    chmod 755 /run_pwn.sh && \\
    chmod 755 /run_challenge.sh && \\
    chmod 755 /prepare_gdb_target.sh && \\
    chown -R root:root .

EXPOSE 1337

CMD socat {socat_listen} {socat_exec}
"""

def render_docker_compose(config):
    resource_labels = docker_resource_labels(config)
    challenge_mount = './' + normalize_portable_relpath(config['challenge_dir_rel'])
    runtime_mount = './' + normalize_portable_relpath(config['runtime_dir_rel'])
    lines = [
        "# docker-compose.yaml generated by libc_tool docker",
        "services:",
        "  pwn:",
        "    build:",
        "      context: .",
        "      labels:",
    ]
    for key, value in resource_labels:
        lines.append(f"        {key}: {yaml_quote(value)}")
    lines.extend([
        f"    container_name: {yaml_quote(config['container_name'])}",
        f"    working_dir: {yaml_quote(config['challenge_root'])}",
        "    restart: unless-stopped",
        "    labels:",
    ])
    for key, value in resource_labels:
        lines.append(f"      {key}: {yaml_quote(value)}")
    lines.extend([
        "    environment:",
        f"      FLAG: {yaml_quote(config['flag'])}",
        f"      ENABLE_POW: {yaml_quote('1' if config['enable_pow'] else '0')}",
        f"      TIMEOUT: {yaml_quote(str(config['timeout']))}",
        f"      LIBC_TOOL_LAUNCH_SCRIPT: {yaml_quote('/run_challenge.sh')}",
        f"      LIBC_TOOL_GDBSERVER: {yaml_quote('1' if config['enable_gdbserver'] else '0')}",
        f"      LIBC_TOOL_GDB_PORT: {yaml_quote(str(config['gdb_port']))}",
        f"      LIBC_TOOL_GDB_PREPARE: {yaml_quote(config['gdb_prepare_script'])}",
        f"      LIBC_TOOL_GDB_TARGET: {yaml_quote(config['gdb_target_path'])}",
        f"      LIBC_TOOL_RUNTIME_OVERLAY: {yaml_quote(config['runtime_overlay_path'])}",
        f"      LIBC_TOOL_LIBRARY_PATH: {yaml_quote(config['library_path_env'])}",
        "    ports:",
        f"      - {yaml_quote(str(config['host_port']) + ':1337')}",
        "    volumes:",
        f"      - {yaml_quote(challenge_mount + ':' + config['challenge_root'])}",
        f"      - {yaml_quote(runtime_mount + ':' + config['runtime_root'])}",
    ])
    if config.get('privileged'):
        lines.insert(lines.index("    environment:"), "    privileged: true")
    if config['enable_gdbserver']:
        lines.insert(
            lines.index("    volumes:"),
            f"      - {yaml_quote('127.0.0.1:' + str(config['gdb_port']) + ':' + str(config['gdb_port']))}",
        )
    lines.append("")
    return "\n".join(lines)
