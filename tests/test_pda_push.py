import io
import os
import sys
import tempfile
import textwrap
import unittest


FAKE_ADB = textwrap.dedent('''\
    #!/bin/sh
    echo "$@" >> "$(dirname "$0")/calls.log"
    if [ "$4" = "ls" ]; then
        echo "BOL_old_task.jpg"
        exit 0
    fi
    if [ "$1" = "devices" ]; then
        echo "List of devices attached"
        echo "PDA123 device usb:1-1 product:ct40 model:CT40 device:ct40"
        exit 0
    fi
    exit 0
''')


@unittest.skipIf(sys.platform == 'win32', 'fake adb is a shell script')
class PdaPushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()

        import config
        config.DATA_DIR = cls.temp_dir.name
        config.DATABASE_PATH = os.path.join(cls.temp_dir.name, 'pda.db')

        import database
        import app as app_module
        import pda

        database.init_db()
        cls.db = database
        cls.pda = pda
        cls.app_module = app_module
        bol_folder = os.path.join(cls.temp_dir.name, 'bol')
        os.makedirs(bol_folder, exist_ok=True)
        app_module.app.config.update(TESTING=True, BOL_FOLDER=bol_folder)
        cls.client = app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def setUp(self):
        self.adb_dir = os.path.join(self.temp_dir.name, 'platform-tools')
        os.makedirs(self.adb_dir, exist_ok=True)
        adb_path = os.path.join(self.adb_dir, 'adb')
        with open(adb_path, 'w') as handle:
            handle.write(FAKE_ADB)
        os.chmod(adb_path, 0o755)
        self.log_path = os.path.join(self.adb_dir, 'calls.log')
        if os.path.exists(self.log_path):
            os.remove(self.log_path)
        with self.db.get_db() as conn:
            conn.execute('DELETE FROM bol_files')
            conn.execute('DELETE FROM checkins')
            conn.execute('DELETE FROM drivers')

    def calls(self):
        with open(self.log_path) as handle:
            return handle.read().splitlines()

    def test_lists_connected_pda(self):
        devices = self.pda.list_devices()
        self.assertEqual(devices, [{
            'serial': 'PDA123', 'state': 'device', 'ready': True,
            'state_text': '已连接', 'model': 'CT40',
        }])
        page = self.client.get('/pda').get_data(as_text=True)
        self.assertIn('CT40', page)

    def test_upload_links_task_and_pushes_to_pda(self):
        driver_id = self.db.create_driver('John Smith')
        checkin_id = self.db.create_checkin(driver_id, truck='ABC123', route='IAD')
        self.db.update_checkin(checkin_id, dms_task_id='MT0001', date='2026-12-17')

        response = self.client.post('/pda/upload', data={
            'date': '2026-12-17',
            'checkin_id': str(checkin_id),
            'push_now': '1',
            'bol_files': [(io.BytesIO(b'jpg-bytes'), 'bol photo.jpg')],
        }, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 302)

        bols = self.db.get_bol_files_by_date('2026-12-17')
        self.assertEqual(len(bols), 1)
        bol = bols[0]
        self.assertEqual(bol['remote_name'], f"BOL_20261217_MT0001_John_Smith_{bol['id']}.jpg")
        self.assertEqual(bol['pushed_device'], 'CT40')
        self.assertIsNotNone(bol['pushed_at'])

        remote = f"/sdcard/Pictures/BOL/{bol['remote_name']}"
        push_calls = [c for c in self.calls() if ' push ' in f' {c} ']
        self.assertEqual(len(push_calls), 1)
        self.assertTrue(push_calls[0].startswith('-s PDA123 push '))
        self.assertTrue(push_calls[0].endswith(remote))
        self.assertTrue(any('MEDIA_SCANNER_SCAN_FILE' in c and remote in c for c in self.calls()))

        # PDA 上上一个任务的 BOL 必须在推送前删除，避免选错。
        calls = self.calls()
        rm_index = next(i for i, c in enumerate(calls)
                        if ' rm -f ' in f' {c} ' and 'BOL_old_task.jpg' in c)
        push_index = next(i for i, c in enumerate(calls) if ' push ' in f' {c} ')
        self.assertLess(rm_index, push_index)

    def test_push_reports_missing_device(self):
        with open(os.path.join(self.adb_dir, 'adb'), 'w') as handle:
            handle.write('#!/bin/sh\necho "List of devices attached"\n')
        bol_id = self.db.create_bol_file('2026-12-17', 'a.jpg', 'missing.jpg', 'BOL_a.jpg')
        with open(os.path.join(self.app_module.app.config['BOL_FOLDER'], 'missing.jpg'), 'wb') as handle:
            handle.write(b'x')
        self.client.post(f'/pda/push/{bol_id}', data={'date': '2026-12-17'})
        bol = self.db.get_bol_file(bol_id)
        self.assertIsNone(bol['pushed_at'])
        self.assertIn('没有检测到 PDA', bol['last_error'])

    def write_fake_scrcpy(self, body):
        scrcpy_dir = os.path.join(self.temp_dir.name, 'scrcpy')
        os.makedirs(scrcpy_dir, exist_ok=True)
        path = os.path.join(scrcpy_dir, 'scrcpy')
        with open(path, 'w') as handle:
            handle.write('#!/bin/sh\n' + body)
        os.chmod(path, 0o755)
        with open(os.path.join(scrcpy_dir, 'scrcpy-server'), 'w') as handle:
            handle.write('server')
        self.addCleanup(os.remove, path)
        return scrcpy_dir

    def test_opens_pda_screen_with_same_adb(self):
        scrcpy_dir = self.write_fake_scrcpy(
            'echo "$@" > "$(dirname "$0")/args.log"\n'
            'echo "$ADB|$SCRCPY_SERVER_PATH" > "$(dirname "$0")/env.log"\n'
            'sleep 5\n')
        self.pda.SCRCPY_STARTUP_SECONDS = 0.5
        page = self.client.get('/pda').get_data(as_text=True)
        self.assertIn('在电脑上操作 PDA', page)

        response = self.client.post('/pda/screen', data={'date': '2026-12-17', 'serial': 'PDA123'})
        self.assertIn('msg=', response.headers['Location'])
        with open(os.path.join(scrcpy_dir, 'args.log')) as handle:
            args = handle.read().split()
        self.assertEqual(args[:2], ['-s', 'PDA123'])
        self.assertIn('/sdcard/Pictures/BOL/', args)
        with open(os.path.join(scrcpy_dir, 'env.log')) as handle:
            adb, server = handle.read().strip().split('|')
        self.assertEqual(adb, os.path.join(self.adb_dir, 'adb'))
        self.assertEqual(server, os.path.join(scrcpy_dir, 'scrcpy-server'))

    def test_pda_screen_reports_startup_error(self):
        self.write_fake_scrcpy('echo "ERROR: Device disconnected"\nexit 1\n')
        self.pda.SCRCPY_STARTUP_SECONDS = 3
        response = self.client.post('/pda/screen', data={'date': '2026-12-17'})
        self.assertIn('err=', response.headers['Location'])
        from urllib.parse import unquote_plus as unquote
        self.assertIn('Device disconnected', unquote(response.headers['Location']))

    def test_rejects_unsupported_file(self):
        response = self.client.post('/pda/upload', data={
            'date': '2026-12-17',
            'bol_files': [(io.BytesIO(b'x'), 'notes.txt')],
        }, content_type='multipart/form-data')
        self.assertIn('err=', response.headers['Location'])
        self.assertEqual(self.db.get_bol_files_by_date('2026-12-17'), [])


if __name__ == '__main__':
    unittest.main()
