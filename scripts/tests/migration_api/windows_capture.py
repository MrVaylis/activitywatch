"""Bounded Windows runtime capture for synthetic ActivityWatch profiles."""

import base64
import ctypes
import hashlib
import http.client
import json
import msvcrt
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import _winapi

from inventory import inventory
from isolation import (WindowsJob, artifact_hash, check_windows_isolation,
                       contains_reparse_point, file_hash)
from parity import BASELINE_SHA, canonical, replay, response_from_wire

MAX_RESPONSE = 1024 * 1024
CAPTURE_DEADLINE_SECONDS = 120
SERVER_START_SECONDS = 20
PROCESS_WAIT_SECONDS = 5


@contextmanager
def temporary_capture_directory(*, prefix, dir=None):
    """Retry Windows handle-release races, but never silently retain a profile."""
    directory = tempfile.TemporaryDirectory(prefix=prefix, dir=dir)
    try:
        yield directory.name
    finally:
        deadline = time.monotonic() + PROCESS_WAIT_SECONDS
        while True:
            try:
                directory.cleanup()
                break
            except PermissionError as exc:
                # После завершения Job Object системные handles ещё могут
                # кратковременно блокировать удаление собственного каталога.
                if getattr(exc, 'winerror', None) not in (32, 33) or time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)


class WindowsProcess:
    """Own the suspended primary thread and process handles returned by CreateProcess."""

    def __init__(self, process_handle, thread_handle, pid, job):
        self.handle = process_handle
        self.thread_handle = thread_handle
        self.pid = pid
        self.job = job
        self._kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self._kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
        self._kernel32.ResumeThread.restype = wintypes.DWORD

    def resume(self):
        if self.thread_handle is None:
            raise RuntimeError('Primary thread handle is already closed')
        if self._kernel32.ResumeThread(self.thread_handle) == 0xFFFFFFFF:
            raise ctypes.WinError(ctypes.get_last_error())
        _winapi.CloseHandle(self.thread_handle)
        self.thread_handle = None

    def poll(self):
        result = _winapi.WaitForSingleObject(self.handle, 0)
        if result == 258:  # WAIT_TIMEOUT
            return None
        if result != 0:  # WAIT_OBJECT_0
            raise RuntimeError(f'Unexpected WaitForSingleObject result {result}')
        return _winapi.GetExitCodeProcess(self.handle)

    def wait(self, timeout=None):
        milliseconds = 0xFFFFFFFF if timeout is None else max(0, int(timeout * 1000))
        result = _winapi.WaitForSingleObject(self.handle, milliseconds)
        if result == 258:
            raise subprocess.TimeoutExpired(self.pid, timeout)
        if result != 0:
            raise RuntimeError(f'Unexpected WaitForSingleObject result {result}')
        return _winapi.GetExitCodeProcess(self.handle)

    def terminate(self):
        if self.poll() is None:
            try:
                _winapi.TerminateProcess(self.handle, 1)
            except OSError:
                if self.poll() is None:
                    raise

    def close(self):
        error = None
        if self.thread_handle is not None:
            try:
                _winapi.CloseHandle(self.thread_handle)
                self.thread_handle = None
            except OSError as exc:
                error = exc
        if self.handle is not None:
            try:
                _winapi.CloseHandle(self.handle)
                self.handle = None
            except OSError as exc:
                error = error or exc
        if error is not None:
            raise error


