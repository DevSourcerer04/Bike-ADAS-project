#!/usr/bin/env python3
"""Bike sensor bench recorder: USB camera, RPLIDAR A1, TFmini-S, MPU-6050.

Put this file, deploy.prototxt, and mobilenet_iter_73000.caffemodel in the
same folder on the Raspberry Pi. Run with the Python environment used for
the working camera/LiDAR tests; it needs cv2, rplidar, pyserial, and smbus2.

Example (from the folder in a VS Code Remote-SSH terminal):
    ~/bike-venv/bin/python main.py --seconds 60

The browser feed is at http://<Pi-IP>:8000/. Every run gets its own timestamped
JSONL logs in THIS file's folder. --save-video also writes an annotated AVI.
Stop with Ctrl+C. These independent sensors are NOT spatially calibrated:
the closest 360-degree RPLIDAR point is not a detected person's distance.
"""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import signal
import threading
import time


HERE = Path(__file__).resolve().parent
CLASSES = (
    "background", "aeroplane", "bicycle", "bird", "boat", "bottle",
    "bus", "car", "cat", "chair", "cow", "diningtable", "dog", "horse",
    "motorbike", "person", "pottedplant", "sheep", "sofa", "train",
    "tvmonitor",
)
STALE_AFTER = {"camera": 4.0, "rplidar": 4.0, "tfmini": 3.0, "mpu6050": 3.0}


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stamp(started_monotonic):
    return {"ts_utc": utc_now(), "elapsed_s": round(time.monotonic() - started_monotonic, 3)}


class JsonlWriter:
    """A separate writer in each sensor thread; flush at least once a second."""

    def __init__(self, path):
        self.file = path.open("w", encoding="utf-8")
        self.last_flush = time.monotonic()

    def write(self, reading):
        self.file.write(json.dumps(reading, separators=(",", ":")) + "\n")
        now = time.monotonic()
        if now - self.last_flush >= 1.0:
            self.file.flush()
            self.last_flush = now

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.file.close()


class SensorState:
    def __init__(self, enabled):
        self.lock = threading.Lock()
        self.states = {
            name: {"status": "waiting" if name in enabled else "disabled",
                   "last_mono": None, "last_utc": None, "reading": None, "error": None}
            for name in STALE_AFTER
        }

    def update(self, name, reading):
        with self.lock:
            self.states[name].update(status="ok", last_mono=time.monotonic(),
                                     last_utc=reading["ts_utc"], reading=reading, error=None)

    def fail(self, name, error):
        with self.lock:
            self.states[name].update(status="error", error=str(error))

    def snapshot(self, include_lidar_points=False):
        now = time.monotonic()
        with self.lock:
            result = {}
            for name, state in self.states.items():
                age = None if state["last_mono"] is None else now - state["last_mono"]
                status = state["status"]
                if status == "ok" and age is not None and age > STALE_AFTER[name]:
                    status = "stale"
                reading = state["reading"]
                if reading is not None:
                    reading = reading.copy()
                    if name == "rplidar" and not include_lidar_points:
                        reading.pop("points", None)
                result[name] = {
                    "status": status,
                    "age_s": None if age is None else round(age, 2),
                    "last_utc": state["last_utc"],
                    "error": state["error"],
                    "reading": reading,
                }
        return result


class FrameStore:
    def __init__(self):
        self.condition = threading.Condition()
        self.jpeg = None
        self.sequence = 0
        self.closed = False

    def update(self, jpeg):
        with self.condition:
            self.jpeg = jpeg
            self.sequence += 1
            self.condition.notify_all()

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()


