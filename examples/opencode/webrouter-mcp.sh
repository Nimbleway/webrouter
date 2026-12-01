#!/bin/sh
set -eu

uvx_path=$(command -v uvx) || {
    printf '%s\n' 'Install uv and make uvx available on the OpenCode server PATH.' >&2
    exit 127
}
case "$uvx_path" in
    /*) ;;
    *) uvx_path="$PWD/$uvx_path" ;;
esac
cache_dir="${XDG_CACHE_HOME:-$HOME/.cache}/webrouter-opencode"
isolated_home=$(mktemp -d)
trap 'rm -rf -- "$isolated_home"' EXIT
cd "$isolated_home"

# Keep uv's download cache while isolating WebRouter's environment and credential files.
env -i PATH="$PATH" HOME="$isolated_home" \
    UV_CACHE_DIR="$cache_dir/uv" UV_PYTHON_INSTALL_DIR="$cache_dir/python" \
    WEB_ROUTER_MCP_TOOLS=search,extract WEB_ROUTER_MCP_LOAD_ENV=off \
    WEB_ROUTER_MCP_CWD_ENV=off WEB_ROUTER_MCP_REMEMBERED_ENV=off \
    "$uvx_path" --no-config --python '>=3.11' --from 'webrouter[mcp]==0.17.0' web-router-mcp
