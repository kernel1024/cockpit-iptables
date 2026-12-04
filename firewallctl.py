#!/usr/bin/python3
"""Root-only controller for a single Bash firewall script."""
import contextlib
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal
import re
import subprocess
import sys
import tempfile
import time

SCRIPT = Path('/etc/cockpit-iptables/firewall.sh')
STATE = Path('/var/lib/cockpit-iptables')
UNIT = 'cockpit-iptables-transaction.service'
WINDOW = 30
SCRIPT_TIMEOUT = 20
MAX_BYTES = 256 * 1024
BUSY = {'queued', 'applying', 'awaiting', 'rolling_back'}


def atomic(path, content):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.' + path.name + '.')
    try:
        with os.fdopen(fd, 'wb') as f:
            os.fchmod(f.fileno(), 0o700 if path == SCRIPT else 0o600)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextlib.contextmanager
def locked():
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (STATE / 'lock').open('a') as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_state():
    path = STATE / 'state.json'
    return json.loads(path.read_text()) if path.exists() else {'phase': 'idle'}


def save(s, phase, message='', **extra):
    s.update(phase=phase, message=message, **extra)
    atomic(STATE / 'state.json', json.dumps(s).encode())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def snapshot(include_script=False):
    s = read_state()
    result = dict(s)
    result['remaining'] = (max(0, math.ceil(s['deadline'] - time.monotonic()))
                           if s['phase'] == 'awaiting' else 0)
    if SCRIPT.exists():
        data = SCRIPT.read_bytes()
        result['revision'] = digest(data)
        if include_script:
            result['script'] = data.decode('utf-8')
    else:
        result['revision'] = None
        if include_script:
            result['script'] = None
    return result


def service_state():
    return subprocess.check_output(['systemctl', 'show', '-p', 'ActiveState',
                                    '--value', UNIT], text=True).strip()


def validate_script(text):
    if not isinstance(text, str):
        raise ValueError('Script must be UTF-8 text.')
    content = text.encode('utf-8')
    if not content.strip() or len(content) > MAX_BYTES or b'\x00' in content:
        raise ValueError('Script must be nonempty UTF-8 text, at most 256 KiB.')
    check = subprocess.run(['/bin/bash', '-n'], input=content, capture_output=True,
                           timeout=5)
    if check.returncode:
        raise ValueError('Bash syntax check failed: ' + check.stderr.decode(errors='replace'))
    return content


def create(request):
    """Install the initial known-good rollback script without executing it."""
    content = validate_script(request['script'])
    with locked():
        if request['revision'] is not None or SCRIPT.exists() or SCRIPT.is_symlink():
            raise ValueError('Script already exists or changed on disk; reload before creating.')
        state = read_state()
        if state['phase'] in BUSY or state['phase'] == 'rollback_failed':
            raise ValueError('A transaction is pending or requires manual recovery.')
        if service_state() not in {'inactive', 'failed'}:
            raise ValueError('Previous transaction service is still finishing; retry shortly.')
        atomic(SCRIPT, content)
        save({}, 'idle', 'Initial script saved without execution.')
        return snapshot(include_script=True)


def enqueue(request):
    txid = request['id']
    if not isinstance(txid, str) or not re.fullmatch(r'[0-9a-f]{32}', txid):
        raise ValueError('Invalid transaction identifier.')
    content = validate_script(request['script'])
    with locked():
        if not SCRIPT.exists():
            raise ValueError('Create a known-good initial script before applying.')
        old = SCRIPT.read_bytes()  # Never apply without an existing recovery script.
        if request['revision'] != digest(old):
            raise ValueError('Script changed on disk; reload before applying.')
        state = read_state()
        if state['phase'] in BUSY or state['phase'] == 'rollback_failed':
            raise ValueError('A transaction is pending or requires manual recovery.')
        if service_state() not in {'inactive', 'failed'}:
            raise ValueError('Previous transaction service is still finishing; retry shortly.')
        atomic(STATE / 'previous.sh', old)
        atomic(STATE / 'candidate.sh', content)
        s = {'id': txid, 'deadline': None, 'candidate_revision': digest(content)}
        save(s, 'queued', 'Starting transaction service…')
        try:
            subprocess.run(['systemctl', 'start', UNIT], check=True,
                           timeout=10)
        except Exception:
            # A start request may already have reached systemd. The worker checks
            # the state before doing anything; if not queued, it does nothing.
            save(s, 'failed', 'Could not start transaction service; firewall unchanged.')
            raise
        return snapshot()


