import argparse
import logging
import re
from urllib.parse import urlsplit
from mtslinker.webinar import fetch_webinar_data

def parse_arguments():
    parser = argparse.ArgumentParser(
        description='mtslinker - tool for downloading MTS Link webinars.'
    )
    parser.add_argument(
        'url',
        help=(
            'Webinar link in one of the following formats: '
            'https://my.mts-link.ru/12345678/987654321/record-new/123456789/record-file/1234567890 or '
            'https://my.mts-link.ru/12345678/987654321/record-new/123456789'
        )
    )
    parser.add_argument(
        '--session-id',
        help='[Optional] sessionId token for accessing private recordings.'
    )
    parser.add_argument(
        '--download-workers',
        type=int,
        default=8,
        help='Number of recording fragments to download concurrently (default: 8).'
    )
    parser.add_argument(
        '--multitrack',
        action='store_true',
        help='Include separate audio tracks for the lecturer and other sources.'
    )
    return parser.parse_args()

def extract_ids_from_url(url: str):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not (host == 'mts-link.ru' or host.endswith('.mts-link.ru')):
        return None, None
    match = re.fullmatch(r'/(?:[^/]+/)*record-new/(\d+)(?:/record-file/(\d+))?/?', parsed.path)
    return match.groups() if match else (None, None)


def main():
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        datefmt='%H:%M:%S',
    )

    args = parse_arguments()

    ids = extract_ids_from_url(args.url)
    if not ids[0] or args.download_workers < 1:
        logging.error('Expected an MTS Link record-new URL and positive --download-workers.')
        return 2

    event_sessions, record_id = ids

    logging.info(f'Starting download: event_sessions={event_sessions}, record_id={record_id}')
    if fetch_webinar_data(
    event_sessions=event_sessions,
        record_id=record_id,
        session_id=args.session_id,
        download_workers=args.download_workers,
        include_multitrack=args.multitrack,
    ):
        logging.info('Download completed.')
        return 0
    return 1

if __name__ == '__main__':
    raise SystemExit(main())