def isolated_environment(root, engine, executable):
    root = Path(root)
    directories = {
        'data': root / 'data',
        'config': root / 'config',
        'logs': root / 'logs',
        'cache': root / 'cache',
        'home': root / 'home',
        'local': root / 'local',
        'roaming': root / 'roaming',
        'profile': root / 'profile',
        'tmp': root / 'tmp',
    }
    for directory in directories.values():
        directory.mkdir()

    paths_file = directories['config'] / 'paths.toml'
    paths_file.write_text('', encoding='utf-8')
    system_root = os.environ.get('SystemRoot')
    if not system_root or not Path(system_root, 'System32').is_dir():
        raise RuntimeError('SystemRoot is unavailable')
    system_drive = Path(system_root).drive
    if not system_drive:
        raise RuntimeError('SystemDrive is unavailable')

    search_paths = [Path(system_root) / 'System32']
    if engine == 'python':
        config = Path(executable).parent.parent / 'pyvenv.cfg'
        values = dict(line.split('=', 1) for line in config.read_text(encoding='utf-8').splitlines() if '=' in line)
        home = next((value.strip() for key, value in values.items() if key.strip().lower() == 'home'), None)
        if not home or not Path(home).is_absolute() or not Path(home).is_dir():
            raise ValueError('Python venv must declare an existing absolute base interpreter home')
        search_paths.extend((Path(executable).parent, Path(home)))

    profile_path = directories['profile']
    env = {
        'SystemRoot': system_root,
        'WINDIR': system_root,
        'SystemDrive': system_drive,
        'HOMEDRIVE': profile_path.drive,
        'HOMEPATH': '\\' + str(profile_path.relative_to(profile_path.anchor)),
        'PATH': os.pathsep.join(str(path) for path in search_paths),
        'PATHEXT': '.COM;.EXE;.BAT;.CMD',
        'APPDATA': str(directories['roaming']),
        'LOCALAPPDATA': str(directories['local']),
        'USERPROFILE': str(profile_path),
        'TEMP': str(directories['tmp']),
        'TMP': str(directories['tmp']),
        'HOME': str(directories['home']),
        'AW_DATA_DIR': str(directories['data']),
        'AW_CONFIG_DIR': str(directories['config']),
        'AW_LOG_DIR': str(directories['logs']),
        'AW_CACHE_DIR': str(directories['cache']),
        'AW_HOME': str(directories['home']),
        'AW_PATHS_FILE': str(paths_file),
        'AW_PROFILE': 'testing',
        'AW_ALLOW_EMPTY_DATA': '1',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONNOUSERSITE': '1',
        'PYTHONUTF8': '1',
        'RAYON_NUM_THREADS': '1',
        'RUST_LOG': 'warn',
        'TZ': 'UTC',
    }
    return env


def reserve_port():
    for _ in range(10):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        if port not in (5600, 5666, 5667):
            return port
    raise RuntimeError('Не удалось выбрать тестовый порт')


def listener_pids(port):
    class TcpRowOwnerPid(ctypes.Structure):
        _fields_ = [
            ('state', wintypes.DWORD),
            ('local_address', wintypes.DWORD),
            ('local_port', wintypes.DWORD),
            ('remote_address', wintypes.DWORD),
            ('remote_port', wintypes.DWORD),
            ('owner_pid', wintypes.DWORD),
        ]

    iphlpapi = ctypes.WinDLL('iphlpapi', use_last_error=True)
    get_table = iphlpapi.GetExtendedTcpTable
    get_table.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
        wintypes.ULONG, ctypes.c_int, wintypes.ULONG,
    ]
    get_table.restype = wintypes.DWORD

    size = wintypes.DWORD()
    buffer = None
    # Таблица меняется параллельно с работой остальных локальных процессов.
    for _ in range(4):
        result = get_table(buffer, ctypes.byref(size), False, 2, 3, 0)
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            break
        if not 0 < size.value <= 16 * 1024 * 1024:
            raise RuntimeError('Недопустимый размер таблицы IPv4 listeners')
        buffer = ctypes.create_string_buffer(size.value)
    if result != 0:
        raise ctypes.WinError(result)
    if buffer is None or ctypes.sizeof(buffer) < ctypes.sizeof(wintypes.DWORD):
        raise RuntimeError('Неполная таблица IPv4 listeners')

    count = wintypes.DWORD.from_buffer(buffer).value
    rows = []
    row_size = ctypes.sizeof(TcpRowOwnerPid)
    first_row = ctypes.addressof(buffer) + ctypes.sizeof(wintypes.DWORD)
    if count > (ctypes.sizeof(buffer) - ctypes.sizeof(wintypes.DWORD)) // row_size:
        raise RuntimeError('Неполная таблица IPv4 listeners')
    loopback = struct.unpack('!I', socket.inet_aton('127.0.0.1'))[0]
    for index in range(count):
        row = TcpRowOwnerPid.from_address(first_row + index * row_size)
        if row.state != 2 or socket.ntohs(row.local_port & 0xFFFF) != port:
            continue
        address = socket.ntohl(row.local_address)
        if address == 0:  # Не допускаем competing wildcard listener.
            return []
        if address == loopback:
            rows.append(int(row.owner_pid))
    return sorted(rows)


