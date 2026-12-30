"""Replay local video detections without inventing missing safety inputs.

Help and --dry-run use only the Python standard library. Actual replay requires
the existing analysis/requirements.txt environment and a local YOLO .pt file.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
NAMES = ('person', 'bicycle', 'car', 'motorcycle', 'bus', 'truck')
SCORER_IDS = (0, 1, 2, 3, 5, 7)
SCORER_NAMES = ('Pedestrian', 'Bicycle', 'Car', 'Motorcycle', 'Bus', 'Truck')
MISSING_INPUTS = (
    'calibrated per-object metric position_3d in the camera frame',
    'time-aligned per-object metric velocity (the current graph reads obj.velocity)',
    'measured ego_speed_mps and validated timing',
    'measured camera intrinsics and camera-to-range-sensor extrinsics, or validated metric depth',
)


def sha256(path):
    value = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def safety_unavailable():
    """An empty detection list is not evidence that a scene is safe."""
    return {'status': 'unavailable', 'safety_score': None, 'risk_label': None,
            'missing_inputs': list(MISSING_INPUTS),
            'reason': '2D detections do not satisfy the existing metric scene-graph scorer contract.'}


def class_mapping(names):
    """Return source-ID -> (dataset-ID, scorer-ID, scorer-name)."""
    if isinstance(names, dict):
        if set(names) != set(range(len(names))):
            raise ValueError('Checkpoint class names must have contiguous integer IDs from zero.')
        names = [names[i] for i in range(len(names))]
    if tuple(names) == NAMES:
        source_ids = range(6)
    elif len(names) == 80 and all(names[i] == name for i, name in zip(SCORER_IDS, NAMES)):
        source_ids = SCORER_IDS
    else:
        raise ValueError('Checkpoint names must match the expected six-class order or standard COCO-80 IDs; '
                         f'got {list(names)!r}. Re-export/retrain with verified class metadata.')
    return {source: (dataset, SCORER_IDS[dataset], SCORER_NAMES[dataset])
            for dataset, source in enumerate(source_ids)}


def detection_record(source_id, bbox, confidence, mapping):
    if source_id not in mapping:
        return None
    bbox = [float(x) for x in bbox]
    confidence = float(confidence)
    if (len(bbox) != 4 or not all(math.isfinite(x) for x in bbox)
            or not math.isfinite(confidence) or not 0 <= confidence <= 1
            or bbox[0] < 0 or bbox[1] < 0 or bbox[2] <= bbox[0] or bbox[3] <= bbox[1]):
        raise ValueError('Model returned an invalid box or confidence.')
    dataset_id, scorer_id, name = mapping[source_id]
    return {'bbox': bbox, 'confidence': confidence, 'class_id': scorer_id,
            'class_name': name, 'dataset_class_id': dataset_id,
            'source_class_id': source_id, 'source_class_name': NAMES[dataset_id]}


def to_perception_detection(record):
    """Optional runtime adapter for the unchanged analysis ByteTracker input.

    This does not add metric state and is deliberately not passed to the scorer.
    The analysis modules use flat imports, so their directory must be importable.
    """
    analysis_dir = str(ROOT / 'analysis')
    if analysis_dir not in sys.path:
        sys.path.insert(0, analysis_dir)
    import numpy as np
    from perception import Detection
    return Detection(bbox=np.asarray(record['bbox'], dtype=float),
                     confidence=record['confidence'], class_id=record['class_id'],
                     class_name=record['class_name'])


def local_child(folder, value):
    if not isinstance(value, str) or not value:
        raise ValueError('Recording metadata has no raw_video filename.')
    child = (folder / value).resolve()
    if not child.is_relative_to(folder):
        raise ValueError('Recording metadata video path escapes the recording directory.')
    return child


def discover_recording(folder):
    """Use raw video and the recorder's real per-frame timestamps."""
    folder = folder.resolve()
    if not folder.is_dir():
        raise ValueError(f'Recording directory does not exist: {folder}')
    infos = sorted(folder.glob('*_run_info.json'))
    if len(infos) != 1:
        raise ValueError(f'Expected one *_run_info.json in {folder}; found {len(infos)}.')
    info = json.loads(infos[0].read_text(encoding='utf-8-sig'))
    video = local_child(folder, info.get('raw_video'))
    if not video.is_file():
        raise ValueError(f'Raw video unavailable: {video}. The recorder must have saved raw video; '
                         'annotated video is not silently substituted.')
    camera = folder / (infos[0].name.removesuffix('_run_info.json') + '_camera.jsonl')
    if not camera.is_file():
        raise ValueError(f'Camera timestamp log unavailable: {camera}')
    records = []
    previous = -1.0
    with camera.open(encoding='utf-8-sig') as source:
        for line_number, line in enumerate(source, 1):
            record = json.loads(line)
            elapsed = record.get('elapsed_s')
            if (type(record.get('frame_index')) is not int or record['frame_index'] != line_number
                    or type(elapsed) not in (int, float) or not math.isfinite(elapsed)
                    or elapsed < 0 or elapsed < previous
                    or not isinstance(record.get('ts_utc'), str)
                    or any(type(record.get(key)) is not int or record[key] <= 0
                           for key in ('width_px', 'height_px'))):
                raise ValueError(f'{camera}:{line_number}: invalid frame ordinal, timestamp or dimensions.')
            previous = elapsed
            records.append(record)
    if not records:
        raise ValueError(f'Camera timestamp log is empty: {camera}')
    sensors = {name: [str(p) for p in sorted(folder.glob(f'*_{name}.jsonl'))]
               for name in ('rplidar', 'tfmini', 'mpu6050')}
    return video, camera, records, sensors


