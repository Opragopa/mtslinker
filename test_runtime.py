import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from mtslinker.cli import main
from mtslinker.runtime import OPTIONS, RuntimeOptions, check_environment
from mtslinker.processor import _video_output_size


class RuntimeTests(unittest.TestCase):
    def test_limits(self):
        self.assertEqual(RuntimeOptions(low_resource=True).thread_count, 2)
        self.assertEqual(RuntimeOptions(low_resource=True, threads=1).thread_count, 1)
        with patch.object(OPTIONS, 'low_resource', True):
            c=SimpleNamespace(w=1920, h=1080, size=(1920,1080))
            self.assertEqual(_video_output_size([c]), (1280,720))
    def test_doctor_missing_tools(self):
        with patch('mtslinker.runtime.shutil.which', return_value=None):
            self.assertTrue(any('ffprobe' in e for e in check_environment()))
    def test_cli_doctor_without_url(self):
        with patch.object(sys, 'argv', ['mtslinker','--doctor']), patch('mtslinker.cli.check_environment',return_value=[]):
            self.assertEqual(main(),0)
    def test_cli_bad_url(self):
        with patch.object(sys, 'argv', ['mtslinker','https://invalid.test']), patch('mtslinker.cli.check_environment',return_value=[]):
            self.assertEqual(main(),2)
