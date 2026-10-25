#!/bin/sh
set -eu
cd "$(dirname "$0")"
npm --prefix web ci --no-audit --no-fund
npm --prefix web run build
python3 - <<'PY'
import gzip
from pathlib import Path
for p in Path('web/dist').rglob('*'):
    if p.is_file() and p.suffix in ('.html','.js','.css','.svg'):
        p.with_name(p.name+'.gz').write_bytes(gzip.compress(p.read_bytes(), compresslevel=9, mtime=0))
PY
mkdir -p .build
go test ./...
CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -trimpath -ldflags='-s -w' -o .build/rock-panel ./cmd/rock-panel
docker build --platform linux/arm64 -f deploy/Dockerfile -t rock-panel:0.2.0 .
docker save -o .build/rock-panel-image.tar rock-panel:0.2.0
docker image inspect rock-panel:0.2.0 --format 'production image: {{.Size}} bytes ({{.Architecture}})'
