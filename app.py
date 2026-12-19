from flask import Flask, render_template, request, redirect, url_for, jsonify, send_file
from datetime import datetime, date
from io import BytesIO
from werkzeug.utils import secure_filename
from werkzeug.exceptions import RequestEntityTooLarge
import os
import re
import pandas as pd

import config
import database as db
import pda
import pda_recorder
import gofo
import flows
import gofo_session

app = Flask(
    __name__,
    template_folder=os.path.join(config.RESOURCE_DIR, 'templates'),
    static_folder=os.path.join(config.RESOURCE_DIR, 'static')
)
app.secret_key = config.SECRET_KEY
app.config['TEMPLATES_AUTO_RELOAD'] = True
app.jinja_env.auto_reload = True
app.config['UPLOAD_FOLDER'] = os.path.join(config.DATA_DIR, 'uploads')
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024  # 200MB：兼容手机原图的驾照照片和一次多张 BOL
app.config['BOL_FOLDER'] = os.path.join(config.DATA_DIR, 'bol')

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['BOL_FOLDER'], exist_ok=True)

# 初始化新数据库，并为已有数据库补齐新增字段。
db.init_db()


DRIVER_NOTICE_COPY = {
    'zh': {
        'name': '中文', 'page_title': '司机须知 - BWIH', 'eyebrow': 'DRIVER INSTRUCTIONS',
        'heading': '司机须知', 'subtitle': '请按以下流程完成运输、等待卸货和回货交接。',
        'workflow_title': '标准作业流程', 'workflow_subtitle': '每趟运输请按顺序执行',
        'steps': [('按 BOL 上的 ETA 到达站点', '请以 BOL 上标注的 ETA 为准到站；站点详细地址及导航信息，以调度后续通知为准。'), ('到站后等待劳务卸车', '即使劳务人员尚未到岗，也必须留在现场等待；请勿自行提前离开。'), ('确认卸货完成后离站', '如现场有异常、无人对接或无法卸货，请先联系您的经纪人。')],
        'important_title': '重要提醒', 'important_message': '不得因现场暂时没有劳务人员卸车而提前离开。请等待劳务到岗，或联系您的经纪人。',
        'station_title': '各站点劳务上班时间', 'station_note': '以下为暂定时间；如有变更，以调度当天通知为准。', 'eta_badge': '请按 BOL 上的 ETA 到站', 'station_headers': ['站点', '劳务开始上班时间', '卸货要求'],
        'stations': [('ORF', '晚上 11:00', '等待劳务卸车'), ('IAD', '凌晨 1:00', '等待劳务卸车'), ('DCA', '凌晨 0:30', '等待劳务卸车'), ('RIC', '晚上 9:00', '等待劳务卸车')],
        'return_title': '往返车辆：回货要求', 'return_intro': '往返车辆必须装回货。请确认以下物品全部带回：', 'return_items': ['包裹箱子', '黑色塑料托盘', '纸皮'], 'return_time_label': '返回时间', 'return_time': '次日 9:00—12:00', 'return_time_note': '请在上午 9:00 后、中午 12:00 前返回，并完成回货卸载。',
        'unload_title': '回货卸载位置', 'unload_items': [('卸货道口', '8—14 道口', '选择空道口卸货'), ('包裹箱子', '调度处', '集中放置'), ('黑色塑料托盘', '卸货道口门口', '整齐码放'), ('纸皮', '2 道口墙边', '请勿放错位置')],
        'broker_title': '问题请先联系您的经纪人', 'broker_message': '如有任何问题、异常或无法处理的情况，请联系您的经纪人，由经纪人反馈给我们。未确认前，请勿自行决定或离开站点。', 'strict_title': '请严格遵守上述要求', 'strict_message': '如不遵守以上规定，我们将直接封禁该司机。',
    },
    'en': {
        'name': 'English', 'page_title': 'Driver Instructions - BWIH', 'eyebrow': 'DRIVER INSTRUCTIONS', 'heading': 'Driver Instructions', 'subtitle': 'Follow this process for delivery, unloading, and return cargo.',
        'workflow_title': 'Standard Process', 'workflow_subtitle': 'Complete every trip in this order',
        'steps': [('Arrive according to the ETA on the BOL', 'Arrive based on the ETA listed on the BOL. Detailed site address and navigation information will be provided by dispatch.'), ('Wait for the unloading crew after arriving', 'You must remain on site if the unloading crew has not arrived yet. Do not leave early on your own.'), ('Leave only after unloading is complete', 'If there is an issue, no one is available to receive the load, or unloading cannot be completed, contact your broker first.')],
        'important_title': 'Important Reminder', 'important_message': 'Do not leave early because the unloading crew is not yet available. Wait for the unloading crew or contact your broker.',
        'station_title': 'Site Unloading Crew Start Times', 'station_note': 'These are tentative times. If there is a change, follow dispatch’s notice for that day.', 'eta_badge': 'Arrive according to the BOL ETA', 'station_headers': ['Site', 'Crew start time', 'Unloading requirement'],
        'stations': [('ORF', '11:00 PM', 'Wait for the unloading crew.'), ('IAD', '1:00 AM', 'Wait for the unloading crew.'), ('DCA', '12:30 AM', 'Wait for the unloading crew.'), ('RIC', '9:00 PM', 'Wait for the unloading crew.')],
        'return_title': 'Round Trips: Return Cargo Requirements', 'return_intro': 'Round-trip vehicles must bring back all return cargo. Confirm that all of the following items are loaded:', 'return_items': ['Package boxes', 'Black plastic pallets', 'Cardboard'], 'return_time_label': 'Return time', 'return_time': 'Next day, 9:00 AM—12:00 PM', 'return_time_note': 'Return after 9:00 AM and before 12:00 PM the next day, and complete return-cargo unloading.',
        'unload_title': 'Return Cargo Unloading Locations', 'unload_items': [('Unloading bay', 'Bays 8—14', 'Use an available bay'), ('Package boxes', 'Dispatch area', 'Place them together'), ('Black plastic pallets', 'At the unloading-bay entrance', 'Stack neatly'), ('Cardboard', 'Against the wall by Bay 2', 'Do not place it in the wrong location')],
        'broker_title': 'Contact Your Broker First', 'broker_message': 'For any question, issue, or exception, contact your broker. Your broker will report the matter to us. Do not make a decision or leave the site until it is confirmed.', 'strict_title': 'Strict Compliance Is Required', 'strict_message': 'Failure to follow these requirements will result in the driver being banned immediately.',
    },
    'es': {
        'name': 'Español', 'page_title': 'Instrucciones para conductores - BWIH', 'eyebrow': 'INSTRUCCIONES PARA CONDUCTORES', 'heading': 'Instrucciones para conductores', 'subtitle': 'Siga este proceso para la entrega, la descarga y la carga de retorno.',
        'workflow_title': 'Proceso estándar', 'workflow_subtitle': 'Complete cada viaje en este orden',
        'steps': [('Llegue según la ETA indicada en el BOL', 'Llegue de acuerdo con la ETA indicada en el BOL. Dispatch proporcionará la dirección detallada y la información de navegación del sitio.'), ('Espere al personal de descarga al llegar', 'Si el personal de descarga aún no ha llegado, debe permanecer en el sitio. No se retire antes por su cuenta.'), ('Retírese solo después de completar la descarga', 'Si hay un problema, no hay nadie disponible para recibir la carga o no se puede descargar, contacte primero a su broker.')],
        'important_title': 'Recordatorio importante', 'important_message': 'No se retire antes porque el personal de descarga aún no está disponible. Espere al personal o contacte a su broker.',
        'station_title': 'Horarios de inicio del personal de descarga', 'station_note': 'Estos horarios son provisionales. Si hay cambios, siga el aviso de Dispatch del día.', 'eta_badge': 'Llegue según la ETA del BOL', 'station_headers': ['Sitio', 'Inicio del personal', 'Requisito de descarga'],
        'stations': [('ORF', '11:00 p. m.', 'Espere al personal de descarga'), ('IAD', '1:00 a. m.', 'Espere al personal de descarga'), ('DCA', '12:30 a. m.', 'Espere al personal de descarga'), ('RIC', '9:00 p. m.', 'Espere al personal de descarga')],
        'return_title': 'Viajes de ida y vuelta: requisitos de carga de retorno', 'return_intro': 'Los vehículos de ida y vuelta deben traer toda la carga de retorno. Confirme que todos estos artículos estén cargados:', 'return_items': ['Cajas de paquetes', 'Tarimas plásticas negras', 'Cartón'], 'return_time_label': 'Hora de regreso', 'return_time': 'Al día siguiente, de 9:00 a. m. a 12:00 p. m.', 'return_time_note': 'Regrese después de las 9:00 a. m. y antes de las 12:00 p. m. del día siguiente, y complete la descarga de la carga de retorno.',
        'unload_title': 'Lugares para descargar la carga de retorno', 'unload_items': [('Andén de descarga', 'Andenes 8—14', 'Use un andén disponible'), ('Cajas de paquetes', 'Área de Dispatch', 'Colóquelas juntas'), ('Tarimas plásticas negras', 'En la entrada del andén de descarga', 'Apílelas ordenadamente'), ('Cartón', 'Contra la pared junto al andén 2', 'No lo coloque en un lugar incorrecto')],
        'broker_title': 'Contacte primero a su broker', 'broker_message': 'Para cualquier pregunta, problema o excepción, contacte a su broker. Su broker nos comunicará el caso. No tome una decisión ni abandone el sitio hasta recibir confirmación.', 'strict_title': 'Se exige cumplimiento estricto', 'strict_message': 'Si no cumple estos requisitos, el conductor será bloqueado inmediatamente.',
    },
}


