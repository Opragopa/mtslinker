"""Lightweight clip metadata for ffmpeg-only low-resource rendering."""
import copy
import json
import subprocess
from dataclasses import dataclass
from types import SimpleNamespace


@dataclass
class MediaSource:
    filename: str
    duration: float
    start: float = 0
    size: tuple = (0, 0)
    audio: object = None
    reader: object = None

    @property
    def w(self): return self.size[0]
    @property
    def h(self): return self.size[1]
    @property
    def end(self): return self.start + self.duration
    def with_start(self, start):
        result = copy.copy(self); result.start = start; return result
    def with_fps(self, fps): return copy.copy(self)
    def subclipped(self, start, end):
        result = copy.copy(self)
        result.duration = end - start
        result._mts_source_offset = getattr(self, '_mts_source_offset', 0) + start
        return result
    def close(self): pass


def probe_source(path):
    result = subprocess.run(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                             '-of', 'json', path], capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=30, check=True)
    data = json.loads(result.stdout)
    streams = data.get('streams', [])
    video = next((s for s in streams if s['codec_type'] == 'video'), None)
    audio = next((s for s in streams if s['codec_type'] == 'audio'), None)
    duration = float(data['format']['duration'])
    if not video and not audio:
        raise ValueError(f'No playable streams: {path}')
    sound = MediaSource(path, float(audio.get('duration', duration))) if audio else None
    if not video:
        return sound
    width, height = video['width'], video['height']
    rotation = next((s.get('rotation', 0) for s in video.get('side_data_list', []) if 'rotation' in s), 0)
    if abs(int(rotation)) % 180 == 90:
        width, height = height, width
    reader = SimpleNamespace(infos={'video_bitrate': float(video.get('bit_rate', 0)) / 1000})
    return MediaSource(path, float(video.get('duration', duration)), size=(width, height),
                       audio=sound, reader=reader)
