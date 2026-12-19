"""GOFO 到车 / 发车流程的步骤定义，全部来自真实操作日志里每步的控件 resource-id / 文本。

设计要点：
- 动作按钮按**文本**定位（GOFO 里 tvAllow / tvBt / tvOK 等 id 会在不同状态复用，
  同一个 id 可能先是"下一步"后是"完成装车"，所以认文本最稳）；
- 输入框、固定控件按 **resource-id** 定位（etInput / tvSubmit / ivImgAdd …）；
- `commit=True` 的步骤会往 TMS 写真实记录（提交 / 已确认 / 完成卸车 / 上传完成 /
  完成装车 / 发车），运行器到这类步骤**停下等操作员确认**，电脑绝不自动提交；
- `manual=True` 的步骤靠现场硬件（扫描枪扫袋号 / 箱号）或现场判断，电脑只做提示。

每个步骤字段：
  key      内部标识
  title    给操作员看的说明
  screen   预期所在的 GOFO Activity（短类名），运行器可据此校验走对了页
  action   launch_home | tap | input | photo | scan | confirm | wait
  by       'text' 或 'id'（tap/confirm 用）
  target   要点的文本或 id
  field    input 动作要填的输入框 id（默认 etInput）
  value    input 的取值来源键（由操作员在电脑上填，如 truck_no / seal_no）
  commit   是否为 TMS 提交点（停下等确认）
  manual   是否需现场人工（扫描/判断）
  note     备注
"""

# —— 到车：到达 → 解封 → 卸车 → BOL 上传 ——
ARRIVE = [
    dict(key='home',        title='打开 GOFO 主菜单',        screen='MainActivity',          action='launch_home'),
    dict(key='enter',       title='进入「到达」',             screen='MainActivity',          action='tap', by='text', target='到达'),
    dict(key='search',      title='输入车次搜索',             screen='ArriveActivity',        action='input', field='etInput', value='truck_no', note='车牌 / 任务编号'),
    dict(key='search_go',   title='点搜索',                   screen='ArriveActivity',        action='tap', by='id',   target='tvOK'),
    dict(key='arrive',      title='点该车「到达」',           screen='ArriveActivity',        action='tap', by='text', target='到达', note='行内的到达按钮 tvBt'),
    dict(key='arrive_ok',   title='确认到达',                 screen='ArriveActivity',        action='confirm', by='text', target='已确认', commit=True, note='弹窗「车辆尚未实际到达，是否继续」'),
    dict(key='arrive_photo',title='拍/选到达照片',           screen='ArriveActivity',        action='photo', note='弹窗「选择相册图片 / 拍照」，可从相册选电子 BOL'),
    dict(key='arrive_submit',title='提交到达',               screen='ArriveActivity',        action='tap', by='id', target='tvSubmit', commit=True),

    dict(key='seal_no',     title='输入封签号',               screen='UnblockActivity',       action='input', field='etInput', value='seal_no', manual=True),
    dict(key='seal_add',    title='点「新增」加封签',         screen='UnblockActivity',       action='tap', by='text', target='新增'),
    dict(key='seal_good',   title='点「完好」',               screen='UnblockActivity',       action='tap', by='text', target='完好'),
    dict(key='seal_photo',  title='拍/选解封照片',           screen='UnblockActivity',       action='photo'),
    dict(key='seal_submit', title='提交解封',                 screen='UnblockActivity',       action='tap', by='id', target='tvSubmit', commit=True),

    dict(key='unload_scan', title='扫描箱号（扫描枪）',       screen='TmsUnloadingActivity',  action='scan', manual=True, note='用 PDA 扫描枪扫箱号，可多次；等于页面 etInput+确认'),
    dict(key='unload_done', title='完成卸车',                 screen='TmsUnloadingActivity',  action='tap', by='text', target='完成卸车', commit=True),
    dict(key='unload_ok',   title='确认完成卸车',             screen='TmsUnloadingActivity',  action='confirm', by='text', target='确定', commit=True),
    dict(key='unload_photo',title='拍/选卸车照片',           screen='TmsUnloadingActivity',  action='photo'),

    dict(key='bol_photo',   title='拍/选 BOL 照片',          screen='BOLUpActivity',         action='photo', note='上传电子 BOL：从相册选电脑推来的 BOL'),
    dict(key='bol_done',    title='上传完成',                 screen='BOLUpActivity',         action='tap', by='text', target='上传完成', commit=True),
]