@app.errorhandler(RequestEntityTooLarge)
def handle_large_upload(error):
    return render_template(
        'error.html',
        title='照片文件过大',
        message='一次上传的文件超过 200MB，无法上传。请分批或使用较小的照片后重试。',
        back_url=url_for('checkin'),
        back_label='返回 Check-in'
    ), 413


# ========== 首页：今日 Check-in ==========

@app.route('/')
def index():
    operational_date = db.get_operational_date()
    selected = request.args.get('date', operational_date.isoformat())
    try:
        selected_date = datetime.fromisoformat(selected).date()
    except ValueError:
        selected_date = operational_date
    
    checkins = db.get_checkins_by_date(selected_date)
    drivers = db.get_drivers()
    carriers = db.get_carriers()
    
    return render_template('index.html', 
                           checkins=checkins, 
                           drivers=drivers,
                           carriers=carriers,
                           selected_date=selected_date,
                           today=operational_date)


# ========== 司机须知 ==========

@app.route('/driver-notice')
def driver_notice():
    language = request.args.get('lang', 'zh')
    if language not in DRIVER_NOTICE_COPY:
        language = 'zh'
    return render_template('driver_notice.html', notice=DRIVER_NOTICE_COPY[language], language=language)


# ========== Check-in ==========

@app.route('/checkin', methods=['GET', 'POST'])
def checkin():
    if request.method == 'POST':
        driver_id = request.form.get('driver_id')
        new_driver_name = request.form.get('new_driver_name', '').strip()
        if not driver_id and not new_driver_name:
            return redirect(url_for('checkin'))

        # 驾照照片以司机档案为主：Check-in 上传的新照片会同步回司机档案。
        license_photo = ''
        if 'license_photo' in request.files:
            file = request.files['license_photo']
            if file and file.filename:
                filename = secure_filename(f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}")
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(filepath)
                license_photo = filename

        # 如果是新司机
        if new_driver_name:
            carrier_id = request.form.get('carrier_id') or None
            if carrier_id:
                carrier_id = int(carrier_id)
            driver_id = db.create_driver(
                name=new_driver_name,
                phone=request.form.get('new_driver_phone', ''),
                carrier_id=carrier_id,
                license_photo=license_photo
            )

        driver_id = int(driver_id)
        driver = db.get_driver(driver_id)
        if license_photo:
            # 在 Check-in 补录或更换照片后，后续记录自动使用新照片。
            if driver and driver.get('license_photo') != license_photo:
                db.update_driver(driver_id, license_photo=license_photo)
        elif driver:
            # 已有司机无需重复上传，直接沿用档案照片。
            license_photo = driver.get('license_photo') or ''

        carrier_id = request.form.get('carrier_id') or None
        if carrier_id:
            carrier_id = int(carrier_id)

        checkin_id = db.create_checkin(
            driver_id=driver_id,
            carrier_id=carrier_id,
            scheduled_time=request.form.get('scheduled_time', ''),
            arrival_time=request.form.get('arrival_time', ''),
            needs_return_cargo=1 if request.form.get('needs_return_cargo') == '1' else 0,
            truck=request.form.get('truck', ''),
            dock=request.form.get('dock', ''),
            license_photo=license_photo,
            notes=request.form.get('notes', ''),
            route=request.form.get('route', '')
        )
        return redirect(url_for('print_checkin', checkin_id=checkin_id))
    
    drivers = db.get_drivers()
    carriers = db.get_carriers()
    
    # 生成时间选项
    time_options = []
    for h in range(15, 24):  # 15:00 - 23:59
        for m in [0, 15, 30, 45]:
            time_options.append(f"{h:02d}:{m:02d}")
    for h in range(0, 8):  # 00:00 - 07:59
        for m in [0, 15, 30, 45]:
            time_options.append(f"{h:02d}:{m:02d}")
    
    return render_template('checkin.html', 
                           drivers=drivers, 
                           carriers=carriers,
                           time_options=time_options,
                           operational_date=db.get_operational_date())


# ========== 记录详情 ==========

@app.route('/print/<int:checkin_id>')
def print_checkin(checkin_id):
    checkin = db.get_checkin(checkin_id)
    if not checkin:
        return redirect(url_for('index'))
    return render_template('print.html', checkin=checkin)


@app.route('/record/<int:checkin_id>/delete', methods=['POST'])
def delete_record(checkin_id):
    db.delete_checkin(checkin_id)
    return redirect(url_for('index'))


