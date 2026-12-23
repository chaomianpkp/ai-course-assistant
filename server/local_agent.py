"""Opt-in, per-owner local CLI execution. Only the local owner can link client-specific home directories."""
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
import time

from server.domain import ValidationError
from tools.keji_agent import GUIDE, command

PROVIDERS = ('codex', 'claude', 'claude-cogai')


def owner_config(database, uid):
    config = Path(database).with_name('agent-local.json')
    try:
        data = json.loads(config.read_text(encoding='utf8'))
        if not isinstance(data, dict) or data.get('userId') != uid:
            return {}
        return data
    except (OSError, ValueError):
        return {}


def profiles(database, uid):
    return {k:v for k,v in owner_config(database, uid).items()
            if k in PROVIDERS and isinstance(v, str) and v}


def profile_path(provider, value):
    if not isinstance(value, str) or not value.strip() or len(value) > 512:
        raise ValidationError('请输入客户端配置目录')
    home = Path.home()
    path = Path(value.strip())
    if path.parts and path.parts[0] == '~':
        path = home.joinpath(*path.parts[1:])
    prefix = '.codex' if provider == 'codex' else '.claude'
    if (path.parent != home or not re.fullmatch(re.escape(prefix) + r'(?:[-_][\w.-]+)?', path.name)
            or path.is_symlink() or not path.is_dir()):
        raise ValidationError(f'请选择主目录中已有的 ~/{prefix} 或 ~/{prefix}-账号名 目录')
    return '~/' + path.name


def change_profile(database, uid, provider, directory):
    data = owner_config(database, uid)
    if not data or provider not in PROVIDERS:
        raise ValidationError('仅本机所有者可以管理客户端配置')
    path = Path(database).with_name('agent-local.json').resolve()
    if directory is None:
        data.pop(provider, None)
    else:
        data[provider] = directory
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf8', delete=False) as f:
        json.dump(data, f, indent=2)
    try:
        os.replace(f.name, path)
    finally:
        Path(f.name).unlink(missing_ok=True)


def prepare(provider, directory):
    codex = provider == 'codex'
    binary = 'codex' if codex else 'claude'
    exe = shutil.which(binary) or str(Path.home()/'.local'/'bin'/binary)
    if not Path(exe).is_absolute() or not Path(exe).is_file():
        raise ValidationError('没有找到本机客户端，请检查安装和 PATH')
    path = Path(directory).expanduser()
    if not path.is_absolute() or not path.is_dir():
        raise ValidationError('请检查 agent-local.json 中的配置目录')
    # Avoid inheriting API billing overrides, other accounts or server secrets.
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        'PATH','HOME','USER','LOGNAME','TMPDIR','TEMP','TMP','LANG','LC_ALL','SYSTEMROOT',
        'USERPROFILE','LOCALAPPDATA','APPDATA','PATHEXT','COMSPEC','HTTPS_PROXY','HTTP_PROXY',
        'NO_PROXY','SSL_CERT_FILE','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS'}}
    env['CODEX_HOME' if codex else 'CLAUDE_CONFIG_DIR'] = str(path)
    args = ['login','status'] if codex else ['auth','status','--json']
    try:
        with tempfile.TemporaryDirectory(prefix='keji-auth-') as folder:
            probe = subprocess.run([exe, *args], cwd=folder, env=env, timeout=15,
                                   stdin=subprocess.DEVNULL, capture_output=True)
        if probe.returncode == 0 and (codex or json.loads(probe.stdout).get('loggedIn') is True):
            return exe, env
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    raise ValidationError('无法确认登录，请先在对应的官方客户端登录，再重新连接')


def run_turn(agent, profile, provider, port, key, turn):
    exe, env = profile
    env = dict(env, KEJI_AGENT_LINK=key, KEJI_AGENT_TURN=turn)
    cmd = command(provider, port, background=True)
    cmd[0] = exe

    def active():
        state = agent.native(key, {'name':'poll'})
        return state.get('turn') == turn and state['state'] in ('queued','working')

    try:
        if not active():
            return
        with tempfile.TemporaryDirectory(prefix='keji-turn-') as folder:
            with subprocess.Popen(cmd, cwd=folder, env=env, stdin=subprocess.PIPE,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as proc:
                try:
                    proc.stdin.write(GUIDE.encode())
                    proc.stdin.close()
                    while proc.poll() is None and active():
                        time.sleep(.5)
                finally:
                    if proc.poll() is None:
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
    except (OSError, ValidationError, subprocess.SubprocessError):
        pass
    finally:
        try:
            if active():
                agent.native(key, {'name':'failed', 'args':{'turn':turn}})
        except ValidationError:
            pass
