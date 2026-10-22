# LASO Dataset Reviewer

A lightweight local web interface for reviewing every object, point cloud,
affordance mask, and language annotation in `data/LASO_dataset`.

## Setup
1. Download the [LASO dataset](https://github.com/yl3800/laso).
2. Install dependencies.
```bash
# Create uv venv
uv venv ~/.venv/laso_env --python 3.9
. ~/.venv/laso_env/bin/activate
# Install dependencies
(laso_env) uv pip install numpy scipy open3d gdown
```

> [!IMPORTANT]
> Pickle files can execute code while loading. Only point this reviewer at a
> dataset you trust.

## Open the viewer
```bash
. ~/.venv/laso_env/bin/activate
python server.py
```
- Add `--dataset \path\to\dataset` to specify path to dataset
- LASO uses <http://127.0.0.1:8080>. The separate mesh annotator uses port
  `8090`; do not start it on `8080`.
- If Chrome was previously showing the mesh annotator on port `8080`, reload
  once with `Ctrl+Shift+R`. The LASO server disables browser caching so the
  stale page will not recur.
## Controls

- Drag to rotate the point cloud.
- Scroll to zoom; double-click to reset the view.
- Pick an affordance to color its mask orange.
- Search or filter the object list; use the arrow buttons or keyboard arrow
  keys to move between visible objects.
- Toggle **Only labeled points** to isolate the selected affordance.

## Export point-wise human-grasp affordance data

`export_human_grasp_affordance.py` converts LASO point clouds and their
source-provided affordance masks into the point-aligned format used by the
`easy_handover` model.

The default export selects only LASO's `grasp` annotation. Objects without a
`grasp` annotation are skipped rather than treated as all-negative samples.

From this project directory, run:

```bash
. ~/.venv/laso_env/bin/activate

python export_human_grasp_affordance.py \
  --dataset data/LASO_dataset \
  --output-dir outputs/human_grasp_affordance
```

The current dataset contains 1,499 objects with a `grasp` annotation: 1,304
train, 67 validation, and 128 test objects. The exporter preserves these source
split names in each object's metadata.

For a small smoke test before running the complete export:

```bash
python export_human_grasp_affordance.py \
  --dataset data/LASO_dataset \
  --output-dir outputs/human_grasp_affordance_smoke \
  --splits val \
  --max-objects 2
```

Existing `affordance.npz` and `metadata.json` outputs are reused. Pass
`--overwrite` to regenerate selected objects:

```bash
python export_human_grasp_affordance.py \
  --dataset data/LASO_dataset \
  --output-dir outputs/human_grasp_affordance \
  --overwrite
```

To combine LASO's `grasp` and `wrap_grasp` annotations using their per-point
maximum score:

```bash
python export_human_grasp_affordance.py \
  --dataset data/LASO_dataset \
  --output-dir outputs/human_grasp_affordance \
  --affordances grasp wrap_grasp \
  --overwrite
```

Useful selection options include:

```text
--splits train val test       Source splits to export
--objects SHAPE_ID ...        Optional shape-ID allow-list
--classes knife mug ...       Optional semantic-class allow-list
--mask-threshold 0.5          Convert continuous scores to a Boolean mask
--normal-neighbors 30         Neighborhood size for PCA normal estimation
--max-objects N               Limit the export for testing
```

### Output format

Each selected shape is stored under its LASO `shape_id`:

```text
outputs/human_grasp_affordance/
├── <shape_id>/
│   ├── affordance.npz
│   ├── affordance.ply
│   └── metadata.json
└── manifest.json
```

`affordance.npz` contains:

```text
points                     float32 [N,3]
normals                    float32 [N,3], estimated using local PCA
affordance_score           float32 [N], source LASO mask score
affordance_mask            bool [N], score >= mask threshold
source_affordance_masks    float32 [A,N]
source_affordance_names    unicode [A]
```

The colored `affordance.ply` is intended for visualization. Cyan represents a
low score, yellow an intermediate score, and red a high score.

LASO coordinates are normalized and unitless. Its affordance scores are
source-provided labels, not metric distance to a hand, measured contact,
pressure, or force. Normals are estimated because LASO does not include them.

### Load an export in Easy Handover

The exported directory can be passed directly to the existing dataset loader:

```python
from easy_handover.utils.data_utils import YCBAffordanceDataset

dataset = YCBAffordanceDataset(
    "/ros2_ws/not-ros-pkg/laso-reviewer/outputs/human_grasp_affordance",
    num_points=1024,
    random_sample=True,
    random_z_rotation=True,
)

sample = dataset[0]
print(sample["object_id"])
print(sample["points"].shape)           # [1024, 3]
print(sample["normals"].shape)          # [1024, 3]
print(sample["affordance_mask"].shape)  # [1024]
```
