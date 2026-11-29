"""Запись ответов одного явно выбранного сервера в одноразовой Linux-среде.

Не предназначено для Windows, обычной пользовательской установки или URL
существующего сервера. Выводит trace в stdout; не устанавливает зависимости.
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from inventory import inventory
from parity import BASELINE_SHA, canonical, replay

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


def transport_for(process, port):
    def transport(request):
        if process.poll() is not None or not owned_listener(process.pid, port):
            raise RuntimeError('Тестовый процесс не владеет портом')
        path = request['path']
        if not path.startswith('/api/0/') or path.startswith('//'):
            raise ValueError('Недопустимый путь fixture')
        headers = dict(request.get('headers', {}))
        payload = request.get('raw')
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
            content_type = response.getheader('Content-Type', '')
            body = raw.decode('utf-8')
            if body and content_type.split(';')[0].strip().lower() == 'application/json':
                body = json.loads(body)
            selected = {'content-disposition', 'access-control-allow-origin', 'access-control-allow-methods', 'access-control-allow-headers'}
            return {'status': response.status, 'content_type': content_type,
                    'headers': {k.lower(): v for k, v in response.getheaders() if k.lower() in selected},
                    'body': body}
        finally:
            conn.close()
    return transport


def capture(engine, executable, source_label, manifest):
    if sys.platform != 'linux':
        raise RuntimeError('Capture разрешён только в одноразовой Linux-среде')
    # Не разрешаем symlink интерпретатора venv: иначе Python потеряет pyvenv.cfg.
    executable = executable.absolute()
    if not executable.is_file():
        raise FileNotFoundError(executable)
    if source_label != BASELINE_SHA[engine] or manifest.get('source_label') != source_label or manifest.get('engine') != engine:
        raise ValueError('Manifest не соответствует зафиксированному baseline')
    artifact_hash = manifest.get('artifact_sha256', '')
    if not isinstance(artifact_hash, str) or not re.fullmatch('[0-9a-f]{64}', artifact_hash):
        raise ValueError('Manifest должен содержать SHA-256 артефакта сборки')
    with executable.open('rb') as stream:
        executable_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    if manifest.get('executable_sha256') != executable_hash:
        raise ValueError('Исполняемый файл не соответствует manifest')
    with tempfile.TemporaryDirectory(prefix='aw-migration-capture-') as tmp:
        root = Path(tmp)
        env = {'PATH': os.defpath, 'HOME': str(root), 'TMPDIR': str(root),
               'PYTHONDONTWRITEBYTECODE': '1', 'LANG': 'C.UTF-8', 'TZ': 'UTC'}
        for name in ('DATA', 'CONFIG', 'CACHE', 'STATE', 'RUNTIME'):
            directory = root / name.lower()
            directory.mkdir(mode=0o700)
            env[f'XDG_{name}_HOME' if name != 'RUNTIME' else 'XDG_RUNTIME_DIR'] = str(directory)
        port = reserve_port()
        command = [str(executable)]
        if engine == 'python':
            command += ['-I', '-B', '-m', 'aw_server', '--storage', 'peewee']
        else:
            command += ['--dbpath', str(root / 'synthetic.db'), '--no-legacy-import']
        command += ['--testing', '--host', '127.0.0.1', '--port', str(port)]
        with (root / 'server.log').open('wb') as log:
            process = subprocess.Popen(command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 20
                while not owned_listener(process.pid, port):
                    if process.poll() is not None or time.monotonic() >= deadline:
                        raise RuntimeError(f'Сервер не начал слушать: exit={process.poll()}')
                    time.sleep(0.1)
                transport = transport_for(process, port)
                info = transport({'method': 'GET', 'path': '/api/0/info'})
                if info['status'] != 200 or info['body'].get('testing') is not True:
                    raise RuntimeError('Не подтверждён testing mode')
                trace = replay(transport, engine, 'runtime')
                trace['provenance'] = {'source_label': source_label, 'executable_sha256': executable_hash,
                                       'artifact_sha256': artifact_hash,
                                       'build_manifest_sha256': hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                                       'source_tree_sha256': inventory()['source_sha256'],
                                       'reported_version': info['body'].get('version')}
                return trace
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('engine', choices=('python', 'rust'))
    parser.add_argument('executable', type=Path)
    parser.add_argument('--source-label', required=True, help='SHA исходников, использованных при сборке/установке')
    parser.add_argument('--build-manifest', required=True, type=Path, help='Внешний manifest проверенной изолированной сборки')
    parser.add_argument('--isolated-linux', action='store_true', required=True)
    args = parser.parse_args()
    manifest = json.loads(args.build_manifest.read_text(encoding='utf-8'))
    print(json.dumps(capture(args.engine, args.executable, args.source_label, manifest), indent=2, ensure_ascii=True))


if __name__ == '__main__':
    main()
