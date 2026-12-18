"""通过 USB（adb）把 BOL 照片推送到安卓 PDA。

PDA 需要打开「开发者选项 → USB 调试」，用数据线连上这台电脑，
并在 PDA 上点「允许 USB 调试」。文件放进 PDA 的 Pictures/BOL 文件夹，
在相册或文件管理里都能看到，PDA 上的 App 选图时直接选即可。
"""
import io
import os
import re
import shutil
import stat
import subprocess
import sys
import time
import urllib.request
import zipfile

import config

REMOTE_DIR = '/sdcard/Pictures/BOL'
ADB_DOWNLOAD_URLS = {
    'win32': 'https://dl.google.com/android/repository/platform-tools-latest-windows.zip',
    'darwin': 'https://dl.google.com/android/repository/platform-tools-latest-darwin.zip',
    'linux': 'https://dl.google.com/android/repository/platform-tools-latest-linux.zip',
}
ADB_NAME = 'adb.exe' if sys.platform == 'win32' else 'adb'
SCRCPY_NAME = 'scrcpy.exe' if sys.platform == 'win32' else 'scrcpy'
SCRCPY_STARTUP_SECONDS = 3


class PdaError(Exception):
    pass


def local_adb_dir():
    return os.path.join(config.DATA_DIR, 'platform-tools')


def bundled_adb_dir():
    """安装包自带的 adb（2026-12-17 起打包时一起放进去，不用再下载）。"""
    return os.path.join(config.RESOURCE_DIR, 'platform-tools')


