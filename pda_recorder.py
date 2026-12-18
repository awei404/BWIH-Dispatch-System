"""记录 PDA 上 App 的操作画面，用来把 GOFO 的各个功能映射到电脑上。

开始记录后，每隔一会儿读一次 PDA 当前的页面：画面有变化时，把页面结构
（按钮、输入框、提示文字，uiautomator 导出的 XML）和截图存到这台电脑上，
同时在 index.jsonl 里记一行摘要。只读，不会点 PDA，也不会改 PDA 上的东西。

记录只存在这台电脑的数据目录里（pda_recordings），导出成 zip 才会离开这台电脑。
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import zipfile
from datetime import datetime
from xml.etree import ElementTree

import config
import pda

DEFAULT_PACKAGE = 'com.zongteng.gofo'   # PDA 上的 GOFO
INTERVAL_SECONDS = 1.5
MAX_MINUTES = 8 * 60                    # 忘了停也最多记 8 小时

_lock = threading.Lock()
_state = {
    'running': False, 'folder': '', 'started_at': '', 'stopped_at': '',
    'package': DEFAULT_PACKAGE, 'serial': '', 'screens': 0, 'last_activity': '',
    'last_change': '', 'status': '', 'error': '',
}
_stop = threading.Event()
_thread = None


def recordings_dir():
    return os.path.join(config.DATA_DIR, 'pda_recordings')


def status():
    with _lock:
        return dict(_state)


def _set(**values):
    with _lock:
        _state.update(values)


def list_recordings():
    root = recordings_dir()
    if not os.path.isdir(root):
        return []
    items = []
    for name in sorted(os.listdir(root), reverse=True):
        folder = os.path.join(root, name)
        index = os.path.join(folder, 'index.jsonl')
        if not os.path.isfile(index):
            continue
        with open(index, encoding='utf-8') as handle:
            screens = sum(1 for line in handle if line.strip())
        items.append({'name': name, 'screens': screens})
    return items


def recording_path(name):
    """只接受 list_recordings 里出现的名字，防止路径穿越。"""
    if not re.fullmatch(r'[0-9_]+', name or ''):
        return None
    folder = os.path.join(recordings_dir(), name)
    return folder if os.path.isdir(folder) else None


def export_zip(name):
    folder = recording_path(name)
    if not folder:
        raise pda.PdaError('这段记录不存在。')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for file_name in sorted(os.listdir(folder)):
            archive.write(os.path.join(folder, file_name), f'pda_recording_{name}/{file_name}')
    buffer.seek(0)
    return buffer


def delete_recording(name):
    folder = recording_path(name)
    if folder and not (status()['running'] and status()['folder'] == folder):
        shutil.rmtree(folder, ignore_errors=True)


# ---------- 读 PDA 当前页面 ----------

def current_activity(serial):
    result = pda._run(['-s', serial, 'shell', 'dumpsys activity activities | grep -E "topResumedActivity|mResumedActivity"'],
                      timeout=20)
    match = re.search(r'u0 ([\w.]+)/([\w.$]+)', result.stdout)
    if not match:
        return '', ''
    package, activity = match.groups()
    if activity.startswith('.'):
        activity = package + activity
    return package, activity


def dump_ui(serial):
    result = pda._run(['-s', serial, 'exec-out', 'uiautomator', 'dump', '/dev/tty'], timeout=30)
    text = result.stdout
    start, end = text.find('<?xml'), text.rfind('</hierarchy>')
    if start < 0 or end < 0:
        return ''
    return text[start:end + len('</hierarchy>')]


def screenshot(serial):
    adb = pda.find_adb()
    kwargs = {}
    if sys.platform == 'win32':
        kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    try:
        result = subprocess.run([adb, '-s', serial, 'exec-out', 'screencap', '-p'],
                                capture_output=True, timeout=30, **kwargs)
    except (OSError, subprocess.TimeoutExpired):
        return b''
    return result.stdout if result.stdout.startswith(b'\x89PNG') else b''


def summarize(xml_text):
    """页面上看得到的文字和可点的控件，写进 index.jsonl，不用打开 XML 也能看懂。"""
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError:
        return {'texts': [], 'clickables': [], 'inputs': []}
    texts, clickables, inputs = [], [], []
    for node in root.iter('node'):
        text = (node.get('text') or '').strip()
        desc = (node.get('content-desc') or '').strip()
        rid = (node.get('resource-id') or '').split('/')[-1]
        label = text or desc
        if label and label not in texts:
            texts.append(label)
        if node.get('class', '').endswith('EditText'):
            inputs.append({'id': rid, 'hint': node.get('hint') or '', 'text': text, 'bounds': node.get('bounds')})
        if node.get('clickable') == 'true':
            child = next((c.get('text') or c.get('content-desc') for c in node.iter('node')
                          if (c.get('text') or c.get('content-desc'))), '')
            clickables.append({'id': rid, 'label': label or child or '', 'bounds': node.get('bounds')})
    return {'texts': texts, 'clickables': clickables, 'inputs': inputs}


def screen_signature(activity, xml_text):
    """同一画面的签名：控件和文字不变就当作没变化（忽略坐标的细微抖动）。"""
    parts = [activity]
    for node in re.finditer(r'<node ([^>]*)>', xml_text):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', node.group(1)))
        parts.append('|'.join(attrs.get(k, '') for k in ('class', 'resource-id', 'text', 'content-desc', 'checked', 'selected')))
    return hashlib.sha1('\n'.join(parts).encode('utf-8')).hexdigest()


# ---------- 记录线程 ----------

def _pick_serial(preferred):
    """优先用开始时选的 PDA；拔线改无线后换成无线那一路，继续记。"""
    devices = [d for d in pda.list_devices() if d['ready']]
    for device in devices:
        if device['serial'] == preferred:
            return device['serial']
    return devices[0]['serial'] if devices else ''


def _loop(folder, package, preferred_serial, interval):
    index_path = os.path.join(folder, 'index.jsonl')
    last_signature = ''
    count = 0
    deadline = time.monotonic() + MAX_MINUTES * 60
    while not _stop.is_set():
        if time.monotonic() > deadline:
            _set(status='已到 8 小时上限，自动停止。')
            break
        try:
            serial = _pick_serial(preferred_serial)
            if not serial:
                _set(status='PDA 已断开，等待重新连接…')
                _stop.wait(interval * 2)
                continue
            current_package, activity = current_activity(serial)
            if package and current_package != package:
                _set(status=f'PDA 当前不在 GOFO（{current_package or "未知"}），等待中…', serial=serial)
                _stop.wait(interval)
                continue
            xml_text = dump_ui(serial)
            if not xml_text:
                _stop.wait(interval)
                continue
            signature = screen_signature(activity, xml_text)
            if signature != last_signature:
                last_signature = signature
                count += 1
                stamp = datetime.now()
                short = activity.rsplit('.', 1)[-1]
                base = f'{count:04d}_{stamp:%H%M%S}_{short}'
                with open(os.path.join(folder, base + '.xml'), 'w', encoding='utf-8') as handle:
                    handle.write(xml_text)
                png = screenshot(serial)
                if png:
                    with open(os.path.join(folder, base + '.png'), 'wb') as handle:
                        handle.write(png)
                entry = {'n': count, 'time': stamp.isoformat(timespec='seconds'), 'activity': activity,
                         'xml': base + '.xml', 'png': base + '.png' if png else '', **summarize(xml_text)}
                with open(index_path, 'a', encoding='utf-8') as handle:
                    handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
                _set(screens=count, last_activity=short, last_change=stamp.strftime('%H:%M:%S'))
            _set(status='记录中', serial=serial, error='')
        except pda.PdaError as exc:
            _set(status='PDA 暂时连不上，等待中…', error=str(exc))
            _stop.wait(interval * 2)
            continue
        except Exception as exc:  # 记录出错不能拖垮调度系统，记下原因继续
            _set(error=f'{type(exc).__name__}: {exc}')
        _stop.wait(interval)
    _set(running=False, stopped_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'))


def start(serial='', package=DEFAULT_PACKAGE, interval=None):
    global _thread
    with _lock:
        if _state['running']:
            raise pda.PdaError('已经在记录了。')
    device = pda.pick_device(serial)
    folder = os.path.join(recordings_dir(), datetime.now().strftime('%Y%m%d_%H%M%S'))
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, 'index.jsonl'), 'w', encoding='utf-8'):
        pass
    _stop.clear()
    _set(running=True, folder=folder, started_at=datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
         stopped_at='', package=package, serial=device['serial'], screens=0,
         last_activity='', last_change='', status='记录中', error='')
    _thread = threading.Thread(target=_loop, name='pda-recorder', daemon=True,
                               args=(folder, package, device['serial'], interval or INTERVAL_SECONDS))
    _thread.start()
    return device


def stop(wait=10):
    _stop.set()
    if _thread is not None:
        _thread.join(timeout=wait)
    _set(running=False)