def make_handler(frames, sensors):
    class Handler(BaseHTTPRequestHandler):
        def send_json(self, payload):
            body = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                body = (b'<!doctype html><meta name="viewport" content="width=device-width">'
                        b'<title>Bike bench recorder</title>'
                        b'<body style="background:#111;color:#eee;font:16px sans-serif">'
                        b'<h2>Bike bench recorder</h2>'
                        b'<img src="/stream.mjpg" style="max-width:100%;height:auto">'
                        b'<p><a style="color:#9cf" href="/status.json">status.json</a> '
                        b'| <a style="color:#9cf" href="/lidar.json">lidar.json</a></p>'
                        b'<pre id="status"></pre><script>setInterval(()=>fetch("/status.json")'
                        b'.then(r=>r.json()).then(x=>{document.getElementById("status")'
                        b'.textContent=JSON.stringify(x,null,2)}).catch(()=>{}),1000)</script>')
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/status.json":
                self.send_json(sensors.snapshot())
                return
            if path == "/lidar.json":
                self.send_json(sensors.snapshot(include_lidar_points=True)["rplidar"])
                return
            if path == "/snapshot.jpg":
                with frames.condition:
                    jpeg = frames.jpeg
                if jpeg is None:
                    self.send_error(503, "Waiting for camera")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg)))
                self.end_headers()
                self.wfile.write(jpeg)
                return
            if path != "/stream.mjpg":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            last_sequence = 0
            try:
                while True:
                    with frames.condition:
                        frames.condition.wait_for(
                            lambda: frames.sequence != last_sequence or frames.closed,
                            timeout=10,
                        )
                        if frames.sequence == last_sequence:
                            if frames.closed:
                                return
                            continue
                        jpeg, last_sequence = frames.jpeg, frames.sequence
                    self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n")
                    self.wfile.write(f"Content-Length: {len(jpeg)}\r\n\r\n".encode())
                    self.wfile.write(jpeg + b"\r\n")
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass

        def log_message(self, *_):
            pass  # Browser polling would flood the Pi terminal.

    return Handler


def signed16(high, low):
    value = (high << 8) | low
    return value - 65536 if value >= 32768 else value


def decode_tfmini(frame):
    """Return all checksum-valid data, including weak/invalid measurements."""
    if len(frame) != 9 or frame[:2] != b"\x59\x59":
        return None
    if sum(frame[:8]) & 0xFF != frame[8]:
        return None
    cm = int.from_bytes(frame[2:4], "little")
    strength = int.from_bytes(frame[4:6], "little")
    valid = 10 <= cm <= 1200 and strength >= 100
    return {"distance_cm_raw": cm, "strength": strength,
            "valid": valid, "distance_m": round(cm / 100, 3) if valid else None}


def decode_imu(data):
    """The recorder sets the MPU-6050 to +/-4 g and +/-500 degrees/s."""
    if len(data) != 14:
        raise ValueError("Expected 14 bytes from MPU-6050")
    axes = [signed16(data[i], data[i + 1]) for i in (0, 2, 4, 8, 10, 12)]
    temperature = signed16(data[6], data[7]) / 340.0 + 36.53
    return {
        "accel_g": [round(n / 8192.0, 4) for n in axes[:3]],
        "gyro_dps": [round(n / 65.5, 3) for n in axes[3:]],
        "chip_temperature_c": round(temperature, 2),
    }


def lidar_loop(args, sensors, stop, path, started):
    from rplidar import RPLidar

    lidar = None
    try:
        with JsonlWriter(path) as log:
            lidar = RPLidar(args.lidar_port, timeout=1)
            print(f"RPLIDAR health: {lidar.get_health()}", flush=True)
            lidar.start_motor()
            for scan in lidar.iter_scans():
                if stop.is_set():
                    break
                points = [
                    [int(q), round(float(a), 2), round(float(d), 1)]
                    for q, a, d in scan
                    if d > 0 and math.isfinite(a) and math.isfinite(d)
                ]
                if not points:
                    continue
                record = {
                    **stamp(started), "point_count": len(points),
                    "closest_m_360": round(min(p[2] for p in points) / 1000, 3),
                    "point_fields": ["quality", "angle_deg", "distance_mm"],
                    "points": points,
                }
                log.write(record)
                sensors.update("rplidar", record)
    finally:
        if lidar is not None:
            for operation in ("stop", "stop_motor", "disconnect"):
                try:
                    getattr(lidar, operation)()
                except Exception as exc:
                    print(f"RPLIDAR cleanup {operation}: {exc}", flush=True)


