import json
from pathlib import Path
import threading
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from unittest.mock import patch

from mtslinker.gui import make_server, Job
from mtslinker.runtime import choose_profile, apply_profile, OPTIONS


class SystemProfileTests(unittest.TestCase):
    def test_selects_conservative_settings(self):
        self.assertEqual(choose_profile(2, 32*1024**3),'low')
        self.assertEqual(choose_profile(8, 4*1024**3),'low')
        self.assertEqual(choose_profile(4, 16*1024**3),'balanced')
        self.assertEqual(choose_profile(16, None),'balanced')
        self.assertEqual(choose_profile(8, 16*1024**3),'normal')
    def test_manual_profile_overrides_auto(self):
        with patch.object(OPTIONS,'threads',0), patch.object(OPTIONS,'low_resource',False):
            mode,workers=apply_profile('low',1)
            self.assertEqual((mode,workers,OPTIONS.thread_count),('low',2,1))


class GUITests(unittest.TestCase):
    def setUp(self):
        with patch('mtslinker.gui.check_environment',return_value=[]):
            self.server,self.job,self.token=make_server()
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.url=f'http://127.0.0.1:{self.server.server_port}'
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
    def test_status_requires_secret(self):
        with self.assertRaises(HTTPError) as error:urlopen(self.url+'/status')
        self.assertEqual(error.exception.code,403)
        error.exception.close()
        with urlopen(Request(self.url+'/status',headers={'X-MTSLinker-Token':self.token})) as r:
            data=json.load(r)
        self.assertFalse(data['active']); self.assertIn('recommended',data['system'])
    def test_invalid_start_is_rejected(self):
        req=Request(self.url+'/start',data=json.dumps({'url':'invalid'}).encode(),headers={'X-MTSLinker-Token':self.token})
        with self.assertRaises(HTTPError) as error:urlopen(req)
        self.assertEqual(error.exception.code,400)
        error.exception.close()
        self.assertFalse(self.job.active)
    def test_page_and_folder_picker(self):
        with urlopen(self.url) as r:self.assertIn(b'MTSLinker',r.read())
        req=Request(self.url+'/folders',headers={'X-MTSLinker-Token':self.token})
        # Default Downloads is not guaranteed to exist on a CI runner.
        self.job.output=str(Path.home())
        with urlopen(req) as r:self.assertIn('children',json.load(r))


class JobTests(unittest.TestCase):
    def test_child_events_and_secret_redaction(self):
        job=Job()
        real_popen=subprocess.Popen
        def child(command, **kwargs):
            self.assertNotIn('private-session', command)
            script="import os; print('MTSLINKER_EVENT {\"phase\": \"download\", \"percent\": 50}'); print(os.environ['MTSLINKER_SESSION_ID'])"
            return real_popen([sys.executable,'-u','-c',script],**kwargs)
        with tempfile.TemporaryDirectory() as d:
            with patch('mtslinker.gui.check_environment',return_value=[]), patch('mtslinker.gui.subprocess.Popen',side_effect=child):
                job.start({'url':'https://my.mts-link.ru/record-new/123','output':d,'session':'private-session'})
            deadline=time.monotonic()+10
            while job.active and time.monotonic()<deadline: time.sleep(0.01)
            try:
                state=job.snapshot()
                self.assertEqual(state['result'],'success')
                self.assertEqual(state['percent'],100)
                self.assertNotIn('private-session','\n'.join(state['logs']))
                self.assertIn('***',state['logs'])
            finally:job.stop()