def find_adb():
    """优先用安装包自带的 adb，其次本应用下载的、系统 PATH 和 Android SDK 常见位置。"""
    candidates = [os.path.join(bundled_adb_dir(), ADB_NAME), os.path.join(local_adb_dir(), ADB_NAME)]
    on_path = shutil.which('adb')
    if on_path:
        candidates.append(on_path)
    home = os.path.expanduser('~')
    if sys.platform == 'win32':
        candidates.append(os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Android', 'Sdk', 'platform-tools', ADB_NAME))
    elif sys.platform == 'darwin':
        candidates += [
            os.path.join(home, 'Library', 'Android', 'sdk', 'platform-tools', ADB_NAME),
            '/opt/homebrew/bin/adb',
            '/usr/local/bin/adb',
        ]
    else:
        candidates.append(os.path.join(home, 'Android', 'Sdk', 'platform-tools', ADB_NAME))
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _ssl_context():
    """打包后的程序找不到系统证书（Mac 上报 CERTIFICATE_VERIFY_FAILED），用 certifi 自带的证书。"""
    import ssl
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def install_adb():
    """从 Google 官方地址下载 platform-tools 到本应用的数据目录。"""
    platform_key = 'linux' if sys.platform.startswith('linux') else sys.platform
    url = ADB_DOWNLOAD_URLS.get(platform_key)
    if not url:
        raise PdaError('当前系统不支持自动下载 adb。')
    try:
        with urllib.request.urlopen(url, timeout=120, context=_ssl_context()) as response:
            payload = response.read()
    except Exception as exc:
        raise PdaError(f'下载 adb 失败，请检查网络后重试：{exc}') from exc
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            archive.extractall(config.DATA_DIR)
    except zipfile.BadZipFile as exc:
        raise PdaError('下载的 adb 文件损坏，请重试。') from exc
    adb_path = os.path.join(local_adb_dir(), ADB_NAME)
    if not os.path.isfile(adb_path):
        raise PdaError('adb 解压后没有找到可执行文件。')
    if sys.platform != 'win32':
        for name in os.listdir(local_adb_dir()):
            path = os.path.join(local_adb_dir(), name)
            if os.path.isfile(path):
                os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return adb_path


def _run(args, timeout=60):
    adb = find_adb()
    if not adb:
        raise PdaError('还没有安装 adb，请先在 PDA 页面点「下载 adb」。')
    kwargs = {}
    if sys.platform == 'win32':
        # 打包后的 Windows 程序没有控制台，避免每次调用 adb 都闪出黑窗口。
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run(
            [adb, *args], capture_output=True, text=True,
            encoding='utf-8', errors='replace', timeout=timeout, **kwargs
        )
    except subprocess.TimeoutExpired as exc:
        raise PdaError('PDA 没有响应，请重新插拔数据线后再试。') from exc
    except OSError as exc:
        raise PdaError(f'无法运行 adb：{exc}') from exc
    return result


DEVICE_STATE_TEXT = {
    'device': '已连接',
    'unauthorized': '未授权：请在 PDA 屏幕上点「允许 USB 调试」',
    'offline': '离线：请重新插拔数据线',
    'no permissions': '没有权限：请重新插拔数据线',
}


def list_devices():
    result = _run(['devices', '-l'], timeout=20)
    devices = []
    for line in result.stdout.splitlines()[1:]:
        line = line.strip()
        if not line or line.startswith('*'):
            continue
        parts = line.split()
        serial = parts[0]
        rest = parts[1:]
        state = rest[0] if rest else 'unknown'
        if state == 'no' and len(rest) > 1 and rest[1] == 'permissions':
            state = 'no permissions'
        info = dict(item.split(':', 1) for item in rest if ':' in item)
        devices.append({
            'serial': serial,
            'state': state,
            'ready': state == 'device',
            'state_text': DEVICE_STATE_TEXT.get(state, state),
            'model': (info.get('model') or info.get('product') or serial).replace('_', ' '),
        })
    return devices


def pick_device(serial=''):
    devices = list_devices()
    ready = [d for d in devices if d['ready']]
    if serial:
        for device in devices:
            if device['serial'] == serial:
                if not device['ready']:
                    raise PdaError(f"{device['model']}：{device['state_text']}")
                return device
        raise PdaError('选择的 PDA 已断开，请刷新页面。')
    if not ready:
        if devices:
            raise PdaError(f"{devices[0]['model']}：{devices[0]['state_text']}")
        raise PdaError('没有检测到 PDA。请用数据线连接，并在 PDA 上打开 USB 调试。')
    return ready[0]


def _media_scan(serial, remote_path):
    # 通知相册刷新：新增的照片马上可选，删除的照片不再留下空白缩略图。失败不影响文件本身。
    _run(['-s', serial, 'shell', 'am', 'broadcast', '-a',
          'android.intent.action.MEDIA_SCANNER_SCAN_FILE',
          '-d', f'file://{remote_path}'], timeout=20)


def clear_remote_dir(serial=''):
    """删除 PDA 上 BOL 文件夹里的旧照片，保证 PDA 上只剩这次推送的 BOL。返回 (设备, 删除数量)。"""
    device = pick_device(serial)
    target = ['-s', device['serial']]
    listing = _run(target + ['shell', 'ls', REMOTE_DIR], timeout=20)
    names = [n.strip() for n in listing.stdout.splitlines()
             if n.strip() and 'No such file' not in n and '/' not in n.strip()]
    for name in names:
        remote_path = f'{REMOTE_DIR}/{name}'
        _run(target + ['shell', 'rm', '-f', f"'{remote_path}'"], timeout=20)
        _media_scan(device['serial'], remote_path)
    return device, len(names)


def push_file(local_path, remote_name, serial=''):
    """推送一个文件，返回 (设备, PDA 上的完整路径)。"""
    if not os.path.isfile(local_path):
        raise PdaError('电脑上的 BOL 文件已不存在。')
    device = pick_device(serial)
    target = ['-s', device['serial']]
    remote_path = f'{REMOTE_DIR}/{remote_name}'
    _run(target + ['shell', 'mkdir', '-p', REMOTE_DIR], timeout=20)
    result = _run(target + ['push', local_path, remote_path], timeout=180)
    if result.returncode != 0:
        message = (result.stderr or result.stdout).strip().splitlines()
        raise PdaError('推送失败：' + (message[-1] if message else '未知错误'))
    _media_scan(device['serial'], remote_path)
    return device, remote_path


def bundled_scrcpy_dir():
    """安装包自带的 scrcpy（开源的安卓投屏工具，Apache 2.0），在电脑上显示并操作 PDA。"""
    return os.path.join(config.RESOURCE_DIR, 'scrcpy')


def find_scrcpy():
    candidates = [os.path.join(bundled_scrcpy_dir(), SCRCPY_NAME),
                  os.path.join(config.DATA_DIR, 'scrcpy', SCRCPY_NAME)]
    on_path = shutil.which('scrcpy')
    if on_path:
        candidates.append(on_path)
    if sys.platform == 'darwin':
        candidates += ['/opt/homebrew/bin/scrcpy', '/usr/local/bin/scrcpy']
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def scrcpy_log_path():
    return os.path.join(config.DATA_DIR, 'scrcpy.log')


def open_screen(serial=''):
    """在电脑上打开 PDA 的屏幕窗口，可以用鼠标键盘直接操作 PDA 上的 App。返回设备。

    把电脑上的文件拖进窗口，会直接放到 PDA 的 BOL 文件夹。
    """
    scrcpy = find_scrcpy()
    if not scrcpy:
        raise PdaError('没有找到投屏工具 scrcpy，请安装最新版调度系统（Mac 从源码运行可执行 brew install scrcpy）。')
    adb = find_adb()
    if not adb:
        raise PdaError('还没有安装 adb，请先在 PDA 页面点「下载 adb」。')
    device = pick_device(serial)

    env = dict(os.environ)
    # 用同一个 adb，避免两个不同版本的 adb 互相把对方的服务关掉，导致 PDA 断开。
    env['ADB'] = adb
    scrcpy_dir = os.path.dirname(scrcpy)
    server = os.path.join(scrcpy_dir, 'scrcpy-server')
    if os.path.isfile(server):
        env['SCRCPY_SERVER_PATH'] = server
    if os.path.isfile(os.path.join(scrcpy_dir, 'scrcpy.png')):
        env['SCRCPY_ICON_DIR'] = scrcpy_dir

    args = [scrcpy, '-s', device['serial'],
            '--window-title', f"PDA - {device['model']}",
            '--push-target', REMOTE_DIR + '/']
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    else:
        kwargs['start_new_session'] = True
    log_path = scrcpy_log_path()
    try:
        with open(log_path, 'w', encoding='utf-8') as log:
            process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=subprocess.STDOUT, env=env, cwd=scrcpy_dir, **kwargs)
    except OSError as exc:
        raise PdaError(f'无法打开 PDA 屏幕：{exc}') from exc

    # 正常情况下窗口会一直开着；几秒内就退出说明出错了，把原因显示出来。
    try:
        code = process.wait(timeout=SCRCPY_STARTUP_SECONDS)
    except subprocess.TimeoutExpired:
        return device
    if code != 0:
        with open(log_path, encoding='utf-8', errors='replace') as log:
            lines = [line.strip() for line in log if line.strip()]
        errors = [line for line in lines if 'ERROR' in line] or lines
        raise PdaError('PDA 屏幕打开失败：' + (errors[-1] if errors else f'退出码 {code}'))
    return device


