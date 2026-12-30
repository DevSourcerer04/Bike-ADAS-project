"""Contract checks for detector commands; no models, training, or runtime dependencies."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import types
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("detector_workflow", ROOT / "scripts/detector_workflow.py")
workflow = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workflow)


class DetectorContracts(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.dataset = self.root / "dataset"
        self.dataset.mkdir()
        self.manifest = {"schema_version": 1, "names": list(workflow.NAMES), "test_available": True,
                         "test_blockers": [], "entries": [], "splits": {}}
        for i, split in enumerate(("train", "val", "test")):
            ride = f"ride_{i+1:02d}"
            frame = ride + "_f0000"
            support = {name: int(index == i) for index, name in enumerate(workflow.NAMES)}
            image = f"images/{split}/{ride}/{frame}.png"
            label = f"labels/{split}/{ride}/{frame}.txt"
            for relative, content in ((image, b"fixture"), (label, f"{i} 0.5 0.5 0.2 0.2\n".encode())):
                target = self.dataset / relative
                target.parent.mkdir(parents=True)
                target.write_bytes(content)
            self.manifest["entries"].append({"frame_id": frame, "ride_id": ride, "source_id": f"source_{i}",
                                             "source_split": "test" if split == "test" else "train",
                                             "split": split, "image": image, "label": label, "status": "labeled"})
            self.manifest["splits"][split] = {"rides": [ride], "images": 1, "class_support": support}
        (self.dataset / "data.yaml").write_text("{}", encoding="utf-8")
        self.save()

    def save(self):
        (self.dataset / "dataset_manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")

    def invoke(self, *arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = workflow.main(list(arguments))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_training_dry_run_needs_no_model_or_heavy_import(self):
        import builtins
        original = builtins.__import__

        def guarded(name, *args, **kwargs):
            if name.split(".")[0] in ("torch", "ultralytics", "numpy", "cv2"):
                raise AssertionError("Heavy import in dry-run: " + name)
            return original(name, *args, **kwargs)

        with mock.patch("builtins.__import__", side_effect=guarded):
            code, output, error = self.invoke("train", "--dataset", str(self.dataset), "--model", str(self.root / "absent.pt"),
                                              "--output", str(self.root / "run"), "--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertFalse(json.loads(output)["checkpoints"]["pretrained"]["available"])
        self.assertFalse((self.root / "run").exists())

    def test_test_dry_run_accepts_complete_ground_truth(self):
        code, output, error = self.invoke("test", "--dataset", str(self.dataset), "--checkpoint", str(self.root / "absent.pt"),
                                          "--output", str(self.root / "run"), "--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual(json.loads(output)["splits"]["test"]["rides"], ["ride_03"])

    def test_incomplete_test_stops_before_loading_weights(self):
        self.manifest.update(test_available=False, test_blockers=["ride_03: 7 pending frames"])
        self.save()
        code, output, error = self.invoke("test", "--dataset", str(self.dataset), "--checkpoint", "absent.pt", "--dry-run")
        self.assertEqual(code, 2)
        self.assertIn("ride_03: 7 pending frames", error)
        self.assertEqual(output, "")

    def test_actual_run_missing_weights_stops_before_model_import(self):
        code, _, error = self.invoke("train", "--dataset", str(self.dataset), "--model", str(self.root / "absent.pt"),
                                     "--output", str(self.root / "run"))
        self.assertEqual(code, 2)
        self.assertIn("No download attempted", error)

    def test_modified_label_is_rejected(self):
        (self.dataset / self.manifest["entries"][0]["label"]).write_text("5 0.5 0.5 0.2 0.2\n")
        with self.assertRaisesRegex(workflow.WorkflowError, "class support changed"):
            workflow.load_dataset(self.dataset)

    def test_unmanifested_image_is_rejected(self):
        (self.dataset / "images/train/ride_01/extra.png").write_bytes(b"extra")
        with self.assertRaisesRegex(workflow.WorkflowError, "Unmanifested"):
            workflow.load_dataset(self.dataset)

    def test_unmanifested_tiff_is_rejected(self):
        (self.dataset / "images/train/ride_01/extra.tiff").write_bytes(b"extra")
        with self.assertRaisesRegex(workflow.WorkflowError, "Unmanifested"):
            workflow.load_dataset(self.dataset)

    def test_hash_detects_box_change_with_unchanged_class_support(self):
        entry = self.manifest["entries"][0]
        label = self.dataset / entry["label"]
        entry["label_sha256"] = workflow.sha256(label)
        self.save()
        label.write_text("0 0.5 0.5 0.1 0.1\n")
        with self.assertRaisesRegex(workflow.WorkflowError, "hash changed"):
            workflow.load_dataset(self.dataset)

    def test_source_ride_cannot_leak_to_another_split(self):
        self.manifest["entries"][1]["source_id"] = self.manifest["entries"][0]["source_id"]
        self.save()
        with self.assertRaisesRegex(workflow.WorkflowError, "Source video leakage"):
            workflow.load_dataset(self.dataset)

    def test_test_cannot_be_reused_as_validation(self):
        self.manifest["entries"][1]["source_split"] = "test"
        self.save()
        with self.assertRaisesRegex(workflow.WorkflowError, "Source train/test split violation"):
            workflow.load_dataset(self.dataset)

    def test_baseline_remaps_bus_and_truck_without_changing_source(self):
        entry = self.manifest["entries"][2]
        source = self.dataset / entry["label"]
        original = b"4 0.5 0.5 0.2 0.2\n5 0.4 0.4 0.1 0.1\n"
        source.write_bytes(original)
        temporary = self.root / "baseline"
        path = workflow.baseline_dataset(self.dataset, self.manifest, [str(i) for i in range(80)], temporary)
        self.assertEqual(source.read_bytes(), original)
        remapped = (temporary / entry["label"]).read_text()
        self.assertEqual([line.split()[0] for line in remapped.splitlines()], ["5", "7"])
        self.assertEqual(json.loads(path.read_text())["test"], "images/test")

    def test_metrics_report_does_not_invent_unsupported_class_ap(self):
        box = types.SimpleNamespace(ap_class_index=[2], mp=0.5, mr=0.6, map50=0.7, map=0.4,
                                    class_result=lambda i: (0.5, 0.6, 0.7, 0.4))
        result = workflow.metrics_report(types.SimpleNamespace(box=box), {"car": 3})
        self.assertEqual(result["per_class"]["car"]["support"], 3)
        self.assertEqual(result["per_class"]["car"]["mAP50-95"], 0.4)
        self.assertIsNone(result["per_class"]["bus"]["mAP50-95"])


if __name__ == "__main__":
    unittest.main()
