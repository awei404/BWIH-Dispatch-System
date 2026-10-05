import io
import os
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

from openpyxl import Workbook, load_workbook


class DriverLicenseProfileTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()

        import config
        config.DATA_DIR = cls.temp_dir.name
        config.DATABASE_PATH = os.path.join(cls.temp_dir.name, 'test.db')

        import database
        import app as app_module

        cls.db = database
        cls.app_module = app_module
        cls.app_module.app.config.update(
            TESTING=True,
            UPLOAD_FOLDER=os.path.join(cls.temp_dir.name, 'uploads')
        )
        os.makedirs(cls.app_module.app.config['UPLOAD_FOLDER'], exist_ok=True)
        cls.client = cls.app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def setUp(self):
        with self.db.get_db() as conn:
            conn.execute('DELETE FROM dms_tasks')
            conn.execute('DELETE FROM dms_import_batches')
            conn.execute('DELETE FROM shared_data_events')
            conn.execute('DELETE FROM checkins')
            conn.execute('DELETE FROM drivers')

    @staticmethod
    def dms_workbook(rows):
        output = io.BytesIO()
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['DMS 任务明细'])
        sheet.append([
            '任务编码', '运输状态', '任务名称', '车牌号', '线路名称',
            '供应商名称', '车型名称', '挂箱号', '计划抵达时间',
            '实际抵达时间', '计划发车时间', '实际发车时间',
        ])
        for row in rows:
            sheet.append(row)
        workbook.save(output)
        output.seek(0)
        return output

    def test_new_suppliers_are_available_by_default(self):
        names = {carrier['name'] for carrier in self.db.get_carriers()}
        self.assertIn('Cargo Convoy Inc', names)
        self.assertIn('Freight Tec', names)

    def test_upload_saves_all_supplier_tasks_and_updates_without_duplicates(self):
        rows = [
            ['MT-CARGO-1', '已完成', 'BWI.H-IAD', 'C100', 'BWI.H-IAD',
             'CARGO CONVOY', '53 ft', 'T100', '18:00', '18:00', '20:00', '20:20'],
            ['MT-FREIGHT-1', '已完成', 'BWI.H-RIC', 'F200', 'BWI.H-RIC',
             'FreightTec', '26 ft', '', '19:00', '19:00', '21:00', '21:15'],
        ]
        response = self.client.post('/upload', data={
            'record_date': '2026-10-01',
            'file': (self.dms_workbook(rows), 'dms-tasks.xlsx'),
        }, content_type='multipart/form-data')

        self.assertEqual(response.status_code, 200)
        self.assertIn('新增 2 条，更新 0 条'.encode('utf-8'), response.data)
        with self.db.get_db() as conn:
            saved = conn.execute('''
                SELECT dt.task_id, c.name AS carrier_name
                FROM dms_tasks dt LEFT JOIN carriers c ON c.id = dt.carrier_id
                ORDER BY dt.task_id
            ''').fetchall()
        self.assertEqual(
            [(row['task_id'], row['carrier_name']) for row in saved],
            [('MT-CARGO-1', 'Cargo Convoy Inc'), ('MT-FREIGHT-1', 'Freight Tec')],
        )

        rows[0][-1] = '20:30'
        response = self.client.post('/upload', data={
            'record_date': '2026-10-01',
            'file': (self.dms_workbook(rows), 'dms-tasks-updated.xlsx'),
        }, content_type='multipart/form-data')
        self.assertIn('新增 0 条，更新 2 条'.encode('utf-8'), response.data)
        with self.db.get_db() as conn:
            task_count = conn.execute('SELECT COUNT(*) FROM dms_tasks').fetchone()[0]
            departure = conn.execute('''
                SELECT actual_departure FROM dms_tasks WHERE task_id = 'MT-CARGO-1'
            ''').fetchone()[0]
        self.assertEqual(task_count, 2)
        self.assertEqual(departure, '20:30')

    def test_analysis_export_contains_saved_data_without_private_fields(self):
        driver_id = self.db.create_driver(
            'Export Driver', phone='555-0100', license_photo='private-license.jpg'
        )
        checkin_id = self.db.create_checkin(
            driver_id, scheduled_time='18:00', arrival_time='18:00', route='IAD'
        )
        self.db.update_checkin(
            checkin_id, dms_task_id='MT-EXPORT-1', dms_match_confirmed=1,
            departure_time='19:00', score_given=100,
        )
        self.db.import_dms_tasks('2026-10-01', 'export.xlsx', [{
            'task_id': 'MT-EXPORT-1', 'task_name': 'BWI.H-IAD',
            'route_name': 'BWI.H-IAD', 'destination': 'IAD',
            'carrier': 'Cargo Convoy Inc', 'departure_time': '19:00',
        }])
        with self.db.get_db() as conn:
            matched_checkin_id = conn.execute('''
                SELECT matched_checkin_id FROM dms_tasks WHERE task_id = 'MT-EXPORT-1'
            ''').fetchone()[0]
        self.assertEqual(matched_checkin_id, checkin_id)

        response = self.client.get('/export/analysis.xlsx')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.mimetype,
            'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )
        workbook = load_workbook(io.BytesIO(response.data), read_only=True)
        self.assertEqual(
            workbook.sheetnames,
            ['说明', '供应商汇总', 'DMS任务', 'Check-in记录', '司机评分', '上传记录'],
        )
        all_text = '\n'.join(
            str(cell.value or '')
            for sheet in workbook.worksheets
            for row in sheet.iter_rows()
            for cell in row
        )
        self.assertIn('MT-EXPORT-1', all_text)
        self.assertIn('Cargo Convoy Inc', all_text)
        self.assertNotIn('555-0100', all_text)
        self.assertNotIn('private-license.jpg', all_text)

    def test_existing_driver_photo_is_reused_for_checkin_and_print(self):
        driver_id = self.db.create_driver('Profile Photo Driver', license_photo='stored-license.jpg')

        response = self.client.post('/checkin', data={
            'driver_id': str(driver_id),
            'scheduled_time': '18:00',
            'arrival_time': '17:45',
            'route': 'RIC',
        })

        self.assertEqual(response.status_code, 302)
        checkin_id = int(response.headers['Location'].rstrip('/').split('/')[-1])
        checkin = self.db.get_checkin(checkin_id)
        self.assertEqual(checkin['license_photo'], 'stored-license.jpg')
        self.assertEqual(checkin['effective_license_photo'], 'stored-license.jpg')

        print_page = self.client.get(f'/print/{checkin_id}')
        self.assertIn(b'/uploads/stored-license.jpg', print_page.data)

    def test_checkin_upload_updates_driver_profile(self):
        driver_id = self.db.create_driver('Photo Update Driver')

        response = self.client.post('/checkin', data={
            'driver_id': str(driver_id),
            'scheduled_time': '18:00',
            'arrival_time': '18:00',
            'route': 'DCA',
            'license_photo': (io.BytesIO(b'fake-image'), 'driver-license.jpg'),
        }, content_type='multipart/form-data')

        self.assertEqual(response.status_code, 302)
        driver = self.db.get_driver(driver_id)
        self.assertTrue(driver['license_photo'].endswith('_driver-license.jpg'))
        self.assertTrue(os.path.exists(os.path.join(
            self.app_module.app.config['UPLOAD_FOLDER'], driver['license_photo']
        )))

        checkin_id = int(response.headers['Location'].rstrip('/').split('/')[-1])
        self.assertEqual(self.db.get_checkin(checkin_id)['license_photo'], driver['license_photo'])

    def test_driver_form_accepts_profile_photo(self):
        response = self.client.get('/driver/new')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'enctype="multipart/form-data"', response.data)
        self.assertIn(b'name="license_photo"', response.data)

    def test_no_return_cargo_choice_is_saved_as_no(self):
        driver_id = self.db.create_driver('No Return Driver')
        response = self.client.post('/checkin', data={
            'driver_id': str(driver_id),
            'needs_return_cargo': '0',
            'scheduled_time': '18:00',
            'arrival_time': '18:00',
            'route': 'RIC',
        })

        checkin_id = int(response.headers['Location'].rstrip('/').split('/')[-1])
        self.assertEqual(self.db.get_checkin(checkin_id)['needs_return_cargo'], 0)
        self.assertIn('不需要回货'.encode('utf-8'), self.client.get(f'/print/{checkin_id}').data)

    def test_operational_day_changes_at_3am(self):
        self.assertEqual(
            self.db.get_operational_date(datetime(2026, 9, 10, 2, 59)),
            datetime(2026, 9, 9).date(),
        )
        self.assertEqual(
            self.db.get_operational_date(datetime(2026, 9, 10, 3, 0)),
            datetime(2026, 9, 10).date(),
        )

    def test_checkin_after_midnight_is_stored_on_previous_operational_day(self):
        driver_id = self.db.create_driver('After Midnight Driver')
        with patch.object(self.db, 'datetime') as mocked_datetime:
            mocked_datetime.now.return_value = datetime(2026, 9, 10, 1, 30)
            checkin_id = self.db.create_checkin(driver_id, arrival_time='01:30')

        self.assertEqual(self.db.get_checkin(checkin_id)['date'], '2026-09-09')

    def test_upload_page_allows_selecting_previous_date(self):
        response = self.client.get('/upload?date=2026-09-09')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'name="record_date" value="2026-09-09"', response.data)
        self.assertIn(b'/?date=2026-09-09', response.data)
        self.assertIn(b'/export/analysis.xlsx', response.data)

    def test_bundled_history_imports_once_and_uses_operational_dates(self):
        first = self.db.import_historical_seed()
        second = self.db.import_historical_seed()

        self.assertEqual(first['inserted'], 335)
        self.assertEqual(second['inserted'], 0)
        self.assertEqual(first['updates_applied'], 123)
        self.assertEqual(second['updates_applied'], 0)
        with self.db.get_db() as conn:
            total = conn.execute('SELECT COUNT(*) FROM checkins').fetchone()[0]
            after_midnight = conn.execute('''
                SELECT date, score_given FROM checkins
                WHERE dms_task_id = 'MT2026091000325'
            ''').fetchone()
            chat_record = conn.execute('''
                SELECT ch.date, ch.scheduled_time, ch.arrival_time, ch.late_minutes,
                       ch.wait_minutes,
                       ch.dms_task_id, ch.dms_match_confirmed, ch.score_given,
                       d.name, d.phone
                FROM checkins ch
                JOIN drivers d ON d.id = ch.driver_id
                WHERE ch.source_record_key = 'CHAT-20260910-IAD-1830-TEMEEKA-WILLIAMS'
            ''').fetchone()
        self.assertEqual(total, 337)
        self.assertEqual(after_midnight['date'], '2026-09-09')
        self.assertEqual(after_midnight['score_given'], 100.0)
        self.assertEqual(chat_record['date'], '2026-09-10')
        self.assertEqual(chat_record['scheduled_time'], '18:30')
        self.assertEqual(chat_record['arrival_time'], '18:30')
        self.assertEqual(chat_record['late_minutes'], 0)
        self.assertEqual(chat_record['dms_task_id'], 'MT2026091000737')
        self.assertEqual(chat_record['dms_match_confirmed'], 1)
        self.assertEqual(chat_record['wait_minutes'], 80)
        self.assertEqual(chat_record['score_given'], 100.0)
        self.assertEqual(chat_record['name'], 'Temeeka Williams')
        self.assertEqual(chat_record['phone'], '240-481-8722')

    def test_completed_history_without_arrival_is_backfilled_as_on_time(self):
        result = self.db.import_historical_seed()

        with self.db.get_db() as conn:
            devon = conn.execute('''
                SELECT ch.scheduled_time, ch.arrival_time, ch.departure_time,
                       ch.late_minutes, ch.wait_minutes, ch.score_given, ch.notes
                FROM checkins ch
                WHERE ch.dms_task_id = 'MT2026091200759'
            ''').fetchone()

        self.assertIn('arrival_times_backfilled', result)
        self.assertEqual(devon['scheduled_time'], '19:30')
        self.assertEqual(devon['arrival_time'], '19:30')
        self.assertEqual(devon['departure_time'], '21:56')
        self.assertEqual(devon['late_minutes'], 0)
        self.assertEqual(devon['wait_minutes'], 146)
        self.assertEqual(devon['score_given'], 75.0)
        self.assertIn('到达时间按约定时间回填', devon['notes'])

        with self.db.get_db() as conn:
            blank_completed = conn.execute('''
                SELECT COUNT(*) FROM checkins
                WHERE COALESCE(departure_time, '') <> ''
                  AND COALESCE(arrival_time, '') = ''
            ''').fetchone()[0]
        self.assertEqual(blank_completed, 0)

    def test_confirmed_return_failures_and_driver_correction_are_shared_once(self):
        self.db.import_historical_seed()

        # Simulate a computer where the DMS task was previously assigned to
        # the wrong driver before this shared correction arrives.
        wrong_driver_id = self.db.create_driver('Wrong DMS Driver')
        with self.db.get_db() as conn:
            conn.execute('''
                UPDATE checkins
                SET driver_id = ?, needs_return_cargo = 0,
                    return_cargo_status = '', score_given = 100
                WHERE dms_task_id = 'MT2026091200759'
            ''', (wrong_driver_id,))
            conn.execute('''
                DELETE FROM shared_data_events
                WHERE event_key = 'USERCONF-20260912-MT2026091200759-DEVON-RETURN-UNLOADING'
            ''')

        result = self.db.import_historical_seed()
        self.assertEqual(result['updates_applied'], 1)

        with self.db.get_db() as conn:
            javad = conn.execute('''
                SELECT ch.needs_return_cargo, ch.return_cargo_status, ch.score_given,
                       d.name AS driver
                FROM checkins ch JOIN drivers d ON d.id = ch.driver_id
                WHERE ch.dms_task_id = 'MT2026091100749'
            ''').fetchone()
            devon = conn.execute('''
                SELECT ch.id, ch.needs_return_cargo, ch.return_cargo_status,
                       ch.score_given, d.name AS driver
                FROM checkins ch JOIN drivers d ON d.id = ch.driver_id
                WHERE ch.dms_task_id = 'MT2026091200759'
            ''').fetchone()

        self.assertEqual(javad['driver'], 'Javad Owens')
        self.assertEqual(javad['needs_return_cargo'], 1)
        self.assertEqual(javad['return_cargo_status'], '未完成')
        self.assertEqual(javad['score_given'], 75.0)
        self.assertEqual(devon['driver'], 'Devon Walston')
        self.assertEqual(devon['needs_return_cargo'], 1)
        self.assertEqual(devon['return_cargo_status'], '未完成')
        self.assertEqual(devon['score_given'], 75.0)

        # Once imported, a later manual edit remains authoritative.
        with self.db.get_db() as conn:
            conn.execute(
                'UPDATE checkins SET score_given = 90 WHERE id = ?',
                (devon['id'],),
            )
        self.db.import_historical_seed()
        self.assertEqual(self.db.get_checkin(devon['id'])['score_given'], 90.0)

    def test_wait_time_recalculates_when_either_time_changes(self):
        driver_id = self.db.create_driver('Wait Time Driver')
        checkin_id = self.db.create_checkin(driver_id, arrival_time='23:30')

        self.db.update_checkin(checkin_id, departure_time='00:15')
        self.assertEqual(self.db.get_checkin(checkin_id)['wait_minutes'], 45)

        self.db.update_checkin(checkin_id, arrival_time='23:45')
        self.assertEqual(self.db.get_checkin(checkin_id)['wait_minutes'], 30)

        self.db.update_checkin(checkin_id, arrival_time='18:00', departure_time='17:57')
        self.assertIsNone(self.db.get_checkin(checkin_id)['wait_minutes'])

    def test_data_overview_shows_wait_time_summary(self):
        driver_id = self.db.create_driver('Average Wait Driver')
        first_id = self.db.create_checkin(driver_id, arrival_time='18:00')
        second_id = self.db.create_checkin(driver_id, arrival_time='18:00')
        self.db.update_checkin(first_id, departure_time='19:00')
        self.db.update_checkin(second_id, departure_time='20:00')

        response = self.client.get('/data')
        self.assertEqual(response.status_code, 200)
        self.assertIn('平均等待（分钟）'.encode('utf-8'), response.data)
        self.assertIn(b'90.0', response.data)
        self.assertIn('最长等待（分钟）'.encode('utf-8'), response.data)
        self.assertIn('平均等待 90.0 分钟'.encode('utf-8'), response.data)

    def test_chat_evidence_updates_scores_once_and_preserves_later_edits(self):
        self.db.import_historical_seed()
        with self.db.get_db() as conn:
            luke = conn.execute('''
                SELECT id, scheduled_time, arrival_time, late_minutes, score_given
                FROM checkins WHERE dms_task_id = 'MT2026082500699'
            ''').fetchone()
            kevin = conn.execute('''
                SELECT score_given, manual_deduction, manual_deduction_category
                FROM checkins WHERE dms_task_id = 'MT2026090100732'
            ''').fetchone()
            joseph = conn.execute('''
                SELECT ch.score_given, ch.manual_deduction, d.status
                FROM checkins ch JOIN drivers d ON d.id = ch.driver_id
                WHERE ch.source_record_key = 'MAPCHAT-20260826-JOSEPH-BEHAVIOR'
            ''').fetchone()

        self.assertEqual(luke['scheduled_time'], '18:30')
        self.assertEqual(luke['arrival_time'], '19:00')
        self.assertEqual(luke['late_minutes'], 30)
        self.assertEqual(luke['score_given'], 55.0)
        self.assertEqual(kevin['score_given'], 0.0)
        self.assertEqual(kevin['manual_deduction'], 100.0)
        self.assertEqual(kevin['manual_deduction_category'], '影响操作')
        self.assertEqual(joseph['score_given'], 0.0)
        self.assertEqual(joseph['status'], '限制')

        with self.db.get_db() as conn:
            conn.execute('''
                UPDATE checkins SET arrival_time = '18:30', late_minutes = 0, score_given = 100
                WHERE id = ?
            ''', (luke['id'],))
        result = self.db.import_historical_seed()
        edited = self.db.get_checkin(luke['id'])
        self.assertEqual(result['updates_applied'], 0)
        self.assertEqual(edited['arrival_time'], '18:30')
        self.assertEqual(edited['score_given'], 100.0)

    def test_bundled_history_does_not_overwrite_existing_task_result(self):
        self.db.import_historical_seed()
        with self.db.get_db() as conn:
            task = conn.execute('''
                SELECT id FROM checkins WHERE dms_task_id = 'MT2026081500668'
            ''').fetchone()
            conn.execute('''
                UPDATE checkins
                SET score_given = 0, route_ok = 0, manual_deduction = 20,
                    manual_deduction_category = '影响操作'
                WHERE id = ?
            ''', (task['id'],))

        self.db.import_historical_seed()
        checkin = self.db.get_checkin(task['id'])
        self.assertEqual(checkin['score_given'], 0)
        self.assertEqual(checkin['route_ok'], 0)
        self.assertEqual(checkin['manual_deduction'], 20)


if __name__ == '__main__':
    unittest.main()