@app.route('/record/<int:checkin_id>', methods=['GET', 'POST'])
def record_detail(checkin_id):
    checkin = db.get_checkin(checkin_id)
    if not checkin:
        return redirect(url_for('index'))
    
    if request.method == 'POST':
        updates = {}
        
        for field in ['dock', 'truck', 'dms_task_id', 'route', 'notes', 
                      'scheduled_time', 'arrival_time', 'departure_time', 'return_cargo_status']:
            if field in request.form:
                updates[field] = request.form[field]
        
        updates['needs_return_cargo'] = int(request.form.get('needs_return_cargo', 0))
        updates['route_ok'] = int(request.form.get('route_ok', 1))
        updates['dms_match_confirmed'] = 1 if request.form.get('dms_match_confirmed') else 0
        try:
            updates['manual_deduction'] = min(100.0, max(0.0, float(request.form.get('manual_deduction', 0) or 0)))
        except ValueError:
            updates['manual_deduction'] = 0.0
        category = request.form.get('manual_deduction_category', '')
        updates['manual_deduction_category'] = category if category in ('行为异常', '影响操作', '其他') else ''
        updates['manual_deduction_reason'] = request.form.get('manual_deduction_reason', '').strip()
        
        # 计算等待时间
        arrival = request.form.get('arrival_time') or checkin.get('arrival_time')
        departure = request.form.get('departure_time') or checkin.get('departure_time')
        if arrival and departure:
            wait = db.calculate_wait_time(arrival, departure)
            if wait is not None:
                updates['wait_minutes'] = wait
        
        db.update_checkin(checkin_id, **updates)
        
        # 每次保存都重算：回货结果会立即反映在本次及司机评分中。
        checkin = db.get_checkin(checkin_id)
        if checkin:
            score = db.calculate_checkin_score(checkin)
            db.update_checkin(checkin_id, score_given=score)
            db.recalculate_driver_score(checkin['driver_id'])
        
        return redirect(url_for('record_detail', checkin_id=checkin_id))
    
    return render_template('record_detail.html', checkin=checkin)


# ========== 上传表格 ==========

ROUTE_CODES = ('IAD', 'DCA', 'RIC', 'ORF')


def normalize_match_value(value):
    return re.sub(r'[^A-Z0-9]', '', str(value or '').upper())


def extract_route_code(value):
    value = str(value or '').upper()
    return next((code for code in ROUTE_CODES if code in value), '')


def clean_cell(value):
    if value is None or pd.isna(value):
        return ''
    return str(value).strip()


def extract_route_label(value):
    """Keep the station suffix when present, e.g. ORF01 instead of only ORF."""
    match = re.search(r'\b(IAD|DCA|RIC|ORF)(01)?\b', clean_cell(value).upper())
    return match.group(0) if match else ''


def task_destination(row, destination_col, route_name_col, task_name_col):
    # The DMS destination can be BWI.H for a return trip; the line/task name still
    # carries the actual branch station, which is more useful for dispatch review.
    raw_destination = clean_cell(row.get(destination_col, '')) if destination_col else ''
    if raw_destination and raw_destination.upper() != 'BWI.H':
        return raw_destination
    for column in (route_name_col, task_name_col, destination_col):
        if column:
            label = extract_route_label(row.get(column, ''))
            if label:
                return label
    return raw_destination or '-'


