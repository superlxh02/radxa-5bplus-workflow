#!/bin/sh
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
umask 077
mkdir -p bin
mkdir -p .build/tmp
TMPDIR="$PWD/.build/tmp" python3 -m unittest discover -s dev -p 'test_*.py'
TMPDIR="$PWD/.build/tmp" python3 -m unittest discover -s perf -p 'test_*.py'
go test ./...
go build -trimpath -o rk_rate/rk5b+_rk_rate ./rk_rate
go build -trimpath -o sync-data/rk5b+_sync-data ./sync-data
go build -trimpath -o upload-data/rk5b+_upload-data ./upload-data
go build -trimpath -o clash/rk5b+_clash ./clash
go build -trimpath -o dev/rk5b+_dev ./dev
go build -trimpath -o perf/rk5b+_perf ./perf
cp -p rk_rate/rk5b+_rk_rate bin/rk5b+_rk_rate
cp -p sync-data/rk5b+_sync-data bin/rk5b+_sync-data
cp -p upload-data/rk5b+_upload-data bin/rk5b+_upload-data
cp -p clash/rk5b+_clash bin/rk5b+_clash
cp -p dev/rk5b+_dev bin/rk5b+_dev
cp -p perf/rk5b+_perf bin/rk5b+_perf
shasum -a 256 bin/rk5b+_rk_rate bin/rk5b+_sync-data bin/rk5b+_upload-data bin/rk5b+_clash bin/rk5b+_dev bin/rk5b+_perf > bin/SHA256SUMS
printf '已构建并备份至 operation-cli/bin（当前操作系统和 CPU 架构）。\n'