def owned_listener(process, port):
    """Return the unique loopback listener PID only if it belongs to our job."""
    if process.poll() is not None:
        return None
    owners = listener_pids(port)
    if len(owners) != 1:
        return None
    members = process.job.process_ids()
    return owners[0] if process.pid in members and owners[0] in members else None


@contextmanager
def pin_executable(executable, expected_digest):
    """Keep the verified executable open against writes, replacement, and reparse redirection."""
    executable = Path(executable).absolute()
    if contains_reparse_point(executable):
        raise ValueError('Reparse point не допускается в executable path')

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateFileW(
        str(executable), 0x80000000, 0x00000001, None, 3,
        0x00000080 | 0x00200000, None,
    )
    handle_value = handle if isinstance(handle, int) else handle.value
    if not handle_value or handle_value == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())

    descriptor = None
    stream = None
    try:
        descriptor = msvcrt.open_osfhandle(handle_value, os.O_RDONLY | os.O_BINARY)
        handle_value = None
        stream = os.fdopen(descriptor, 'rb', buffering=0)
        descriptor = None
        attributes = getattr(os.fstat(stream.fileno()), 'st_file_attributes', 0)
        if attributes & 0x400:
            raise ValueError('Executable handle points to a reparse point')
        if hashlib.file_digest(stream, 'sha256').hexdigest() != expected_digest:
            raise ValueError('Executable changed after manifest verification')
        stream.seek(0)
        yield stream
    finally:
        if stream is not None:
            stream.close()
        elif descriptor is not None:
            os.close(descriptor)
        elif handle_value is not None:
            if not kernel32.CloseHandle(handle_value):
                raise ctypes.WinError(ctypes.get_last_error())


def _terminate_raw_process(process_handle, thread_handle):
    if process_handle is not None:
        try:
            _winapi.TerminateProcess(process_handle, 1)
        except OSError:
            pass
        try:
            _winapi.WaitForSingleObject(process_handle, PROCESS_WAIT_SECONDS * 1000)
        except OSError:
            pass
    for handle in (thread_handle, process_handle):
        if handle is not None:
            try:
                _winapi.CloseHandle(handle)
            except OSError:
                pass