# —— 发车：出发 → 靠台 → 抵达始发地(绑定/车型/提交) → 装车 → 完成装车 → 发车 → 离开始发地 ——
DEPART = [
    dict(key='home',        title='打开 GOFO 主菜单',        screen='MainActivity',              action='launch_home'),
    dict(key='enter',       title='进入「出发」',             screen='MainActivity',              action='tap', by='text', target='出发'),
    dict(key='search',      title='输入车次搜索',             screen='DepartureActivity',         action='input', field='etInput', value='truck_no'),
    dict(key='search_go',   title='点搜索',                   screen='DepartureActivity',         action='tap', by='id',   target='tvOK'),
    dict(key='dock',        title='点「靠台」',               screen='DepartureActivity',         action='tap', by='text', target='靠台'),

    dict(key='bind_input',  title='输入绑定设备号',           screen='DepartureOriginActivity',   action='input', field='etInput', value='device_no', optional=True, note='可选，视现场'),
    dict(key='bind',        title='点「绑定」',               screen='DepartureOriginActivity',   action='tap', by='text', target='绑定'),
    dict(key='model',       title='选车型',                   screen='DepartureOriginActivity',   action='tap', by='text', value='vehicle_type', note='按任务车型点，如 26FT/53FT；取自 dms_tasks.vehicle_type'),
    dict(key='origin_photo',title='拍/选抵达始发地照片',      screen='DepartureOriginActivity',   action='photo'),
    dict(key='origin_submit',title='提交（抵达始发地）',      screen='DepartureOriginActivity',   action='tap', by='id', target='tvBracket', commit=True),
    dict(key='origin_ok',   title='确认继续',                 screen='DepartureOriginActivity',   action='confirm', by='text', target='确定', commit=True, note='弹窗「线路未绑定设备，是否继续」'),

    dict(key='load',        title='进入「装车」',             screen='DepartureActivity',         action='tap', by='text', target='装车'),
    dict(key='load_scan',   title='扫描袋号（扫描枪）',       screen='TmsLoadingActivity',        action='scan', manual=True, note='扫描枪扫袋号，可多次；重复扫会弹「已扫描装车，是否删除」'),
    dict(key='load_next',   title='点「下一步」',             screen='TmsLoadingActivity',        action='tap', by='text', target='下一步'),
    dict(key='load_photo',  title='拍/选装车照片',           screen='TmsLoadingActivity',        action='photo', note='可「新增」多张'),
    dict(key='load_done',   title='完成装车',                 screen='TmsLoadingActivity',        action='tap', by='text', target='完成装车', commit=True),

    dict(key='depart',      title='发车',                     screen='TmsLoadingSuccessActivity', action='tap', by='text', target='发车', commit=True, note='另有「暂不发车」'),
    dict(key='leave_photo', title='拍/选离开始发地照片',      screen='FromStartingPointActivity', action='photo', note='可多张'),
    dict(key='leave_submit',title='提交（离开始发地）',       screen='FromStartingPointActivity', action='tap', by='id', target='tvSubmit', commit=True),
]

FLOWS = {
    'arrive': {'title': '到车', 'steps': ARRIVE},
    'depart': {'title': '发车', 'steps': DEPART},
}


def flow(name):
    return FLOWS[name]


def inputs_needed(name):
    """该流程需要操作员在电脑上填的字段。"""
    keys = []
    for s in FLOWS[name]['steps']:
        if s.get('action') == 'input' and s.get('value') and s['value'] not in keys:
            keys.append(s['value'])
    return keys