def extract_time(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ''
    if hasattr(value, 'strftime'):
        return value.strftime('%H:%M')
    match = re.search(r'(?<!\d)([01]\d|2[0-3]):([0-5]\d)', str(value))
    return match.group(0) if match else ''


def time_difference_minutes(first, second):
    if not first or not second:
        return None
    first_minutes = int(first[:2]) * 60 + int(first[3:5])
    second_minutes = int(second[:2]) * 60 + int(second[3:5])
    return min(abs(first_minutes - second_minutes), 1440 - abs(first_minutes - second_minutes))


def find_unique_checkin_match(row, checkins, carrier_col, route_col, arrival_col):
    """只在供应商、线路、到达时间中至少两项吻合且无并列候选时自动匹配。"""
    source_carrier = normalize_match_value(row.get(carrier_col, '')) if carrier_col else ''
    source_route = extract_route_code(row.get(route_col, '')) if route_col else ''
    source_arrival = extract_time(row.get(arrival_col, '')) if arrival_col else ''
    candidates = []

    for checkin in checkins:
        signals = []
        if source_carrier and source_carrier == normalize_match_value(checkin.get('carrier_name')):
            signals.append('供应商')
        if source_route and source_route == extract_route_code(checkin.get('route')):
            signals.append('线路')
        if source_arrival and checkin.get('arrival_time'):
            difference = time_difference_minutes(source_arrival, checkin['arrival_time'])
            if difference is not None and difference <= 30:
                signals.append('到达时间')
        if len(signals) >= 2:
            candidates.append((checkin, signals))

    if len(candidates) == 1:
        return candidates[0], ''
    if not candidates:
        return None, '缺少至少两项一致信息（供应商、线路、到达时间）'
    return None, '存在多个相同候选记录，需人工确认'


def selected_upload_date(raw_value=''):
    if raw_value:
        try:
            return date.fromisoformat(raw_value)
        except ValueError:
            pass
    return db.get_operational_date()


def read_dms_excel(file_storage):
    """Find the real DMS header row instead of assuming it is the first row."""
    for header_row in range(5):
        file_storage.stream.seek(0)
        dataframe = pd.read_excel(file_storage, header=header_row)
        if any('任务编码' in str(column) for column in dataframe.columns):
            return dataframe
    raise ValueError('找不到任务编码列，请确认上传的是 DMS 任务明细表')

@app.route('/upload', methods=['GET', 'POST'])
def upload_excel():
    selected_date = selected_upload_date(
        request.form.get('record_date', '') if request.method == 'POST'
        else request.args.get('date', '')
    )
    template_context = {
        'selected_date': selected_date,
        'operational_date': db.get_operational_date(),
    }

    if request.method == 'POST':
        results = {
            'tasks': [],
            'record_date': selected_date.isoformat(),
            # 已经人工确认的记录无需再次出现在弹窗中；待确认和未填 MT 的记录需要处理。
            'pending_checkins': [
                checkin for checkin in db.get_checkins_by_date(selected_date)
                if not checkin.get('dms_match_confirmed')
            ],
        }
        
        if 'file' not in request.files:
            return render_template('upload.html', error='请选择文件', **template_context)
        
        file = request.files['file']
        if not file.filename:
            return render_template('upload.html', error='请选择文件', **template_context)
        
        try:
            df = read_dms_excel(file)
            
            # 识别关键列
            task_col = None
            arrival_col = None
            departure_col = None
            carrier_col = None
            destination_col = None
            route_name_col = None
            task_name_col = None
            truck_col = None
            trailer_col = None
            status_col = None
            vehicle_type_col = None
            scheduled_arrival_col = None
            scheduled_departure_col = None
            
            for col in df.columns:
                col_lower = str(col).lower()
                if task_col is None and '任务编码' in str(col):
                    task_col = col
                elif arrival_col is None and (
                    '实际抵达始发' in str(col) or '人工抵达始发' in str(col)
                    or str(col) in ('实际抵达时间', '人工抵达时间')
                ):
                    arrival_col = col
                elif departure_col is None and ('实际发车' in str(col) or '人工发车' in str(col)):
                    departure_col = col
                elif carrier_col is None and '供应商' in str(col):
                    carrier_col = col
                elif destination_col is None and str(col) == '目的地':
                    destination_col = col
                elif route_name_col is None and '线路名称' in str(col):
                    route_name_col = col
                elif task_name_col is None and '任务名称' in str(col):
                    task_name_col = col
                elif truck_col is None and '车牌' in str(col):
                    truck_col = col
                elif trailer_col is None and '挂箱' in str(col):
                    trailer_col = col
                elif status_col is None and '运输状态' in str(col):
                    status_col = col
                elif vehicle_type_col is None and '车型名称' in str(col):
                    vehicle_type_col = col
                elif scheduled_arrival_col is None and str(col) == '计划抵达时间':
                    scheduled_arrival_col = col
                elif scheduled_departure_col is None and str(col) == '计划发车时间':
                    scheduled_departure_col = col
            
            if not task_col:
                return render_template('upload.html', error='找不到任务编码列', **template_context)
            
            for _, row in df.iterrows():
                task_id = str(row.get(task_col, '')).strip()
                if not task_id or task_id == 'nan':
                    continue
                
                departure_time = extract_time(row.get(departure_col, '')) if departure_col else ''
                results['tasks'].append({
                    'task_id': task_id,
                    'task_name': clean_cell(row.get(task_name_col, '')) if task_name_col else '',
                    'route_name': clean_cell(row.get(route_name_col, '')) if route_name_col else '',
                    'destination': task_destination(row, destination_col, route_name_col, task_name_col),
                    'carrier': clean_cell(row.get(carrier_col, '')) if carrier_col else '-',
                    'transport_status': clean_cell(row.get(status_col, '')) if status_col else '',
                    'vehicle_type': clean_cell(row.get(vehicle_type_col, '')) if vehicle_type_col else '',
                    'scheduled_arrival': extract_time(row.get(scheduled_arrival_col, '')) if scheduled_arrival_col else '',
                    'arrival_time': extract_time(row.get(arrival_col, '')) if arrival_col else '-',
                    'scheduled_departure': extract_time(row.get(scheduled_departure_col, '')) if scheduled_departure_col else '',
                    'departure_time': departure_time or '-',
                    'truck': clean_cell(row.get(truck_col, '')) if truck_col else '',
                    'trailer': clean_cell(row.get(trailer_col, '')) if trailer_col else '',
                })

            results['import'] = db.import_dms_tasks(
                selected_date,
                secure_filename(file.filename),
                results['tasks'],
            )
            return render_template('upload.html', results=results, **template_context)
            
        except Exception as e:
            return render_template('upload.html', error=f'处理文件时出错: {str(e)}', **template_context)
    
    return render_template('upload.html', **template_context)


@app.route('/upload/confirm', methods=['POST'])
def confirm_upload_match():
    """Only a dispatcher can bind a DMS task ID to a Check-in record."""
    try:
        checkin_id = int(request.form.get('checkin_id', ''))
    except ValueError:
        return redirect(url_for('upload_excel'))

    task_id = request.form.get('task_id', '').strip()
    checkin = db.get_checkin(checkin_id)
    if not task_id or not checkin:
        return redirect(url_for('upload_excel'))

    updates = {'dms_task_id': task_id, 'dms_match_confirmed': 1}
    arrival_time = request.form.get('arrival_time', '').strip()
    if arrival_time and arrival_time != '-' and not checkin.get('arrival_time'):
        updates['arrival_time'] = arrival_time
        if not checkin.get('scheduled_time'):
            updates['scheduled_time'] = arrival_time
    departure_time = request.form.get('departure_time', '').strip()
    if departure_time and departure_time != '-':
        updates['departure_time'] = departure_time
        if checkin.get('arrival_time'):
            wait = db.calculate_wait_time(checkin['arrival_time'], departure_time)
            if wait is not None:
                updates['wait_minutes'] = wait
    db.update_checkin(checkin_id, **updates)
    db.link_dms_task_to_checkin(task_id, checkin_id)
    return redirect(url_for('record_detail', checkin_id=checkin_id))


@app.route('/upload/confirm-bulk', methods=['POST'])
def confirm_upload_matches_bulk():
    """Apply only the dispatcher-selected DMS task mappings from the upload modal."""
    selected_task_ids = set()
    for key, value in request.form.items():
        if not key.startswith('task_') or not value:
            continue
        try:
            checkin_id = int(key.removeprefix('task_'))
            value_parts = value.split('||')
            if len(value_parts) == 3:
                task_id, arrival_time, departure_time = value_parts
            elif len(value_parts) == 2:
                # 兼容旧页面在刷新前已生成的选项。
                task_id, departure_time = value_parts
                arrival_time = ''
            else:
                continue
        except (ValueError, AttributeError):
            continue

        # 同一个 MT 任务只能确认给一位司机。
        if task_id in selected_task_ids:
            continue
        checkin = db.get_checkin(checkin_id)
        if not checkin:
            continue

        updates = {'dms_task_id': task_id, 'dms_match_confirmed': 1}
        if arrival_time and arrival_time != '-' and not checkin.get('arrival_time'):
            updates['arrival_time'] = arrival_time
            if not checkin.get('scheduled_time'):
                updates['scheduled_time'] = arrival_time
        if departure_time and departure_time != '-':
            updates['departure_time'] = departure_time
            if checkin.get('arrival_time'):
                wait = db.calculate_wait_time(checkin['arrival_time'], departure_time)
                if wait is not None:
                    updates['wait_minutes'] = wait
        db.update_checkin(checkin_id, **updates)
        db.link_dms_task_to_checkin(task_id, checkin_id)
        selected_task_ids.add(task_id)

    record_date = selected_upload_date(request.form.get('record_date', ''))
    return redirect(url_for('index', date=record_date.isoformat()))


def export_frame(rows, columns):
    """Build a stable export table even when the local database is still empty."""
    frame = pd.DataFrame(rows)
    for source_column in columns:
        if source_column not in frame.columns:
            frame[source_column] = ''
    return frame[list(columns)].rename(columns=columns)


def readable_flags(frame, mappings):
    """Convert database flags to labels that are clearer in Excel."""
    for column, labels in mappings.items():
        if column in frame.columns:
            frame[column] = frame[column].map(
                lambda value: '' if pd.isna(value) else labels.get(int(value), value)
            )
    return frame


@app.route('/export/analysis.xlsx')
def export_analysis():
    """Download a privacy-conscious workbook for analysis on another computer."""
    dms_rows = db.get_dms_tasks_for_export()
    checkin_rows = db.get_checkins_for_export()
    driver_rows = db.get_drivers_for_export()
    batch_rows = db.get_import_batches_for_export()

    dms_columns = {
        'operational_date': '调度日',
        'task_id': '任务编码',
        'task_name': '任务名称',
        'route_name': '线路名称',
        'destination': '目的地',
        'carrier_name': '标准供应商',
        'carrier_raw': 'DMS供应商原文',
        'transport_status': '运输状态',
        'vehicle_type': '车型',
        'truck': '车牌',
        'trailer': '挂箱号',
        'scheduled_arrival': '计划抵达时间',
        'actual_arrival': '实际抵达时间',
        'scheduled_departure': '计划发车时间',
        'actual_departure': '实际发车时间',
        'match_status': '司机匹配状态',
        'driver_name': '司机',
        'score_given': '任务评分',
        'late_minutes': '迟到分钟',
        'wait_minutes': '等待分钟',
        'route_ok': '线路正确',
        'needs_return_cargo': '需要回货',
        'return_cargo_status': '回货结果',
        'manual_deduction': '人工扣分',
        'manual_deduction_category': '扣分类型',
        'manual_deduction_reason': '扣分原因',
        'source_filename': '来源文件',
        'imported_at': '首次导入时间',
        'updated_at': '最近更新时间',
    }
    checkin_columns = {
        'date': '调度日',
        'dms_task_id': '任务编码',
        'driver_name': '司机',
        'carrier_name': '供应商',
        'route': '线路',
        'truck': '车牌',
        'dock': 'Dock',
        'scheduled_time': '约定到达时间',
        'arrival_time': '实际到达时间',
        'departure_time': '实际发车时间',
        'wait_minutes': '等待分钟',
        'late_minutes': '迟到分钟',
        'needs_return_cargo': '需要回货',
        'return_cargo_status': '回货结果',
        'route_ok': '线路正确',
        'manual_deduction': '人工扣分',
        'manual_deduction_category': '扣分类型',
        'manual_deduction_reason': '扣分原因',
        'score_given': '任务评分',
        'notes': '备注',
        'dms_match_confirmed': 'MT已确认',
        'created_at': '录入时间',
        'updated_at': '更新时间',
    }
    driver_columns = {
        'driver_name': '司机',
        'carrier_name': '供应商',
        'usual_routes': '常跑线路',
        'status': '状态',
        'auto_score': '自动评分',
        'current_score': '当前评分',
        'manual_score': '人工评分',
        'manual_score_reason': '人工评分原因',
        'manual_score_updated_at': '人工评分更新时间',
        'created_at': '建档时间',
    }
    batch_columns = {
        'operational_date': '调度日',
        'filename': '上传文件',
        'row_count': '读取任务数',
        'inserted_count': '新增任务数',
        'updated_count': '更新任务数',
        'imported_at': '上传时间',
    }

    carrier_names = {carrier['name'] for carrier in db.get_carriers()}
    carrier_names.update(
        row.get('carrier_name') for row in dms_rows if row.get('carrier_name')
    )
    carrier_names.update(
        row.get('carrier_name') for row in checkin_rows if row.get('carrier_name')
    )
    carrier_summary = []
    for carrier_name in sorted(carrier_names):
        carrier_tasks = [row for row in dms_rows if row.get('carrier_name') == carrier_name]
        carrier_checkins = [
            row for row in checkin_rows if row.get('carrier_name') == carrier_name
        ]
        scores = [
            float(row['score_given']) for row in carrier_checkins
            if row.get('score_given') is not None
        ]
        carrier_summary.append({
            '供应商': carrier_name,
            'DMS任务数': len(carrier_tasks),
            '已匹配DMS任务': sum(row.get('match_status') == '已匹配' for row in carrier_tasks),
            '未匹配DMS任务': sum(row.get('match_status') == '未匹配' for row in carrier_tasks),
            'Check-in任务数': len(carrier_checkins),
            '任务平均分': round(sum(scores) / len(scores), 1) if scores else '',
            '迟到任务数': sum((row.get('late_minutes') or 0) > 0 for row in carrier_checkins),
            '线路错误数': sum(not bool(row.get('route_ok', 1)) for row in carrier_checkins),
            '回货未完成数': sum(
                str(row.get('return_cargo_status') or '') in ('未完成', '未带回')
                for row in carrier_checkins
            ),
            '人工扣分任务数': sum(
                float(row.get('manual_deduction') or 0) > 0 for row in carrier_checkins
            ),
        })

    dms_frame = readable_flags(export_frame(dms_rows, dms_columns), {
        '线路正确': {0: '否', 1: '是'},
        '需要回货': {0: '否', 1: '是'},
    })
    checkin_frame = readable_flags(export_frame(checkin_rows, checkin_columns), {
        '需要回货': {0: '否', 1: '是'},
        '线路正确': {0: '否', 1: '是'},
        'MT已确认': {0: '否', 1: '是'},
    })

    sheets = {
        '说明': pd.DataFrame([
            {'项目': '导出时间', '说明': datetime.now().strftime('%Y-%m-%d %H:%M:%S')},
            {'项目': '数据范围', '说明': '本机数据库中的全部 DMS 上传任务、Check-in、司机评分与供应商汇总'},
            {'项目': '隐私处理', '说明': '不包含司机电话号码、驾照照片或照片文件路径'},
            {'项目': '匹配说明', '说明': '没有司机姓名的 Cargo Convoy、Freight Tec 等任务仍保留在 DMS任务 工作表'},
        ]),
        '供应商汇总': pd.DataFrame(carrier_summary, columns=[
            '供应商', 'DMS任务数', '已匹配DMS任务', '未匹配DMS任务',
            'Check-in任务数', '任务平均分', '迟到任务数', '线路错误数',
            '回货未完成数', '人工扣分任务数',
        ]),
        'DMS任务': dms_frame,
        'Check-in记录': checkin_frame,
        '司机评分': export_frame(driver_rows, driver_columns),
        '上传记录': export_frame(batch_rows, batch_columns),
    }

    output = BytesIO()
    with pd.ExcelWriter(output, engine='openpyxl') as writer:
        for sheet_name, frame in sheets.items():
            frame.to_excel(writer, sheet_name=sheet_name, index=False)

        from openpyxl.styles import Alignment, Font, PatternFill
        header_fill = PatternFill('solid', fgColor='1D4ED8')
        header_font = Font(color='FFFFFF', bold=True)
        for sheet_name, worksheet in writer.sheets.items():
            worksheet.sheet_view.showGridLines = False
            worksheet.freeze_panes = 'A2'
            if worksheet.max_row > 1 and sheet_name != '说明':
                worksheet.auto_filter.ref = worksheet.dimensions
            for cell in worksheet[1]:
                cell.fill = header_fill
                cell.font = header_font
                cell.alignment = Alignment(horizontal='center', vertical='center')
            for column_cells in worksheet.columns:
                values = [str(cell.value or '') for cell in column_cells[:200]]
                width = min(max(max((len(value) for value in values), default=8) + 2, 10), 36)
                worksheet.column_dimensions[column_cells[0].column_letter].width = width
            if sheet_name == '说明':
                worksheet.column_dimensions['A'].width = 18
                worksheet.column_dimensions['B'].width = 72

    output.seek(0)
    filename = f"BWIH_analysis_data_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    )


# ========== 司机管理 ==========

@app.route('/drivers')
def drivers():
    all_drivers = db.get_drivers()
    return render_template('drivers.html', drivers=all_drivers)


@app.route('/driver/new', methods=['GET', 'POST'])
def new_driver():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            return render_template('driver_form.html', error='姓名不能为空', carriers=db.get_carriers())
        
        carrier_id = request.form.get('carrier_id') or None
        if carrier_id:
            carrier_id = int(carrier_id)
        
        # 处理驾照图片
        license_photo = ''
        if 'license_photo' in request.files:
            file = request.files['license_photo']
            if file and file.filename:
                filename = secure_filename(f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}")
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(filepath)
                license_photo = filename
        
        driver_id = db.create_driver(
            name=name,
            phone=request.form.get('phone', ''),
            carrier_id=carrier_id,
            usual_routes=request.form.get('usual_routes', ''),
            license_photo=license_photo
        )
        return redirect(url_for('driver_detail', driver_id=driver_id))
    
    return render_template('driver_form.html', driver=None, carriers=db.get_carriers())


@app.route('/driver/<int:driver_id>', methods=['GET', 'POST'])
def driver_detail(driver_id):
    driver = db.get_driver(driver_id)
    if not driver:
        return redirect(url_for('drivers'))
    
    if request.method == 'POST':
        updates = {}
        for field in ['name', 'phone', 'usual_routes', 'status']:
            if field in request.form:
                updates[field] = request.form[field]
        
        carrier_id = request.form.get('carrier_id') or None
        if carrier_id:
            updates['carrier_id'] = int(carrier_id)
        else:
            updates['carrier_id'] = None
        
        # 处理驾照图片
        if 'license_photo' in request.files:
            file = request.files['license_photo']
            if file and file.filename:
                filename = secure_filename(f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{file.filename}")
                filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
                file.save(filepath)
                updates['license_photo'] = filename
        
        db.update_driver(driver_id, **updates)
        return redirect(url_for('driver_detail', driver_id=driver_id))
    
    checkins = db.get_checkins_by_driver(driver_id, days=30)
    db.recalculate_driver_score(driver_id)
    driver = db.get_driver(driver_id)
    
    return render_template('driver_detail.html', 
                           driver=driver, 
                           checkins=checkins,
                           carriers=db.get_carriers(),
                           score_adjustments=db.get_driver_score_adjustments(driver_id))


@app.route('/driver/<int:driver_id>/score', methods=['POST'])
def update_driver_manual_score(driver_id):
    driver = db.get_driver(driver_id)
    if not driver:
        return redirect(url_for('drivers'))

    action = request.form.get('score_action', 'set')
    reason = request.form.get('score_reason', '').strip()

    if action == 'restore_auto':
        db.clear_driver_manual_score(driver_id, reason or '恢复自动评分')
        return redirect(url_for('driver_detail', driver_id=driver_id))

    try:
        new_score = float(request.form.get('manual_score', ''))
    except (TypeError, ValueError):
        return redirect(url_for('driver_detail', driver_id=driver_id, score_error='请输入0到100之间的评分'))

    if not 0 <= new_score <= 100:
        return redirect(url_for('driver_detail', driver_id=driver_id, score_error='评分必须在0到100之间'))
    if not reason:
        return redirect(url_for('driver_detail', driver_id=driver_id, score_error='请填写评分调整原因'))

    db.set_driver_manual_score(driver_id, new_score, reason)
    return redirect(url_for('driver_detail', driver_id=driver_id))


# ========== 供应商管理 ==========

@app.route('/carriers')
def carriers():
    all_carriers = db.get_carriers()
    return render_template('carriers.html', carriers=all_carriers)


@app.route('/carrier/new', methods=['GET', 'POST'])
def new_carrier():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            return render_template('carrier_form.html', error='名称不能为空')
        
        carrier_id = db.create_carrier(
            name=name,
            contact=request.form.get('contact', ''),
            phone=request.form.get('phone', ''),
            notes=request.form.get('notes', '')
        )
        return redirect(url_for('carriers'))
    
    return render_template('carrier_form.html', carrier=None)


@app.route('/carrier/<int:carrier_id>', methods=['GET', 'POST'])
def carrier_detail(carrier_id):
    carrier = db.get_carrier(carrier_id)
    if not carrier:
        return redirect(url_for('carriers'))
    
    if request.method == 'POST':
        updates = {}
        for field in ['name', 'contact', 'phone', 'notes']:
            if field in request.form:
                updates[field] = request.form[field]
        db.update_carrier(carrier_id, **updates)
        return redirect(url_for('carrier_detail', carrier_id=carrier_id))
    
    return render_template('carrier_form.html', carrier=carrier)


# ========== 数据总览 ==========

@app.route('/data')
def data_view():
    from datetime import timedelta

    def wait_stats(checkins):
        waits = [
            int(checkin['wait_minutes'])
            for checkin in checkins
            if checkin.get('wait_minutes') is not None
        ]
        return {
            'count': len(waits),
            'average': round(sum(waits) / len(waits), 1) if waits else None,
            'maximum': max(waits) if waits else None,
        }

    carriers_data = []
    carriers = db.get_carriers()
    all_drivers = db.get_drivers()

    for carrier in carriers:
        carrier_info = {
            'id': carrier['id'],
            'name': carrier['name'],
            'drivers': [],
            'checkin_count': 0
        }

        # 获取该供应商的司机
        for driver in all_drivers:
            if driver.get('carrier_id') == carrier['id']:
                driver_checkins = db.get_checkins_by_driver(driver['id'], days=365)
                driver_info = {
                    'id': driver['id'],
                    'name': driver['name'],
                    'phone': driver.get('phone', ''),
                    'score': driver.get('score', 100),
                    'checkins': driver_checkins,
                    'wait_stats': wait_stats(driver_checkins),
                }
                carrier_info['drivers'].append(driver_info)
                carrier_info['checkin_count'] += len(driver_checkins)

        carrier_info['wait_stats'] = wait_stats([
            checkin
            for driver in carrier_info['drivers']
            for checkin in driver['checkins']
        ])
        carriers_data.append(carrier_info)

    # 无供应商的司机
    no_carrier = {
        'id': None,
        'name': '(无供应商)',
        'drivers': [],
        'checkin_count': 0
    }
    for driver in all_drivers:
        if not driver.get('carrier_id'):
            driver_checkins = db.get_checkins_by_driver(driver['id'], days=365)
            driver_info = {
                'id': driver['id'],
                'name': driver['name'],
                'phone': driver.get('phone', ''),
                'score': driver.get('score', 100),
                'checkins': driver_checkins,
                'wait_stats': wait_stats(driver_checkins),
            }
            no_carrier['drivers'].append(driver_info)
            no_carrier['checkin_count'] += len(driver_checkins)

    if no_carrier['drivers']:
        no_carrier['wait_stats'] = wait_stats([
            checkin
            for driver in no_carrier['drivers']
            for checkin in driver['checkins']
        ])
        carriers_data.append(no_carrier)

    # 统计
    week_ago = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d')
    all_checkins = [
        checkin
        for carrier in carriers_data
        for driver in carrier['drivers']
        for checkin in driver['checkins']
    ]
    stats = {
        'total_carriers': len(carriers),
        'total_drivers': len(all_drivers),
        'total_checkins': sum(c['checkin_count'] for c in carriers_data),
        'recent_checkins': len([
            checkin for checkin in all_checkins
            if checkin.get('date', '') >= week_ago
        ]),
        'wait': wait_stats(all_checkins),
    }

    return render_template('data_view.html', carriers=carriers_data, stats=stats)


# ========== BOL 照片推送到 PDA ==========

BOL_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.webp', '.heic', '.pdf'}


def bol_remote_name(bol_id, operational_date, checkin, original_name):
    """PDA 上的文件名：日期_MT编码_司机_编号，方便在相册里按任务找到。"""
    ext = os.path.splitext(original_name)[1].lower() or '.jpg'
    parts = [operational_date.replace('-', '')]
    if checkin:
        parts += [checkin.get('dms_task_id') or '', checkin.get('driver_name') or '']
    else:
        parts.append(os.path.splitext(original_name)[0])
    parts.append(str(bol_id))
    base = secure_filename('_'.join(p for p in parts if p)) or f'BOL_{bol_id}'
    if not base.upper().startswith('BOL'):
        base = 'BOL_' + base
    return base + ext


def push_bols(bols, serial=''):
    """先清空 PDA 上的 BOL 文件夹，再推送这一批；返回 (成功张数, 错误文字)。

    PDA 上始终只有本次推送的 BOL，选图时不会选到别的任务。
    """
    try:
        pda.clear_remote_dir(serial)
    except pda.PdaError as exc:
        for bol in bols:
            db.mark_bol_push_failed(bol['id'], str(exc))
        return 0, str(exc)
    for index, bol in enumerate(bols):
        local_path = os.path.join(app.config['BOL_FOLDER'], bol['stored_name'])
        try:
            device, _ = pda.push_file(local_path, bol['remote_name'], serial)
        except pda.PdaError as exc:
            db.mark_bol_push_failed(bol['id'], str(exc))
            return index, str(exc)
        db.mark_bol_pushed(bol['id'], device['model'])
    return len(bols), ''


def pda_redirect(selected_date, **params):
    return redirect(url_for('pda_page', date=selected_date, **params))


@app.route('/pda')
def pda_page():
    operational_date = db.get_operational_date()
    try:
        selected_date = datetime.fromisoformat(request.args.get('date', '')).date()
    except ValueError:
        selected_date = operational_date

    adb_path = pda.find_adb()
    devices, device_error = [], ''
    if adb_path:
        try:
            devices = pda.list_devices()
        except pda.PdaError as exc:
            device_error = str(exc)

    return render_template(
        'pda.html',
        adb_path=adb_path,
        scrcpy_path=pda.find_scrcpy(),
        usb_devices=[d for d in devices if d['ready'] and ':' not in d['serial']],
        recorder=pda_recorder.status(),
        recordings=pda_recorder.list_recordings(),
        devices=devices,
        device_error=device_error,
        checkins=db.get_checkins_by_date(selected_date),
        bol_files=db.get_bol_files_by_date(selected_date.isoformat()),
        selected_date=selected_date,
        today=operational_date,
        selected_checkin=request.args.get('checkin', type=int),
        selected_serial=request.args.get('serial', ''),
        message=request.args.get('msg', ''),
        error=request.args.get('err', ''),
        remote_dir=pda.REMOTE_DIR,
    )


@app.route('/pda/install-adb', methods=['POST'])
def pda_install_adb():
    selected_date = request.form.get('date', '')
    try:
        pda.install_adb()
    except pda.PdaError as exc:
        return pda_redirect(selected_date, err=str(exc))
    return pda_redirect(selected_date, msg='adb 已安装，现在可以连接 PDA。')


@app.route('/pda/screen', methods=['POST'])
def pda_screen():
    selected_date = request.form.get('date', '')
    serial = request.form.get('serial', '')
    try:
        device = pda.open_screen(serial)
    except pda.PdaError as exc:
        return pda_redirect(selected_date, serial=serial, err=str(exc))
    return pda_redirect(selected_date, serial=serial,
                        msg=f"已在电脑上打开 {device['model']} 的屏幕窗口，用鼠标点、键盘打字即可操作 PDA。")


@app.route('/pda/wireless', methods=['POST'])
def pda_wireless():
    selected_date = request.form.get('date', '')
    serial = request.form.get('serial', '')
    address = request.form.get('address', '').strip()
    try:
        address = pda.connect_wireless(address) if address else pda.enable_wireless(serial)
    except pda.PdaError as exc:
        return pda_redirect(selected_date, err=str(exc))
    return pda_redirect(selected_date, serial=address,
                        msg=f'已无线连接 PDA（{address}），现在可以拔掉数据线。PDA 重启后需要插线再点一次。')


@app.route('/pda/record/start', methods=['POST'])
def pda_record_start():
    selected_date = request.form.get('date', '')
    serial = request.form.get('serial', '')
    package = '' if request.form.get('all_apps') else pda_recorder.DEFAULT_PACKAGE
    try:
        device = pda_recorder.start(serial, package)
    except pda.PdaError as exc:
        return pda_redirect(selected_date, err=str(exc))
    return pda_redirect(selected_date, serial=serial,
                        msg=f"开始记录 {device['model']} 的操作画面。用完回到这里点「停止记录」。")


@app.route('/pda/record/stop', methods=['POST'])
def pda_record_stop():
    pda_recorder.stop()
    state = pda_recorder.status()
    return pda_redirect(request.form.get('date', ''), msg=f"已停止记录，共记下 {state['screens']} 个画面。")


@app.route('/pda/record/status')
def pda_record_status():
    return jsonify(pda_recorder.status())


@app.route('/pda/record/<name>.zip')
def pda_record_download(name):
    try:
        buffer = pda_recorder.export_zip(name)
    except pda.PdaError as exc:
        return str(exc), 404
    return send_file(buffer, mimetype='application/zip', as_attachment=True,
                     download_name=f'PDA操作记录_{name}.zip')


@app.route('/pda/record/<name>/delete', methods=['POST'])
def pda_record_delete(name):
    pda_recorder.delete_recording(name)
    return pda_redirect(request.form.get('date', ''), msg='已删除这段记录。')


@app.route('/pda/upload', methods=['POST'])
def pda_upload():
    selected_date = request.form.get('date') or db.get_operational_date().isoformat()
    serial = request.form.get('serial', '')
    checkin_id = request.form.get('checkin_id', type=int)
    checkin = db.get_checkin(checkin_id) if checkin_id else None
    if checkin:
        selected_date = checkin['date']

    saved, skipped = [], []
    for file in request.files.getlist('bol_files'):
        if not file or not file.filename:
            continue
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in BOL_EXTENSIONS:
            skipped.append(file.filename)
            continue
        stamp = datetime.now().strftime('%Y%m%d%H%M%S%f')
        stored_name = f'bol_{stamp}{ext}'
        file.save(os.path.join(app.config['BOL_FOLDER'], stored_name))
        bol_id = db.create_bol_file(selected_date, file.filename, stored_name, '',
                                    checkin['id'] if checkin else None)
        remote_name = bol_remote_name(bol_id, selected_date, checkin, file.filename)
        with db.get_db() as conn:
            conn.execute('UPDATE bol_files SET remote_name = ? WHERE id = ?', (remote_name, bol_id))
        saved.append(db.get_bol_file(bol_id))

    if not saved:
        err = '请选择 BOL 照片（JPG / PNG / PDF）。'
        if skipped:
            err = '不支持的文件类型：' + '、'.join(skipped)
        return pda_redirect(selected_date, serial=serial, err=err)

    if request.form.get('push_now'):
        _, error = push_bols(saved, serial)
        if error:
            return pda_redirect(selected_date, serial=serial,
                                err=f'已保存 {len(saved)} 张 BOL，但推送失败：{error}')
    msg = f'已保存 {len(saved)} 张 BOL'
    if request.form.get('push_now'):
        msg += f'，PDA 上的旧 BOL 已清空，并已推送到 {pda.REMOTE_DIR}'
    if skipped:
        msg += '；跳过不支持的文件：' + '、'.join(skipped)
    return pda_redirect(selected_date, serial=serial, msg=msg)


@app.route('/pda/push/<int:bol_id>', methods=['POST'])
def pda_push_one(bol_id):
    selected_date = request.form.get('date', '')
    serial = request.form.get('serial', '')
    bol = db.get_bol_file(bol_id)
    if not bol:
        return pda_redirect(selected_date, serial=serial, err='BOL 记录不存在。')
    _, error = push_bols([bol], serial)
    if error:
        return pda_redirect(selected_date, serial=serial, err=error)
    return pda_redirect(selected_date, serial=serial,
                        msg=f"PDA 上的旧 BOL 已清空，已推送 {bol['remote_name']}")


@app.route('/pda/push-pending', methods=['POST'])
def pda_push_pending():
    selected_date = request.form.get('date') or db.get_operational_date().isoformat()
    serial = request.form.get('serial', '')
    pending = [b for b in db.get_bol_files_by_date(selected_date) if not b['pushed_at']]
    if not pending:
        return pda_redirect(selected_date, serial=serial, msg='这一天的 BOL 都已推送过。')
    pushed, error = push_bols(pending, serial)
    if error:
        return pda_redirect(selected_date, serial=serial,
                            err=f'已推送 {pushed} 张，其余失败：{error}')
    return pda_redirect(selected_date, serial=serial, msg=f'已推送 {len(pending)} 张 BOL 到 PDA。')


@app.route('/pda/delete/<int:bol_id>', methods=['POST'])
def pda_delete(bol_id):
    selected_date = request.form.get('date', '')
    bol = db.get_bol_file(bol_id)
    if bol:
        db.delete_bol_file(bol_id)
        try:
            os.remove(os.path.join(app.config['BOL_FOLDER'], bol['stored_name']))
        except OSError:
            pass
    return pda_redirect(selected_date, serial=request.form.get('serial', ''),
                        msg='已删除电脑上的这张 BOL（PDA 上已推送的文件不受影响）。')


@app.route('/bol/<filename>')
def bol_file(filename):
    from flask import send_from_directory
    return send_from_directory(app.config['BOL_FOLDER'], filename)


# ========== GOFO 操作：电脑端驱动 PDA 走到车/发车流程 ==========

def _gofo_tasks(operational_date):
    with db.get_db() as conn:
        rows = conn.execute(
            '''SELECT task_id, task_name, route_name, destination, truck, trailer,
                      vehicle_type, transport_status, scheduled_arrival, scheduled_departure,
                      matched_checkin_id
               FROM dms_tasks WHERE operational_date = ?
               ORDER BY scheduled_arrival, task_id''',
            (operational_date,)).fetchall()
    return [dict(r) for r in rows]


def _bol_path(bol_id):
    bol = db.get_bol_file(bol_id) if bol_id else None
    if bol:
        return os.path.join(app.config['BOL_FOLDER'], bol['stored_name'])
    return None


@app.route('/gofo')
def gofo_page():
    operational_date = db.get_operational_date()
    try:
        selected_date = datetime.fromisoformat(request.args.get('date', '')).date()
    except ValueError:
        selected_date = operational_date

    devices, device_error = [], ''
    if pda.find_adb():
        try:
            devices = gofo.find_gofo_devices()
        except Exception as exc:  # noqa
            device_error = str(exc)

    return render_template(
        'gofo.html',
        selected_date=selected_date,
        today=operational_date,
        tasks=_gofo_tasks(selected_date.isoformat()),
        bol_files=db.get_bol_files_by_date(selected_date.isoformat()),
        devices=devices,
        device_error=device_error,
        flows=[{'key': k, 'title': v['title']} for k, v in flows.FLOWS.items()],
        adb_path=pda.find_adb(),
        scrcpy_path=pda.find_scrcpy(),
    )


@app.route('/gofo/start', methods=['POST'])
def gofo_start():
    data = request.get_json(silent=True) or request.form
    serial = (data.get('serial') or '').strip()
    flow_name = (data.get('flow') or '').strip()
    task_id = (data.get('task_id') or '').strip()
    bol_id = data.get('bol_id')
    if not serial:
        return jsonify({'status': 'error', 'error': '请先选择要操作的 PDA。'}), 400
    if flow_name not in flows.FLOWS:
        return jsonify({'status': 'error', 'error': '请选择到车或发车。'}), 400

    task = None
    if task_id:
        with db.get_db() as conn:
            row = conn.execute('SELECT * FROM dms_tasks WHERE task_id = ?', (task_id,)).fetchone()
        task = dict(row) if row else None

    try:
        bol_id = int(bol_id) if bol_id else None
    except (TypeError, ValueError):
        bol_id = None
    try:
        run = gofo_session.start(serial, flow_name, task, _bol_path(bol_id))
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    return jsonify(gofo_session.advance(run.id))


@app.route('/gofo/advance', methods=['POST'])
def gofo_advance():
    data = request.get_json(silent=True) or request.form
    run_id = (data.get('run_id') or '').strip()
    seal = data.get('seal')
    if seal is not None:
        seal = str(seal).strip()
    confirm = bool(data.get('confirm'))
    if not gofo_session.get(run_id):
        return jsonify({'status': 'error', 'error': '操作已过期，请重新开始。'}), 404
    return jsonify(gofo_session.advance(run_id, seal=seal or None, confirm=confirm))


@app.route('/gofo/screen', methods=['POST'])
def gofo_screen():
    serial = (request.form.get('serial') or '').strip()
    try:
        device = pda.open_screen(serial)
    except pda.PdaError as exc:
        return redirect(url_for('gofo_page', err=str(exc)))
    return redirect(url_for('gofo_page', msg=f"已打开 {device['model']} 屏幕窗口"))


# ========== 静态文件：上传的图片 ==========

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    from flask import send_from_directory
    return send_from_directory(app.config['UPLOAD_FOLDER'], filename)


if __name__ == '__main__':
    app.run(host=config.HOST, port=config.PORT, debug=config.DEBUG)
