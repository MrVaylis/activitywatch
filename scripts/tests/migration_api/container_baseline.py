"""Подготовка pinned baseline и изолированный capture в одноразовых Linux-контейнерах."""

import argparse
import json
import shutil
import subprocess
import sys
import sysconfig
import tarfile
import tempfile
import tomllib
from collections import Counter
from pathlib import Path

from inventory import ROOT, inventory
from isolation import artifact_hash, file_hash
from parity import BASELINE_SHA, compare

BASELINE_ROOT = '3b9553f5439e24741ba4264cf2ee7fb32b330fad'
SOURCES = {
    'aw-client': '7c11f03bb797cfc1faccf3cb277b880fa579c854',
    'aw-core': 'd1dc5703167e312965bb6f20dee83cd10a6be454',
    'aw-server': BASELINE_SHA['python'],
    'aw-server-rust': BASELINE_SHA['rust'],
}
REL_HARNESS = Path('scripts/tests/migration_api')
TMPFS_CONFIG = 'rw,noexec,nosuid,nodev,size=128m,mode=1777'
RUNTIME_OPTIONS = [
    '--network', 'none', '--hostname', 'aw-migration', '--user', '10001:10001',
    '--read-only', '--tmpfs', f'/tmp:{TMPFS_CONFIG}',
    '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges', '--cgroupns', 'private',
    '--ipc', 'private',
    '--memory', '1g', '--memory-swap', '1g', '--cpus', '1', '--pids-limit', '64',
]


def command(*args, cwd=None, timeout=120):
    return subprocess.check_output(args, cwd=cwd, timeout=timeout, text=True, encoding='utf-8').strip()


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=True, indent=2, sort_keys=True) + '\n', encoding='utf-8')


def locked_requirements(lock):
    """Только runtime-пакеты из исторического lock, с исходными markers и хешами."""
    rows = []
    for package in lock['package']:
        if 'main' not in package.get('groups', []) or package['name'] in ('aw-client', 'aw-core'):
            continue
        if package.get('source') or not package.get('files'):
            raise ValueError(f'Нет проверяемых PyPI артефактов: {package["name"]}')
        marker = package.get('markers')
        if isinstance(marker, dict):
            marker = marker.get('main')
        hashes = sorted({entry['hash'] for entry in package['files']})
        if any(not digest.startswith('sha256:') or len(digest) != 71 for digest in hashes):
            raise ValueError(f'Недопустимый lock hash: {package["name"]}')
        requirement = f'{package["name"]}=={package["version"]}'
        if marker:
            requirement += f' ; {marker}'
        rows.append(requirement + ' ' + ' '.join(f'--hash={digest}' for digest in hashes))
    if not rows:
        raise ValueError('Пустой runtime lock')
    return '\n'.join(sorted(rows)) + '\n'


def prepare(destination):
    destination.mkdir(parents=True, exist_ok=False)
    for name, pin in SOURCES.items():
        link = command('git', 'ls-tree', BASELINE_ROOT, name, cwd=ROOT)
        if link != f'160000 commit {pin}\t{name}':
            raise ValueError(f'Исторический gitlink изменён: {name}')
        checkout = ROOT / name
        # В рабочем checkout сохраняем существующую ветку и index. Init нужен только
        # для пустых gitlinks одноразового сборочного checkout.
        if not (checkout / '.git').exists():
            subprocess.run(['git', 'submodule', 'update', '--init', '--depth', '1', '--', name], cwd=ROOT, check=True, timeout=120)
        if subprocess.run(['git', 'cat-file', '-e', f'{pin}^{{commit}}'], cwd=checkout, capture_output=True).returncode:
            subprocess.run(['git', 'fetch', '--depth', '1', 'origin', pin], cwd=checkout, check=True, timeout=120)
        # Архивируются только tracked bytes исторической ревизии, без .git и данных хоста.
        target = destination / name
        target.mkdir()
        with tempfile.TemporaryDirectory() as temporary:
            archive = Path(temporary) / 'source.tar'
            command('git', 'archive', '--format=tar', f'--output={archive}', pin, cwd=checkout)
            with tarfile.open(archive) as source:
                source.extractall(target, filter='data')
    harness = destination / REL_HARNESS
    harness.mkdir(parents=True)
    for name in ('Containerfile', 'container_baseline.py', 'capture.py', 'inventory.py', 'isolation.py', 'parity.py', 'cases.json'):
        shutil.copyfile(ROOT / REL_HARNESS / name, harness / name)
    lock = destination / 'aw-server/poetry.lock'
    (destination / 'requirements.txt').write_text(locked_requirements(tomllib.loads(lock.read_text(encoding='utf-8'))), encoding='utf-8')
    write_json(destination / 'source-pins.json', {'root': BASELINE_ROOT, 'gitlinks': SOURCES,
              'python_lock_sha256': file_hash(lock), 'rust_lock_sha256': file_hash(destination / 'aw-server-rust/Cargo.lock')})