def prepare(args):
    camera = None
    records = None
    sensors = {}
    if args.recording:
        video, camera, records, sensors = discover_recording(args.recording)
    else:
        video = args.video.resolve()
        if not video.is_file():
            raise ValueError(f'Local video does not exist: {video}')
    checkpoint = args.checkpoint.resolve()
    if checkpoint.suffix.lower() != '.pt' or not checkpoint.is_file():
        raise ValueError(f'Provide an existing local .pt checkpoint (no downloads): {checkpoint}')
    output = args.output.resolve()
    if output.exists():
        raise ValueError(f'Output already exists; choose a new directory: {output}')
    if video.is_relative_to(output) or checkpoint.is_relative_to(output):
        raise ValueError('Output directory cannot contain replay inputs.')
    return video, checkpoint, output, camera, records, sensors


def replay(args):
    video, checkpoint, output, camera, camera_records, sensors = prepare(args)
    plan = {'operation': 'replay', 'video': str(video), 'checkpoint': str(checkpoint),
            'output': str(output), 'device': args.device, 'seed': args.seed,
            'conf': args.conf, 'iou': args.iou, 'max_frames': args.max_frames,
            'camera_log': str(camera) if camera else None,
            'camera_records': len(camera_records) if camera_records is not None else None,
            'sensor_files_present_but_not_fused': sensors, 'safety': safety_unavailable()}
    if args.dry_run:
        return {'dry_run': True, **plan, 'model_loaded': False, 'video_decoded': False}
    try:
        import cv2
        from ultralytics import YOLO
    except ImportError as exc:
        raise ValueError('Replay dependencies unavailable. Use the existing analysis/requirements.txt '
                         f'environment: {exc}') from exc
    random.seed(args.seed)
    # A local checkpoint is mandatory before importing/constructing YOLO.
    model = YOLO(str(checkpoint), task='detect')
    mapping = class_mapping(model.names)
    capture = cv2.VideoCapture(str(video))
    if not capture.isOpened():
        capture.release()
        raise ValueError(f'OpenCV cannot open local video: {video}')
    count = 0
    total_detections = 0
    fps = float(capture.get(cv2.CAP_PROP_FPS))
    if not math.isfinite(fps) or fps <= 0:
        fps = None
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='adas-replay-', dir=output.parent) as temp:
            staged = Path(temp) / 'replay'
            staged.mkdir()
            with (staged / 'detections.jsonl').open('w', encoding='utf-8', newline='\n') as target:
                while not args.max_frames or count < args.max_frames:
                    ok, frame = capture.read()
                    if not ok:
                        break
                    if camera_records is not None and count >= len(camera_records):
                        raise ValueError('Decoded video has more frames than the camera timestamp log.')
                    height, width = frame.shape[:2]
                    stamp = camera_records[count] if camera_records is not None else None
                    if stamp and (stamp['width_px'], stamp['height_px']) != (width, height):
                        raise ValueError(f'Frame {count + 1}: video/log dimensions differ.')
                    results = model.predict(source=frame, device=args.device, conf=args.conf,
                                            iou=args.iou, classes=list(mapping),
                                            save=False, verbose=False)
                    detections = []
                    for box in results[0].boxes:
                        record = detection_record(int(box.cls[0]), box.xyxy[0].cpu().tolist(),
                                                  float(box.conf[0]), mapping)
                        if record is not None:
                            if record['bbox'][2] > width or record['bbox'][3] > height:
                                raise ValueError(f'Frame {count + 1}: detection box outside image.')
                            detections.append(record)
                    item = {'schema': 'bike_adas.replay_detections', 'schema_version': 1,
                            'frame_index_0based': count, 'width_px': width, 'height_px': height,
                            'video_source': str(video), 'video_frame_offset_zero_based': count,
                            'elapsed_s': stamp['elapsed_s'] if stamp else (count / fps if fps else None),
                            'ts_utc': stamp['ts_utc'] if stamp else None,
                            'timing_basis': 'recorded_camera_host_stamp' if stamp else 'nominal_video_fps',
                            'camera_source': {'file': str(camera), 'line': count + 1} if stamp else None,
                            'detections': detections, 'safety': safety_unavailable()}
                    target.write(json.dumps(item, allow_nan=False) + '\n')
                    count += 1
                    total_detections += len(detections)
            if not count:
                raise ValueError('Video yielded no decodable frames.')
            if camera_records is not None and not args.max_frames and count != len(camera_records):
                raise ValueError(f'Video/log frame counts differ: {count} vs {len(camera_records)}.')
            summary = {**plan, 'schema': 'bike_adas.replay_summary', 'schema_version': 1,
                       'frames': count, 'detections': total_detections,
                       'limit_requested': args.max_frames, 'nominal_video_fps': fps,
                       'checkpoint_sha256': sha256(checkpoint), 'video_sha256': sha256(video),
                       'camera_log_sha256': sha256(camera) if camera else None,
                       'class_mapping': {str(k): {'dataset_class_id': v[0], 'class_id': v[1],
                                                 'class_name': v[2]} for k, v in mapping.items()},
                       'dependencies': {'opencv': cv2.__version__},
                       'risk_ground_truth_used': False}
            (staged / 'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False) + '\n',
                                                encoding='utf-8')
            staged.rename(output)
            return summary
    finally:
        capture.release()


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    source = cli.add_mutually_exclusive_group(required=True)
    source.add_argument('--video', type=Path, help='Existing local saved video; never a camera or URL')
    source.add_argument('--recording', type=Path, help='Local Pi run folder with raw video, run_info and camera log')
    cli.add_argument('--checkpoint', type=Path, required=True, help='Existing local six-class or COCO-80 YOLO .pt')
    cli.add_argument('--output', type=Path, required=True, help='New output directory, preferably outputs/replay_NAME')
    cli.add_argument('--device', default='cpu', help='Ultralytics device, e.g. cpu or 0')
    cli.add_argument('--conf', type=float, default=0.35)
    cli.add_argument('--iou', type=float, default=0.5)
    cli.add_argument('--max-frames', type=int, default=0, help='0 means all frames')
    cli.add_argument('--seed', type=int, default=42, help='Recorded replay seed; no training occurs')
    cli.add_argument('--dry-run', action='store_true', help='Validate local inputs and print plan without heavy imports or writes')
    return cli


def main():
    cli = parser()
    args = cli.parse_args()
    if (not 0 < args.conf <= 1 or not 0 < args.iou <= 1 or args.max_frames < 0):
        cli.error('--conf/--iou must be in (0,1] and --max-frames must be nonnegative')
    try:
        print(json.dumps(replay(args), indent=2, allow_nan=False))
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        print(f'ERROR: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
