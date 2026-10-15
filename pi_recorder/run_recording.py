#!/usr/bin/env python3
"""Start one Bike ADAS service run and report its saved video and sensor logs.

Place this file in /home/bikepi/bike_adas and run: ./run_recording.py
The installed bike-adas.service controls the recording duration (currently 600 s).
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time


PROJECT_DIR = Path(__file__).resolve().parent
SERVICE = "bike-adas.service"
MAX_WAIT_SECONDS = 15 * 60
EXPECTED_SENSORS = {"camera", "rplidar", "tfmini", "mpu6050"}


def service_state():
    result = subprocess.run(
        ["systemctl", "show", SERVICE, "--property=ActiveState", "--property=Result",
         "--property=ExecMainStatus", "--no-pager"],
        capture_output=True, text=True, check=False,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or f"Cannot inspect {SERVICE}")
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def start_service():
    command = (["systemctl"] if os.geteuid() == 0 else ["sudo", "systemctl"])
    result = subprocess.run(command + ["start", SERVICE], check=False)
    if result.returncode:
        raise RuntimeError(f"Could not start {SERVICE}. Check: sudo journalctl -u bike-adas -n 30 --no-pager")


def wait_for_service():
    begun = time.monotonic()
    last_update = begun
    while True:
        state = service_state()
        active = state.get("ActiveState")
        if active in ("inactive", "failed"):
            if active == "failed" or state.get("Result") != "success" or state.get("ExecMainStatus") != "0":
                raise RuntimeError(
                    f"Recording ended with {active=}, Result={state.get('Result')}, "
                    f"ExecMainStatus={state.get('ExecMainStatus')}. "
                    "Check: sudo journalctl -u bike-adas -n 30 --no-pager"
                )
            return

        elapsed = time.monotonic() - begun
        if elapsed > MAX_WAIT_SECONDS:
            raise RuntimeError(
                "Recording is still running after 15 minutes. "
                "Check: sudo systemctl status bike-adas --no-pager"
            )
        if time.monotonic() - last_update >= 30:
            print(f"Recording in progress: {elapsed / 60:.1f} minutes", flush=True)
            last_update = time.monotonic()
        time.sleep(2)


def report_new_run(old_manifests):
    new_manifests = sorted(set(PROJECT_DIR.glob("*_run_info.json")) - old_manifests)
    if not new_manifests:
        raise RuntimeError(f"Service finished, but no new run info was found in {PROJECT_DIR}")

    manifest_path = new_manifests[-1]
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    statuses = manifest.get("final_status", {})
    if not EXPECTED_SENSORS.issubset(statuses):
        raise RuntimeError(f"Incomplete sensor status in {manifest_path}")
    errors = {name: statuses[name].get("status") for name in EXPECTED_SENSORS
              if statuses[name].get("status") != "ok"}
    if errors:
        raise RuntimeError(f"Sensor errors in {manifest_path}: {errors}")

    video_name = manifest.get("video")
    if not video_name:
        raise RuntimeError(f"No video listed in {manifest_path}")
    video = PROJECT_DIR / Path(video_name).name
    if not video.is_file() or video.stat().st_size == 0:
        raise RuntimeError(f"Video was not saved correctly: {video}")

    log_paths = {}
    for name in EXPECTED_SENSORS:
        filename = manifest.get("files", {}).get(name)
        if not filename:
            raise RuntimeError(f"Missing {name} log name in {manifest_path}")
        log = PROJECT_DIR / Path(filename).name
        if not log.is_file() or log.stat().st_size == 0:
            raise RuntimeError(f"Missing or empty {name} log: {log}")
        log_paths[name] = log

    print("\nRecording finished successfully. All four sensors: OK")
    print(f"Video: {video} ({video.stat().st_size / 1024 / 1024:.1f} MiB)")
    print(f"Run info: {manifest_path}")
    for name, log in sorted(log_paths.items()):
        print(f"{name} log: {log}")


def main():
    if not (PROJECT_DIR / "main.py").is_file():
        raise RuntimeError(f"Put this script inside the Pi's bike_adas folder: {PROJECT_DIR}")
    state = service_state()
    if state.get("ActiveState") in ("active", "activating", "reloading", "deactivating"):
        raise RuntimeError("A recording is already running. Wait for it to finish.")
    old_manifests = set(PROJECT_DIR.glob("*_run_info.json"))

    print("Starting the installed Bike ADAS service (10-minute recording)...", flush=True)
    start_service()
    print("The service will keep recording even if this terminal disconnects.", flush=True)
    try:
        wait_for_service()
    except KeyboardInterrupt:
        print("\nDisplay stopped; the service is still recording and will save its video.")
        print("Check: sudo systemctl status bike-adas --no-pager")
        return 130
    report_new_run(old_manifests)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
