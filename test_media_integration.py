"""Short real ffmpeg exports: audio presence, fallback tracks and stderr pressure."""
import json
import os
import shutil
import subprocess
import tempfile
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from mtslinker.runtime import OPTIONS
from mtslinker.processor import process_video_clips, compile_final_video, compile_final_video_ffmpeg, close_media_clip


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'ffmpeg required')
class MediaIntegrationTests(unittest.TestCase):
    def test_embedded_audio_and_fallback_multitrack(self):
        with tempfile.TemporaryDirectory() as d:
            av=os.path.join(d,'av.mp4')
            subprocess.run(['ffmpeg','-y','-loglevel','error','-f','lavfi','-i','color=red:s=64x64:r=25',
                            '-f','lavfi','-i','sine=frequency=440:sample_rate=44100','-t','0.4',
                            '-c:v','libx264','-c:a','aac',av],check=True)
            data={'duration':0.4,'eventLogs':[{'relativeTime':0,'data':{'url':'https://example.test/av.mp4',
                    'stream':{'conference':{'id':1}}}}]}
            with patch('mtslinker.processor.download_video_chunks',return_value=[av]):
                duration,v,a=process_video_clips(d,data)
            try:
                self.assertEqual(len(a),1)
                out=os.path.join(d,'out.mp4')
                with patch('mtslinker.processor._select_video_encoder',return_value=('libx264',['-preset','ultrafast'])):
                    compile_final_video_ffmpeg(duration,v,a,out,True)
                self.assert_tracks(out)
                fallback=os.path.join(d,'fallback.mp4')
                with patch('mtslinker.processor.compile_final_video_ffmpeg',side_effect=ValueError('forced fallback')):
                    compile_final_video(duration,v,a,fallback,None,True)
                self.assert_tracks(fallback)
            finally:
                for clip in v+a:close_media_clip(clip)
    def test_low_resource_without_moviepy_decoders(self):
        with tempfile.TemporaryDirectory() as d:
            av=os.path.join(d,'лекция.mp4')
            subprocess.run(['ffmpeg','-y','-loglevel','error','-f','lavfi','-i','color=blue:s=64x64:r=25',
                            '-f','lavfi','-i','sine=frequency=440:sample_rate=44100','-t','0.4',
                            '-c:v','libx264','-c:a','aac',av], check=True)
            data={'duration':0.4,'eventLogs':[{'relativeTime':0,'data':{'url':'https://example.test/av.mp4'}}]}
            with patch.object(OPTIONS, 'low_resource', True), \
                 patch('mtslinker.processor.VideoFileClip', side_effect=AssertionError('Decoder must not open')), \
                 patch('mtslinker.processor.download_video_chunks',return_value=[av]):
                duration,v,a=process_video_clips(d,data)
                out=os.path.join(d,'итог.mp4')
                compile_final_video_ffmpeg(duration,v,a,out,True,software=True)
                self.assert_tracks(out)

    def test_large_stderr_does_not_block_render(self):
        clip = SimpleNamespace(w=64, h=64, size=(64,64), duration=0.1, start=0,
                               filename='unused.mp4')
        real_popen = subprocess.Popen
        def fake_encoder(*args, **kwargs):
            return real_popen([sys.executable, '-c',
                "import sys; sys.stderr.write('x'*200000); sys.stderr.flush(); print('progress=end')"], **kwargs)
        with patch('mtslinker.processor._select_video_encoder', return_value=('libx264', [])), \
             patch('mtslinker.processor.subprocess.Popen', side_effect=fake_encoder):
            compile_final_video_ffmpeg(0.1, [clip], [], 'unused.mp4')

    def assert_tracks(self,path):
        r=subprocess.run(['ffprobe','-v','error','-show_streams','-of','json',path],capture_output=True,text=True,encoding="utf-8",errors="strict",check=True)
        streams=json.loads(r.stdout)['streams']
        self.assertEqual(sum(s['codec_type']=='audio' for s in streams),2)
        self.assertEqual(sum(s['codec_type']=='video' for s in streams),1)
        pcm=subprocess.run(['ffmpeg','-v','error','-i',path,'-map','0:a:0','-f','s16le','-'],capture_output=True,check=True).stdout
        self.assertTrue(any(pcm), 'exported audio must not be silent')

if __name__ == '__main__':unittest.main()