def tfmini_loop(args, sensors, stop, path, started):
    import serial

    with JsonlWriter(path) as log, serial.Serial(
        args.tfmini_port, 115200, timeout=0.5
    ) as sensor:
        while not stop.is_set():
            if sensor.read(1) != b"\x59" or sensor.read(1) != b"\x59":
                continue
            reading = decode_tfmini(b"\x59\x59" + sensor.read(7))
            if reading is None:
                continue
            record = {**stamp(started), **reading}
            log.write(record)
            sensors.update("tfmini", record)


def imu_loop(args, sensors, stop, path, started):
    try:
        from smbus2 import SMBus
    except ImportError:
        from smbus import SMBus  # Raspberry Pi OS python3-smbus, if exposed in this venv.

    with JsonlWriter(path) as log, SMBus(args.i2c_bus) as bus:
        identity = bus.read_byte_data(args.imu_address, 0x75)
        if identity != 0x68:
            raise RuntimeError(f"MPU-6050 WHO_AM_I is 0x{identity:02x}, expected 0x68")
        bus.write_byte_data(args.imu_address, 0x6B, 0x00)  # Wake up.
        bus.write_byte_data(args.imu_address, 0x1B, 0x08)  # Gyro +/-500 dps.
        bus.write_byte_data(args.imu_address, 0x1C, 0x08)  # Accel +/-4 g.
        if stop.wait(0.1):
            return
        interval = 1.0 / args.imu_hz
        while not stop.is_set():
            begun = time.monotonic()
            data = bus.read_i2c_block_data(args.imu_address, 0x3B, 14)
            record = {**stamp(started), **decode_imu(data)}
            log.write(record)
            sensors.update("mpu6050", record)
            stop.wait(max(0, interval - (time.monotonic() - begun)))


def open_camera(cv2, device, width, height):
    # Retain the fallback sequence from the camera setup that worked on this Pi.
    for label, pixel_format, size in (
        ("native/default", None, None),
        (f"YUYV {width}x{height}", "YUYV", (width, height)),
        (f"MJPG {width}x{height}", "MJPG", (width, height)),
        ("YUYV 320x240", "YUYV", (320, 240)),
    ):
        cap = cv2.VideoCapture(device, cv2.CAP_V4L2)
        if not cap.isOpened():
            cap.release()
            continue
        if pixel_format:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*pixel_format))
        if size:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, size[0])
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, size[1])
        ok, frame = cap.read()
        if ok and frame is not None:
            print(f"USB camera: {frame.shape[1]}x{frame.shape[0]} ({label})", flush=True)
            return cap
        cap.release()
    raise RuntimeError(f"No frames from {device}; check camera device/USB power")


def detect_people(cv2, net, frame, threshold, all_objects):
    height, width = frame.shape[:2]
    blob = cv2.dnn.blobFromImage(
        frame, scalefactor=1.0 / 127.5, size=(300, 300),
        mean=(127.5, 127.5, 127.5), swapRB=False, crop=False,
    )
    net.setInput(blob)
    detections = net.forward()
    found = []
    for row in detections[0, 0]:
        class_id, confidence = int(row[1]), float(row[2])
        if confidence < threshold or not (0 < class_id < len(CLASSES)):
            continue
        if not all_objects and class_id != 15:  # VOC person class
            continue
        x1, y1, x2, y2 = (
            int(row[3] * width), int(row[4] * height),
            int(row[5] * width), int(row[6] * height),
        )
        x1, x2 = max(0, x1), min(width - 1, x2)
        y1, y2 = max(0, y1), min(height - 1, y2)
        if x2 <= x1 or y2 <= y1:
            continue
        found.append({"class": CLASSES[class_id], "confidence": round(confidence, 3),
                      "box_xyxy_px": [x1, y1, x2, y2]})
        cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
        cv2.putText(frame, f"{CLASSES[class_id]} {confidence:.0%}",
                    (x1, max(18, y1 - 8)), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (0, 255, 0), 2)
    return found


