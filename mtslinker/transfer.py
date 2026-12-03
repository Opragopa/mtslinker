"""Validated HTTP transfers with bounded connections and resumable ranges."""
import hashlib
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import httpx

TIMEOUT = httpx.Timeout(30.0, connect=15.0)
RANGE_THRESHOLD = 16 * 1024 * 1024
RANGE_SIZE = 4 * 1024 * 1024
RANGE_WORKERS = 4
RETRIES = 4


class RangeUnsupported(Exception):
    pass


def atomic_json(path, value):
    with open(path + '.tmp', 'w', encoding='utf-8') as f:
        json.dump(value, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + '.tmp', path)


def read_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def digest(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def resource_path(url, directory):
    # Full URL identity avoids collisions between hosts, paths and signed URLs.
    return os.path.join(directory, hashlib.sha256(url.encode()).hexdigest() + '.mp4')


class Transfers:
    def __init__(self, connections=8):
        self.connections = connections
        self.lock = threading.Lock()
        self.hosts = {}
        self.client = httpx.Client(timeout=TIMEOUT, follow_redirects=True,
                                   headers={'Accept-Encoding': 'identity'},
                                   limits=httpx.Limits(max_connections=connections,
                                                      max_keepalive_connections=connections))

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.client.close()

    @contextmanager
    def slot(self, url):
        host = urlsplit(url).netloc
        with self.lock:
            semaphore = self.hosts.setdefault(host, threading.BoundedSemaphore(self.connections))
        with semaphore:
            yield

    @staticmethod
    def delay(error, attempt):
        response = getattr(error, 'response', None)
        value = response.headers.get('Retry-After', '') if response is not None else ''
        try:
            seconds = float(value)
        except ValueError:
            try:
                seconds = parsedate_to_datetime(value).timestamp() - time.time()
            except (ValueError, TypeError, OverflowError):
                seconds = 2 ** attempt
        time.sleep(max(0, min(seconds, 30)))

    def probe(self, url):
        for attempt in range(RETRIES):
            try:
                with self.slot(url), self.client.stream('GET', url, headers={'Range': 'bytes=0-0'}) as r:
                    r.raise_for_status()
                    match = re.fullmatch(r'bytes 0-0/(\d+)', r.headers.get('Content-Range', ''))
                    ranged = r.status_code == 206 and match is not None
                    if r.status_code == 206 and not ranged:
                        return {'size': 0, 'validator': None, 'validator_header': 'ETag', 'ranged': False}
                    size = int(match[1]) if ranged else int(r.headers.get('Content-Length') or 0)
                    etag = r.headers.get('ETag')
                    validator = etag if etag and not etag.startswith('W/') else r.headers.get('Last-Modified')
                    return {'size': size, 'validator': validator,
                            'validator_header': 'ETag' if validator == etag else 'Last-Modified',
                            'ranged': ranged}
            except httpx.HTTPError as error:
                if isinstance(error, httpx.HTTPStatusError) and error.response.status_code not in (408, 429, 500, 502, 503, 504):
                    raise
                if attempt == RETRIES - 1:
                    raise
                self.delay(error, attempt)

    def fetch(self, url, path, progress=None):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        meta_path = path + '.json'
        remote = self.probe(url)
        previous = read_json(meta_path)
        identity = {**remote, 'url': url}
        if (remote['validator'] and previous and previous.get('remote') == identity and os.path.isfile(path)
                and os.path.getsize(path) == previous.get('size')
                and digest(path) == previous.get('sha256')):
            if progress:
                progress(previous['size'], previous['size'])
            return path
        state_dir = path + '.parts'
        os.makedirs(state_dir, exist_ok=True)
        state_path = os.path.join(state_dir, 'state.json')
        old = read_json(state_path)
        # Never resume across changed/unknown validators.
        if old != identity or not remote['validator']:
            for name in os.listdir(state_dir):
                os.remove(os.path.join(state_dir, name))
        atomic_json(state_path, identity)
        if progress and remote['size']:
            progress(remote['size'], 0)
        received = 0
        progress_lock = threading.Lock()
        def advance(count):
            nonlocal received
            with progress_lock:
                received += count
                if progress:
                    progress(0, count)
        part = path + '.part'
        try:
            if remote['ranged'] and remote['validator'] and remote['size'] >= RANGE_THRESHOLD:
                ranges = [(a, min(a + RANGE_SIZE, remote['size']) - 1)
                          for a in range(0, remote['size'], RANGE_SIZE)]
                with ThreadPoolExecutor(max_workers=min(RANGE_WORKERS, self.connections)) as pool:
                    pieces = list(pool.map(lambda bounds: self.range_piece(url, state_dir, remote, *bounds, advance=advance), ranges))
                with open(part, 'wb') as out:
                    for piece in pieces:
                        with open(piece, 'rb') as src:
                            for block in iter(lambda: src.read(1024 * 1024), b''):
                                out.write(block)
                    out.flush()
                    os.fsync(out.fileno())
            else:
                self.whole(url, part, remote, advance)
        except RangeUnsupported:
            advance(-received)
            # A server may advertise ranges and then ignore/reject them.
            # Re-probe its current version and restart a sequential transfer.
            remote = self.probe(url)
            identity = {**remote, 'url': url}
            self.whole(url, part, remote, advance)
        size = os.path.getsize(part)
        if remote['size'] and size != remote['size']:
            raise IOError('Downloaded file size does not match server metadata')
        checksum = digest(part)
        os.replace(part, path)
        atomic_json(meta_path, {'remote': identity, 'size': size, 'sha256': checksum})
        shutil.rmtree(state_dir)
        if progress and not remote['size']:
            progress(size, 0)
        return path

    def range_piece(self, url, directory, remote, start, end, advance):
        reported = 0
        path = os.path.join(directory, f'{start}-{end}')
        for attempt in range(RETRIES):
            offset = os.path.getsize(path) if os.path.exists(path) else 0
            advance(offset - reported)
            reported = offset
            if offset == end - start + 1:
                return path
            if offset > end - start + 1:
                os.remove(path)
                offset = 0
                advance(-reported)
                reported = 0
            try:
                headers = {'Range': f'bytes={start + offset}-{end}', 'If-Range': remote['validator']}
                with self.slot(url), self.client.stream('GET', url, headers=headers) as r:
                    expected = f'bytes {start + offset}-{end}/{remote["size"]}'
                    if r.status_code in (200, 416):
                        raise RangeUnsupported('Server ignored range or resource changed')
                    r.raise_for_status()
                    if r.status_code != 206 or r.headers.get('Content-Range') != expected:
                        raise RangeUnsupported('Server returned an unexpected Content-Range')
                    validator = r.headers.get(remote['validator_header'])
                    if validator and validator != remote['validator']:
                        raise RangeUnsupported('Resource changed during range transfer')
                    with open(path, 'ab') as out:
                        for block in r.iter_bytes(256 * 1024):
                            if out.tell() + len(block) > end - start + 1:
                                raise RangeUnsupported('Range response exceeded requested size')
                            out.write(block)
                            advance(len(block))
                            reported += len(block)
                        out.flush()
                        os.fsync(out.fileno())
                if os.path.getsize(path) != end - start + 1:
                    raise httpx.ReadError('Truncated range response')
                return path
            except httpx.HTTPError as error:
                if isinstance(error, httpx.HTTPStatusError) and error.response.status_code not in (408,429,500,502,503,504):
                    raise
                if attempt == RETRIES - 1:
                    raise
                self.delay(error, attempt)

    def whole(self, url, path, remote, advance):
        reported = 0
        for attempt in range(RETRIES):
            try:
                advance(-reported)
                reported = 0
                with self.slot(url), self.client.stream('GET', url) as r:
                    r.raise_for_status()
                    if r.status_code != 200:
                        raise IOError('Expected a complete HTTP 200 response')
                    if remote['validator']:
                        actual = r.headers.get(remote['validator_header'])
                        if actual and actual != remote['validator']:
                            raise IOError('Resource changed; restart download')
                    with open(path, 'wb') as out:
                        for block in r.iter_bytes(256 * 1024):
                            out.write(block)
                            advance(len(block))
                            reported += len(block)
                        out.flush()
                        os.fsync(out.fileno())
                if remote['size'] and os.path.getsize(path) != remote['size']:
                    raise httpx.ReadError('Truncated file response')
                return
            except httpx.HTTPError as error:
                if isinstance(error, httpx.HTTPStatusError) and error.response.status_code not in (408,429,500,502,503,504):
                    raise
                if attempt == RETRIES - 1:
                    raise
                self.delay(error, attempt)
