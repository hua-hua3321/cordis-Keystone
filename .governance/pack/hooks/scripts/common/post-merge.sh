#!/usr/bin/env bash
# post-merge.sh — registry 登记包装；实体触发器 = hooks/post-merge（由 install 安装）
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
exec bash "$ROOT/hooks/post-merge" "$@"
