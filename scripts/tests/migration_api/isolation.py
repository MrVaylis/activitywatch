"""Fail-closed preflight для заранее подготовленного disposable Linux container.

Внешняя проверка происхождения image и отсутствия host data остаётся обязательной.
"""

import hashlib
import json
import os
import socket
import tempfile
import time
from pathlib import Path

from parity import canonical

MAX_MEMORY = 1024 * 1024 * 1024
MAX_PIDS = 64
HOSTNAME = 'aw-migration'
WINDOWS_MAX_PROCESSES = 64
WINDOWS_MAX_MEMORY = 1024 * 1024 * 1024
WINDOWS_CPU_RATE = 10_000
WINDOWS_PROCESS_TIME_100NS = 60 * 10_000_000


def windows_cpu_rate_limit(logical_processors=None):
    """Return a Job Object hard cap equivalent to at most one logical CPU."""
    if logical_processors is None:
        logical_processors = os.cpu_count() or 1
    if (type(logical_processors) is not int or not 0 < logical_processors <= WINDOWS_CPU_RATE):
        raise ValueError('Число логических процессоров должно быть от 1 до 10000')
    return WINDOWS_CPU_RATE // logical_processors


def _is_reparse_point(path):
    try:
        attributes = os.lstat(path).st_file_attributes
    except AttributeError:
        return Path(path).is_symlink()
    return bool(attributes & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT


def contains_reparse_point(path):
    """Reject a reparse point in the path or any existing ancestor."""
    path = Path(path).absolute()
    for candidate in (path, *path.parents):
        try:
            if _is_reparse_point(candidate):
                return True
        except OSError:
            return True
    return False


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


def check_windows_isolation(root, env, job, process_pid, listener_pid, listener_ip, transport_ip,
                            temp_parent=None):
    """Validate a live Windows Job Object and the temporary ActivityWatch profile."""
    temp_parent = Path(temp_parent or env.get('AW_MIGRATION_TEMP_ROOT') or tempfile.gettempdir()).absolute()
    if contains_reparse_point(temp_parent) or not temp_parent.is_dir():
        raise ValueError('Temporary parent must be an existing directory without reparse ancestors')
    temp_parent = temp_parent.resolve(strict=True)

    root = Path(root).absolute()
    if contains_reparse_point(root) or not root.is_dir():
        raise ValueError('Capture root must be a real temporary directory')
    root = root.resolve(strict=True)
    if root.parent != temp_parent:
        raise ValueError('Capture root must be a direct child of the selected temporary directory')

    path_variables = {
        'AW_DATA_DIR': 'data',
        'AW_CONFIG_DIR': 'config',
        'AW_LOG_DIR': 'logs',
        'AW_CACHE_DIR': 'cache',
        'AW_HOME': 'home',
        'APPDATA': 'roaming',
        'LOCALAPPDATA': 'local',
        'USERPROFILE': 'profile',
        'TEMP': 'tmp',
        'TMP': 'tmp',
        'HOME': 'home',
    }
    for name, child in path_variables.items():
        value = env.get(name)
        if not isinstance(value, str) or not value:
            raise ValueError(f'Отсутствует изолированный путь {name}')
        path = Path(value)
        if contains_reparse_point(path) or not path.is_dir():
            raise ValueError(f'{name} должен указывать на существующий обычный каталог')
        resolved = path.resolve(strict=True)
        if resolved != root / child:
            raise ValueError(f'{name} не совпадает с выделенным временным каталогом')

    paths_file = env.get('AW_PATHS_FILE')
    expected_paths_file = root / 'config' / 'paths.toml'
    if (not isinstance(paths_file, str) or Path(paths_file).resolve(strict=True) != expected_paths_file
            or contains_reparse_point(paths_file) or not expected_paths_file.is_file()):
        raise ValueError('AW_PATHS_FILE не совпадает с временным конфигурационным файлом')

    system_root = env.get('SystemRoot')
    if not isinstance(system_root, str) or not Path(system_root, 'System32').is_dir():
        raise ValueError('Не подтверждён системный каталог Windows')
    if env.get('SystemDrive') != Path(system_root).drive:
        raise ValueError('SystemDrive должен соответствовать системному каталогу Windows')
    if env.get('AW_PROFILE') != 'testing' or env.get('AW_ALLOW_EMPTY_DATA') != '1':
        raise ValueError('Требуется пустой изолированный testing profile')
    if env.get('AW_DB_PASSWORD') or env.get('AW_ENGINE_DB_PATH'):
        raise ValueError('В capture не допускаются ключи или внешние database overrides')
    if listener_ip != '127.0.0.1' or transport_ip != '127.0.0.1':
        raise ValueError('Capture должен использовать только IPv4 loopback')
    required = ('job_object', 'assigned', 'kill_on_close', 'cpu_hard_cap')
    if not isinstance(job, dict) or any(job.get(name) is not True for name in required):
        raise ValueError('Windows Job Object не подтверждён чтением системных параметров')
    process_ids = job.get('process_ids')
    if (not isinstance(process_ids, list) or not process_ids
            or any(type(pid) is not int or pid <= 0 for pid in process_ids)
            or type(process_pid) is not int or type(listener_pid) is not int
            or process_pid not in process_ids or listener_pid not in process_ids):
        raise ValueError('Loopback listener не принадлежит выделенному Windows Job Object')
    limits = ('memory_bytes', 'process_memory_bytes', 'max_processes', 'cpu_rate',
              'logical_processors', 'process_time_100ns', 'job_time_100ns')
    if any(type(job.get(name)) is not int for name in limits):
        raise ValueError('Windows Job Object limits отсутствуют')
    cpu_rate_limit = windows_cpu_rate_limit(job['logical_processors'])
    if (not 0 < job['memory_bytes'] <= WINDOWS_MAX_MEMORY
            or not 0 < job['process_memory_bytes'] <= WINDOWS_MAX_MEMORY
            or not 0 < job['max_processes'] <= WINDOWS_MAX_PROCESSES
            or not 0 < job['cpu_rate'] <= cpu_rate_limit
            or not 0 < job['process_time_100ns'] <= WINDOWS_PROCESS_TIME_100NS
            or not 0 < job['job_time_100ns'] <= WINDOWS_PROCESS_TIME_100NS):
        raise ValueError('Windows Job Object limits превышают допустимый бюджет')

    return {
        'platform': 'windows',
        'hostname': HOSTNAME,
        'temporary_user_dirs': True,
        'isolated_profile': True,
        'isolated_storage_roots': True,
        'job_object': True,
        'job_assigned': True,
        'job_kill_on_close': True,
        'cpu_hard_cap': True,
        'loopback_listener_verified': True,
        'loopback_transport': True,
        'legacy_import_disabled': True,
        'memory_bytes': job['memory_bytes'],
        'process_memory_bytes': job['process_memory_bytes'],
        'max_processes': job['max_processes'],
        'cpu_rate': job['cpu_rate'],
        'logical_processors': job['logical_processors'],
        'process_time_100ns': job['process_time_100ns'],
        'job_time_100ns': job['job_time_100ns'],
        'host_filesystem_restricted': False,
        'registry_access_restricted': False,
        'network_egress_restricted': False,
        'redacted_info_fields': ['hostname', 'device_id'],
    }


class WindowsJob:
    """Ограничивает process tree до запуска процесса и завершает его при close."""

    def __init__(self, memory_bytes=WINDOWS_MAX_MEMORY, max_processes=WINDOWS_MAX_PROCESSES,
                 cpu_rate=None, process_time_100ns=WINDOWS_PROCESS_TIME_100NS,
                 job_time_100ns=WINDOWS_PROCESS_TIME_100NS):
        if os.name != 'nt':
            raise RuntimeError('Windows Job Object доступен только на Windows')

        import ctypes
        from ctypes import wintypes

        class IoCounters(ctypes.Structure):
            _fields_ = [(name, ctypes.c_ulonglong) for name in (
                'ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount',
            )]

        class BasicLimitInformation(ctypes.Structure):
            _fields_ = [
                ('PerProcessUserTimeLimit', ctypes.c_longlong),
                ('PerJobUserTimeLimit', ctypes.c_longlong),
                ('LimitFlags', wintypes.DWORD),
                ('MinimumWorkingSetSize', ctypes.c_size_t),
                ('MaximumWorkingSetSize', ctypes.c_size_t),
                ('ActiveProcessLimit', wintypes.DWORD),
                ('Affinity', ctypes.c_size_t),
                ('PriorityClass', wintypes.DWORD),
                ('SchedulingClass', wintypes.DWORD),
            ]

        class ExtendedLimitInformation(ctypes.Structure):
            _fields_ = [
                ('BasicLimitInformation', BasicLimitInformation),
                ('IoInfo', IoCounters),
                ('ProcessMemoryLimit', ctypes.c_size_t),
                ('JobMemoryLimit', ctypes.c_size_t),
                ('PeakProcessMemoryUsed', ctypes.c_size_t),
                ('PeakJobMemoryUsed', ctypes.c_size_t),
            ]

        class CpuRateControlInformation(ctypes.Structure):
            _fields_ = [('ControlFlags', wintypes.DWORD), ('CpuRate', wintypes.DWORD)]

        class BasicAccountingInformation(ctypes.Structure):
            _fields_ = [
                ('TotalUserTime', ctypes.c_longlong),
                ('TotalKernelTime', ctypes.c_longlong),
                ('ThisPeriodTotalUserTime', ctypes.c_longlong),
                ('ThisPeriodTotalKernelTime', ctypes.c_longlong),
                ('TotalPageFaultCount', wintypes.DWORD),
                ('TotalProcesses', wintypes.DWORD),
                ('ActiveProcesses', wintypes.DWORD),
                ('TotalTerminatedProcesses', wintypes.DWORD),
            ]

        class BasicProcessIdList(ctypes.Structure):
            _fields_ = [
                ('NumberOfAssignedProcesses', wintypes.DWORD),
                ('NumberOfProcessIdsInList', wintypes.DWORD),
                ('ProcessIdList', ctypes.c_size_t * WINDOWS_MAX_PROCESSES),
            ]

        self._ctypes = ctypes
        self._wintypes = wintypes
        self._extended_limit_type = ExtendedLimitInformation
        self._cpu_rate_type = CpuRateControlInformation
        self._accounting_type = BasicAccountingInformation
        self._process_id_list_type = BasicProcessIdList
        self.logical_processors = os.cpu_count() or 1
        cpu_rate = windows_cpu_rate_limit(self.logical_processors) if cpu_rate is None else cpu_rate
        if (type(memory_bytes) is not int or not 0 < memory_bytes <= WINDOWS_MAX_MEMORY
                or type(max_processes) is not int or not 0 < max_processes <= WINDOWS_MAX_PROCESSES
                or type(cpu_rate) is not int or not 0 < cpu_rate <= windows_cpu_rate_limit(self.logical_processors)
                or type(process_time_100ns) is not int
                or not 0 < process_time_100ns <= WINDOWS_PROCESS_TIME_100NS
                or type(job_time_100ns) is not int
                or not 0 < job_time_100ns <= WINDOWS_PROCESS_TIME_100NS):
            raise ValueError('Недопустимые Windows Job Object limits')

        self._kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
        self._kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        self._kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
        ]
        self._kernel32.SetInformationJobObject.restype = wintypes.BOOL
        self._kernel32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryInformationJobObject.restype = wintypes.BOOL
        self._kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self._kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        self._kernel32.IsProcessInJob.argtypes = [wintypes.HANDLE, wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
        self._kernel32.IsProcessInJob.restype = wintypes.BOOL
        self._kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self._kernel32.TerminateJobObject.restype = wintypes.BOOL
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL

        self.handle = self._kernel32.CreateJobObjectW(None, None)
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self._assigned_process_handle = None
        try:
            limits = ExtendedLimitInformation()
            limits.BasicLimitInformation.LimitFlags = 0x0002 | 0x0004 | 0x0008 | 0x0100 | 0x0200 | 0x2000
            limits.BasicLimitInformation.PerProcessUserTimeLimit = process_time_100ns
            limits.BasicLimitInformation.PerJobUserTimeLimit = job_time_100ns
            limits.BasicLimitInformation.ActiveProcessLimit = max_processes
            limits.ProcessMemoryLimit = memory_bytes
            limits.JobMemoryLimit = memory_bytes
            if not self._kernel32.SetInformationJobObject(
                    self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                raise ctypes.WinError(ctypes.get_last_error())

            cpu = CpuRateControlInformation()
            cpu.ControlFlags = 0x0001 | 0x0004
            cpu.CpuRate = cpu_rate
            if not self._kernel32.SetInformationJobObject(
                    self.handle, 15, ctypes.byref(cpu), ctypes.sizeof(cpu)):
                raise ctypes.WinError(ctypes.get_last_error())
            evidence = self.evidence()
            if (evidence['memory_bytes'] != memory_bytes
                    or evidence['process_memory_bytes'] != memory_bytes
                    or evidence['max_processes'] != max_processes
                    or evidence['cpu_rate'] != cpu_rate
                    or evidence['process_time_100ns'] != process_time_100ns
                    or evidence['job_time_100ns'] != job_time_100ns
                    or not evidence['kill_on_close'] or not evidence['cpu_hard_cap']):
                raise RuntimeError('Windows Job Object не сохранил запрошенные ограничения')
        except BaseException:
            self.close()
            raise

    def _query(self, information_class, structure_type):
        value = structure_type()
        returned = self._wintypes.DWORD()
        if not self._kernel32.QueryInformationJobObject(
                self.handle, information_class, self._ctypes.byref(value),
                self._ctypes.sizeof(value), self._ctypes.byref(returned)):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        return value

    def assign(self, process_handle):
        process_handle = self._ctypes.c_void_p(int(process_handle))
        if not self._kernel32.AssignProcessToJobObject(self.handle, process_handle):
            raise self._ctypes.WinError(self._ctypes.get_last_error())
        assigned = self._wintypes.BOOL()
        if not self._kernel32.IsProcessInJob(process_handle, self.handle, self._ctypes.byref(assigned)) or not assigned.value:
            raise RuntimeError('Процесс не подтверждён внутри Windows Job Object')
        self._assigned_process_handle = process_handle

    def evidence(self):
        limits = self._query(9, self._extended_limit_type)
        cpu = self._query(15, self._cpu_rate_type)
        accounting = self._query(1, self._accounting_type)
        flags = limits.BasicLimitInformation.LimitFlags
        assigned = False
        if self._assigned_process_handle is not None:
            value = self._wintypes.BOOL()
            if not self._kernel32.IsProcessInJob(
                    self._assigned_process_handle, self.handle, self._ctypes.byref(value)):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            assigned = bool(value.value)
        return {
            'job_object': bool(self.handle),
            'assigned': assigned,
            'kill_on_close': bool(flags & 0x2000),
            'cpu_hard_cap': bool(cpu.ControlFlags & 0x0001 and cpu.ControlFlags & 0x0004),
            'memory_bytes': int(limits.JobMemoryLimit),
            'process_memory_bytes': int(limits.ProcessMemoryLimit),
            'max_processes': int(limits.BasicLimitInformation.ActiveProcessLimit),
            'cpu_rate': int(cpu.CpuRate),
            'logical_processors': self.logical_processors,
            'process_time_100ns': int(limits.BasicLimitInformation.PerProcessUserTimeLimit),
            'job_time_100ns': int(limits.BasicLimitInformation.PerJobUserTimeLimit),
            'active_processes': int(accounting.ActiveProcesses),
            'process_ids': self.process_ids(),
        }

    def process_ids(self):
        # Venv redirector на Windows запускает интерпретатор отдельным
        # процессом. Читаем состав только нашего Job Object из ядра.
        result = self._query(3, self._process_id_list_type)
        count = result.NumberOfProcessIdsInList
        if count != result.NumberOfAssignedProcesses or count > WINDOWS_MAX_PROCESSES:
            raise RuntimeError('Не удалось получить полный состав Windows Job Object')
        return sorted(int(pid) for pid in result.ProcessIdList[:count])

    def wait_empty(self, timeout):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._query(1, self._accounting_type).ActiveProcesses == 0 and not self.process_ids():
                return True
            time.sleep(0.05)
        return self._query(1, self._accounting_type).ActiveProcesses == 0 and not self.process_ids()

    def terminate(self):
        if self.handle and not self._kernel32.TerminateJobObject(self.handle, 1):
            raise self._ctypes.WinError(self._ctypes.get_last_error())

    def close(self):
        if self.handle:
            if not self._kernel32.CloseHandle(self.handle):
                raise self._ctypes.WinError(self._ctypes.get_last_error())
            self.handle = None


def file_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def artifact_hash(engine, executable):
    """Rust: bytes бинарника. Python: canonical digest полного venv и interpreter.

    Базовая stdlib и shared libs принадлежат внешнему проверенному image.
    """
    if engine == 'rust':
        if os.name == 'nt' and contains_reparse_point(executable):
            raise ValueError('Reparse point не допускается в Rust artifact path')
        return file_hash(executable)
    root = executable.parent.parent
    config = root / 'pyvenv.cfg'
    if os.name == 'nt' and any(contains_reparse_point(path) for path in (root, executable, config)):
        raise ValueError('Reparse point не допускается в Python artifact')
    if executable.parent.name.casefold() not in ('bin', 'scripts') or not config.is_file():
        raise ValueError('Python executable должен принадлежать отдельному venv')
    values = dict(line.split('=', 1) for line in config.read_text(encoding='utf-8').splitlines() if '=' in line)
    values = {key.strip().lower(): value.strip().lower() for key, value in values.items()}
    if values.get('include-system-site-packages') != 'false':
        raise ValueError('Python venv не должен наследовать system-site-packages')
    entries = []
    for path in sorted(root.rglob('*')):
        rel = path.relative_to(root).as_posix()
        if os.name == 'nt' and _is_reparse_point(path):
            raise ValueError('Reparse point не допускается в Python artifact')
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
