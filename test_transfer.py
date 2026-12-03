import hashlib
import io
from contextlib import redirect_stderr
import os
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from mtslinker.transfer import Transfers, resource_path, atomic_json
from mtslinker.downloader import download_video_chunks
from mtslinker.cli import extract_ids_from_url

DATA = bytes(range(256)) * 1024


class Handler(BaseHTTPRequestHandler):
    calls = []
    mode = 'range'
    etag = '"v1"'
    def log_message(self, *args):
        pass
    def do_GET(self):
        cls = type(self)
        header = self.headers.get('Range')
        if cls.mode == 'whole':
            header = None
        cls.calls.append((self.path, header))
        if cls.mode == 'retry' and len(cls.calls) == 1:
            self.send_response(503); self.send_header('Content-Length', '0')
            self.send_header('Retry-After', '0'); self.end_headers(); return
        if header and cls.mode != 'whole':
            a,b = map(int, header.removeprefix('bytes=').split('-'))
            if cls.mode == 'ignore' and b > 0:
                header = None
            else:
                body = DATA[a:b+1]
                self.send_response(206)
                self.send_header('Content-Range', f'bytes {a}-{b}/{len(DATA)}' if cls.mode != 'bad' or b == 0 else 'bytes 1-2/3')
        if not header:
            body=DATA; self.send_response(200)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('ETag', cls.etag)
        self.end_headers()
        if cls.mode == 'drop' and header and header != 'bytes=0-0' and not cls.dropped:
            cls.dropped = True
            self.wfile.write(body[:len(body)//2]); self.wfile.flush()
            self.connection.shutdown(socket.SHUT_RDWR); self.connection.close()
            return
        try: self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError): pass


class TransferTests(unittest.TestCase):
    def setUp(self):
        Handler.calls=[]; Handler.mode='range'; Handler.etag='"v1"'; Handler.dropped=False
        self.server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True); self.thread.start()
        self.temp=tempfile.TemporaryDirectory()
        self.url=f'http://127.0.0.1:{self.server.server_port}/file.mp4'
        self.patches=[patch('mtslinker.transfer.RANGE_THRESHOLD',1024), patch('mtslinker.transfer.RANGE_SIZE',65536)]
        for p in self.patches:p.start()
    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join()
        self.temp.cleanup()
        for p in self.patches:p.stop()
    def fetch(self):
        path=resource_path(self.url,self.temp.name)
        changes=[]
        with Transfers(3) as t:t.fetch(self.url,path,lambda total,done:changes.append((total,done)))
        self.assertEqual(sum(done for _,done in changes),len(DATA))
        with open(path,'rb') as f:self.assertEqual(f.read(),DATA)
        return path
    def test_ranges_and_verified_cache(self):
        path=self.fetch()
        self.assertTrue(any(h=='bytes=65536-131071' for _,h in Handler.calls))
        Handler.calls=[]; self.fetch()
        self.assertEqual(len(Handler.calls),1)  # probe only
        with open(path,'wb') as f:f.write(b'broken')
        self.fetch()
    def test_ignored_ranges_fallback(self):
        Handler.mode='ignore'; self.fetch()
        self.assertTrue(any(h is None for _,h in Handler.calls))
    def test_bad_content_range_fallback(self):
        Handler.mode='bad'; self.fetch()
    def test_dropped_range_recovers(self):
        Handler.mode='drop'
        with patch.object(Transfers, 'delay'):
            self.fetch()
        self.assertTrue(Handler.dropped)
    def test_no_ranges(self):
        Handler.mode='whole'; self.fetch()
    def test_retry_503(self):
        Handler.mode='retry'; self.fetch()
    def test_resume_piece_and_changed_etag(self):
        path=resource_path(self.url,self.temp.name); directory=path+'.parts'
        os.makedirs(directory)
        with Transfers(3) as t:
            remote=t.probe(self.url)
        atomic_json(os.path.join(directory,'state.json'),{**remote,'url':self.url})
        with open(os.path.join(directory,'0-65535'),'wb') as f:f.write(DATA[:1000])
        self.fetch()
        self.assertTrue(any(h=='bytes=1000-65535' for _,h in Handler.calls))
        Handler.etag='"v2"'; Handler.calls=[]
        self.fetch(); self.assertGreater(len(Handler.calls),1)
    def test_duplicate_urls_and_basename_collision(self):
        with redirect_stderr(io.StringIO()):
            paths=download_video_chunks([self.url,self.url,self.url+'?other=1'],self.temp.name,max_workers=3)
        self.assertEqual(paths[0],paths[1]); self.assertNotEqual(paths[0],paths[2])
        for path in paths:
            with open(path,'rb') as f:self.assertEqual(f.read(),DATA)


class URLTests(unittest.TestCase):
    def test_record_urls(self):
        self.assertEqual(extract_ids_from_url('https://spbpu.mts-link.ru/j/SPbPU/123/record-new/456/record-file/789?x=1'),('456','789'))
        self.assertEqual(extract_ids_from_url('https://evil-mts-link.ru/record-new/456'),(None,None))
        self.assertEqual(extract_ids_from_url('https://my.mts-link.ru/stream-new/456'),(None,None))

if __name__ == '__main__':unittest.main()