def start_video_writer(cv2, path, fps, frame, role):
    """Open an MJPG writer, reporting which output failed before any write."""
    size = (frame.shape[1], frame.shape[0])
    writer = None
    try:
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), fps, size)
        if not writer.isOpened():
            raise RuntimeError("isOpened() returned false")
    except Exception as exc:
        if writer is not None:
            try:
                writer.release()
            except Exception:
                pass  # Preserve the startup error, not a cleanup error.
        raise RuntimeError(
            f"Cannot start {role} video writer: {path} "
            f"(MJPG, {fps:g} FPS, {size[0]}x{size[1]}): {exc}"
        ) from exc
    return writer


def camera_loop(args, sensors, frames, video_path, stop, path, started,
                *, raw_video_path=None, video_counts=None):
    model_proto = HERE / "deploy.prototxt"
    model_weights = HERE / "mobilenet_iter_73000.caffemodel"
    cap = None
    writer = None
    raw_writer = None
    if video_counts is None:
        video_counts = {"video_attempted_frames": 0, "raw_video_attempted_frames": 0}
    try:
        import cv2

        if not model_proto.is_file() or not model_weights.is_file():
            raise FileNotFoundError(f"Put {model_proto.name} and {model_weights.name} beside main.py")
        net = cv2.dnn.readNetFromCaffe(str(model_proto), str(model_weights))
        cap = open_camera(cv2, args.device, args.width, args.height)
        with JsonlWriter(path) as log:
            index = 0
            while not stop.is_set():
                begun = time.monotonic()
                ok, frame = cap.read()
                if not ok or frame is None:
                    raise RuntimeError("USB camera stopped providing frames")
                captured = stamp(started)
                if raw_video_path is not None:
                    if raw_writer is None:
                        raw_writer = start_video_writer(cv2, raw_video_path, args.camera_fps, frame, "raw")
                        # Validate both outputs before the first raw write. The
                        # default annotated-only path retains its original order.
                        writer = start_video_writer(cv2, video_path, args.camera_fps, frame, "annotated")
                    # Same read/stamp and next frame_index as the annotated frame.
                    # detect_people below draws boxes onto frame in place.
                    video_counts["raw_video_attempted_frames"] += 1
                    raw_writer.write(frame)
                found = detect_people(cv2, net, frame, args.confidence, args.all_objects)
                index += 1
                record = {**captured, "frame_index": index,
                          "width_px": frame.shape[1], "height_px": frame.shape[0],
                          "detections": found}
                log.write(record)
                sensors.update("camera", record)

                others = sensors.snapshot()
                lidar = others["rplidar"]
                tfmini = others["tfmini"]
                lidar_read = lidar["reading"]
                tf_read = tfmini["reading"]
                lidar_text = (f"360 LiDAR closest {lidar_read['closest_m_360']:.2f}m"
                              if lidar["status"] == "ok" else
                              f"360 LiDAR {lidar['status']}")
                tf_text = (f"TFmini {tf_read['distance_m']:.2f}m"
                           if tfmini["status"] == "ok" and tf_read["valid"] else
                           f"TFmini {tfmini['status']}/invalid")
                for y, text in ((22, f"Detected: {len(found)}"),
                                (44, lidar_text), (66, tf_text)):
                    cv2.putText(frame, text, (8, y), cv2.FONT_HERSHEY_SIMPLEX,
                                0.52, (255, 255, 255), 2)

                if video_path is not None:
                    if writer is None:
                        writer = start_video_writer(cv2, video_path, args.camera_fps, frame, "annotated")
                    video_counts["video_attempted_frames"] += 1
                    writer.write(frame)

                encoded, jpeg = cv2.imencode(".jpg", frame,
                                             [cv2.IMWRITE_JPEG_QUALITY, 75])
                if encoded:
                    frames.update(jpeg.tobytes())
                stop.wait(max(0, 1.0 / args.camera_fps - (time.monotonic() - begun)))
    finally:
        try:
            if raw_writer is not None:
                raw_writer.release()
        finally:
            try:
                if writer is not None:
                    writer.release()
            finally:
                try:
                    if cap is not None:
                        cap.release()
                finally:
                    frames.close()


