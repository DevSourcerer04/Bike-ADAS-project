"""Read-only annotation audit and reproducible, ride-grouped YOLO dataset staging.

Uses only the Python standard library; neither command imports a detector.
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import tempfile
import xml.etree.ElementTree as ET
import zipfile

NAMES = ("person", "bicycle", "car", "motorcycle", "bus", "truck")
ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = ROOT / "data" / "vlog_annotations"
STATUSES = ("labeled", "background", "exclude", "pending", "malformed", "missing_review")


class DatasetError(ValueError):
    """An annotation or staging precondition failed."""


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _support():
    return dict.fromkeys(NAMES, 0)


def _statuses():
    return dict.fromkeys(STATUSES, 0)


def _read_csv(path, required, errors, *, exact=False):
    """Return (line, row, malformed) without repairing extra or missing cells."""
    rows = []
    if not path.is_file():
        errors.append(f"Missing CSV: {path.name}")
        return rows
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.reader(handle, strict=True)
            header = next(reader, [])
            if (len(set(header)) != len(header) or not set(required).issubset(header)
                    or (exact and header != list(required))):
                errors.append(f"{path.name}: invalid header {header!r}; expected {'exactly ' if exact else 'at least '}{list(required)!r}")
                return rows
            for values in reader:
                line = reader.line_num
                malformed = len(values) != len(header)
                if malformed:
                    errors.append(f"{path.name}:{line}: malformed CSV row: expected {len(header)} fields, got {len(values)} (extra commas or missing fields)")
                rows.append((line, dict(zip(header, values)), malformed))
    except (OSError, UnicodeError, csv.Error) as exc:
        errors.append(f"{path.name}: cannot read CSV: {exc}")
    return rows


def _inside(root, relative, errors, location):
    path = (root / relative).resolve()
    if Path(relative).is_absolute() or not path.is_relative_to(root):
        errors.append(f"{location}: path escapes annotation root: {relative!r}")
        return None
    return path


def _yaml_names(text):
    """Parse only the small names field used by YOLO exports, without PyYAML."""
    lines = text.splitlines()
    for pos, line in enumerate(lines):
        match = re.match(r"^names\s*:\s*(.*?)\s*$", line)
        if not match:
            continue
        inline = match.group(1).split(" #", 1)[0]
        if inline:
            if inline.startswith("["):
                try:
                    names = ast.literal_eval(inline)
                except (ValueError, SyntaxError):
                    names = [part.strip().strip("\"'") for part in inline.strip("[]").split(",")]
                return list(names)
            if inline.startswith("{"):
                mapping = {}
                for part in inline.strip("{}").split(","):
                    key, value = part.split(":", 1)
                    mapping[int(key.strip())] = value.strip().strip("\"'")
                if set(mapping) != set(range(len(mapping))):
                    raise ValueError("names IDs must be contiguous from zero")
                return [mapping[i] for i in range(len(mapping))]
            raise ValueError("unsupported names syntax")
        mapping, names = {}, []
        for child in lines[pos + 1:]:
            if not child.strip() or child.lstrip().startswith("#"):
                continue
            if not child[0].isspace() and not child.startswith("- "):
                break
            match_id = re.match(r"\s+(\d+)\s*:\s*(.*?)\s*(?:#.*)?$", child)
            match_item = re.match(r"\s*-\s+(.*?)\s*(?:#.*)?$", child)
            if match_id:
                key = int(match_id.group(1))
                if key in mapping:
                    raise ValueError(f"duplicate names ID {key}")
                mapping[key] = match_id.group(2).strip().strip("\"'")
            elif match_item:
                names.append(match_item.group(1).strip().strip("\"'"))
            else:
                raise ValueError(f"unsupported names entry: {child.strip()}")
        if mapping:
            if names or set(mapping) != set(range(len(mapping))):
                raise ValueError("names IDs must be contiguous from zero")
            return [mapping[i] for i in range(len(mapping))]
        return names
    return None


def _check_metadata(source, errors, warnings):
    found = {}
    classes = source / "classes.txt"
    if not classes.is_file():
        errors.append("Missing classes.txt; class order cannot be verified")
    else:
        found["classes.txt"] = classes.read_text(encoding="utf-8-sig").splitlines()
    for path in sorted(source.rglob("*")):
        if not path.is_file() or not path.resolve().is_relative_to(source):
            continue
        relative = path.relative_to(source).as_posix()
        try:
            if path.suffix.lower() in (".yaml", ".yml"):
                names = _yaml_names(path.read_text(encoding="utf-8-sig"))
                if names is not None:
                    found[relative] = names
            elif path.suffix.lower() == ".xml":
                tree = ET.parse(path)
                names = [item.text for item in tree.findall(".//meta//labels/label/name")]
                if names:
                    found[relative] = names
            elif path.suffix.lower() == ".zip":
                with zipfile.ZipFile(path) as archive:
                    for member in archive.namelist():
                        if Path(member).name in ("classes.txt", "obj.names"):
                            found[f"{relative}!{member}"] = archive.read(member).decode("utf-8-sig").splitlines()
                        elif Path(member).suffix.lower() in (".yaml", ".yml"):
                            names = _yaml_names(archive.read(member).decode("utf-8-sig"))
                            if names is not None:
                                found[f"{relative}!{member}"] = names
                        elif Path(member).suffix.lower() == ".xml":
                            tree = ET.fromstring(archive.read(member))
                            names = [item.text for item in tree.findall(".//meta//labels/label/name")]
                            if names:
                                found[f"{relative}!{member}"] = names
        except (OSError, UnicodeError, ValueError, SyntaxError, ET.ParseError, zipfile.BadZipFile) as exc:
            errors.append(f"{relative}: cannot verify export metadata: {exc}")
    for location, names in found.items():
        if names != list(NAMES):
            errors.append(f"{location}: class order mismatch: found {names!r}; expected {list(NAMES)!r}. Re-export/review source labels; IDs will not be guessed or remapped")
    if set(found) <= {"classes.txt"}:
        warnings.append("No additional CVAT/YOLO export class metadata found; only classes.txt can be checked")
    return found


def _parse_label(path, errors, source):
    counts = _support()
    try:
        raw = path.read_bytes()
        lines = raw.decode("utf-8-sig").splitlines()
    except (OSError, UnicodeError) as exc:
        errors.append(f"{path.relative_to(source)}: cannot read label: {exc}")
        return counts, False, None
    nonempty = False
    for line_no, line in enumerate(lines, 1):
        if not line.strip():
            continue
        nonempty = True
        where = f"{path.relative_to(source).as_posix()}:{line_no}"
        values = line.split()
        if len(values) != 5:
            errors.append(f"{where}: expected 5 YOLO detection fields, got {len(values)}")
            continue
        if not re.fullmatch(r"\d+", values[0]) or not 0 <= int(values[0]) < len(NAMES):
            errors.append(f"{where}: invalid class ID {values[0]!r}; expected integer 0..5")
            continue
        try:
            x, y, w, h = map(float, values[1:])
        except ValueError:
            errors.append(f"{where}: box coordinates must be numeric")
            continue
        if (not all(math.isfinite(v) for v in (x, y, w, h))
                or not (0 <= x <= 1 and 0 <= y <= 1 and 0 < w <= 1 and 0 < h <= 1)
                or x - w / 2 < -1e-6 or y - h / 2 < -1e-6
                or x + w / 2 > 1 + 1e-6 or y + h / 2 > 1 + 1e-6):
            errors.append(f"{where}: invalid normalized box (finite center/size and corners inside [0,1] required): {values[1:]}")
            continue
        counts[NAMES[int(values[0])]] += 1
    return counts, nonempty, hashlib.sha256(raw).hexdigest()


def audit(source=DEFAULT_SOURCE):
    source = Path(source).resolve()
    errors, warnings = [], []
    counts = {"frames": 0, "status": _statuses(), "source_split": {s: _statuses() for s in ("train", "test")},
              "label_files": 0, "eligible_frames": 0, "missing_images": 0,
              "missing_labeled_labels": 0, "missing_labels_by_status": _statuses(), "background_labels_synthesized": 0}
    report = {"schema_version": 1, "source_root": str(source), "expected_names": list(NAMES),
              "errors": errors, "warnings": warnings, "counts": counts, "rides": {},
              "classes": {"observed": _support(), "eligible": _support(), "observed_ids": dict.fromkeys(map(str, range(len(NAMES))), 0)}, "frames": [],
              "class_metadata": {}, "test_available": False, "test_blockers": []}
    if not source.is_dir():
        errors.append(f"Annotation directory does not exist: {source}")
        return report
    metadata_files = [path for path in source.rglob("*") if path.is_file() and (
        path.name in ("classes.txt", "split_manifest.csv", "frame_index.csv", "frame_review_train.csv", "frame_review_test.csv", "source_manifest.json")
        or path.suffix.lower() in (".yaml", ".yml", ".xml", ".zip"))]
    report["source_files"] = {path.relative_to(source).as_posix(): sha256(path) for path in metadata_files}
    try:
        report["class_metadata"] = _check_metadata(source, errors, warnings)
    except (OSError, UnicodeError) as exc:
        errors.append(f"Cannot read class metadata: {exc}")
    manifest = {}
    groups = {"source_id": {}, "creator": {}}
    for line, row, bad in _read_csv(source / "split_manifest.csv", ("ride_id", "split", "creator", "source_id"), errors):
        rid, split = row.get("ride_id", ""), row.get("split", "")
        if bad:
            continue
        if not rid or not row["source_id"] or split not in ("train", "test") or rid in manifest:
            errors.append(f"split_manifest.csv:{line}: duplicate/empty ride/source or invalid split")
            continue
        manifest[rid] = row
        report["rides"][rid] = {"source_split": split, "source_id": row["source_id"], "status": _statuses(), "eligible_frames": 0, "class_support": _support(), "observed_class_support": _support()}
        for key in groups:
            value = row[key]
            previous = groups[key].get(value)
            if value and previous and previous != split:
                errors.append(f"split_manifest.csv:{line}: {key} {value!r} leaks between train and held-out test")
            groups[key][value] = split
    report["source_rides"] = {s: sorted(rid for rid, row in manifest.items() if row["split"] == s) for s in ("train", "test")}
    if not all(report["source_rides"].values()):
        errors.append("split_manifest.csv must designate both training and held-out test rides")
    source_manifest = source / "source_manifest.json"
    if source_manifest.is_file():
        try:
            records = json.loads(source_manifest.read_text(encoding="utf-8-sig"))["records"]
            source_records = {r["ride_id"]: r for r in records}
            if len(source_records) != len(records) or set(source_records) != set(manifest):
                errors.append("source_manifest.json rides differ from split_manifest.csv or contain duplicates")
            for rid, row in manifest.items():
                item = source_records.get(rid, {})
                if any(item.get(k) != row[csv_key] for k, csv_key in (("source_id", "source_id"), ("suggested_split", "split"), ("creator", "creator"))):
                    errors.append(f"source_manifest.json: source identity/split for {rid} differs from split_manifest.csv")
        except (OSError, UnicodeError, ValueError, KeyError, TypeError) as exc:
            errors.append(f"source_manifest.json: cannot verify source manifest: {exc}")
    index = {}
    image_ids = {}
    for line, row, bad in _read_csv(source / "frame_index.csv", ("frame_id", "ride_id", "split", "image_path"), errors):
        if bad:
            continue
        fid, rid, split = row["frame_id"], row["ride_id"], row["split"]
        if not fid or fid in index:
            errors.append(f"frame_index.csv:{line}: empty or duplicate frame_id {fid!r}")
            continue
        if rid not in manifest or split != manifest.get(rid, {}).get("split"):
            errors.append(f"frame_index.csv:{line}: {fid}: ride/split differs from split_manifest.csv")
            continue
        image = _inside(source, row["image_path"], errors, f"frame_index.csv:{line}")
        if image is None:
            continue
        expected_parent = source / "frames" / split / rid
        if image.parent != expected_parent or image.stem != fid or image.suffix.lower() not in (".jpg", ".jpeg", ".png", ".bmp", ".webp"):
            errors.append(f"frame_index.csv:{line}: {fid}: image must preserve frames/{split}/{rid}/{fid} and an image extension")
        if image in image_ids:
            errors.append(f"frame_index.csv:{line}: image reused by {fid} and {image_ids[image]}")
        image_ids[image] = fid
        if not image.is_file() or image.stat().st_size == 0:
            errors.append(f"frame_index.csv:{line}: missing/empty image: {row['image_path']}")
            counts["missing_images"] += 1
        index[fid] = {"frame_id": fid, "ride_id": rid, "source_id": manifest[rid]["source_id"], "source_split": split,
                      "image_path": row["image_path"], "image_sha256": sha256(image) if image.is_file() else None,
                      "status": "missing_review", "label_path": None, "label_sha256": None, "class_support": _support()}
    counts["frames"] = len(index)
    seen = set()
    for split in ("train", "test"):
        path = source / f"frame_review_{split}.csv"
        for line, row, bad in _read_csv(path, ("frame_id", "image_path", "frame_review", "reviewer"), errors, exact=True):
            fid = row.get("frame_id", "")
            if fid in seen:
                errors.append(f"{path.name}:{line}: duplicate review frame_id {fid!r}")
                continue
            seen.add(fid)
            frame = index.get(fid)
            if frame is None:
                errors.append(f"{path.name}:{line}: frame_id {fid!r} not in frame_index.csv")
                continue
            if frame["source_split"] != split or frame["image_path"] != row.get("image_path"):
                errors.append(f"{path.name}:{line}: {fid}: image/split differs from frame index")
                bad = True
            status = row.get("frame_review", "").strip()
            if status not in ("", "labeled", "background", "exclude"):
                errors.append(f"{path.name}:{line}: {fid}: invalid frame_review {status!r}; allowed labeled/background/exclude/blank")
                bad = True
            frame["status"] = "malformed" if bad else (status or "pending")
    for fid, frame in index.items():
        if frame["status"] == "missing_review":
            errors.append(f"{fid}: missing frame review row")
    label_cache = {}
    used_labels = set()
    label_root = source / "labels"
    if label_root.is_dir():
        for path in sorted(label_root.rglob("*.txt")):
            if not path.resolve().is_relative_to(source):
                errors.append(f"Label path escapes annotation root: {path}")
                continue
            label_cache[path.resolve()] = _parse_label(path, errors, source)
    counts["label_files"] = len(label_cache)
    for support, _, _digest in label_cache.values():
        for name in NAMES:
            report["classes"]["observed"][name] += support[name]
    report["classes"]["observed_ids"] = {str(i): report["classes"]["observed"][name] for i, name in enumerate(NAMES)}
    report["class_semantics_verified"] = bool(report["class_metadata"]) and all(names == list(NAMES) for names in report["class_metadata"].values())
    for frame in index.values():
        fid, rid, split, status = (frame[k] for k in ("frame_id", "ride_id", "source_split", "status"))
        candidates = [source / "labels" / split / rid / f"{fid}.txt", source / "labels" / split / f"{fid}.txt"]
        matches = [path.resolve() for path in candidates if path.resolve() in label_cache]
        if len(matches) > 1:
            errors.append(f"{fid}: ambiguous labels in flat and ride subdirectory layouts; keep one source export")
        if matches:
            label = matches[0]
            used_labels.update(matches)
            frame["label_path"] = label.relative_to(source).as_posix()
            frame["class_support"] = label_cache[label][0]
            frame["label_sha256"] = label_cache[label][2]
            nonempty = label_cache[label][1]
            if status == "background" and nonempty:
                errors.append(f"{fid}: frame marked background has nonempty labels")
            if status == "labeled" and not nonempty:
                errors.append(f"{fid}: labeled frame has an empty label; use reviewed background only when appropriate")
            if status in ("pending", "malformed", "missing_review"):
                warnings.append(f"{fid}: label exists but frame review is {status}; excluded from staging")
        elif status == "labeled":
            errors.append(f"{fid}: reviewed labeled frame is missing its YOLO label (checked ride and flat layouts)")
            counts["missing_labeled_labels"] += 1
        elif status == "background":
            counts["background_labels_synthesized"] += 1
        if not matches:
            counts["missing_labels_by_status"][status] += 1
        counts["status"][status] += 1
        counts["source_split"][split][status] += 1
        ride = report["rides"][rid]
        ride["status"][status] += 1
        for name in NAMES:
            ride["observed_class_support"][name] += frame["class_support"][name]
        if status in ("labeled", "background"):
            counts["eligible_frames"] += 1
            ride["eligible_frames"] += 1
            for name in NAMES:
                ride["class_support"][name] += frame["class_support"][name]
                report["classes"]["eligible"][name] += frame["class_support"][name]
        report["frames"].append(frame)
    for path in sorted(set(label_cache) - used_labels):
        errors.append(f"{path.relative_to(source).as_posix()}: orphan label has no matching indexed frame at an accepted label location")
    for image in (source / "frames").rglob("*") if (source / "frames").is_dir() else ():
        if image.is_file() and image.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp") and image.resolve() not in image_ids:
            errors.append(f"{image.relative_to(source).as_posix()}: image has no frame_index/review pair")
    blockers = report["test_blockers"]
    for rid in report["source_rides"]["test"]:
        ride = report["rides"][rid]
        outstanding = {key: ride["status"][key] for key in ("pending", "malformed", "missing_review") if ride["status"][key]}
        if outstanding:
            blockers.append(f"{rid}: outstanding test reviews {outstanding}")
        if not sum(ride["status"].values()):
            blockers.append(f"{rid}: no indexed test frames")
    if not any(f["source_split"] == "test" and f["status"] in ("labeled", "background") for f in index.values()):
        blockers.append("No reviewed held-out test images; annotate designated test rides before evaluation")
    report["test_available"] = not blockers and not errors
    reviewed_train = [rid for rid in report["source_rides"]["train"] if report["rides"][rid]["eligible_frames"]]
    reviewed_sources = {report["rides"][rid]["source_id"] for rid in reviewed_train}
    report["training_readiness"] = {"reviewed_rides": reviewed_train,
        "reviewed_sources": sorted(reviewed_sources),
        "unreviewed_rides": [rid for rid in report["source_rides"]["train"] if rid not in reviewed_train],
        "blockers": ([] if len(reviewed_sources) >= 2 else [f"Need reviewed eligible images on at least two training rides from distinct sources for train/validation; found {len(reviewed_train)} rides from {len(reviewed_sources)} sources: {reviewed_train}"])}
    for rid, ride in report["rides"].items():
        ride["observed_ids"] = {str(i): ride["observed_class_support"][name] for i, name in enumerate(NAMES)}
    if any(not (source / name).is_file() or sha256(source / name) != digest for name, digest in report["source_files"].items()):
        errors.append("Source annotation metadata changed during audit; rerun after annotation edits finish")
        report["test_available"] = False
    return report


def stage(source, output, val_rides, dry_run=False):
    source, output = Path(source).resolve(), Path(output).resolve()
    if output.exists():
        raise DatasetError(f"Output already exists; choose a fresh directory: {output}")
    if output == source or output.is_relative_to(source) or source.is_relative_to(output):
        raise DatasetError("Output and source directories must be separate (neither may contain the other)")
    report = audit(source)
    blockers = list(report["errors"])
    val_rides = set(rid for value in val_rides for rid in value.split(",") if rid)
    source_rides = report.get("source_rides", {"train": [], "test": []})
    if not val_rides:
        blockers.append("Specify --val-rides with at least one reviewed training ride; no frame-level or held-out-test validation fallback is allowed")
    unknown = val_rides - set(source_rides["train"])
    if unknown:
        blockers.append(f"Validation rides must come exclusively from the fixed training portion; invalid rides: {sorted(unknown)}")
    reviewed = {rid for rid, ride in report["rides"].items() if ride["source_split"] == "train" and ride["eligible_frames"]}
    missing_val = val_rides - reviewed
    if missing_val:
        blockers.append(f"Validation rides lack reviewed labeled/background images: {sorted(missing_val)}")
    if not reviewed - val_rides:
        blockers.append(f"No reviewed training ride remains after validation selection; reviewed={sorted(reviewed)}, validation={sorted(val_rides)}. Review another training ride; do not move held-out rides")
    for rid in val_rides & set(report["rides"]):
        same_source = [other for other in source_rides["train"] if other not in val_rides and report["rides"][other]["source_id"] == report["rides"][rid]["source_id"]]
        if same_source:
            blockers.append(f"Validation source for {rid} is shared by training rides {same_source}; select all rides from that source together")
    if blockers:
        raise DatasetError("Dataset staging blocked:\n- " + "\n- ".join(blockers))
    entries = []
    splits = {s: {"rides": [], "images": 0, "class_support": _support()} for s in ("train", "val", "test")}
    for frame in report["frames"]:
        if frame["status"] not in ("labeled", "background"):
            continue
        rid = frame["ride_id"]
        split = "test" if frame["source_split"] == "test" else ("val" if rid in val_rides else "train")
        stem = Path(frame["image_path"]).name
        image = f"images/{split}/{rid}/{stem}"
        label = f"labels/{split}/{rid}/{Path(stem).stem}.txt"
        entries.append({key: frame[key] for key in ("frame_id", "ride_id", "source_id", "source_split", "status", "class_support", "image_sha256", "label_sha256")} | {"split": split, "image": image, "label": label,
                       "source_image": frame["image_path"], "source_label": frame["label_path"]})
        summary = splits[split]
        summary["images"] += 1
        summary["rides"].append(rid)
        for name in NAMES:
            summary["class_support"][name] += frame["class_support"][name]
    for summary in splits.values():
        summary["rides"] = sorted(set(summary["rides"]))
    originals = report["source_files"]
    manifest = {"schema_version": 1, "names": list(NAMES), "source_root": str(source), "source_files": originals,
                "splits": splits, "entries": entries, "test_available": report["test_available"], "test_blockers": report["test_blockers"],
                "excluded_status_counts": {key: report["counts"]["status"][key] for key in ("pending", "exclude", "malformed", "missing_review")}}
    if dry_run:
        return manifest
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".vlog-stage-", dir=output.parent) as temporary:
        target = Path(temporary) / "dataset"
        target.mkdir()
        for entry in entries:
            image, label = target / entry["image"], target / entry["label"]
            image.parent.mkdir(parents=True, exist_ok=True)
            label.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / entry["source_image"], image)
            if entry["source_label"] is None:
                label.write_text("", encoding="utf-8")
            else:
                shutil.copyfile(source / entry["source_label"], label)
            if sha256(image) != entry["image_sha256"] or (entry["source_label"] is not None and sha256(label) != entry["label_sha256"]):
                raise DatasetError(f"Source image/label changed after audit for {entry['frame_id']}; rerun after annotation edits finish")
            entry["label_sha256"] = sha256(label)
        # Compare identities again so annotation edits during a build cannot silently change provenance.
        if any(sha256(source / name) != expected for name, expected in originals.items()):
            raise DatasetError("Source annotation metadata changed during staging; rerun after annotation edits finish")
        yaml = [f"path: {json.dumps(output.as_posix())}", "train: images/train", "val: images/val"]
        if splits["test"]["images"]:
            yaml.append("test: images/test")
        yaml.extend(["names:", *[f"  {i}: {name}" for i, name in enumerate(NAMES)]])
        (target / "data.yaml").write_text("\n".join(yaml) + "\n", encoding="utf-8")
        (target / "dataset_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        target.rename(output)
    return manifest


def _print_audit(report):
    print(f"Annotation audit: {report['source_root']}")
    print("Status counts: " + json.dumps(report["counts"]["status"]))
    for split, statuses in report["counts"]["source_split"].items():
        print(f"  {split}: {json.dumps(statuses)}")
    print(f"Images indexed={report['counts']['frames']}; label files={report['counts']['label_files']}; eligible frames={report['counts']['eligible_frames']}")
    for rid, ride in report["rides"].items():
        print(f"  {rid} ({ride['source_split']}): {json.dumps(ride['status'])}; reviewed classes={json.dumps(ride['class_support'])}; observed raw IDs={json.dumps(ride.get('observed_ids', {}))}")
    print("Observed raw class IDs: " + json.dumps(report["classes"]["observed_ids"]))
    print("Class semantics verified: " + str(report.get("class_semantics_verified", False)))
    print("Observed support under EXPECTED class order (semantic counts unavailable when metadata conflicts): " + json.dumps(report["classes"]["observed"]))
    print("Reviewed eligible class support: " + json.dumps(report["classes"]["eligible"]))
    for issue in report["errors"]:
        print(f"ERROR: {issue}")
    for warning in report["warnings"]:
        print(f"WARNING: {warning}")
    for blocker in report.get("training_readiness", {}).get("blockers", []):
        print(f"TRAINING BLOCKER: {blocker}")
    for blocker in report["test_blockers"]:
        print(f"TEST BLOCKER: {blocker}")
    print(f"Audit errors={len(report['errors'])}; test_available={report['test_available']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("audit", "build"):
        command = sub.add_parser(name, help="Audit annotations without source edits" if name == "audit" else "Copy reviewed frames into a new YOLO dataset")
        command.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
        command.add_argument("--report", type=Path, help="Optional JSON report outside the source directory")
        if name == "build":
            command.add_argument("--output", type=Path, required=True, help="New output directory; existing directories are refused")
            command.add_argument("--val-rides", nargs="+", default=[], help="Whole development validation rides from fixed training portion (spaces or commas)")
            command.add_argument("--dry-run", action="store_true", help="Validate and print plan without creating output or importing ML libraries")
    args = parser.parse_args(argv)
    try:
        if args.report and args.report.resolve().is_relative_to(args.source.resolve()):
            raise DatasetError("--report must be outside source annotations; source files are read-only")
        if args.command == "audit":
            result = audit(args.source)
            _print_audit(result)
            code = 2 if result["errors"] else 0
        else:
            result = stage(args.source, args.output, args.val_rides, args.dry_run)
            print(json.dumps({"dry_run": args.dry_run, "output": str(args.output.resolve()), "splits": result["splits"], "test_available": result["test_available"], "test_blockers": result["test_blockers"]}, indent=2))
            code = 0
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        return code
    except (DatasetError, OSError, UnicodeError) as exc:
        print(f"ERROR: {exc}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
