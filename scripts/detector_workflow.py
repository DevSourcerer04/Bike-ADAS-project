"""Fine-tune local YOLO weights or evaluate the fixed held-out vlog rides.

Help and --dry-run use only the Python standard library. Install the existing
analysis/requirements.txt workflow before actual model execution. No checkpoint
or dataset is downloaded by this wrapper. Ultralytics API references:
https://docs.ultralytics.com/modes/train/
https://docs.ultralytics.com/modes/val/
"""
from __future__ import annotations

import argparse
import ast
from collections import Counter
import hashlib
import importlib.metadata
import json
import math
from pathlib import Path
import shutil
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
NAMES = ("person", "bicycle", "car", "motorcycle", "bus", "truck")
COCO_IDS = (0, 1, 2, 3, 5, 7)


class WorkflowError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise WorkflowError(message)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def configured_model():
    """Read the existing model choice without importing numpy/config/perception."""
    tree = ast.parse((ROOT / "analysis/config.py").read_text(encoding="utf-8-sig"))
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            if node.target.id == "detector_backbone" and isinstance(node.value, ast.Constant):
                return ROOT / "weights" / (str(node.value.value) + ".pt")
    raise WorkflowError("analysis/config.py does not define a literal detector_backbone")


def inside(root, relative):
    path = (root / relative).resolve()
    require(path.is_relative_to(root), f"Staged file escapes dataset directory: {relative}")
    return path


def load_dataset(directory):
    """Recheck staged labels and grouping; never trust a changed YAML's split paths."""
    directory = Path(directory).resolve()
    path = directory / "dataset_manifest.json"
    require(path.is_file(), f"Missing {path}; first run scripts/vlog_dataset.py build")
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    require(manifest.get("schema_version") == 1, "Unsupported dataset manifest version")
    require(manifest.get("names") == list(NAMES), "Dataset class order differs from the six-class contract")
    require((directory / "data.yaml").is_file(), "Staged data.yaml is missing")
    entries = manifest.get("entries", [])
    require(isinstance(entries, list), "Manifest entries must be a list")
    owners, source_owners, frame_ids = {}, {}, set()
    actual = {split: {"rides": set(), "images": 0, "class_support": Counter()}
              for split in ("train", "val", "test")}
    files = set()
    for entry in entries:
        split, ride = entry.get("split"), entry.get("ride_id")
        require(split in actual and isinstance(ride, str) and ride, "Invalid staged split or ride")
        require(entry.get("status") in ("labeled", "background"), "Pending/excluded frame in staged dataset")
        require(entry.get("source_split") == ("test" if split == "test" else "train"),
                f"Source train/test split violation for {entry.get('frame_id')}")
        require(ride not in owners or owners[ride] == split, f"Ride leakage: {ride}")
        owners[ride] = split
        source = entry.get("source_id", ride)
        require(source not in source_owners or source_owners[source] == split,
                f"Source video leakage: {source}")
        source_owners[source] = split
        frame = entry.get("frame_id")
        require(frame and frame not in frame_ids, f"Duplicate/empty frame ID: {frame}")
        frame_ids.add(frame)
        image, label = inside(directory, entry["image"]), inside(directory, entry["label"])
        require(image.is_file() and label.is_file(), f"Missing staged image/label pair: {frame}")
        for path, key in ((image, "image_sha256"), (label, "label_sha256")):
            if key in entry:
                require(sha256(path) == entry[key], f"Staged file hash changed; rebuild dataset: {path}")
        require(image.parent == directory / "images" / split / ride,
                f"Unexpected staged image location: {image}")
        require(label.parent == directory / "labels" / split / ride and label.stem == image.stem,
                f"Unexpected staged label location: {label}")
        require(image not in files and label not in files, f"Duplicate staged path: {frame}")
        files.update((image, label))
        lines = label.read_text(encoding="utf-8-sig").splitlines()
        boxes = [line.split() for line in lines if line.strip()]
        require(entry["status"] != "background" or not boxes, f"Nonempty background label: {frame}")
        require(entry["status"] != "labeled" or boxes, f"Empty labeled frame: {frame}")
        for fields in boxes:
            require(len(fields) == 5, f"Invalid staged label row: {label}")
            require(fields[0].isdigit() and 0 <= int(fields[0]) < len(NAMES), f"Invalid class ID: {label}")
            cls = int(fields[0])
            x, y, w, h = map(float, fields[1:])
            require(all(math.isfinite(v) for v in (x, y, w, h)) and w > 0 and h > 0
                    and min(x-w/2, y-h/2) >= -1e-6 and max(x+w/2, y+h/2) <= 1+1e-6,
                    f"Invalid box coordinates: {label}")
            actual[split]["class_support"][NAMES[cls]] += 1
        actual[split]["rides"].add(ride)
        actual[split]["images"] += 1
    for split, counts in actual.items():
        declared = manifest.get("splits", {}).get(split, {})
        require(sorted(counts["rides"]) == sorted(declared.get("rides", [])) and
                counts["images"] == declared.get("images"), f"Staged {split} counts/ride manifest mismatch")
        support = {name: counts["class_support"][name] for name in NAMES}
        require(support == {name: declared.get("class_support", {}).get(name, 0) for name in NAMES},
                f"Staged {split} class support changed; rebuild dataset")
    # Refuse additional images/labels that Ultralytics would otherwise silently include.
    for base in (directory / "images", directory / "labels"):
        discovered = {p.resolve() for p in base.rglob("*") if p.is_file() and p.suffix.lower() != ".cache"}
        require(discovered <= files, f"Unmanifested staged images/labels under {base}; rebuild dataset")
    return directory, manifest


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def safe_yaml(directory, destination, names=NAMES):
    # JSON is valid YAML. Paths are constructed here, with no dataset download stanza.
    data = {"path": str(directory), "train": "images/train", "val": "images/val",
            "test": "images/test", "names": list(names)}
    write_json(destination, data)
    return destination