def verify_installed_sources(root, purelib):
    packages = {'aw-core': ('aw_cli', 'aw_core', 'aw_datastore', 'aw_transform', 'aw_query'),
                'aw-client': ('aw_client',), 'aw-server': ('aw_server',)}
    count = 0
    for repository, names in packages.items():
        for name in names:
            sources = sorted((root / repository / name).rglob('*.py'))
            if not sources:
                raise ValueError(f'Отсутствуют исходники Python package: {name}')
            for source in sources:
                installed = purelib / source.relative_to(root / repository)
                if not installed.is_file() or file_hash(source) != file_hash(installed):
                    raise ValueError(f'Установленный Python source отличается: {source.relative_to(root)}')
                count += 1
    if count == 0:
        raise ValueError('Python sources не найдены')
    return count


def manifest():
    pins = json.loads((ROOT / 'source-pins.json').read_text(encoding='utf-8'))
    if pins['root'] != BASELINE_ROOT or pins['gitlinks'] != SOURCES:
        raise ValueError('Неверные source pins')
    verified = verify_installed_sources(ROOT, Path(sysconfig.get_paths()['purelib']))
    for engine, executable in [('python', Path(sys.executable)), ('rust', ROOT / 'bin/aw-server')]:
        metadata = {'source_pins': pins, 'engine': engine, 'source_label': BASELINE_SHA[engine],
                    'source_tree_sha256': inventory()['source_sha256'], 'executable_sha256': file_hash(executable),
                    'artifact_sha256': artifact_hash(engine, executable)}
        if engine == 'python':
            metadata.update(python_version=sys.version, verified_python_files=verified,
                            installed_packages=command(str(executable), '-I', '-B', '-m', 'pip', 'freeze', '--all').splitlines())
        else:
            metadata['toolchain'] = (ROOT / 'rust-build.txt').read_text(encoding='utf-8')
        write_json(ROOT / f'{engine}.manifest.json', metadata)


def verify_container(inspection, image_id):
    host = inspection['HostConfig']
    config = inspection['Config']
    expected = {'NetworkMode': 'none', 'ReadonlyRootfs': True, 'Privileged': False,
                'CgroupnsMode': 'private', 'IpcMode': 'private', 'Memory': 1024**3, 'MemorySwap': 1024**3,
                'NanoCpus': 10**9, 'PidsLimit': 64, 'CapDrop': ['ALL']}
    if any(host.get(key) != value for key, value in expected.items()):
        raise ValueError('Docker runtime config не соответствует isolation policy')
    if (inspection['Image'] != image_id or config['Hostname'] != 'aw-migration' or config['User'] != '10001:10001'
            or host.get('Binds') or host.get('VolumesFrom') or host.get('Mounts') or host.get('PortBindings')
            or host.get('Devices') or host.get('DeviceRequests') or host.get('CapAdd')
            or host.get('PidMode') not in ('', 'private', None) or host.get('UTSMode') not in ('', 'private', None)
            or host.get('Tmpfs') != {'/tmp': TMPFS_CONFIG}
            or not any(option in ('no-new-privileges', 'no-new-privileges:true') for option in host.get('SecurityOpt', []))
            or any(mount.get('Type') != 'tmpfs' or mount.get('Destination') != '/tmp' for mount in inspection['Mounts'])):
        raise ValueError('Обнаружена внешняя связь контейнера или неверная identity')
    return {'image_id': image_id, 'container_id': inspection['Id'], 'host_config': expected,
            'security_opt': host['SecurityOpt'], 'tmpfs': host['Tmpfs'], 'mounts': inspection['Mounts'],
            'hostname': config['Hostname'], 'user': config['User']}