def worker(name, function, args, state, stop, path, started, *extra, **options):
    try:
        function(args, state, *extra, stop, path, started, **options)
    except Exception as exc:
        state.fail(name, exc)
        print(f"{name} ERROR: {exc}", flush=True)


def cli():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=0,
                        help="Duration in seconds (0 = until Ctrl+C)")
    parser.add_argument("--device", default="/dev/video0", help="USB camera video device")
    parser.add_argument("--lidar-port", default="/dev/ttyUSB0")
    parser.add_argument("--tfmini-port", default="/dev/ttyUSB1")
    parser.add_argument("--i2c-bus", type=int, default=1)
    parser.add_argument("--imu-address", type=lambda s: int(s, 0), default=0x68)
    parser.add_argument("--imu-hz", type=float, default=20.0)
    parser.add_argument("--camera-fps", type=float, default=5.0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--confidence", type=float, default=0.45)
    parser.add_argument("--all-objects", action="store_true", help="Detect all VOC classes")
    parser.add_argument("--save-video", action="store_true", help="Write annotated MJPEG AVI")
    parser.add_argument("--save-raw-video", action="store_true",
                        help="Also write unannotated MJPEG AVI from the same frames (requires --save-video)")
    parser.add_argument("--stop-on-sensor-error", action="store_true",
                        help="End the run if an enabled sensor fails or goes stale after startup")
    parser.add_argument("--http-port", type=int, default=8000)
    parser.add_argument("--no-camera", action="store_true")
    parser.add_argument("--no-lidar", action="store_true")
    parser.add_argument("--no-tfmini", action="store_true")
    parser.add_argument("--no-imu", action="store_true")
    args = parser.parse_args()
    if args.seconds < 0 or args.imu_hz <= 0 or args.camera_fps <= 0:
        parser.error("seconds must be >= 0; sample rates must be > 0")
    if args.width <= 0 or args.height <= 0 or not 0 < args.confidence <= 1:
        parser.error("width/height must be > 0 and confidence must be (0, 1]")
    if args.lidar_port == args.tfmini_port and not (args.no_lidar or args.no_tfmini):
        parser.error("RPLIDAR and TFmini-S need different serial ports")
    if all((args.no_camera, args.no_lidar, args.no_tfmini, args.no_imu)):
        parser.error("All sensors have been disabled")
    if args.save_raw_video and (not args.save_video or args.no_camera):
        parser.error("--save-raw-video requires --save-video and an enabled camera")
    return args


def main():
    args = cli()
    enabled = {name for name, disabled in (
        ("camera", args.no_camera), ("rplidar", args.no_lidar),
        ("tfmini", args.no_tfmini), ("mpu6050", args.no_imu),
    ) if not disabled}
    started = time.monotonic()
    run_id = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    paths = {name: HERE / f"{run_id}_{name}.jsonl" for name in enabled}
    video_path = HERE / f"{run_id}_annotated.avi" if args.save_video and "camera" in enabled else None
    raw_video_path = HERE / f"{run_id}_raw.avi" if args.save_raw_video else None
    video_counts = {"video_attempted_frames": 0, "raw_video_attempted_frames": 0}
    info_path = HERE / f"{run_id}_run_info.json"
    manifest = {
        "started_utc": utc_now(), "folder": str(HERE),
        "settings": vars(args),
        "files": {name: path.name for name, path in paths.items()},
        "video": video_path.name if video_path else None,
        "raw_video": raw_video_path.name if raw_video_path else None,
        **video_counts,
        "notes": ["All distances are independent readings, not camera-to-LiDAR fusion.",
                  "RPLIDAR closest_m_360 can come from any direction.",
                  "MPU-6050 uses +/-4g and +/-500 deg/s; no orientation calibration."],
    }
    info_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    state, frames, stop = SensorState(enabled), FrameStore(), threading.Event()
    threads = []

    def request_stop(signum, _frame):
        print(f"Received {signal.Signals(signum).name}; stopping...", flush=True)
        stop.set()

    previous_sigterm = signal.signal(signal.SIGTERM, request_stop)

    def spawn(name, fn, *extra, **options):
        t = threading.Thread(target=worker,
                             args=(name, fn, args, state, stop, paths[name], started, *extra),
                             kwargs=options,
                             name=name, daemon=True)
        t.start()
        threads.append(t)

    server = None
    server_thread = None
    try:
        if "camera" in enabled:
            spawn("camera", camera_loop, frames, video_path,
                  raw_video_path=raw_video_path, video_counts=video_counts)
        if "rplidar" in enabled:
            spawn("rplidar", lidar_loop)
        if "tfmini" in enabled:
            spawn("tfmini", tfmini_loop)
        if "mpu6050" in enabled:
            spawn("mpu6050", imu_loop)
        if "camera" in enabled:
            server = ThreadingHTTPServer(("0.0.0.0", args.http_port),
                                         make_handler(frames, state))
            server.daemon_threads = True
            server_thread = threading.Thread(target=server.serve_forever, daemon=True)
            server_thread.start()
            print(f"Feed: http://<Pi-IP>:{args.http_port}/", flush=True)
        print(f"Saving this run beside main.py: {info_path.name}", flush=True)
        for name, path in paths.items():
            print(f"  {name}: {path.name}", flush=True)
        if video_path:
            print(f"  video: {video_path.name}", flush=True)
        if raw_video_path:
            print(f"  raw video: {raw_video_path.name}", flush=True)
        print("Stop with Ctrl+C.", flush=True)

        while not stop.is_set():
            stop.wait(2.0)
            current = state.snapshot()
            print(" | ".join(f"{name}: {current[name]['status']}"
                             for name in ("camera", "rplidar", "tfmini", "mpu6050")),
                  flush=True)
            if args.stop_on_sensor_error and time.monotonic() - started >= 15:
                unhealthy = [name for name in enabled if current[name]["status"] != "ok"]
                if unhealthy:
                    print("Unhealthy sensors: " + ", ".join(sorted(unhealthy)), flush=True)
                    break
            if args.seconds and time.monotonic() - started >= args.seconds:
                break
            if not any(t.is_alive() for t in threads):
                print("All enabled sensor workers stopped.", flush=True)
                break
    except KeyboardInterrupt:
        print("Stopping...", flush=True)
    finally:
        # Judge freshness before shutdown and thread joins make readings age out.
        status_at_stop = state.snapshot()
        stop.set()
        if server is not None:
            server.shutdown()
            server.server_close()
        for t in threads:
            t.join(timeout=3.0)
        frames.close()
        final_readings = state.snapshot()
        manifest["ended_utc"] = utc_now()
        # Attempts count calls to write(), not successfully encoded frames.
        manifest.update(video_counts)
        manifest["final_status"] = {
            name: {"status": "error" if item["status"] == "error"
                    else status_at_stop[name]["status"], "error": item["error"],
                   "last_utc": item["last_utc"]}
            for name, item in final_readings.items()
        }
        info_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        print(f"Saved logs in {HERE}", flush=True)
        for name in enabled:
            item = manifest["final_status"][name]
            if item["status"] != "ok":
                print(f"Check {name}: {item['status']} {item['error'] or ''}", flush=True)
    signal.signal(signal.SIGTERM, previous_sigterm)
    return 1 if any(manifest["final_status"][name]["status"] != "ok"
                    for name in enabled) else 0


if __name__ == "__main__":
    raise SystemExit(main())
