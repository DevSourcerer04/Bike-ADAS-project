# Bike ADAS recorder: one-command runs

This package uses the already working USB camera, RPLIDAR A1, TFmini-S and
MPU6050 setup on `bikepi`. Keep the existing model files in
`/home/bikepi/bike_adas`. Each run still saves its AVI, JSONL sensor readings,
and run manifest beside `main.py`.

## One-time installation

1. Back up the current `main.py` in the VS Code remote folder. Copy the five
   files from this package into `/home/bikepi/bike_adas`, replacing `main.py`.
   Do not remove the model files or recordings.
2. In the remote VS Code terminal, install the service and begin the first run:

   ```bash
   sudo bash ~/bike_adas/install-service.sh
   ```

The installer copies a systemd service into `/etc/systemd/system`, reloads
systemd, and starts a 10-minute recording. It does **not** enable recording
at boot.

## Every later run

```bash
sudo systemctl start bike-adas
```

The run continues if VS Code or SSH disconnects, ends after 10 minutes, and
finalizes the annotated AVI. The service retries on failure at most three
starts per two minutes. If any enabled sensor remains unhealthy after 15
seconds, the run ends with an error rather than silently saving partial data.

```bash
sudo systemctl status bike-adas --no-pager   # Running or completed?
sudo journalctl -u bike-adas -f             # Live messages
sudo systemctl stop bike-adas               # Stop early and finalize files
```

During a run, the camera feed is at `http://bikepi.local:8000/` on the same
network. A completed 10-minute run shows `inactive (dead)` in systemd; that
is expected. A `failed` status means check the journal and sensor wiring.

For a foreground test, without installing the service:

```bash
bash ~/bike_adas/record.sh 60
```

`record.sh` accepts a positive duration in seconds, defaults to `600`, uses
the working virtual environment, verifies camera, I2C, model files and at
least 1 GiB free space, and prevents two simultaneous runs. It tries to
identify the CP2102 RPLIDAR and CH340 TFmini adapters by USB ID, falling
back to the earlier tested `/dev/ttyUSB0` and `/dev/ttyUSB1` assignments.
If an adapter differs, set `LIDAR_PORT` or `TFMINI_PORT` in the environment.

This is the managed recording stage. A sudden power loss can still leave the
current AVI incomplete. Copy good recordings off the SD card regularly;
this package never deletes recordings automatically. Camera and LiDAR are
not spatially calibrated, so a LiDAR range is not a person's distance.
