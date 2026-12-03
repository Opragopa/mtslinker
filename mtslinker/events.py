"""Optional machine-readable events for the local GUI subprocess."""
import json
import os
import threading

_lock = threading.Lock()


def emit(phase, percent):
    if os.environ.get('MTSLINKER_JSON_EVENTS') != '1':
        return
    with _lock:
        print('MTSLINKER_EVENT ' + json.dumps({'phase': phase, 'percent': max(0, min(100, percent))}), flush=True)
