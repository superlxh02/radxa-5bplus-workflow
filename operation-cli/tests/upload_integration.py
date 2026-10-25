#!/usr/bin/env python3
"""Live SFTP test; uses only its own local/remote temporary directories."""
import json
from pathlib import Path
import os
import shlex
import subprocess
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[1]
BASE = '/home/dev-lxh/tmp/radxa-upload-test-' + uuid.uuid4().hex
DEST = BASE + "/remote '[] 中文"
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
       '-o', 'HostKeyAlias=rock5bplus.local', '-i',
       str(Path.home()/'.ssh/id_ed25519_rock5bplus'), 'dev-lxh@192.168.50.100']


def remote(code):
    return subprocess.run(SSH + ['python3 -c '+shlex.quote(code)], check=True,
                          capture_output=True, text=True).stdout


try:
    local_tmp = ROOT / '.build/test-tmp'
    local_tmp.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='radxa-upload-', dir=local_tmp) as tmp:
        source = Path(tmp)/'''project [x]*?"' \\ 中文'''
        (source/'empty').mkdir(parents=True)
        (source/'nested').mkdir()
        (source/'.hidden').write_bytes(b'hello\x00hidden')
        filename = '''file*?[1]"'\\.txt'''
        (source/'nested'/filename).write_text('你好 SFTP\n')
        os.symlink('nested/'+filename, source/'symlink')
        args = [str(ROOT/'bin/rk5b+_upload-data'), '--source', str(source), '--path', DEST]
        subprocess.run(args+['--dry-run'], check=True)
        assert remote(f'import os; print(os.path.exists({BASE!r}))').strip() == 'False'
        subprocess.run(args, check=True)
        check = remote(f'''from pathlib import Path
import os,json
p=Path({DEST!r}); copies=list(p.iterdir()); assert len(copies)==1,copies
b=copies[0]; assert not b.name.endswith('.partial')
assert (b/'.hidden').read_bytes()==b'hello\\x00hidden'
assert (b/'nested'/{filename!r}).read_text()=='你好 SFTP\\n'
assert (b/'empty').is_dir()
assert os.readlink(b/'symlink')=={'nested/'+filename!r}
print(json.dumps({{'status':'PASS', 'files':[str(x.relative_to(b)) for x in b.rglob('*')]}}))
''')
        print(check)
        subprocess.run([str(ROOT/'bin/rk5b+_upload-data'), '--source', str(source/'nested'/filename), '--path', DEST], check=True)
        assert remote(f'from pathlib import Path; print(len(list(Path({DEST!r}).iterdir())))').strip() == '2'
        bad = subprocess.run([str(ROOT/'bin/rk5b+_upload-data'), '--source', str(source/'missing'), '--path', DEST])
        assert bad.returncode != 0
    print('PASS: real SFTP recursive/single upload, hidden files, empty directories,')
    print('symlinks, Unicode, spaces, quotes, literal glob/backslash paths, dry-run, missing source.')
finally:
    remote(f'import shutil; shutil.rmtree({BASE!r},ignore_errors=True)')
