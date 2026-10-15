"""Local recorder regression tests with fake cameras/codecs; no Pi or models."""
from contextlib import redirect_stderr, redirect_stdout
import inspect
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import struct
import sys
import tempfile
import threading
import types
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'pi_recorder/main.py'


def load_source(text):
    module = types.ModuleType('phase2c_recorder_test')
    module.__file__ = str(SOURCE)
    exec(compile(text, str(SOURCE), 'exec'), module.__dict__)
    return module


class Frame:
    shape = (480, 640, 3)
    def __init__(self):
        self.pixels = ['captured pixels']


class Capture:
    def __init__(self):
        self.frame = Frame()
        self.reads = 0
        self.released = False
    def read(self):
        self.reads += 1
        if self.reads != 1:
            raise AssertionError('A paired frame must use exactly one camera read')
        return True, self.frame
    def release(self):
        self.released = True


class Preview:
    def __init__(self, stop):
        self.stop = stop
        self.closed = False
        self.images = []
    def update(self, data):
        self.images.append(data)
        self.stop.set()
    def close(self):
        self.closed = True
        self.stop.set()


class FakeCV2:
    FONT_HERSHEY_SIMPLEX = 0
    IMWRITE_JPEG_QUALITY = 1
    def __init__(self, fail_open=None, fail_write=None, fail_constructor=None):
        self.writers = []
        self.fail_open = fail_open
        self.fail_write = fail_write
        self.fail_constructor = fail_constructor
        self.dnn = types.SimpleNamespace(readNetFromCaffe=lambda *args: object())
    def VideoWriter_fourcc(self, *letters):
        return ''.join(letters)
    def VideoWriter(self, path, codec, fps, size):
        role = 'raw' if path.endswith('_raw.avi') else 'annotated'
        if role == self.fail_constructor:
            raise RuntimeError('codec constructor failed')
        parent = self
        class Writer:
            released = False
            def __init__(self):
                self.frames = []
                self.settings = (codec, fps, size)
                self.role = role
            def isOpened(self):
                return role != parent.fail_open
            def write(self, frame):
                if role == parent.fail_write:
                    raise RuntimeError('mock write failure')
                self.frames.append(list(frame.pixels))
            def release(self):
                self.released = True
        writer = Writer()
        self.writers.append(writer)
        return writer
    def putText(self, frame, *args):
        frame.pixels.append('overlay text')
    def imencode(self, extension, frame, options):
        data = json.dumps(frame.pixels).encode()
        return True, types.SimpleNamespace(tobytes=lambda: data)


class RawVideoTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='raw-video-test-', dir=ROOT / 'outputs')
        self.directory = Path(self.temp.name).resolve()
        if not self.directory.is_relative_to((ROOT / 'outputs').resolve()):
            raise RuntimeError('Test cleanup path escaped outputs')
        self.addCleanup(self.temp.cleanup)
        self.module = load_source(SOURCE.read_text(encoding='utf-8'))

    def args(self, module=None, raw=False, video=True):
        module = module or self.module
        flags = ['main.py', '--no-lidar', '--no-tfmini', '--no-imu']
        if video:
            flags.append('--save-video')
        if raw:
            flags.append('--save-raw-video')
        with mock.patch.object(sys, 'argv', flags):
            return module.cli()

    def scenario(self, *, module=None, raw=False, video=True, worker=False, main=False, **failures):
        module = module or self.module
        folder = self.directory / str(len(list(self.directory.iterdir())))
        folder.mkdir()
        # Tiny fake files satisfy existence checks; no actual weights are read.
        for filename in ('deploy.prototxt', 'mobilenet_iter_73000.caffemodel'):
            (folder / filename).write_bytes(b'unit-test stub, not a model')
        args = self.args(module, raw=raw, video=video)
        stop = threading.Event()
        preview = Preview(stop)
        cap = Capture()
        cv2 = FakeCV2(**failures)
        sensors = module.SensorState({'camera'})
        counts = {'video_attempted_frames': 0, 'raw_video_attempted_frames': 0}
        stamp = {'ts_utc': '2026-10-15T12:00:01.500+00:00', 'elapsed_s': 1.5}
        def detector(cv2, net, frame, *args):
            frame.pixels.append('detector boxes')
            return [{'class': 'person', 'confidence': .9, 'box_xyxy_px': [1,2,3,4]}]
        annotated = folder / 'fixture_annotated.avi' if video else None
        options = {}
        if 'raw_video_path' in inspect.signature(module.camera_loop).parameters:
            options = dict(raw_video_path=folder/'fixture_raw.avi' if raw else None, video_counts=counts)
        class InlineThread:
            def __init__(self, target, args=(), kwargs=None, **ignored):
                self.target, self.args, self.kwargs = target, args, kwargs or {}
            def start(self):
                self.target(*self.args, **self.kwargs)
            def is_alive(self):
                return False
            def join(self, timeout=None):
                pass
        server = types.SimpleNamespace(serve_forever=lambda:None, shutdown=lambda:None, server_close=lambda:None)
        with mock.patch.dict(sys.modules, {'cv2':cv2}), \
             mock.patch.object(module, 'HERE', folder), \
             mock.patch.object(module, 'open_camera', return_value=cap), \
             mock.patch.object(module, 'detect_people', side_effect=detector), \
             mock.patch.object(module, 'stamp', return_value=stamp) as stamping, \
             redirect_stdout(io.StringIO()):
            if main:
                with mock.patch.object(module, 'cli', return_value=args), \
                     mock.patch.object(module.threading, 'Thread', InlineThread), \
                     mock.patch.object(module.threading, 'Event', return_value=stop), \
                     mock.patch.object(module, 'FrameStore', return_value=preview), \
                     mock.patch.object(module, 'ThreadingHTTPServer', return_value=server), \
                     mock.patch.object(module.signal, 'signal'):
                    code = module.main()
            elif worker:
                module.worker('camera', module.camera_loop, args, sensors, stop,
                              folder/'camera.jsonl', 0, preview, annotated, **options)
                code = None
            else:
                module.camera_loop(args,sensors,preview,annotated,stop,folder/'camera.jsonl',0,**options)
                code = None
            stamp_calls = stamping.call_count
        camera_files = list(folder.glob('*camera.jsonl'))
        logs = [json.loads(line) for line in camera_files[0].read_text().splitlines()]
        manifests = list(folder.glob('*_run_info.json'))
        return types.SimpleNamespace(cv2=cv2,cap=cap,preview=preview,counts=counts,logs=logs,
                                     sensors=sensors,stamp_calls=stamp_calls,code=code,
                                     manifest=json.loads(manifests[0].read_text()) if manifests else None)

    def test_raw_is_written_before_detector_and_text_from_same_capture(self):
        r = self.scenario(raw=True)
        writers = {w.role:w for w in r.cv2.writers}
        self.assertEqual(writers['raw'].frames, [['captured pixels']])
        self.assertEqual(writers['annotated'].frames, [['captured pixels','detector boxes']+['overlay text']*3])
        self.assertEqual(r.cap.reads, 1)
        self.assertEqual(r.stamp_calls, 1)
        self.assertEqual(r.logs[0]['frame_index'], 1)
        self.assertEqual(r.logs[0]['elapsed_s'], 1.5)
        self.assertEqual(r.logs[0]['ts_utc'], '2026-10-15T12:00:01.500+00:00')
        self.assertEqual(r.counts, {'video_attempted_frames':1,'raw_video_attempted_frames':1})
        self.assertTrue(all(w.released for w in writers.values()) and r.cap.released and r.preview.closed)

    def test_default_output_matches_verified_prechange_recorder(self):
        old = subprocess.check_output(['git','-C',str(ROOT),'show','6ebc6f18bbd6faf0f373422b3a7cdaf81cd15bab:pi_recorder/main.py']).decode()
        previous = self.scenario(module=load_source(old))
        current = self.scenario()
        self.assertEqual(current.logs, previous.logs)
        self.assertEqual(current.preview.images, previous.preview.images)
        self.assertEqual(current.cv2.writers[0].frames,previous.cv2.writers[0].frames)
        self.assertEqual(current.cv2.writers[0].settings,previous.cv2.writers[0].settings)
        self.assertEqual(len(current.cv2.writers),1)

    def test_default_without_video_keeps_preview_and_log(self):
        r = self.scenario(video=False)
        self.assertEqual(r.cv2.writers, [])
        self.assertEqual(len(r.logs),1)
        self.assertEqual(len(r.preview.images),1)
        self.assertEqual(r.counts['raw_video_attempted_frames'],0)

    def test_raw_startup_failure_reports_role_and_no_write_attempt(self):
        r = self.scenario(raw=True,worker=True,fail_open='raw')
        self.assertIn('Cannot start raw video writer:',r.sensors.snapshot()['camera']['error'])
        self.assertEqual(r.logs,[])
        self.assertEqual(r.counts['raw_video_attempted_frames'],0)
        self.assertTrue(r.cv2.writers[0].released and r.cap.released and r.preview.closed)

    def test_annotated_startup_failure_releases_both_without_raw_write(self):
        r = self.scenario(raw=True,worker=True,fail_open='annotated')
        self.assertIn('Cannot start annotated video writer:',r.sensors.snapshot()['camera']['error'])
        self.assertEqual(r.counts['raw_video_attempted_frames'],0)
        self.assertTrue(all(w.released and not w.frames for w in r.cv2.writers))

    def test_constructor_error_reports_output_settings(self):
        r = self.scenario(raw=True,worker=True,fail_constructor='raw')
        message=r.sensors.snapshot()['camera']['error']
        self.assertIn('MJPG, 5 FPS, 640x480',message)
        self.assertIn('codec constructor failed',message)

    def test_write_failure_is_still_an_attempt(self):
        r = self.scenario(raw=True,worker=True,fail_write='raw')
        self.assertEqual(r.counts['raw_video_attempted_frames'],1)
        self.assertEqual(r.counts['video_attempted_frames'],0)
        self.assertEqual(r.sensors.snapshot()['camera']['status'],'error')

    def test_manifest_counts_and_original_video_key_for_raw_mode(self):
        r = self.scenario(raw=True,main=True)
        self.assertEqual(r.code,0)
        self.assertTrue(r.manifest['raw_video'].endswith('_raw.avi'))
        self.assertTrue(r.manifest['video'].endswith('_annotated.avi'))
        self.assertEqual(r.manifest['raw_video_attempted_frames'],1)
        self.assertEqual(r.manifest['video_attempted_frames'],1)
        self.assertEqual(r.manifest['final_status']['camera']['status'],'ok')

    def test_manifest_raw_off_and_failure_counts(self):
        off=self.scenario(main=True)
        self.assertIsNone(off.manifest['raw_video'])
        self.assertEqual(off.manifest['raw_video_attempted_frames'],0)
        self.assertEqual(off.manifest['video_attempted_frames'],1)
        failed=self.scenario(raw=True,main=True,fail_open='raw')
        self.assertEqual(failed.code,1)
        self.assertEqual(failed.manifest['raw_video_attempted_frames'],0)
        self.assertIn('Cannot start raw video writer:',failed.manifest['final_status']['camera']['error'])

    def test_cli_rejects_raw_without_annotated_or_camera(self):
        with redirect_stderr(io.StringIO()):
            for flags in [['main.py','--save-raw-video'],['main.py','--save-video','--save-raw-video','--no-camera']]:
                with self.subTest(flags=flags),mock.patch.object(sys,'argv',flags),self.assertRaises(SystemExit) as error:
                    self.module.cli()
                self.assertEqual(error.exception.code,2)