def checkpoint_identity(path):
    return {"path": str(path), "sha256": sha256(path), "bytes": path.stat().st_size}


def metrics_report(metrics, support, index_map=None):
    box = metrics.box
    evaluated = {int(class_id): i for i, class_id in enumerate(box.ap_class_index)}
    per_class = {}
    for index, name in enumerate(NAMES):
        native_id = index if index_map is None else index_map[index]
        row = {"support": int(support.get(name, 0)), "precision": None, "recall": None,
               "mAP50": None, "mAP50-95": None}
        if row["support"] and native_id in evaluated:
            precision, recall, ap50, ap = box.class_result(evaluated[native_id])
            row.update(precision=float(precision), recall=float(recall),
                       mAP50=float(ap50), **{"mAP50-95": float(ap)})
        elif row["support"]:
            # Some older Ultralytics versions return no class results for zero detections.
            row.update(precision=0.0, recall=0.0, mAP50=0.0, **{"mAP50-95": 0.0})
        per_class[name] = row
    return {"precision": float(box.mp), "recall": float(box.mr), "mAP50": float(box.map50),
            "mAP50-95": float(box.map), "per_class": per_class,
            "note": "Means cover classes with ground-truth support; unsupported classes are null."}


def model_names(model):
    values = model.names
    if isinstance(values, dict):
        return [values[i] for i in range(len(values))]
    return list(values)


def baseline_dataset(directory, manifest, names, temporary):
    """Copy test media and remap custom GT IDs to COCO IDs; never rewrite originals."""
    temporary = Path(temporary)
    for entry in manifest["entries"]:
        if entry["split"] != "test":
            continue
        image, label = temporary / entry["image"], temporary / entry["label"]
        image.parent.mkdir(parents=True, exist_ok=True)
        label.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(inside(directory, entry["image"]), image)
        rows = []
        for line in inside(directory, entry["label"]).read_text(encoding="utf-8-sig").splitlines():
            if line.strip():
                fields = line.split()
                rows.append(" ".join((str(COCO_IDS[int(fields[0])]), *fields[1:])))
        label.write_text("\n".join(rows) + ("\n" if rows else ""), encoding="utf-8")
    # val points at held-out images only in this temporary evaluation-only view.
    data = {"path": str(temporary), "train": "images/test", "val": "images/test",
            "test": "images/test", "names": names}
    path = temporary / "data.yaml"
    write_json(path, data)
    return path


