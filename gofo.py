"""从电脑驱动 PDA 上的 GOFO 官方界面。

设备无关设计：
- 不写死序列号——按"装了 GOFO"动态发现设备；
- 不写死坐标——每次读当前界面的控件树，按 resource-id / 文本定位，
  点击坐标取自该设备自己的控件 bounds，换机型/分辨率都不会错位；
- 用的是 GOFO 官方 App，电脑只负责读界面、点控件、填输入，不逆向协议。

依赖同目录的 pda.py（复用其 adb 查找逻辑）。
"""
import os
import subprocess
import time
import re
import xml.etree.ElementTree as ET

import pda

GOFO = 'com.zongteng.gofo'


class GofoError(Exception):
    pass


def _adb(args, serial=None, timeout=60):
    cmd = [pda.find_adb()]
    if serial:
        cmd += ['-s', serial]
    cmd += args
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def find_gofo_devices():
    """返回当前连着、且装了 GOFO 的设备列表 [{'serial','model'}]。"""
    _, out, _ = _adb(['devices'])
    serials = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == 'device':
            serials.append(parts[0])
    res = []
    for s in serials:
        _, o, _ = _adb(['shell', 'pm', 'list', 'packages', GOFO], serial=s)
        if GOFO in o:
            _, m, _ = _adb(['shell', 'getprop', 'ro.product.model'], serial=s)
            res.append({'serial': s, 'model': m.strip()})
    return res


def current_activity(serial):
    """当前前台 Activity 的类名（短名）。"""
    _, out, _ = _adb(['shell', 'dumpsys', 'activity', 'activities'], serial=serial)
    m = re.search(r'topResumedActivity=\S+ \S+ ([\w.]+)/([\w.$]+)', out)
    if not m:
        m = re.search(r'mResumedActivity\S* \S+ \S+ ([\w.]+)/([\w.$]+)', out)
    return m.group(2).split('.')[-1] if m else ''


def _parse_bounds(b):
    pts = re.findall(r'\[(\d+),(\d+)\]', b)
    (x1, y1), (x2, y2) = [(int(a), int(c)) for a, c in pts]
    return x1, y1, x2, y2


