"""Exercise the real installer with tiny local archives, without downloading models."""
import io
from pathlib import Path
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import prepare_speech as setup


class SpeechSetupTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        paths = patch.multiple(setup, ROOT=self.root, CACHE=self.root/'cache', TARGET=self.root/'speech')
        paths.start()
        self.addCleanup(paths.stop)

    def tar(self, name, files):
        path = self.root / name
        with tarfile.open(path, 'w:bz2') as archive:
            for filename in files:
                info = tarfile.TarInfo(filename)
                info.size = 4
                archive.addfile(info, io.BytesIO(b'data'))
        return path

    def test_platforms_share_model_and_pin_native_executables(self):
        win = setup.artifacts('Windows','AMD64')
        arm = setup.artifacts('Darwin','arm64')
        intel = setup.artifacts('Darwin','x86_64')
        self.assertEqual(arm[1:], win[1:4])
        self.assertEqual(intel[1:], arm[1:])
        self.assertIn('osx-arm64', arm[0][0])
        self.assertIn('osx-x64', intel[0][0])
        self.assertIn('win-x64', win[0][0])
        self.assertIn('ffmpeg', win[-1][0])
        with self.assertRaises(SystemExit):
            setup.artifacts('Linux','x86_64')

    def test_mac_and_windows_installs(self):
        model = self.tar('model.tar.bz2',['data/model.int8.onnx','data/tokens.txt'])
        mac = self.tar('mac.tar.bz2',['pkg/bin/other','pkg/bin/sherpa-onnx-offline'])
        win = self.tar('win.tar.bz2',['pkg/bin/sherpa-onnx-offline.exe','pkg/bin/onnxruntime.dll'])
        ffmpeg = self.root/'ffmpeg.zip'
        with ZipFile(ffmpeg,'w') as archive:
            archive.writestr('pkg/bin/ffmpeg.exe',b'data')
        license_file = self.root/'license'
        license_file.write_text('license')
        with patch.object(setup, 'download', side_effect=[mac,model,license_file,license_file,
                                                         win,model,license_file,license_file,ffmpeg]), \
                patch.object(setup.shutil, 'which', return_value='ffmpeg'):
            setup.prepare('Darwin','arm64')
            self.assertFalse((setup.TARGET/'other').exists())
            if setup.os.name != 'nt':
                self.assertTrue((setup.TARGET/'sherpa-onnx-offline').stat().st_mode & 0o111)
            setup.prepare('Windows','x64')
            for name in ['ffmpeg.exe','sherpa-onnx-offline.exe','onnxruntime.dll','model.int8.onnx','tokens.txt']:
                self.assertEqual((setup.TARGET/name).read_bytes(),b'data')

    def test_bad_download_never_replaces_installed_files(self):
        setup.TARGET.mkdir()
        previous = setup.TARGET/'tokens.txt'
        previous.write_text('keep')
        with patch.object(setup,'urlopen',return_value=io.BytesIO(b'incomplete')):
            with self.assertRaisesRegex(ValueError,'Checksum mismatch'):
                setup.prepare('Windows','x64')
        self.assertEqual(previous.read_text(),'keep')
        self.assertFalse(list(setup.CACHE.iterdir()))
