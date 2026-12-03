import logging
import os
import re

LOGS_ROOT = 'logs'
LOG_FILENAME = 'mtslinker.log'
LOG_FILEPATH = os.path.join(LOGS_ROOT, LOG_FILENAME)


def initialize_logger():
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    if not root_logger.handlers:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(logging.Formatter(
            '%(asctime)s [%(levelname)s] %(message)s', datefmt='%H:%M:%S'
        ))
        root_logger.addHandler(console_handler)
    logging.getLogger('httpx').setLevel(logging.WARNING)
    logging.getLogger('httpcore').setLevel(logging.WARNING)


def create_directory_if_not_exists(directory: str) -> str:
    directory = directory.rstrip(' .')[:120] or 'recording'
    if re.fullmatch(r'(?i)(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', directory):
        directory = '_' + directory
    os.makedirs(directory, exist_ok=True)
    return directory
