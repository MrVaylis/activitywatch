"""Fail-closed preflight для заранее подготовленного disposable Linux container.

Внешняя проверка происхождения image и отсутствия host data остаётся обязательной.
"""

import hashlib
import json
import os
import socket
from pathlib import Path

from parity import canonical

MAX_MEMORY = 1024 * 1024 * 1024
MAX_PIDS = 64
HOSTNAME = 'aw-migration'


def check_isolation(status, cgroup, interfaces, mounts, limits, uid, hostname):
    """Проверяет измеримые ограничения; не принимает декларацию вместо данных."""
    if uid == 0 or hostname != HOSTNAME:
        raise ValueError('Требуется non-root и синтетический hostname aw-migration')
    if any(status.get(key) != '0000000000000000' for key in ('CapEff', 'CapBnd')) or status.get('NoNewPrivs') != '1':
        raise ValueError('Требуются cap-drop ALL и no-new-privileges')
    if cgroup.strip() != '0::/' or set(interfaces) != {'lo'}:
        raise ValueError('Требуются private cgroup v2 и loopback-only network')
    if not 0 < limits['memory_bytes'] <= MAX_MEMORY or limits['swap_bytes'] != 0:
        raise ValueError('Требуются memory <= 1 GiB и swap=0')
    if not 0 < limits['pids'] <= MAX_PIDS or not 0 < limits['cpu_quota'] <= limits['cpu_period']:
        raise ValueError('Требуются pids <= 64 и CPU <= 1 core')
    root = mounts.get('/')
    tmp = mounts.get('/tmp')
    if not root or 'ro' not in root[0] or not tmp or tmp[1] != 'tmpfs' or 'rw' not in tmp[0]:
        raise ValueError('Требуются read-only rootfs и writable tmpfs /tmp')
    for path, (_, fs) in mounts.items():
        if path in ('/', '/tmp'):
            continue
        if path in ('/etc/hosts', '/etc/hostname', '/etc/resolv.conf'):
            continue  # Runtime-generated container metadata; проверяет оператор.
        if path.startswith(('/proc/', '/sys/', '/dev/')) or path in ('/proc', '/sys', '/dev'):
            if fs in ('proc', 'sysfs', 'tmpfs', 'devpts', 'mqueue', 'cgroup2'):
                continue
        raise ValueError('Обнаружен дополнительный mount вне разрешённой системной области')
    return {'hostname': hostname, 'non_root': True, 'capabilities_dropped': True,
            'no_new_privs': True, 'private_cgroup_v2': True, 'interfaces': ['lo'],
            'readonly_rootfs': True, 'tmpfs': True, 'mount_allowlist': True, **limits}


def inspect_isolation():
    proc = Path('/proc/self')
    status = dict(line.split(':', 1) for line in (proc / 'status').read_text().splitlines() if ':' in line)
    status = {key: value.strip() for key, value in status.items()}
    mounts = {}
    for line in (proc / 'mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        fields = left.split()
        if fields[4] in mounts:
            raise ValueError('Обнаружены stacked mounts')
        mounts[fields[4]] = (fields[5].split(','), right.split()[0])
    cg = Path('/sys/fs/cgroup')
    try:
        quota, period = map(int, (cg / 'cpu.max').read_text().split())
        limits = {'memory_bytes': int((cg / 'memory.max').read_text()),
                  'swap_bytes': int((cg / 'memory.swap.max').read_text()),
                  'pids': int((cg / 'pids.max').read_text()),
                  'cpu_quota': quota, 'cpu_period': period}
    except (OSError, ValueError) as exc:
        raise ValueError('Не подтверждены конечные cgroup v2 limits') from exc
    return check_isolation(status, (proc / 'cgroup').read_text(),
                           [name for _, name in socket.if_nameindex()], mounts,
                           limits, os.geteuid(), socket.gethostname())


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def artifact_hash(engine, executable):
    """Rust: bytes бинарника. Python: canonical digest полного venv и interpreter.

    Базовая stdlib и shared libs принадлежат внешнему проверенному image.
    """
    if engine == 'rust':
        return file_hash(executable)
    root = executable.parent.parent
    config = root / 'pyvenv.cfg'
    if executable.parent.name != 'bin' or not config.is_file():
        raise ValueError('Python executable должен принадлежать отдельному venv')
    values = dict(line.split('=', 1) for line in config.read_text().splitlines() if '=' in line)
    values = {key.strip().lower(): value.strip().lower() for key, value in values.items()}
    if values.get('include-system-site-packages') != 'false':
        raise ValueError('Python venv не должен наследовать system-site-packages')
    entries = []
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            target = path.resolve(strict=True)
            if not target.is_relative_to(root.resolve()):
                if path.parent != executable.parent or not target.is_file() or file_hash(target) != file_hash(executable):
                    raise ValueError('Внешний symlink в Python artifact')
            entries.append([rel, 'symlink', os.readlink(path), file_hash(target) if target.is_file() else None])
        elif path.is_file():
            if path.suffix == '.egg-link' or path.name.startswith('__editable__'):
                raise ValueError('Editable install не поддерживается для baseline artifact')
            if path.name == 'direct_url.json' and json.loads(path.read_text(encoding='utf-8')).get('dir_info', {}).get('editable'):
                raise ValueError('Editable install не поддерживается для baseline artifact')
            if path.suffix == '.pth':
                for line in path.read_text(encoding='utf-8').splitlines():
                    line = line.strip()
                    if line and not line.startswith(('#', 'import ', 'import\t')):
                        if not (path.parent / line).resolve().is_relative_to(root.resolve()):
                            raise ValueError('Внешний import path в Python artifact')
            entries.append([rel, 'file', file_hash(path)])
        elif not path.is_dir():
            raise ValueError('Необычный тип файла в Python artifact')
    return hashlib.sha256(canonical(entries).encode()).hexdigest()
