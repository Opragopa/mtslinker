import argparse
import logging
import os
import re
from urllib.parse import urlsplit
from mtslinker.runtime import OPTIONS, check_environment, configure_console, apply_profile, system_report

def parse_arguments():
    parser = argparse.ArgumentParser(
        description='mtslinker - tool for downloading MTS Link webinars.'
    )
    parser.add_argument(
        'url',
        nargs='?',
        help=(
            'Webinar link in one of the following formats: '
            'https://my.mts-link.ru/12345678/987654321/record-new/123456789/record-file/1234567890 or '
            'https://my.mts-link.ru/12345678/987654321/record-new/123456789'
        )
    )
    parser.add_argument(
        '--session-id',
        default=os.environ.get('MTSLINKER_SESSION_ID'),
        help='[Optional] sessionId token for accessing private recordings.'
    )
    parser.add_argument(
        '--download-workers',
        type=int,
        default=None,
        help='Number of recording fragments to download concurrently (default: 8, or 2 with --low-resource).'
    )
    parser.add_argument(
        '--multitrack',
        action='store_true',
        help='Include separate audio tracks for the lecturer and other sources.'
    )
    parser.add_argument('--gui', action='store_true', help='Open the local browser interface.')
    parser.add_argument('--doctor', action='store_true', help='Check Python dependencies and FFmpeg, then exit.')
    parser.add_argument('--low-resource', action='store_true', help='Limit downloads to 2 connections by default, render to 720p, use 2 CPU threads.')
    parser.add_argument('--threads', type=int, default=0, help='CPU threads for rendering (default: up to 8, or 2 with --low-resource).')
    parser.add_argument('--profile', choices=('auto','low','balanced','normal'), default='auto', help='System profile (default: auto).')
    parser.add_argument('--output-dir', help='Directory for downloaded recordings.')
    return parser.parse_args()

def extract_ids_from_url(url: str):
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    if parsed.scheme != 'https' or not (host == 'mts-link.ru' or host.endswith('.mts-link.ru')):
        return None, None
    match = re.fullmatch(r'/(?:[^/]+/)*record-new/(\d+)(?:/record-file/(\d+))?/?', parsed.path)
    return match.groups() if match else (None, None)


def main():
    configure_console()
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        datefmt='%H:%M:%S',
    )

    args = parse_arguments()

    if args.gui:
        from mtslinker.gui import main as gui_main
        return gui_main([])

    if args.threads < 0:
        logging.error('--threads must be zero (automatic) or positive.')
        return 2
    errors = check_environment()
    if errors:
        for error in errors:
            logging.error('%s', error)
        return 1
    report = system_report()
    logging.info('System: %s %s, %s CPU, RAM %s GiB; recommended profile: %s', report['os'], report['arch'], report['cpu'], report['ram_gib'], report['recommended'])
    if args.doctor:
        logging.info('Environment OK: Python dependencies, ffmpeg and ffprobe are available.')
        return 0
    if not args.url:
        logging.error('A record-new URL is required. Use --help for examples.')
        return 2
    selected, default_workers = apply_profile('low' if args.low_resource else args.profile, args.threads)
    workers = args.download_workers if args.download_workers is not None else default_workers
    logging.info('Profile: %s; download connections: %d; CPU threads: %d', selected, workers, OPTIONS.thread_count)
    ids = extract_ids_from_url(args.url)
    if not ids[0] or workers < 1:
        logging.error('Expected an MTS Link record-new URL and positive --download-workers.')
        return 2

    event_sessions, record_id = ids

    logging.info(f'Starting download: event_sessions={event_sessions}, record_id={record_id}')
    try:
        if args.output_dir:
            os.makedirs(args.output_dir, exist_ok=True)
            os.chdir(args.output_dir)
        from mtslinker.webinar import fetch_webinar_data
        if fetch_webinar_data(
            event_sessions=event_sessions,
            record_id=record_id,
            session_id=args.session_id,
            download_workers=workers,
            include_multitrack=args.multitrack,
        ):
            logging.info('Download completed.')
            return 0
        return 1
    except KeyboardInterrupt:
        logging.warning('Interrupted. Completed download ranges will be reused on the next run.')
        return 130
    except Exception as error:
        logging.getLogger(__name__).debug('Download failed', exc_info=True)
        logging.error('%s: %s. See recording.log if it was created.', type(error).__name__, error)
        return 1

if __name__ == '__main__':
    raise SystemExit(main())
