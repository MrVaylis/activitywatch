"""Запись ответов одного явно выбранного сервера в изолированной среде.

Linux использует одноразовый контейнер, Windows — временный профиль и Job Object.
Не предназначено для обычной пользовательской установки или URL существующего
сервера. Выводит trace в stdout; не устанавливает зависимости.
"""

import argparse
import base64
import hashlib
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from inventory import inventory
from isolation import artifact_hash as measure_artifact, file_hash, inspect_isolation
from parity import BASELINE_SHA, canonical, replay, response_from_wire

MAX_RESPONSE = 1024 * 1024


def owned_listener(pid, port):
    """Проверяем inode слушающего IPv4 socket в таблице и fd процесса."""
    fds = set()
    try:
        for fd in Path(f'/proc/{pid}/fd').iterdir():
            try:
                fds.add(os.readlink(fd))
            except FileNotFoundError:
                continue
        for line in Path(f'/proc/{pid}/net/tcp').read_text().splitlines()[1:]:
            cols = line.split()
            if cols[1] == f'0100007F:{port:04X}' and cols[3] == '0A':
                if f'socket:[{cols[9]}]' in fds:
                    return True
    except (FileNotFoundError, ProcessLookupError):
        return False
    return False


def reserve_port():
    for _ in range(10):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        if port not in (5600, 5666, 5667):
            return port
    raise RuntimeError('Не удалось выбрать тестовый порт')


def transport_for(process, port, records=None):
    def transport(request):
        if process.poll() is not None or not owned_listener(process.pid, port):
            raise RuntimeError('Тестовый процесс не владеет портом')
        path = request['path']
        if not path.startswith('/api/0/') or path.startswith('//'):
            raise ValueError('Недопустимый путь fixture')
        headers = dict(request.get('headers', {}))
        payload = request['raw'].encode('utf-8') if 'raw' in request else None
        if 'body' in request:
            payload = json.dumps(request['body'], ensure_ascii=False).encode('utf-8')
            headers.setdefault('Content-Type', 'application/json')
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
        try:
            conn.request(request['method'], path, payload, headers)
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise ValueError('Превышен лимит синтетического ответа')
            wire = {'request': request, 'status': response.status, 'reason': response.reason,
                    'http_version': response.version, 'headers': [list(h) for h in response.getheaders()],
                    'body_base64': base64.b64encode(raw).decode('ascii')}
            if records is not None:
                records.append(wire)
            return response_from_wire(wire)
        finally:
            conn.close()
    return transport


