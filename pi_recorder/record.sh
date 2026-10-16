#!/usr/bin/env bash
# One command to record raw + annotated video. Defaults to 10 minutes.
set -euo pipefail

PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="${BIKE_PYTHON:-/home/bikepi/bike-venv/bin/python}"
SECONDS_TO_RECORD="${1:-600}"

if [[ $# -gt 2 || ! "$SECONDS_TO_RECORD" =~ ^[1-9][0-9]*$ ||
      ( $# -eq 2 && "${2:-}" != "--save-raw-video" && "${2:-}" != "--no-raw-video" ) ]]; then
    echo "Usage: bash record.sh [positive-duration-in-seconds] [--save-raw-video|--no-raw-video]" >&2
    exit 2
fi
raw_video_args=(--save-raw-video)
if [[ "${2:-}" == "--no-raw-video" ]]; then
    raw_video_args=()
fi

if [[ ! -x "$PYTHON" ]]; then
    echo "Missing Python environment: $PYTHON" >&2
    exit 1
fi
for required in main.py deploy.prototxt mobilenet_iter_73000.caffemodel; do
    if [[ ! -f "$PROJECT_DIR/$required" ]]; then
        echo "Missing $PROJECT_DIR/$required" >&2
        exit 1
    fi
done

# Preserve the previous working recorder's port assignments as a fallback.
# Identify the two different USB adapters by vendor/product ID when possible.
port_for_usb_id() {
    local vendor="$1" product="$2" node properties
    command -v udevadm >/dev/null || return 1
    for node in /dev/ttyUSB* /dev/ttyACM*; do
        [[ -e "$node" ]] || continue
        properties="$(udevadm info --query=property --name="$node" 2>/dev/null)" || continue
        if grep -qx "ID_VENDOR_ID=$vendor" <<< "$properties" &&
           grep -qx "ID_MODEL_ID=$product" <<< "$properties"; then
            printf '%s\n' "$node"
            return 0
        fi
    done
    return 1
}

LIDAR_PORT="${LIDAR_PORT:-$(port_for_usb_id 10c4 ea60 || true)}"
TFMINI_PORT="${TFMINI_PORT:-$(port_for_usb_id 1a86 7523 || true)}"
LIDAR_PORT="${LIDAR_PORT:-/dev/ttyUSB0}"
TFMINI_PORT="${TFMINI_PORT:-/dev/ttyUSB1}"
CAMERA_DEVICE="${CAMERA_DEVICE:-/dev/video0}"

for device in "$LIDAR_PORT" "$TFMINI_PORT" "$CAMERA_DEVICE" /dev/i2c-1; do
    if [[ ! -e "$device" ]]; then
        echo "Missing device $device; check the USB/I2C connections." >&2
        exit 1
    fi
done
if [[ "$LIDAR_PORT" == "$TFMINI_PORT" ]]; then
    echo "RPLIDAR and TFmini resolved to the same USB port." >&2
    exit 1
fi

available_kib="$(df -Pk -- "$PROJECT_DIR" | awk 'NR == 2 {print $4}')"
if [[ ! "$available_kib" =~ ^[0-9]+$ || "$available_kib" -lt 1048576 ]]; then
    echo "Less than 1 GiB free (or disk space unknown); move old recordings first." >&2
    exit 1
fi

# Keep a second manual or service invocation from taking the same camera/ports.
exec 9>"$PROJECT_DIR/.recording.lock"
if ! flock -n 9; then
    echo "A recording is already running." >&2
    exit 1
fi

printf 'Recording %s seconds | camera=%s | RPLIDAR=%s | TFmini=%s\n' \
    "$SECONDS_TO_RECORD" "$CAMERA_DEVICE" "$LIDAR_PORT" "$TFMINI_PORT"
exec "$PYTHON" "$PROJECT_DIR/main.py" \
    --seconds "$SECONDS_TO_RECORD" --save-video --stop-on-sensor-error \
    --device "$CAMERA_DEVICE" --lidar-port "$LIDAR_PORT" \
    --tfmini-port "$TFMINI_PORT" "${raw_video_args[@]}"