WIRELESS_PORT = 5555


def wifi_ip(serial):
    result = _run(['-s', serial, 'shell', 'ip', '-f', 'inet', 'addr', 'show', 'wlan0'], timeout=20)
    match = re.search(r'inet (\d+\.\d+\.\d+\.\d+)/', result.stdout)
    return match.group(1) if match else ''


def connect_wireless(address):
    address = address.strip()
    if not re.fullmatch(r'\d+\.\d+\.\d+\.\d+(:\d+)?', address):
        raise PdaError('请输入 PDA 的 IP，例如 192.168.1.23 或 192.168.1.23:5555。')
    if ':' not in address:
        address = f'{address}:{WIRELESS_PORT}'
    result = _run(['connect', address], timeout=20)
    output = (result.stdout + result.stderr).strip()
    if 'connected' not in output or 'cannot' in output or 'failed' in output:
        raise PdaError(f'无线连接失败：{output or "没有响应"}。PDA 和电脑要连同一个 Wi-Fi。')
    return address


def enable_wireless(serial=''):
    """PDA 还插着线的时候调用：打开 PDA 的无线 adb 并连上，之后可以拔线拿走。返回地址。

    PDA 重启后无线 adb 会关掉，需要插线再点一次。
    """
    device = pick_device(serial)
    if ':' in device['serial']:
        return device['serial']
    ip = wifi_ip(device['serial'])
    if not ip:
        raise PdaError('PDA 没有连 Wi-Fi，请先让 PDA 连上和这台电脑同一个 Wi-Fi。')
    result = _run(['-s', device['serial'], 'tcpip', str(WIRELESS_PORT)], timeout=20)
    if result.returncode != 0:
        raise PdaError('打开无线连接失败：' + (result.stderr or result.stdout).strip())
    last_error = None
    for _ in range(5):   # PDA 切到无线模式要一两秒
        time.sleep(1)
        try:
            return connect_wireless(f'{ip}:{WIRELESS_PORT}')
        except PdaError as exc:
            last_error = exc
    raise last_error
