"""桌面端 GOFO 操作的运行状态管理。

本机单用户，运行状态存在内存即可。每次"推进"会把能自动执行的步骤
一路跑到第一个停点（现场封签 / TMS 提交 / 扫描 / 相册选图），把控制权
交回界面；操作员处理后再推进，继续到下一个停点。
"""
import threading
import uuid

import gofo
import flows

_runs = {}
_lock = threading.Lock()


class Run:
    def __init__(self, serial, flow_name, task, bol_image=None):
        self.id = uuid.uuid4().hex[:12]
        self.serial = serial
        self.flow_name = flow_name
        self.task = task
        self.bol_image = bol_image
        self.inputs = gofo.inputs_from_task(task) if task else {}
        self.index = 0
        self.status = 'ready'   # ready | paused | done | error
        self.pause = None
        self.log = []


def start(serial, flow_name, task, bol_image=None):
    if flow_name not in flows.FLOWS:
        raise ValueError('未知流程 %r' % flow_name)
    r = Run(serial, flow_name, task, bol_image)
    with _lock:
        _runs[r.id] = r
    return r


def get(run_id):
    return _runs.get(run_id)


def _steps(r):
    return flows.FLOWS[r.flow_name]['steps']


def advance(run_id, seal=None, confirm=False):
    """推进流程。seal/confirm 只作用于当前停下的那一步，之后的提交点会再次停下。"""
    r = _runs.get(run_id)
    if not r:
        return {'status': 'error', 'error': '运行不存在'}
    steps = _steps(r)
    first = True
    while r.index < len(steps):
        step = steps[r.index]
        confirmed = False
        if first:
            if seal is not None and step.get('action') == 'input':
                r.inputs['seal_no'] = seal
                confirmed = True
            if confirm:
                confirmed = True
            first = False
        res = gofo.run_step(r.serial, step, r.inputs, r.bol_image, confirmed=confirmed)
        if res.get('pause'):
            r.status = 'paused'
            r.pause = {
                'kind': res['pause'],
                'prompt': res.get('prompt', ''),
                'index': r.index,
                'key': step['key'],
                'title': step['title'],
                'screen': step.get('screen', ''),
                'commit': bool(step.get('commit')),
            }
            return snapshot(r)
        if res.get('error'):
            r.status = 'error'
            r.pause = {'kind': 'error', 'prompt': res['error'], 'index': r.index,
                       'key': step['key'], 'title': step['title']}
            r.log.append({'key': step['key'], 'title': step['title'], 'result': '出错：' + res['error']})
            return snapshot(r)
        r.log.append({'key': step['key'], 'title': step['title'], 'result': 'ok'})
        r.index += 1
    r.status = 'done'
    r.pause = None
    return snapshot(r)


def snapshot(r):
    steps = _steps(r)
    return {
        'run_id': r.id,
        'status': r.status,
        'flow': flows.FLOWS[r.flow_name]['title'],
        'serial': r.serial,
        'index': r.index,
        'total': len(steps),
        'pause': r.pause,
        'next_title': steps[r.index]['title'] if r.index < len(steps) else '',
        'log': r.log[-14:],
    }
