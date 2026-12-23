#!/bin/sh
# 在解压后的 testcases 目录中运行。使用包内纯 Python 依赖，不安装到用户环境。
set -eu
cd "$(dirname "$0")"
PYTHON="${PYTHON:-python3}"
if [ -d offline ]; then
    export PYTHONPATH="$PWD/offline${PYTHONPATH:+:$PYTHONPATH}"
fi
case "${1:-doctor}" in
  conversation) shift; exec "$PYTHON" -B conversation.py "$@" ;;
  check|policy|replay|sdk) exec "$PYTHON" -B run.py "$@" ;;
  *) if [ "$#" -eq 0 ]; then set -- doctor; fi
     exec "$PYTHON" -B bench.py "$@" ;;
esac