def launch_process(command, executable, cwd, env, stdin_file, log_file, job):
    stdin_handle = msvcrt.get_osfhandle(stdin_file.fileno())
    log_handle = msvcrt.get_osfhandle(log_file.fileno())
    current_process = _winapi.GetCurrentProcess()
    inherited_handles = []
    process_handle = thread_handle = None
    creation_error = None
    duplicate_error = None
    try:
        for handle in (stdin_handle, log_handle):
            inherited_handles.append(_winapi.DuplicateHandle(
                current_process, handle, current_process, 0, True, _winapi.DUPLICATE_SAME_ACCESS,
            ))
        handle_values = [int(handle) for handle in inherited_handles]
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESTDHANDLES
        startup.hStdInput = handle_values[0]
        startup.hStdOutput = handle_values[1]
        startup.hStdError = handle_values[1]
        startup.lpAttributeList = {'handle_list': handle_values}
        process_handle, thread_handle, pid, _ = _winapi.CreateProcess(
            str(executable), subprocess.list2cmdline(command), None, None, True,
            0x00000004 | 0x00000400 | _winapi.CREATE_NO_WINDOW,
            env, str(cwd), startup,
        )
    except BaseException as exc:
        creation_error = exc
    finally:
        for handle in inherited_handles:
            try:
                _winapi.CloseHandle(handle)
            except OSError as exc:
                duplicate_error = duplicate_error or exc

    if creation_error is not None or duplicate_error is not None:
        _terminate_raw_process(process_handle, thread_handle)
        if creation_error is not None:
            raise creation_error.with_traceback(creation_error.__traceback__)
        raise duplicate_error

    try:
        process = WindowsProcess(process_handle, thread_handle, pid, job)
    except BaseException:
        _terminate_raw_process(process_handle, thread_handle)
        raise

    try:
        job.assign(process.handle)
        process.resume()
    except BaseException:
        try:
            job.terminate()
        except OSError:
            pass
        try:
            process.terminate()
        except OSError:
            pass
        try:
            process.wait(PROCESS_WAIT_SECONDS)
        except (OSError, subprocess.TimeoutExpired):
            pass
        try:
            process.close()
        except OSError:
            pass
        raise
    return process


