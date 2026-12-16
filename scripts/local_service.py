"""Manage the current user's launchd job for the local FastAPI service."""
import argparse
import os
from pathlib import Path
import plistlib
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LABEL = 'local.risingalltheway.api'
PLIST = Path.home() / 'Library/LaunchAgents' / (LABEL + '.plist')
DOMAIN = f'gui/{os.getuid()}'


def configuration():
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node.js 未安装')
    directory = ROOT / '.runtime'
    directory.mkdir(exist_ok=True)
    python = ROOT / '.venv/bin/python'
    if not python.exists():
        raise RuntimeError('请先安装后端依赖')
    return dict(Label=LABEL, WorkingDirectory=str(ROOT), RunAtLoad=True, KeepAlive=True,
                ThrottleInterval=15,
                ProgramArguments=[str(python), '-m', 'uvicorn', 'backend.main:app',
                                  '--host', '127.0.0.1', '--port', '8000',
                                  '--no-proxy-headers', '--no-access-log'],
                EnvironmentVariables={'PATH': str(Path(node).parent)+':/usr/bin:/bin:/usr/sbin:/sbin'},
                StandardOutPath=str(directory / 'service.log'),
                StandardErrorPath=str(directory / 'service-error.log'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=['install','start','stop','status','uninstall','preview'])
    action = parser.parse_args().action
    if action == 'preview':
        print(plistlib.dumps(configuration()).decode())
        return
    if action == 'status':
        subprocess.run(['launchctl','print',DOMAIN+'/'+LABEL], check=True)
        return
    if action == 'install':
        config = configuration()
        PLIST.parent.mkdir(exist_ok=True)
        with PLIST.open('xb') as f:
            plistlib.dump(config, f)
    info = plistlib.loads(PLIST.read_bytes())
    if info.get('WorkingDirectory') != str(ROOT) or info.get('Label') != LABEL:
        raise RuntimeError('已有其他项目的同名配置')
    if action in ('stop','uninstall'):
        if subprocess.run(['launchctl','print',DOMAIN+'/'+LABEL], stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            subprocess.run(['launchctl','bootout',DOMAIN+'/'+LABEL],check=True)
        if action == 'uninstall':
            PLIST.unlink()
    else:
        subprocess.run(['launchctl','bootstrap',DOMAIN,str(PLIST)],check=True)


if __name__ == '__main__':
    main()
