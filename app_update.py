"""Single-EXE update, separate from Mod environments. Never touches game processes.

Authenticated HTTPS metadata + SHA-256; private staging; startup probe before
replacement; old executable retained. No arbitrary download URL or shell code.
"""
from __future__ import annotations
from i18n import tr
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid

from app_version import VERSION
from core import ACTIVE_GAME, GLOBAL_ROOT as ROOT, remember_profile_root
from package_format import game_id as validate_game_id
MAX_BYTES = 160 * 1024 * 1024


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def version_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{1,4}\.\d{1,4}\.\d{1,4}', value):
        raise ValueError(tr('助手版本号无效'))
    return tuple(map(int, value.split('.')))


def release_info(info, current=VERSION):
    if not isinstance(info, dict):
        raise ValueError(tr('助手更新清单格式无效'))
    if not info.get('available'):
        return {'available': False, 'newer': False, 'message': tr('尚未发布助手更新')}
    version_key(info.get('version'))
    if not isinstance(info.get('sha256'), str) or not re.fullmatch('[0-9a-f]{64}', info['sha256']):
        raise ValueError(tr('助手更新哈希无效'))
    if type(info.get('size')) is not int or not 1024 <= info['size'] <= MAX_BYTES:
        raise ValueError(tr('助手更新大小无效'))
    return {'available': True, 'newer': version_key(info['version']) > version_key(current),
            'version': info['version'], 'sha256': info['sha256'], 'size': info['size'],
            'notes': str(info.get('notes', ''))[:2000]}


def verify_package(path, info):
    if path.stat().st_size != info['size'] or sha(path) != info['sha256']:
        raise ValueError(tr('助手更新文件大小或 SHA-256 不匹配；未修改当前程序'))
    with path.open('rb') as stream:
        if stream.read(2) != b'MZ':
            raise ValueError(tr('不是 Windows 程序；未修改当前程序'))


def write_json(path, value):
    pending = path.with_suffix('.pending')
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(pending, path)


def spawn_env():
    env = os.environ.copy()
    env['PYINSTALLER_RESET_ENVIRONMENT'] = '1'
    return env


def prepare(package, info, data, *, executable=None, game_id=ACTIVE_GAME):
    game_id = validate_game_id(game_id)
    executable = Path(executable or sys.executable).resolve()
    if not getattr(sys, 'frozen', False):
        raise RuntimeError(tr('请通过分发 EXE 使用助手自更新'))
    info = release_info(info)
    if not info['newer']:
        raise RuntimeError(tr('当前助手已是此渠道的最新版本'))
    verify_package(package, info)
    job = data/'updates'/uuid.uuid4().hex
    job.mkdir(parents=True)
    staged = job/'new.exe'
    shutil.copy2(package, staged)
    verify_package(staged, info)
    runner = job/'updater.exe'
    shutil.copy2(executable, runner)
    # Verify write access before asking the UI to exit. Never request elevation.
    trial = executable.parent/('.ce2-write-test-'+job.name)
    with trial.open('xb') as stream:
        stream.write(b'')
    trial.unlink()
    plan = {'target': str(executable), 'old_sha256': sha(executable), 'source_pid': os.getpid(),
            'release': info, 'token': job.name, 'stage': str(staged), 'game_id': game_id}
    write_json(job/'plan.json', plan)
    subprocess.Popen([str(runner), '--apply-app-update', str(job/'plan.json'), *restart_game_args(plan)],
                     env=spawn_env(), creationflags=0x08000000)
    return tr('管理器更新已校验，正在安装')


def process_alive(pid):
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
    kernel.OpenProcess.restype = ctypes.c_void_p
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    handle = kernel.OpenProcess(0x100000, False, pid)
    if not handle:
        return False
    try:
        return kernel.WaitForSingleObject(handle, 0) == 258
    finally:
        kernel.CloseHandle(handle)


def replace_files(target, stage, backup, old_hash, new_info):
    """Exact-file transaction. On install failure restore original bytes."""
    if sha(target) != old_hash or backup.exists():
        raise RuntimeError(tr('当前程序已变化或备份路径冲突；拒绝覆盖'))
    verify_package(stage, new_info)
    os.replace(target, backup)
    try:
        os.replace(stage, target)
    except Exception:
        os.replace(backup, target)
        raise