def run_script():
    # Output goes to the service journal. No web session or terminal is needed.
    proc = subprocess.Popen(['/bin/bash', str(SCRIPT)], cwd=SCRIPT.parent,
                            stdin=subprocess.DEVNULL, start_new_session=True,
                            env={'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
                                 'HOME': '/root', 'LANG': 'C.UTF-8'})
    try:
        rc = proc.wait(timeout=SCRIPT_TIMEOUT)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        raise RuntimeError(f'Script exceeded {SCRIPT_TIMEOUT} seconds.')
    if rc:
        raise RuntimeError(f'Script exited with status {rc}. See the service journal.')


def rollback(reason):
    # Only the transaction worker or systemd's ExecStopPost calls this routine.
    with locked():
        s = read_state()
        if s['phase'] not in {'applying', 'awaiting', 'rolling_back', 'rollback_failed'}:
            return
        save(s, 'rolling_back', reason, deadline=None)
        try:
            atomic(SCRIPT, (STATE / 'previous.sh').read_bytes())
        except Exception as exc:
            save(s, 'rollback_failed', f'Cannot restore previous script: {exc}')
            return
    try:
        run_script()
    except Exception as exc:
        with locked():
            save(s, 'rollback_failed', f'Previous script restored but execution failed: {exc}')
        return
    with locked():
        save(s, 'rolled_back', reason + ' Previous script restored and executed.')


def worker():
    with locked():
        retry = read_state()['phase'] == 'rollback_failed'
    if retry:
        rollback('Manual recovery.')
        return
    with locked():
        s = read_state()
        if s['phase'] != 'queued':
            return
        # Refuse to overwrite modifications made outside Cockpit after staging.
        if SCRIPT.read_bytes() != (STATE / 'previous.sh').read_bytes():
            save(s, 'failed', 'Script changed after staging; firewall unchanged.')
            return
        save(s, 'applying', 'Executing new script…')
        atomic(SCRIPT, (STATE / 'candidate.sh').read_bytes())
    try:
        run_script()
    except Exception as exc:
        rollback(f'Apply failed: {exc}')
        return
    with locked():
        s = read_state()
        save(s, 'awaiting', 'New script executed. Confirm to keep it.',
             deadline=time.monotonic() + WINDOW)
    while True:
        with locked():
            s = read_state()
            if s['phase'] == 'confirmed':
                return
            if s['phase'] != 'awaiting':
                return
            if time.monotonic() >= s['deadline']:
                # Claim rollback under the same lock used by confirm.
                save(s, 'rolling_back', 'Confirmation expired.', deadline=None)
                break
        time.sleep(0.15)
    rollback('Confirmation expired.')


def confirm(txid):
    with locked():
        s = read_state()
        if s.get('id') != txid or s['phase'] != 'awaiting':
            raise ValueError('No matching transaction awaiting confirmation.')
        if time.monotonic() >= s['deadline']:
            raise ValueError('Confirmation window expired.')
        if SCRIPT.read_bytes() != (STATE / 'candidate.sh').read_bytes():
            raise ValueError('Script changed during transaction; confirmation refused.')
        save(s, 'confirmed', 'Changes confirmed.', deadline=None)
        return snapshot()


def recover():
    # Called by systemd after the worker and its cgroup have been stopped.
    with locked():
        s = read_state()
        if s['phase'] == 'queued':
            save(s, 'failed', 'Transaction stopped before applying; firewall unchanged.')
            return
        phase = s['phase']
    if phase in {'applying', 'awaiting', 'rolling_back'}:
        rollback('Transaction service interrupted.')


def main():
    if os.geteuid() != 0:
        raise PermissionError('Administrative access required.')
    os.umask(0o077)
    command = sys.argv[1] if len(sys.argv) > 1 else ''
    if command in {'get', 'status'}:
        with locked():
            # A web process can disappear after staging but before starting systemd.
            s = read_state()
            if s['phase'] == 'queued' and service_state() in {'inactive', 'failed'}:
                save(s, 'failed', 'Transaction never started; firewall unchanged.')
            result = snapshot(command == 'get')
    elif command in {'create', 'apply'}:
        raw = sys.stdin.buffer.read(MAX_BYTES * 6 + 4096)
        request = json.loads(raw)
        result = create(request) if command == 'create' else enqueue(request)
    elif command == 'confirm' and len(sys.argv) == 3:
        result = confirm(sys.argv[2])
    elif command == 'worker':
        worker()
        return
    elif command == 'recover':
        recover()
        return
    elif command == 'retry-rollback':
        with locked():
            if service_state() not in {'inactive', 'failed'} or read_state()['phase'] != 'rollback_failed':
                raise ValueError('No failed rollback available for retry.')
            subprocess.run(['systemctl', 'start', UNIT], check=True, timeout=10)
            result = snapshot()
    else:
        raise ValueError('Unknown command.')
    print(json.dumps(result))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        print(str(exc), file=sys.stderr)
        sys.exit(1)