def run(args):
    directory, manifest = load_dataset(args.dataset)
    if args.command == "train":
        for split in ("train", "val"):
            require(manifest["splits"][split]["images"] > 0,
                    f"No reviewed {split} images; annotate at least two separate training rides and reserve one for validation")
            require(sum(manifest["splits"][split]["class_support"].values()) > 0,
                    f"{split} contains no ground-truth boxes; annotate target objects before training")
    else:
        require(manifest.get("test_available") is True,
                "Held-out test annotations are unavailable/incomplete: " +
                "; ".join(manifest.get("test_blockers") or ["annotate and review the designated held-out rides, then rebuild"]))
        require(manifest["splits"]["test"]["images"] > 0, "Held-out test set has no eligible reviewed images")
        require(sum(manifest["splits"]["test"]["class_support"].values()) > 0,
                "Held-out test set contains no ground-truth boxes; detection metrics are unavailable")
    output = args.output.resolve()
    require(not output.exists(), f"Output already exists; choose a new run directory: {output}")
    require(not output.is_relative_to(directory), "Output must be outside the staged dataset")
    primary = (args.model if args.command == "train" else args.checkpoint).resolve()
    checkpoints = {"pretrained" if args.command == "train" else "checkpoint": primary}
    if args.command == "test" and args.baseline:
        checkpoints["baseline"] = args.baseline.resolve()
    plan = {"command": args.command, "dataset": str(directory), "output": str(output),
            "device": args.device, "seed": args.seed, "imgsz": args.imgsz, "batch": args.batch,
            "checkpoints": {role: {"path": str(path), "available": path.is_file()} for role, path in checkpoints.items()},
            "splits": manifest["splits"], "dry_run": args.dry_run,
            "dependency_workflow": "Install matching PyTorch, then python -m pip install -r analysis/requirements.txt",
            "manifest_sha256": sha256(directory / "dataset_manifest.json")}
    if args.command == "train":
        plan["epochs"] = args.epochs
        plan["baseline_preservation"] = "Original weights retained; byte-identical baseline.pt saved in the training output"
    else:
        plan["evaluation"] = "Fixed test split only; baseline GT copied and mapped to native COCO IDs 0,1,2,3,5,7"
    if args.dry_run:
        print(json.dumps(plan, indent=2))
        return plan
    for role, path in checkpoints.items():
        require(path.is_file() and path.suffix.lower() == ".pt", f"{role} must be an existing local .pt checkpoint: {path}. No download attempted.")
    # No heavy runtime imports above this line.
    try:
        from ultralytics import YOLO
    except ImportError as exc:
        raise WorkflowError("Missing model dependencies. Install matching PyTorch, then python -m pip install -r analysis/requirements.txt") from exc
    model = YOLO(str(primary), task="detect")
    require(getattr(model, "task", "detect") == "detect", "Checkpoint must be a YOLO object detector")
    names = model_names(model)
    baseline_model = None
    if args.command == "test":
        require(names == list(NAMES), "Supplied fine-tuned checkpoint must use the six-class order. Use --baseline for COCO weights.")
        if args.baseline:
            baseline_model = YOLO(str(args.baseline.resolve()), task="detect")
            baseline_names = model_names(baseline_model)
            require(len(baseline_names) == 80 and [baseline_names[i] for i in COCO_IDS] == list(NAMES),
                    "Baseline must use the standard 80-class COCO mapping (0,1,2,3,5,7)")
    output.mkdir(parents=True)
    plan["versions"] = {package: importlib.metadata.version(package) for package in ("ultralytics", "torch")}
    plan["checkpoints"] = {role: checkpoint_identity(path) for role, path in checkpoints.items()}
    write_json(output / "run_config.json", plan)
    data_path = safe_yaml(directory, output / "runtime_data.yaml")
    common = dict(data=str(data_path), device=args.device, imgsz=args.imgsz, batch=args.batch,
                  seed=args.seed, workers=0, plots=False, project=str(output), exist_ok=False,
                  verbose=True)
    if args.command == "train":
        shutil.copy2(primary, output / "baseline.pt")
        model.train(**common, name="finetuned", epochs=args.epochs, pretrained=str(primary),
                    deterministic=True, amp=False, val=True, cache=False)
        result = {"training_completed": True, "baseline": checkpoint_identity(output / "baseline.pt"),
                  "best_checkpoint": str(output / "finetuned/weights/best.pt"),
                  "held_out_evaluation_run": False}
        # Train's returned metrics vary between Ultralytics versions; explicitly validate
        # the chosen best checkpoint on development validation, never on the held-out set.
        best = output / "finetuned/weights/best.pt"
        require(best.is_file(), f"Training did not produce the expected best checkpoint: {best}")
        metrics = YOLO(str(best)).val(**common, name="development_validation", split="val", conf=0.001, iou=0.7)
        result["development_validation"] = metrics_report(metrics, manifest["splits"]["val"]["class_support"])
    else:
        metrics = model.val(**common, name="finetuned_test", split="test", conf=0.001, iou=0.7)
        result = {"test": metrics_report(metrics, manifest["splits"]["test"]["class_support"]),
                  "test_rides": manifest["splits"]["test"]["rides"],
                  "manifest_sha256": plan["manifest_sha256"]}
        if baseline_model is not None:
            with tempfile.TemporaryDirectory(prefix="baseline-view-", dir=output) as temporary:
                baseline_data = baseline_dataset(directory, manifest, baseline_names, temporary)
                baseline_common = {**common, "data": str(baseline_data)}
                baseline_metrics = baseline_model.val(**baseline_common, name="baseline_test", split="test",
                                                       classes=list(COCO_IDS), conf=0.001, iou=0.7)
                result["baseline"] = metrics_report(baseline_metrics, manifest["splits"]["test"]["class_support"], COCO_IDS)
                result["baseline_id_mapping"] = {str(i): COCO_IDS[i] for i in range(len(NAMES))}
    write_json(output / "metrics.json", result)
    print(json.dumps(result, indent=2))
    return result


