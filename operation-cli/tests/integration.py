#!/usr/bin/env python3
"""Explicit live checks; board fixtures stay under /home/dev-lxh/tmp."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
KEY = str(Path.home() / '.ssh/id_ed25519_rock5bplus')
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', '-o',
       'HostKeyAlias=rock5bplus.local', '-i', KEY, 'dev-lxh@192.168.50.100']
BASE = '/home/dev-lxh/tmp/radxa-cli-test-' + uuid.uuid4().hex
SOURCE = BASE + "/a '中文"


def remote_python(code):
    import shlex
    return subprocess.run(SSH + ['python3 -c ' + shlex.quote(code)], check=True,
                          capture_output=True, text=True)


try:
    remote_python(f"""from pathlib import Path
import os
p=Path({SOURCE!r}); (p/'nested space').mkdir(parents=True)
(p/'.hidden').write_bytes(b'hidden\\x00content')
(p/'nested space'/\"quote ' 中文.txt\").write_text('hello 中文\\n')
os.link(p/'.hidden',p/'hardlink')
os.symlink('nested space',p/'symlink')
""")
    local_tmp = ROOT / '.build/test-tmp'
    local_tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='radxa-backup-check-', dir=local_tmp) as dest:
        args = [str(ROOT/'bin/rk5b+_sync-data'), '--path', SOURCE, '--dest', dest]
        subprocess.run(args + ['--dry-run'], check=True)
        assert list(Path(dest).iterdir()) == [], 'dry-run wrote files'
        subprocess.run(args + ['--interval', '100ms', '--count', '2'], check=True)
        copies = [p for p in Path(dest).iterdir() if p.is_dir()]
        assert len(copies) == 2
        for p in copies:
            assert (p/'.hidden').read_bytes() == b'hidden\x00content'
            assert (p/'nested space'/"quote ' 中文.txt").read_text() == 'hello 中文\n'
            assert os.readlink(p/'symlink') == 'nested space'
            assert (p/'.hidden').stat().st_ino == (p/'hardlink').stat().st_ino
            meta = json.loads(Path(str(p)+'.json').read_text())
            assert meta['status'] == 'complete' and meta['remote_path'] == SOURCE
        failed = subprocess.run([str(ROOT/'bin/rk5b+_sync-data'), '--path', BASE+'/missing', '--dest', dest])
        assert failed.returncode != 0
        assert not any(p.name.endswith('.partial') for p in Path(dest).iterdir())
        remote_python(f"from pathlib import Path; p=Path({SOURCE!r})/'unreadable'; p.write_text('blocked'); p.chmod(0)")
        partial = subprocess.run(args)
        assert partial.returncode != 0, 'unreadable file was reported as success'
        assert sum(p.name.endswith('.partial') for p in Path(dest).iterdir()) == 1
        assert len(list(Path(dest).glob('*.json'))) == 2, 'failed copy got success metadata'
        assert Path(dest).stat().st_mode & 0o777 == 0o700
    rate = subprocess.run([str(ROOT/'bin/rk5b+_rk_rate'), '--duration', '1', '--json'],
                          check=True, capture_output=True, text=True)
    result = json.loads(rate.stdout)
    assert {r['direction'] for r in result} == {'upload', 'download'}
    assert all(r['bytes'] > 0 and r['mbps'] > 0 for r in result)
    print('PASS: live SSH upload/download, recursive copies, hidden/Unicode/quoted paths,')
    print('symlinks, hardlinks, dry-run, periodic mode, missing-source/partial failure.')
    print(json.dumps(result, indent=2))
finally:
    remote_python(f"import shutil; shutil.rmtree({BASE!r}, ignore_errors=True)")
