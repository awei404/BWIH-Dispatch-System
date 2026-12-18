import io
import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
import zipfile


# 假的 adb：画面内容来自 screen.txt，测试里改这个文件就等于 PDA 换了一页。
FAKE_ADB = textwrap.dedent('''\
    #!/bin/sh
    DIR="$(dirname "$0")"
    echo "$@" >> "$DIR/calls.log"
    case "$*" in
      "devices -l")
        echo "List of devices attached"
        echo "PDA123 device usb:1-1 product:D360 model:AUTOID_Q9 device:D360"
        [ -f "$DIR/wireless" ] && echo "192.168.1.23:5555 device product:D360 model:AUTOID_Q9 device:D360"
        exit 0 ;;
      *dumpsys*)
        echo "  topResumedActivity=ActivityRecord{1 u0 $(cat "$DIR/package.txt")/com.zongteng.parcelhub.ui.$(cat "$DIR/activity.txt") t1}"
        exit 0 ;;
      *"uiautomator dump"*)
        printf '<?xml version="1.0" encoding="UTF-8"?><hierarchy rotation="0">'
        cat "$DIR/screen.txt"
        printf '</hierarchy>UI hierchary dumped to: /dev/tty'
        exit 0 ;;
      *screencap*)
        printf '\\211PNG fake'
        exit 0 ;;
      *"addr show wlan0"*)
        echo "    inet 192.168.1.23/24 brd 192.168.1.255 scope global wlan0"
        exit 0 ;;
      *tcpip*)
        touch "$DIR/wireless"
        exit 0 ;;
      "connect 192.168.1.23:5555")
        echo "connected to 192.168.1.23:5555"
        exit 0 ;;
      connect*)
        echo "cannot connect to $2: Connection refused"
        exit 1 ;;
    esac
    exit 0
''')

HOME = '<node class="android.widget.TextView" resource-id="com.zongteng.gofo:id/tvHomeName" text="集包" clickable="false" bounds="[0,0][1,1]"/>'
PACK = ('<node class="android.widget.EditText" resource-id="com.zongteng.gofo:id/etNo" text="" hint="请扫描单号" bounds="[0,0][9,9]"/>'
        '<node class="android.widget.Button" resource-id="com.zongteng.gofo:id/btnOk" text="确认" clickable="true" bounds="[0,10][9,19]"/>')


@unittest.skipIf(sys.platform == 'win32', 'fake adb is a shell script')
class PdaRecorderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        import config
        config.DATA_DIR = cls.temp_dir.name
        config.DATABASE_PATH = os.path.join(cls.temp_dir.name, 'rec.db')
        import database
        import app as app_module
        import pda
        import pda_recorder
        database.init_db()
        cls.pda = pda
        cls.rec = pda_recorder
        app_module.app.config.update(TESTING=True)
        cls.client = app_module.app.test_client()

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def setUp(self):
        self.adb_dir = os.path.join(self.temp_dir.name, 'platform-tools')
        os.makedirs(self.adb_dir, exist_ok=True)
        path = os.path.join(self.adb_dir, 'adb')
        with open(path, 'w') as handle:
            handle.write(FAKE_ADB)
        os.chmod(path, 0o755)
        for name in ('calls.log', 'wireless'):
            if os.path.exists(os.path.join(self.adb_dir, name)):
                os.remove(os.path.join(self.adb_dir, name))
        self.set_screen('com.zongteng.gofo', 'MainActivity', HOME)
        self.rec.INTERVAL_SECONDS = 0.05

    def tearDown(self):
        self.rec.stop()

    def set_screen(self, package, activity, xml):
        for name, value in (('package.txt', package), ('activity.txt', activity), ('screen.txt', xml)):
            with open(os.path.join(self.adb_dir, name), 'w') as handle:
                handle.write(value)

    def wait_for(self, screens, timeout=5):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.rec.status()['screens'] >= screens:
                return
            time.sleep(0.05)
        self.fail(f"only {self.rec.status()['screens']} screens recorded: {self.rec.status()}")

    def test_records_each_new_screen_once(self):
        response = self.client.post('/pda/record/start', data={'date': '2026-12-18'})
        self.assertIn('msg=', response.headers['Location'])
        self.wait_for(1)
        time.sleep(0.3)  # 同一画面不重复记
        self.assertEqual(self.rec.status()['screens'], 1)

        self.set_screen('com.zongteng.gofo', 'transport.ArriveActivity', PACK)
        self.wait_for(2)
        # 切到别的 App 不记
        self.set_screen('com.android.settings', 'Settings', HOME)
        time.sleep(0.3)
        self.assertEqual(self.rec.status()['screens'], 2)
        self.assertIn('不在 GOFO', self.rec.status()['status'])

        self.client.post('/pda/record/stop', data={'date': '2026-12-18'})
        self.assertFalse(self.rec.status()['running'])

        name = self.rec.list_recordings()[0]['name']
        folder = self.rec.recording_path(name)
        with open(os.path.join(folder, 'index.jsonl'), encoding='utf-8') as handle:
            entries = [json.loads(line) for line in handle]
        self.assertEqual([e['n'] for e in entries], [1, 2])
        self.assertTrue(entries[1]['activity'].endswith('ArriveActivity'))
        self.assertEqual(entries[1]['inputs'][0]['hint'], '请扫描单号')
        self.assertEqual(entries[1]['clickables'][0]['label'], '确认')
        self.assertTrue(os.path.isfile(os.path.join(folder, entries[1]['png'])))

        # 不会对 PDA 做任何点击或输入
        with open(os.path.join(self.adb_dir, 'calls.log')) as handle:
            calls = handle.read()
        self.assertNotIn('input', calls)

        page = self.client.get('/pda').get_data(as_text=True)
        self.assertIn('2 个画面', page)
        download = self.client.get(f'/pda/record/{name}.zip')
        self.assertEqual(download.status_code, 200)
        names = zipfile.ZipFile(io.BytesIO(download.data)).namelist()
        self.assertIn(f'pda_recording_{name}/index.jsonl', names)

    def test_rejects_bad_recording_names(self):
        self.assertEqual(self.client.get('/pda/record/..%2F..%2Fetc.zip').status_code, 404)
        self.assertIsNone(self.rec.recording_path('../x'))

    def test_switch_to_wireless(self):
        page = self.client.get('/pda').get_data(as_text=True)
        self.assertIn('切换到无线连接', page)
        response = self.client.post('/pda/wireless', data={'date': '2026-12-18', 'serial': 'PDA123'})
        self.assertIn('msg=', response.headers['Location'])
        with open(os.path.join(self.adb_dir, 'calls.log')) as handle:
            calls = handle.read().splitlines()
        self.assertIn('-s PDA123 tcpip 5555', calls)
        self.assertIn('connect 192.168.1.23:5555', calls)

    def test_manual_reconnect_reports_failure(self):
        response = self.client.post('/pda/wireless', data={'date': '2026-12-18', 'address': '10.0.0.9'})
        self.assertIn('err=', response.headers['Location'])
        response = self.client.post('/pda/wireless', data={'date': '2026-12-18', 'address': 'rm -rf'})
        self.assertIn('err=', response.headers['Location'])


if __name__ == '__main__':
    unittest.main()