def restore_installed(target, backup, token):
    # Keep both moves on the installation volume (user data may be on C:, EXE on F:).
    failed = target.with_name(target.name+'.failed-'+token+'.exe')
    if failed.exists():
        raise RuntimeError(tr('失败程序保留路径已存在，拒绝覆盖'))
    os.replace(target, failed)
    os.replace(backup, target)
    return failed


def restart_game_args(plan):
    """Keep an explicit active game; historical update plans used the saved selection."""
    return ["--game-id", validate_game_id(plan["game_id"])] if "game_id" in plan else []


def run_worker(plan_path):
    plan_path = Path(plan_path).resolve()
    job = plan_path.parent
    status = job/'status.json'
    try:
        plan = json.loads(plan_path.read_text(encoding='utf-8'))
        game_args = restart_game_args(plan)
        root = (ROOT / 'updates').resolve()
        if job.parent != root or not re.fullmatch('[0-9a-f]{32}', job.name) or plan['token'] != job.name:
            raise ValueError('Invalid updater job')
        stage, target = Path(plan['stage']), Path(plan['target'])
        if stage.resolve() != job/'new.exe' or not target.is_absolute() or target.suffix.lower() != '.exe':
            raise ValueError('Invalid updater paths')
        if target.is_symlink() or stage.is_symlink() or target.resolve() == Path(sys.executable).resolve():
            raise ValueError('Unsafe updater target')
        info = release_info(plan['release'], '0.0.0')
        verify_package(stage, info)
        write_json(status, {'phase': 'waiting_for_exit'})
        deadline = time.monotonic()+60
        while process_alive(plan['source_pid']):
            if time.monotonic() > deadline:
                raise TimeoutError(tr('旧助手未退出，取消替换'))
            time.sleep(.2)
        from core import game_pids
        if game_pids(all_games=True):
            raise RuntimeError(tr('游戏正在运行，更新已延后'))
        # Isolated UI/API preflight; no user settings, games or cloud startup tasks.
        env = spawn_env()
        env['LOCALAPPDATA'] = str(job/'probe')
        probe = subprocess.run([str(stage), '--self-test-ui', *game_args], env=env,
                               timeout=40, creationflags=0x08000000)
        if probe.returncode:
            raise RuntimeError(tr('新版启动自检失败，原程序保留'))
        if game_pids(all_games=True):
            raise RuntimeError(tr('游戏正在运行，更新已延后'))
        pending = target.parent/('.ce2-update-'+job.name+'.pending')
        backup = target.with_name(target.name+'.rollback-'+job.name+'.bak')
        shutil.copy2(stage, pending)
        for attempt in range(100):
            try:
                replace_files(target, pending, backup, plan['old_sha256'], info)
                break
            except PermissionError:
                if attempt == 99:
                    raise
                time.sleep(.2)
        write_json(status, {'phase': 'starting', 'backup': str(backup), 'version': info['version']})
        launched = None
        try:
            launched = subprocess.Popen([str(target), '--updated-ack', str(job/'ack.json'), job.name, *game_args],
                                        env=spawn_env())
            deadline = time.monotonic()+45
            while time.monotonic() < deadline:
                if (job/'ack.json').is_file():
                    ack = json.loads((job/'ack.json').read_text(encoding='utf-8'))
                    if ack == {'token': job.name, 'version': info['version'], 'sha256': info['sha256']}:
                        write_json(status, {'phase': 'complete', 'backup': str(backup), 'version': info['version']})
                        return 0
                if launched.poll() is not None:
                    raise RuntimeError(tr('新版助手启动后退出'))
                time.sleep(.2)
            raise TimeoutError(tr('新版未返回就绪确认'))
        except Exception as error:
            if launched is not None and launched.poll() is None:
                # 只结束由本更新进程启动且尚未就绪的新实例。
                launched.terminate()
                launched.wait(timeout=10)
            restore_installed(target, backup, job.name)
            subprocess.Popen([str(target), *game_args], env=spawn_env())
            write_json(status, {'phase': 'rolled_back', 'error': str(error)})
            return 1
    except Exception as error:
        write_json(status, {'phase': 'failed', 'error': str(error)})
        return 1


def acknowledge():
    if '--updated-ack' not in sys.argv:
        return
    index = sys.argv.index('--updated-ack')
    path, token = Path(sys.argv[index+1]).resolve(), sys.argv[index+2]
    root = (ROOT / 'updates').resolve()
    if not re.fullmatch('[0-9a-f]{32}', token) or path != root/token/'ack.json':
        return
    remember_profile_root()
    write_json(path, {'token': token, 'version': VERSION, 'sha256': sha(sys.executable)})