def run(image, evidence):
    evidence.mkdir(parents=True, exist_ok=False)
    image_id = command('docker', 'image', 'inspect', '--format', '{{.Id}}', image)
    for engine, executable in [('python', '/baseline/venv/bin/python'), ('rust', '/baseline/bin/aw-server')]:
        container = command('docker', 'create', *RUNTIME_OPTIONS, image_id, '/baseline/venv/bin/python', '-B',
                            '/baseline/scripts/tests/migration_api/capture.py', engine, executable,
                            '--source-label', BASELINE_SHA[engine], '--build-manifest', f'/baseline/{engine}.manifest.json',
                            '--isolated-linux')
        try:
            inspection = json.loads(command('docker', 'inspect', container))[0]
            write_json(evidence / f'{engine}.isolation.json', verify_container(inspection, image_id))
            subprocess.run(['docker', 'cp', f'{container}:/baseline/{engine}.manifest.json', str(evidence / f'{engine}.manifest.json')], check=True, timeout=30)
            with (evidence / f'{engine}.trace.json').open('wb') as stdout, (evidence / f'{engine}.stderr.log').open('wb') as stderr:
                subprocess.run(['docker', 'start', '-a', container], stdout=stdout, stderr=stderr, check=True, timeout=150)
            state = json.loads(command('docker', 'inspect', '--format', '{{json .State}}', container))
            if state['Running'] or state['ExitCode'] != 0 or state['OOMKilled']:
                raise RuntimeError(f'{engine}: capture container did not exit cleanly')
            write_json(evidence / f'{engine}.state.json', {key: state[key] for key in ('Running', 'ExitCode', 'OOMKilled')})
        finally:
            subprocess.run(['docker', 'rm', '-f', container], check=True, timeout=30)
    traces = [json.loads((evidence / f'{engine}.trace.json').read_text(encoding='utf-8')) for engine in ('python', 'rust')]
    manifests = {engine: json.loads((evidence / f'{engine}.manifest.json').read_text(encoding='utf-8')) for engine in ('python', 'rust')}
    rows = compare(*traces, manifests=manifests)
    summary = dict(Counter(row['status'] for row in rows))
    write_json(evidence / 'parity.json', {'trace_kind': 'runtime', 'evidence_kind': 'characterization',
               'gate_status': 'NOT_RUN', 'summary': summary, 'cases': rows})
    write_json(evidence / 'sha256.json', {path.name: file_hash(path) for path in sorted(evidence.iterdir()) if path.is_file()})
    print(json.dumps(summary, sort_keys=True))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='operation', required=True)
    sub.add_parser('manifest')
    prepare_parser = sub.add_parser('prepare')
    prepare_parser.add_argument('destination', type=Path)
    run_parser = sub.add_parser('run')
    run_parser.add_argument('image')
    run_parser.add_argument('evidence', type=Path)
    args = parser.parse_args()
    if args.operation == 'prepare':
        prepare(args.destination)
    elif args.operation == 'manifest':
        manifest()
    else:
        run(args.image, args.evidence)