def dump(serial):
    """读当前界面控件树，返回节点列表。"""
    _adb(['shell', 'uiautomator', 'dump', '/sdcard/ui.xml'], serial=serial, timeout=30)
    _, xml, _ = _adb(['shell', 'cat', '/sdcard/ui.xml'], serial=serial, timeout=30)
    if '<?xml' in xml:
        xml = xml[xml.find('<?xml'):]
    nodes = []
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return nodes
    for n in root.iter('node'):
        b = n.get('bounds', '')
        if not b:
            continue
        x1, y1, x2, y2 = _parse_bounds(b)
        nodes.append({
            'id': n.get('resource-id', ''),
            'text': n.get('text', ''),
            'desc': n.get('content-desc', ''),
            'clickable': n.get('clickable') == 'true',
            'bounds': (x1, y1, x2, y2),
            'center': ((x1 + x2) // 2, (y1 + y2) // 2),
        })
    return nodes


def find(nodes, id=None, text=None, desc=None, contains=False):
    out = []
    for n in nodes:
        if id is not None and not (n['id'] == id or n['id'].endswith('/' + id)):
            continue
        if text is not None:
            if contains:
                if text not in n['text']:
                    continue
            elif n['text'] != text:
                continue
        if desc is not None and n['desc'] != desc:
            continue
        out.append(n)
    return out


def tap(serial, node):
    x, y = node['center']
    _adb(['shell', 'input', 'tap', str(x), str(y)], serial=serial)


def tap_by(serial, id=None, text=None, desc=None, contains=False, timeout=8):
    """等控件出现再点它（按 id/文本定位，坐标取自该设备的 bounds）。"""
    end = time.time() + timeout
    last = None
    while time.time() < end:
        hits = find(dump(serial), id=id, text=text, desc=desc, contains=contains)
        if hits:
            tap(serial, hits[0])
            return hits[0]
        last = (id, text, desc)
        time.sleep(0.6)
    raise GofoError('找不到控件 %r' % (last,))


def input_text(serial, text):
    """填入文本（ASCII/数字可靠；中文需另装输入法方案）。"""
    _adb(['shell', 'input', 'text', text.replace(' ', '%s')], serial=serial)


def launch(serial):
    _adb(['shell', 'monkey', '-p', GOFO, '-c', 'android.intent.category.LAUNCHER', '1'], serial=serial)


def back(serial):
    _adb(['shell', 'input', 'keyevent', '4'], serial=serial)


def wait_activity(serial, name, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        if name in current_activity(serial):
            return True
        time.sleep(0.5)
    return False


# ——————————————————————————————————————————————————————————
# 流程运行器：按 flows.py 的步骤定义，在设备上一步步执行。
# 电脑按"已知信息"自动驱动；遇到现场封签录入、TMS 提交点、扫描枪步骤时
# 停下，把控制权交回界面，由操作员处理后再继续。
# ——————————————————————————————————————————————————————————

# run_step 的返回里 pause 的取值：
PAUSE_SEAL = 'seal'      # 需要现场录入真实封签号
PAUSE_COMMIT = 'commit'  # TMS 提交点，等操作员确认
PAUSE_SCAN = 'scan'      # 等操作员用扫描枪扫箱号/袋号
PAUSE_PHOTO = 'photo'    # 相册里选好照片后由操作员确认


def inputs_from_task(task):
    """把调度系统的一条 DMS 任务（dms_tasks 行，dict 或 sqlite Row）转成流程输入。
    现场字段（封签号等）不在这里，执行时再录。"""
    def g(k):
        try:
            return task[k]
        except (KeyError, IndexError, TypeError):
            return ''
    return {
        'truck_no': g('task_id') or g('truck') or '',
        'vehicle_type': g('vehicle_type') or '',
    }


def run_step(serial, step, inputs, bol_image=None, confirmed=False):
    """执行一个步骤。返回 dict：
      {'done': True}                 已完成
      {'pause': PAUSE_*, 'step':..., 'prompt':...}  需要操作员介入
      {'error': '...'}               出错
    对 commit / 现场封签 / 扫描 / 照片步骤：第一次调用返回 pause；
    界面处理好后（封签填进 inputs['seal_no']、或 confirmed=True）再调一次，即真正执行。
    """
    act = step.get('action')
    try:
        if act == 'launch_home':
            # 流程开始，给个干净的主菜单起点：冷启动最可靠
            # （GOFO 用 LAUNCHER 唤起会停在上次的页面，且子页返回会弹"确认退出"）。
            _adb(['shell', 'am', 'force-stop', GOFO], serial=serial)
            time.sleep(1.5)
            launch(serial)
            if not wait_activity(serial, 'MainActivity', timeout=15):
                return {'error': '打不开 GOFO 主菜单（可能卡在启动页/登录页）'}
            return {'done': True}

        if act == 'input':
            val = inputs.get(step.get('value'))
            if val:
                tap_by(serial, id=step.get('field', 'etInput'))
                input_text(serial, str(val))
                return {'done': True}
            if step.get('manual'):
                # 现场手输（封签号）→ 停下等操作员录入
                return {'pause': PAUSE_SEAL, 'step': step, 'field': step.get('field', 'etInput'),
                        'prompt': step.get('title', '请录入')}
            if step.get('optional'):
                return {'done': True}  # 可选项没填就跳过
            return {'error': '缺少必要输入：%s（请先选对应任务）' % step.get('value')}

        if act in ('tap', 'confirm'):
            if step.get('commit') and not confirmed:
                return {'pause': PAUSE_COMMIT, 'step': step,
                        'prompt': step.get('title', '确认提交？')}
            by = step.get('by', 'text')
            # target 可以写死，也可以取自任务数据（如车型 vehicle_type）
            if step.get('value'):
                target = inputs.get(step['value'])
                if not target:
                    return {'error': '缺少「%s」（请先选对应任务）' % step.get('title', step['value'])}
            else:
                target = step['target']
            tap_by(serial, **{by: target})
            return {'done': True}

        if act == 'photo':
            if not confirmed:
                if bol_image:
                    try:
                        pda.push_file(bol_image, os.path.basename(bol_image), serial=serial)
                    except Exception as e:  # noqa
                        return {'error': 'BOL 推送失败：%s' % e}
                # 打开加图 → 选择相册图片
                try:
                    tap_by(serial, id='ivImgAdd', timeout=4)
                except GofoError:
                    pass
                try:
                    tap_by(serial, text='选择相册图片', timeout=4)
                except GofoError:
                    pass
                return {'pause': PAUSE_PHOTO, 'step': step,
                        'prompt': step.get('title', '在相册里选好照片后确认')}
            return {'done': True}

        if act == 'scan':
            if not confirmed:
                return {'pause': PAUSE_SCAN, 'step': step,
                        'prompt': step.get('title', '用扫描枪扫描后确认')}
            return {'done': True}

        return {'error': '未知动作 %r' % act}
    except GofoError as e:
        return {'error': str(e)}
    except Exception as e:  # noqa
        return {'error': '%s: %s' % (type(e).__name__, e)}