class LauncherTests(unittest.TestCase):
    def test_bash_syntax_and_legacy_and_opt_in_arguments(self):
        git_bash=Path('C:/Program Files/Git/bin/bash.exe')
        bash=str(git_bash) if git_bash.is_file() else shutil.which('bash')
        if not bash:
            self.skipTest('No local Bash; syntax check remains pending')
        script=str(ROOT/'pi_recorder/record.sh')
        subprocess.run([bash,'-n',script],check=True,capture_output=True)
        env=dict(os.environ,BIKE_PYTHON='/nonexistent-phase2c-test-interpreter')
        for args in [[],['60'],['60','--save-raw-video']]:
            result=subprocess.run([bash,script,*args],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertIn('Missing Python environment',result.stderr)
        for args in [['-1'],['60','--unknown'],['60',''],['60','--save-raw-video','extra']]:
            result=subprocess.run([bash,script,*args],env=env,capture_output=True,text=True)
            self.assertEqual(result.returncode,2,result.stderr)
            self.assertIn('Usage:',result.stderr)


class BenchCheckerTests(unittest.TestCase):
    def test_paired_decode_counts_invalid_ranges_and_hash_failure(self):
        if importlib.util.find_spec('PIL') is None:
            self.skipTest('Pillow unavailable; no decoder is installed by tests')
        from PIL import Image
        from datetime import datetime, timezone
        import hashlib
        spec=importlib.util.spec_from_file_location('raw_bench_checker',ROOT/'scripts/Inspect-RawVideoBench.py')
        checker=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(checker)
        with tempfile.TemporaryDirectory(prefix='raw-bench-unit-',dir=ROOT/'data') as tmp:
            folder=Path(tmp).resolve()
            self.assertTrue(folder.is_relative_to((ROOT/'data').resolve()))
            run_id='20000101_000000_'+datetime.now(timezone.utc).strftime('%f')
            run=folder/run_id
            run.mkdir()
            output=ROOT/'outputs/raw_video_bench'/run_id/'comparison.json'
            self.assertFalse(output.parent.exists())
            self.assertTrue(output.resolve().is_relative_to((ROOT/'outputs').resolve()))
            def cleanup_report():
                output.unlink(missing_ok=True)
                if output.parent.exists():
                    for preview in output.parent.glob('frame_*.png'):
                        preview.unlink()
                    output.parent.rmdir()
            self.addCleanup(cleanup_report)
            def chunk(kind,payload):
                return kind+struct.pack('<I',len(payload))+payload+(b'\0' if len(payload)%2 else b'')
            jpeg=io.BytesIO()
            Image.new('RGB',(16,12),(30,60,90)).save(jpeg,format='JPEG')
            payload=jpeg.getvalue()
            avih=struct.pack('<14I',200000,0,0,0,2,0,1,0,16,12,0,0,0,0)
            strh=bytearray(56)
            strh[:8]=b'vidsMJPG'
            struct.pack_into('<4I',strh,20,1,5,0,2)
            strf=struct.pack('<IiiHH4sIiiII',40,16,12,1,24,b'MJPG',len(payload),0,0,0,0)
            hdrl=chunk(b'LIST',b'hdrl'+chunk(b'avih',avih)+chunk(b'LIST',b'strl'+chunk(b'strh',strh)+chunk(b'strf',strf)))
            avi=chunk(b'RIFF',b'AVI '+hdrl+chunk(b'LIST',b'movi'+chunk(b'00dc',payload)*2))
            manifest=dict(settings={'save_raw_video':True,'save_video':True},files={},
                          video=run_id+'_annotated.avi',raw_video=run_id+'_raw.avi',
                          video_attempted_frames=2,raw_video_attempted_frames=2,
                          started_utc='2026-10-15T00:00:00+00:00',ended_utc='2026-10-15T00:00:01+00:00',final_status={})
            for role in ('camera','rplidar','tfmini','mpu6050'):
                rows=[]
                for i,t in enumerate([.1,.3],1):
                    stamp=f'2026-10-15T00:00:00.{int(t*1000):03d}+00:00'
                    row={'ts_utc':stamp,'elapsed_s':t}
                    row.update({'camera':dict(frame_index=i,width_px=16,height_px=12,detections=[]),
                                'rplidar':dict(point_count=1,point_fields=['quality','angle_deg','distance_mm'],points=[[15,0,1000]],closest_m_360=1),
                                'tfmini':dict(distance_cm_raw=100 if i==1 else 65535,strength=200,valid=i==1,distance_m=1 if i==1 else None),
                                'mpu6050':dict(accel_g=[0,0,1],gyro_dps=[0,0,0],chip_temperature_c=40)}[role])
                    rows.append(row)
                name=run_id+'_'+role+'.jsonl'
                (run/name).write_text(''.join(json.dumps(r)+'\n' for r in rows),encoding='utf-8')
                manifest['files'][role]=name
                manifest['final_status'][role]=dict(status='ok',error=None,last_utc=rows[-1]['ts_utc'])
            for key in ('video','raw_video'):
                (run/manifest[key]).write_bytes(avi)
            info=run/(run_id+'_run_info.json')
            info.write_text(json.dumps(manifest),encoding='utf-8')
            hashes=folder/'pi_sha256.txt'
            hashes.write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+p.name+'\n' for p in run.iterdir()),encoding='utf-8')
            with redirect_stdout(io.StringIO()):
                self.assertEqual(checker.inspect_run(run,hashes),0)
            report=json.loads(output.read_text())
            self.assertEqual(report['videos']['raw']['jpeg_decoded'],2)
            self.assertEqual(report['streams']['tfmini']['valid_counts']['False'],1)
            self.assertIn('Pending',report['visual_review'])
            self.assertFalse(report['bench_checks_passed_except_visual_review'])
            self.assertEqual(len(report['preview_frames']['raw']),2)
            (run/manifest['raw_video']).write_bytes(b'corrupt')
            with self.assertRaisesRegex(ValueError,'hash mismatch'):
                checker.inspect_run(run,hashes)


if __name__=='__main__':
    unittest.main()
