# Source provenance

Recorded for Phase 1 on 2026-10-15 (Asia/Calcutta).

- Original repository URL (read from the existing `origin`): https://github.com/ayaz314271/motorcycle-safety-score.git
- Original local clone: `A:/adas/motorcycle-safety-score`.
- Exact source HEAD: `f51005ce6a6d9efef3e5ef0f3cd82856797ab44a`.
- Commit link: https://github.com/ayaz314271/motorcycle-safety-score/commit/f51005ce6a6d9efef3e5ef0f3cd82856797ab44a
- Source branch: `main`; local Git reported up to date with `origin/main`. No fetch was performed, so this describes the local remote-tracking reference.
- HEAD author: `ayaz314271 <ayazahmed2718@gmail.com>`.
- HEAD committer: `GitHub <noreply@github.com>`.
- HEAD author/committer date: `2026-10-12T13:33:37+05:30`.
- Subject: `Revise notes section in README for clarity`.
- Earlier local history includes `Ayaz <ayazahmed2718@gmail.com>` as the initial-commit author.

## Copy boundary and attribution

The destination was absent before work and was initialized as an independent Git
repository with initial branch `main`. Only the 12 paths returned by the source
`git ls-files` inventory were copied into `analysis/`. Their bytes were compared
with the source and SHA-256 hashed. All Python modules remain siblings, retaining
existing imports, names, comments, and authorship. The original README,
requirements, and `.gitignore` are unchanged. The source Git directory and
history were not copied. The new repository has no remote and no commits.

No tracked datasets, recordings, model weights, caches, environments, generated
outputs, license, or separate notice file were present in this snapshot. No
untracked or ignored source files were included. No license or upstream author
identity has been invented. Preserve the original citation and acknowledgements
in `analysis/README.md:327-336` when making future changes.

`A:/adas/main.py` is outside the source repository and is **not** part of this
commit or the copied inventory. It was inspected read-only as an undocumented
recorder reference. It has not been verified against the tested installation at
`/home/bikepi/bike_adas`; selected Pi files will be copied in a later phase.
Its local identity and behavior are documented in `CODE_AUDIT.md`.

## Original clone status

Before the copy, `git status` reported:

```text
On branch main
Your branch is up to date with 'origin/main'.

nothing to commit, working tree clean
```

The after-work check retained this status and the exact HEAD above. No source
files, branches, commits, remotes, or pushes were changed by this phase.
Completion verification is recorded below.

## Exact copied file inventory

Hashes apply to actual working-tree bytes, including their original line endings.

| Source path (copied to `analysis/`) | Bytes | SHA-256 |
| --- | ---: | --- |
| `.gitignore` | 469 | `6075cf82ba264fb7d68f0171cd749dbd797c9653538866b7c1be20ae4eeb59ee` |
| `README.md` | 23060 | `df76798f19dcd40a8d151dfce079e17dae2d75c023220881a7150fc983113bb0` |
| `config.py` | 14427 | `12ffdde3be25eef9b21aede6aff855e42eab10ea2671212f3429e76eb3cc5672` |
| `device_loader.py` | 16536 | `dcc7ae31bf8925c83ca926287ea317e447c5d36eedb90bb27979553162faf7a7` |
| `fusion_updated.py` | 21377 | `e68e99080a2a47632713c52ed99d1c3ee9fe3463f68e90dde050baef8bedbfc8` |
| `imu_rider_safety.py` | 52779 | `b2f0efa669a6cd8b13b135be89c2b2a2ea3716ae1d602767efee7dacd14de571` |
| `kitti_loader.py` | 20548 | `0872dc6fd3051b287142cf90de933f6a4013351369595552aef218a023ded092` |
| `perception.py` | 23061 | `509b9cf186a0ff590fd2a2cfccf8c962ed78d626e9a6cb853ef66a71f984c12b` |
| `requirements.txt` | 754 | `4a999787da9a971758681af260ee16dc8a46dd3a550a4277fe14ab6c60e88cc0` |
| `run.py` | 38263 | `36baac50712279b137be1e0f2b24c2a5d55df6a8c7ab7f395f7b4b42885f516f` |
| `safety_engine_updated.py` | 26841 | `917dcd01492eda6c2a2650744ecb465991e0d34750b3a34c8fdcb5798507c97a` |
| `scene_graph.py` | 24568 | `5e9b45c6b52eaf115f30e5fa0699296e4248eb4eca812a168d2c9abe9067bc39` |

## Completion verification

The original clone's final HEAD is `f51005ce6a6d9efef3e5ef0f3cd82856797ab44a`. Final status:

```text
On branch main
Your branch is up to date with 'origin/main'.

nothing to commit, working tree clean
```

All 12 copied files remain byte-identical to the original working tree and to
the SHA-256 inventory above. All nine copied Python modules passed standard
library AST parsing without importing them or creating bytecode/cache files.
All 424 explicit path/line citations were checked for existing files and valid
line bounds; this structural check complements the manual source/peer review,
not a runtime test. Forty representative ignore/allow checks passed for data,
video, logs, weights, environments, caches, source, calibration configs and
`.gitkeep` placeholders. Local documentation links and new-file whitespace
were checked. No dependencies or weights were installed, full pipeline run,
remote created, commit made, or push performed.

The new repository contains 22 project/documentation/placeholder files. All are
untracked and unstaged on initial branch `main`; there are no commits or remotes.
Only the new repository has its own `.git/` metadata (omitted from tree):

```text
bike-adas-integrated/
|-- analysis/
|   |-- .gitignore
|   |-- README.md
|   |-- config.py
|   |-- device_loader.py
|   |-- fusion_updated.py
|   |-- imu_rider_safety.py
|   |-- kitti_loader.py
|   |-- perception.py
|   |-- requirements.txt
|   |-- run.py
|   |-- safety_engine_updated.py
|   `-- scene_graph.py
|-- bridge/
|   `-- .gitkeep
|-- configs/
|   `-- .gitkeep
|-- data/
|   `-- .gitkeep
|-- docs/
|   |-- CODE_AUDIT.md
|   |-- INTEGRATION_PLAN.md
|   `-- SOURCE_PROVENANCE.md
|-- outputs/
|   `-- .gitkeep
|-- pi_recorder/
|   `-- .gitkeep
|-- .gitignore
`-- README.md
```

Final new-repository `git status --short --branch --untracked-files=all`:

```text
## No commits yet on main
?? .gitignore
?? README.md
?? analysis/.gitignore
?? analysis/README.md
?? analysis/config.py
?? analysis/device_loader.py
?? analysis/fusion_updated.py
?? analysis/imu_rider_safety.py
?? analysis/kitti_loader.py
?? analysis/perception.py
?? analysis/requirements.txt
?? analysis/run.py
?? analysis/safety_engine_updated.py
?? analysis/scene_graph.py
?? bridge/.gitkeep
?? configs/.gitkeep
?? data/.gitkeep
?? docs/CODE_AUDIT.md
?? docs/INTEGRATION_PLAN.md
?? docs/SOURCE_PROVENANCE.md
?? outputs/.gitkeep
?? pi_recorder/.gitkeep
```
