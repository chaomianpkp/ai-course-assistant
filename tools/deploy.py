"""Manage one user-owned Linux deployment, without systemd or root."""
import argparse
import fcntl
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from server.deployment import Deployment
from server.speech import LocalSpeech


def process_id(pidfile):
    if not pidfile.is_file():
        return None
    pid = int(pidfile.read_text().strip())
    proc = Path('/proc') / str(pid)
    try:
        argv = (proc / 'cmdline').read_bytes().split(b'\0')
        if not argv[0]:  # already stopped, waiting to be reaped
            return None
        if proc.stat().st_uid != os.getuid() or argv[1:2] != [os.fsencode(ROOT / 'server/app.py')]:
            raise SystemExit('进程与当前安装不匹配，请核实 PID 记录')
    except FileNotFoundError:
        return None
    return pid


def healthy(host, port, site):
    conn = HTTPConnection('127.0.0.1' if host == '0.0.0.0' else host, port, timeout=2)
    try:
        conn.request('GET', '/api/health', headers={'Host': site.host})
        response = conn.getresponse()
        result = json.loads(response.read(4096))
        return (response.status == 200 and result.get('status') == 'ok'
                and result.get('mode') == 'server' and bool(result.get('build')))
    except (OSError, ValueError, AttributeError):
        return False
    finally:
        conn.close()


def stop(pidfile):
    pid = process_id(pidfile)
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(100):
            if not process_id(pidfile):
                break
            time.sleep(.1)
        else:
            raise SystemExit('停止超时，请检查服务日志')
    pidfile.unlink(missing_ok=True)
    print('服务已停止')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['check', 'start', 'status', 'stop', 'restart'])
    action = parser.parse_args().action
    os.umask(0o077)
    db = Path(os.environ.get('KEJI_DB_PATH', ''))
    if not db.is_absolute() or db.resolve().is_relative_to(ROOT):
        parser.error('KEJI_DB_PATH 必须是项目外的绝对路径')
    data = db.parent
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    if data.stat().st_uid != os.getuid() or data.stat().st_mode & 0o077:
        parser.error('请使用当前用户独占的目录（权限 700）')
    pidfile = data / 'keji.pid'
    with (data / 'keji.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if action == 'stop':
            return stop(pidfile)
        bind = os.getenv('KEJI_BIND') or '127.0.0.1'
        port = int(os.getenv('KEJI_PORT') or '8765')
        site = Deployment.parse(bind, port, os.getenv('KEJI_PUBLIC_ORIGIN') or '')
        if not site:
            parser.error('请指定 KEJI_PUBLIC_ORIGIN')
        if action == 'status':
            if not process_id(pidfile) or not healthy(bind, port, site):
                raise SystemExit('服务未启动或健康检查失败')
            print('本机健康检查通过')
            return
        if not (ROOT / 'dist/index.html').is_file():
            parser.error('缺少前端构建文件')
        speech = LocalSpeech()
        print('Python', sys.version.split()[0], '· ffmpeg', bool(speech.ffmpeg()),
              '· SenseVoice', speech.status()['ready'])
        if action == 'check':
            return
        if action == 'restart':
            stop(pidfile)
        elif process_id(pidfile):
            raise SystemExit('当前目录的服务已启动')
        pidfile.unlink(missing_ok=True)
        log = data / 'keji.log'
        with log.open('ab') as output:
            start_offset = output.tell()
            child = subprocess.Popen([sys.executable, str(ROOT / 'server/app.py')], cwd=ROOT,
                                     stdin=subprocess.DEVNULL, stdout=output, stderr=output,
                                     start_new_session=True)
        try:
            for _ in range(100):
                if child.poll() is not None:
                    break
                # Do not accept a different instance's health check on a busy port.
                with log.open('rb') as stream:
                    stream.seek(start_offset)
                    started = site.origin.encode() in stream.read(4096)
                if started and healthy(bind, port, site) and child.poll() is None:
                    pidfile.write_text(str(child.pid))
                    print('服务已启动，外部访问地址待从另一台设备验证', site.origin)
                    return
                time.sleep(.1)
            raise SystemExit(f'启动失败，请检查 {log}')
        finally:
            if not pidfile.is_file() and child.poll() is None:
                child.terminate()
                child.wait(timeout=5)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from None