def limit_child():
    import resource

    for name, limit in ((resource.RLIMIT_CPU, 60), (resource.RLIMIT_FSIZE, 64 * 1024 * 1024),
                        (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(name, (limit, limit))


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait(timeout=5)


def deadline_exceeded(*_):
    raise TimeoutError('Общий deadline capture превышен')


def capture(engine, executable, source_label, manifest, isolation_mode=None):
    if sys.platform == 'linux' and isolation_mode == 'linux':
        isolation = inspect_isolation()
        previous = signal.signal(signal.SIGALRM, deadline_exceeded)
        signal.alarm(120)
        try:
            return capture_bounded(engine, executable, source_label, manifest, isolation)
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous)
    if sys.platform == 'win32' and isolation_mode == 'windows':
        from windows_capture import capture_windows

        return capture_windows(engine, executable, source_label, manifest)
    if sys.platform == 'linux':
        raise RuntimeError('На Linux требуется явный флаг --isolated-linux')
    if sys.platform == 'win32':
        raise RuntimeError('На Windows требуется явный флаг --isolated-windows')
    raise RuntimeError(f'Capture не поддерживает платформу {sys.platform}')


def capture_bounded(engine, executable, source_label, manifest, isolation):
    # Не разрешаем symlink интерпретатора venv: иначе Python потеряет pyvenv.cfg.
    executable = executable.absolute()
    if not executable.is_file():
        raise FileNotFoundError(executable)
    if source_label != BASELINE_SHA[engine] or manifest.get('source_label') != source_label or manifest.get('engine') != engine:
        raise ValueError('Manifest не соответствует зафиксированному baseline')
    artifact_hash = manifest.get('artifact_sha256', '')
    if not isinstance(artifact_hash, str) or not re.fullmatch('[0-9a-f]{64}', artifact_hash):
        raise ValueError('Manifest должен содержать SHA-256 артефакта сборки')
    executable_hash = file_hash(executable)
    if manifest.get('executable_sha256') != executable_hash:
        raise ValueError('Исполняемый файл не соответствует manifest')
    if artifact_hash != measure_artifact(engine, executable):
        raise ValueError('Содержимое установленного артефакта не соответствует manifest')
    sources = inventory()['source_sha256']
    if manifest.get('source_tree_sha256') != sources:
        raise ValueError('Manifest не соответствует проверяемым исходникам')
    with tempfile.TemporaryDirectory(prefix='aw-migration-capture-', dir='/tmp') as tmp:
        root = Path(tmp)
        env = {'PATH': os.defpath, 'HOME': str(root), 'TMPDIR': str(root),
               'PYTHONDONTWRITEBYTECODE': '1', 'LANG': 'C.UTF-8', 'TZ': 'UTC',
               'AW_ALLOW_EMPTY_DATA': '1', 'AW_PROFILE': 'testing', 'RAYON_NUM_THREADS': '1'}
        for name in ('DATA', 'CONFIG', 'CACHE', 'STATE', 'RUNTIME'):
            directory = root / name.lower()
            directory.mkdir(mode=0o700)
            env[f'XDG_{name}_HOME' if name != 'RUNTIME' else 'XDG_RUNTIME_DIR'] = str(directory)
        port = reserve_port()
        command = [str(executable)]
        if engine == 'python':
            command += ['-I', '-B', '-m', 'aw_server', '--storage', 'peewee']
        else:
            command += ['--dbpath', str(root / 'synthetic.db'), '--no-legacy-import', '--device-id', 'synthetic-device']
        command += ['--profile', 'testing', '--host', '127.0.0.1', '--port', str(port)]
        with (root / 'server.log').open('wb') as log:
            process = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL,
                                       stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                                       preexec_fn=limit_child)
            try:
                deadline = time.monotonic() + 20
                while not owned_listener(process.pid, port):
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(f'Сервер не начал слушать: exit={process.poll()}')
                    time.sleep(0.1)
                transport = transport_for(process, port)
                info = transport({'method': 'GET', 'path': '/api/0/info'})
                if (info['status'] != 200 or not isinstance(info['body'], dict)
                        or info['body'].get('testing') is not True
                        or info['body'].get('profile') != 'testing'
                        or info['body'].get('hostname') != isolation['hostname']
                        or not isinstance(info['body'].get('version'), str) or not info['body']['version']):
                    raise RuntimeError('Не подтверждён testing mode')
                records = []
                trace = replay(transport_for(process, port, records), engine, 'runtime')
                trace['wire_responses'] = dict(zip(trace['responses'], records, strict=True))
                trace['provenance'] = {'source_label': source_label, 'executable_sha256': executable_hash,
                                       'artifact_sha256': artifact_hash,
                                       'build_manifest_sha256': hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                                       'source_tree_sha256': sources,
                                       'reported_version': info['body'].get('version'),
                                       'isolation': isolation, 'profile': 'testing',
                                       'owned_loopback_listener': True}
                return trace
            finally:
                # Отключаем alarm до bounded cleanup, включая потомков процесса.
                signal.alarm(0)
                stop_group(process)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine', choices=('python', 'rust'))
    parser.add_argument('executable', type=Path)
    parser.add_argument('--source-label', required=True, help='SHA исходников, использованных при сборке/установке')
    parser.add_argument('--build-manifest', required=True, type=Path, help='Внешний manifest проверенной изолированной сборки')
    isolation = parser.add_mutually_exclusive_group(required=True)
    isolation.add_argument('--isolated-linux', action='store_true')
    isolation.add_argument('--isolated-windows', action='store_true')
    args = parser.parse_args()
    manifest = json.loads(args.build_manifest.read_text(encoding='utf-8'))
    isolation_mode = 'linux' if args.isolated_linux else 'windows'
    print(json.dumps(capture(args.engine, args.executable, args.source_label, manifest, isolation_mode),
                     indent=2, ensure_ascii=True))


if __name__ == '__main__':
    main()