def parser():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = cli.add_subparsers(dest="command", required=True)
    for name in ("train", "test"):
        command = sub.add_parser(name, help="Fine-tune on train/val rides" if name == "train" else "Evaluate annotated held-out test rides")
        command.add_argument("--dataset", type=Path, required=True, help="Staged directory from vlog_dataset.py build (contains data.yaml and manifest)")
        command.add_argument("--device", default="cpu", help="Ultralytics device, e.g. cpu or 0 (default: cpu)")
        command.add_argument("--output", type=Path, default=Path("outputs") / ("detector_" + name), help="New output directory; existing directories refused")
        command.add_argument("--seed", type=int, default=42, help="Reproducibility seed (default: 42)")
        command.add_argument("--imgsz", type=int, default=640, help="Model input size (default: 640)")
        command.add_argument("--batch", type=int, default=4, help="Batch size (default: 4)")
        command.add_argument("--dry-run", action="store_true", help="Validate dataset and print plan without model imports or checkpoint loading; absent weights are reported")
        if name == "train":
            command.add_argument("--model", type=Path, default=configured_model(), help="Existing pretrained .pt; default weights/<analysis config detector_backbone>.pt")
            command.add_argument("--epochs", type=int, default=50, help="Fine-tuning epochs (default: 50)")
        else:
            command.add_argument("--checkpoint", type=Path, required=True, help="Existing fine-tuned six-class .pt checkpoint")
            command.add_argument("--baseline", type=Path, help="Optional existing 80-class COCO .pt, evaluated on the identical test frames with GT ID remapping")
    return cli


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if args.imgsz < 32 or args.batch < 1 or (args.command == "train" and args.epochs < 1):
        cli.error("imgsz must be >=32; batch and epochs must be positive")
    try:
        run(args)
    except (WorkflowError, OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