def redact_info_wire(wire):
    original = base64.b64decode(wire['body_base64'], validate=True)
    try:
        body = json.loads(original)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('Info response is not valid JSON') from exc
    if not isinstance(body, dict) or not isinstance(body.get('hostname'), str):
        raise ValueError('Info response does not contain a hostname')

    redacted = ['hostname']
    body['hostname'] = 'aw-migration'
    if isinstance(body.get('device_id'), str):
        body['device_id'] = 'synthetic-device'
        redacted.append('device_id')
    elif body.get('device_id') is not None:
        raise ValueError('Unexpected info device_id type')

    sanitized = json.dumps(body, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    result = dict(wire)
    result['body_base64'] = base64.b64encode(sanitized).decode('ascii')
    result['redacted_fields'] = redacted
    result['original_body_sha256'] = hashlib.sha256(original).hexdigest()
    return result


def transport_for(process, port, deadline, records=None):
    def transport(request):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Общий deadline Windows capture превышен')
        owner = owned_listener(process, port)
        if not owner:
            raise RuntimeError('Тестовый процесс не владеет loopback-портом')
        path = request['path']
        if not path.startswith('/api/0/') or path.startswith('//'):
            raise ValueError('Недопустимый путь fixture')
        headers = dict(request.get('headers', {}))
        payload = request['raw'].encode('utf-8') if 'raw' in request else None
        if 'body' in request:
            payload = json.dumps(request['body'], ensure_ascii=False).encode('utf-8')
            headers.setdefault('Content-Type', 'application/json')

        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=min(5, remaining))
        expired = threading.Event()
        timer = None
        connected_socket = None
        response = None

        def abort_connection():
            expired.set()
            # HTTPConnection может передать socket HTTPResponse и обнулить
            # connection.sock при Connection: close, пока body ещё читается.
            sock = connected_socket
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass

        try:
            connection.connect()
            connected_socket = connection.sock
            if time.monotonic() >= deadline:
                raise TimeoutError('Общий deadline Windows capture превышен')
            if owned_listener(process, port) != owner:
                raise RuntimeError('Loopback listener сменил владельца после connect')
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('Общий deadline Windows capture превышен')
            timer = threading.Timer(remaining, abort_connection)
            timer.daemon = True
            timer.start()
            connected_socket.settimeout(min(5, remaining))
            connection.request(request['method'], path, payload, headers)
            response = connection.getresponse()
            chunks = []
            total = 0
            while True:
                remaining = deadline - time.monotonic()
                if expired.is_set() or remaining <= 0:
                    raise TimeoutError('Общий deadline Windows capture превышен')
                # read1() закрывает HTTPResponse при исчерпании Content-Length.
                # Для Connection: close это может закрыть и системный socket.
                if response.isclosed():
                    break
                connected_socket.settimeout(min(5, remaining))
                chunk = response.read1(min(64 * 1024, MAX_RESPONSE + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > MAX_RESPONSE:
                    raise ValueError('Превышен лимит синтетического ответа')
            if response.length not in (None, 0):
                raise http.client.IncompleteRead(b''.join(chunks), response.length)
            if expired.is_set() or time.monotonic() >= deadline:
                raise TimeoutError('Общий deadline Windows capture превышен')
            raw = b''.join(chunks)
            wire = {
                'request': request,
                'status': response.status,
                'reason': response.reason,
                'http_version': response.version,
                'headers': [list(header) for header in response.getheaders()],
                'body_base64': base64.b64encode(raw).decode('ascii'),
            }
            if records is not None:
                if path == '/api/0/info':
                    wire = redact_info_wire(wire)
                records.append(wire)
            return response_from_wire(wire)
        except (OSError, http.client.HTTPException) as exc:
            if expired.is_set() or time.monotonic() >= deadline:
                raise TimeoutError('Общий deadline Windows capture превышен') from exc
            raise
        finally:
            if timer is not None:
                timer.cancel()
            if response is not None:
                response.close()
            connection.close()
    return transport


def capture_windows(engine, executable, source_label, manifest):
    if sys.platform != 'win32':
        raise RuntimeError('Windows capture разрешён только на Windows')
    if engine not in BASELINE_SHA:
        raise ValueError(f'Unsupported engine {engine!r}')
    executable = Path(executable).absolute()
    if contains_reparse_point(executable) or not executable.is_file():
        raise FileNotFoundError(executable)
    if (source_label != BASELINE_SHA[engine] or manifest.get('source_label') != source_label
            or manifest.get('engine') != engine):
        raise ValueError('Manifest не соответствует зафиксированному baseline')
    artifact_digest = manifest.get('artifact_sha256', '')
    if not isinstance(artifact_digest, str) or len(artifact_digest) != 64:
        raise ValueError('Manifest должен содержать SHA-256 артефакта сборки')
    executable_digest = file_hash(executable)
    if manifest.get('executable_sha256') != executable_digest:
        raise ValueError('Исполняемый файл не соответствует manifest')
    if artifact_digest != artifact_hash(engine, executable):
        raise ValueError('Содержимое установленного артефакта не соответствует manifest')
    source_digests = inventory()['source_sha256']
    if manifest.get('source_tree_sha256') != source_digests:
        raise ValueError('Manifest не соответствует проверяемым исходникам')

    temp_parent = Path(os.environ.get('AW_MIGRATION_TEMP_ROOT') or tempfile.gettempdir()).absolute()
    if contains_reparse_point(temp_parent) or not temp_parent.is_dir():
        raise ValueError('AW_MIGRATION_TEMP_ROOT должен быть обычным существующим каталогом без reparse points')
    temp_parent = temp_parent.resolve(strict=True)
    with temporary_capture_directory(prefix='aw-migration-capture-', dir=temp_parent) as temporary:
        root = Path(temporary)
        env = isolated_environment(root, engine, executable)
        port = reserve_port()
        command = [str(executable)]
        if engine == 'python':
            command += ['-I', '-B', '-m', 'aw_server', '--storage', 'peewee']
        else:
            command += ['--dbpath', str(root / 'synthetic.db'), '--no-legacy-import',
                        '--device-id', 'synthetic-device']
        command += ['--profile', 'testing', '--host', '127.0.0.1', '--port', str(port)]

        job = WindowsJob()
        process = None
        trace = None
        capture_error = None
        try:
            with open(os.devnull, 'rb', buffering=0) as stdin_file, (root / 'server.log').open('wb', buffering=0) as log_file:
                with pin_executable(executable, executable_digest):
                    process = launch_process(command, executable, root, env, stdin_file, log_file, job)
                deadline = time.monotonic() + CAPTURE_DEADLINE_SECONDS
                startup_deadline = min(deadline, time.monotonic() + SERVER_START_SECONDS)
                while not owned_listener(process, port):
                    if process.poll() is not None or time.monotonic() >= startup_deadline:
                        raise RuntimeError(f'Сервер не начал слушать: exit={process.poll()}')
                    time.sleep(0.1)

                info = transport_for(process, port, deadline)({
                    'method': 'GET', 'path': '/api/0/info',
                })
                if (info['status'] != 200 or not isinstance(info['body'], dict)
                        or info['body'].get('testing') is not True
                        or info['body'].get('profile') != 'testing'
                        or not isinstance(info['body'].get('version'), str)
                        or not info['body']['version']):
                    raise RuntimeError('Не подтверждён testing mode')

                listener_pid = owned_listener(process, port)
                isolation = check_windows_isolation(
                    root, env, job.evidence(), process.pid, listener_pid,
                    '127.0.0.1', '127.0.0.1', temp_parent,
                )
                records = []
                trace = replay(transport_for(process, port, deadline, records), engine, 'runtime')
                trace['wire_responses'] = dict(zip(trace['responses'], records, strict=True))
                isolation['redacted_info_fields'] = trace['wire_responses']['info']['redacted_fields']
                trace['provenance'] = {
                    'source_label': source_label,
                    'executable_sha256': executable_digest,
                    'artifact_sha256': artifact_digest,
                    'build_manifest_sha256': hashlib.sha256(canonical(manifest).encode()).hexdigest(),
                    'source_tree_sha256': source_digests,
                    'reported_version': info['body']['version'],
                    'isolation': isolation,
                    'profile': 'testing',
                    'owned_loopback_listener': True,
                }
        except BaseException as exc:
            capture_error = exc
        finally:
            cleanup_error = None
            if process is not None:
                try:
                    job.terminate()
                    process.wait(PROCESS_WAIT_SECONDS)
                except subprocess.TimeoutExpired:
                    try:
                        process.terminate()
                        process.wait(PROCESS_WAIT_SECONDS)
                    except (OSError, subprocess.TimeoutExpired) as exc:
                        cleanup_error = exc
                except OSError as exc:
                    cleanup_error = exc
            try:
                if not job.wait_empty(PROCESS_WAIT_SECONDS):
                    job.terminate()
                    if not job.wait_empty(PROCESS_WAIT_SECONDS):
                        cleanup_error = RuntimeError('Windows Job Object process tree did not exit')
            except OSError as exc:
                cleanup_error = cleanup_error or exc
            try:
                job.close()
            except OSError as exc:
                cleanup_error = cleanup_error or exc
            if process is not None:
                try:
                    process.wait(PROCESS_WAIT_SECONDS)
                except (OSError, subprocess.TimeoutExpired) as exc:
                    cleanup_error = cleanup_error or exc
                try:
                    process.close()
                except OSError as exc:
                    cleanup_error = cleanup_error or exc

        if capture_error is not None:
            if cleanup_error is not None:
                capture_error.add_note(f'Windows capture cleanup also failed: {cleanup_error}')
            raise capture_error.with_traceback(capture_error.__traceback__)
        if cleanup_error is not None:
            raise cleanup_error
        if artifact_hash(engine, executable) != artifact_digest:
            raise RuntimeError('Build artifact изменился во время Windows capture')
        if inventory()['source_sha256'] != source_digests:
            raise RuntimeError('Исходники изменились во время Windows capture')
        if trace is None:
            raise RuntimeError('Windows capture не сформировал trace')
        return trace
