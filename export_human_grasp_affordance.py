#!/usr/bin/env python3
"""Export LASO source affordance masks as point-aligned training samples.

LASO provides normalized XYZ point clouds and continuous, source-provided
affordance masks. It does not provide metric meshes, hand poses, contact
distances, or normals. This exporter preserves LASO coordinates and mask scores,
creates a Boolean mask using a configurable threshold, and estimates normals
with local PCA so the result can use the same model interface as the YCB export.

LASO pickle files must be trusted: loading a pickle can execute arbitrary code.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
from collections import defaultdict
from pathlib import Path
from typing import Iterable

import numpy as np
from scipy.spatial import cKDTree


SCHEMA = "laso-human-grasp-affordance/v1"
SPLITS = ("train", "val", "test")


def atomic_json(path: Path, document: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(document, indent=2, sort_keys=True) + "\n")
    os.replace(temporary, path)


def atomic_npz(path: Path, **arrays: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("wb") as stream:
        np.savez_compressed(stream, **arrays)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def colors_from_score(score: np.ndarray) -> np.ndarray:
    """Use the same cyan-to-yellow-to-red map as the YCB exporter."""
    value = np.clip(score, 0.0, 1.0)
    red = np.clip(2.0 * value, 0.0, 1.0)
    green = np.clip(2.0 - 2.0 * value, 0.0, 1.0)
    blue = np.clip(1.0 - 2.0 * value, 0.0, 1.0)
    return np.rint(np.column_stack((red, green, blue)) * 255).astype(np.uint8)


def estimate_normals(points: np.ndarray, neighbors: int = 30) -> np.ndarray:
    """Estimate outward-oriented normals using PCA of local neighborhoods."""
    points = np.asarray(points, dtype=np.float32)
    if points.ndim != 2 or points.shape[1:] != (3,):
        raise ValueError(f"points must have shape [N, 3], got {points.shape}")
    if len(points) < 3:
        raise ValueError("at least three points are required to estimate normals")
    if not np.isfinite(points).all():
        raise ValueError("points contain non-finite values")

    k = min(max(int(neighbors), 3), len(points))
    indices = cKDTree(points).query(points, k=k, workers=-1)[1]
    neighborhoods = points[indices]
    centered = neighborhoods - neighborhoods.mean(axis=1, keepdims=True)
    covariance = np.einsum("nki,nkj->nij", centered, centered) / float(k)
    _, eigenvectors = np.linalg.eigh(covariance)
    normals = eigenvectors[:, :, 0]

    # PCA normal signs are arbitrary. Orient approximately away from the cloud
    # centroid; this is deterministic and adequate for an object-only encoder.
    outward = points - points.mean(axis=0, keepdims=True)
    flip = np.einsum("ni,ni->n", normals, outward) < 0
    normals[flip] *= -1.0
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(lengths, 1e-12)
    return normals.astype(np.float32)


def combine_affordance_masks(
    masks: Iterable[np.ndarray],
    point_count: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Return source masks and their per-point maximum union score."""
    prepared = []
    for mask in masks:
        array = np.asarray(mask, dtype=np.float32).reshape(-1)
        if array.shape != (point_count,):
            raise ValueError(
                f"affordance mask has shape {array.shape}; expected ({point_count},)"
            )
        if not np.isfinite(array).all():
            raise ValueError("affordance mask contains non-finite values")
        prepared.append(np.clip(array, 0.0, 1.0))
    if not prepared:
        raise ValueError("no selected affordance masks were supplied")
    stacked = np.stack(prepared).astype(np.float32)
    return stacked, stacked.max(axis=0).astype(np.float32)


def write_ply(
    path: Path,
    points: np.ndarray,
    normals: np.ndarray,
    score: np.ndarray,
    mask: np.ndarray,
) -> None:
    """Write an ASCII colored PLY with scalar affordance properties."""
    colors = colors_from_score(score)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        stream.write("ply\nformat ascii 1.0\n")
        stream.write(f"element vertex {len(points)}\n")
        for name in ("x", "y", "z", "nx", "ny", "nz"):
            stream.write(f"property float {name}\n")
        for name in ("red", "green", "blue"):
            stream.write(f"property uchar {name}\n")
        stream.write("property float affordance_score\n")
        stream.write("property uchar affordance_mask\nend_header\n")
        for point, normal, color, soft, hard in zip(points, normals, colors, score, mask):
            values = [*point, *normal, *color, soft, int(hard)]
            stream.write(
                "{:.9g} {:.9g} {:.9g} {:.9g} {:.9g} {:.9g} "
                "{} {} {} {:.9g} {}\n".format(*values)
            )
    os.replace(temporary, path)


def load_pickle(path: Path):
    # The caller explicitly points this exporter at trusted LASO distribution
    # files. Never call this function on an untrusted pickle.
    with path.open("rb") as stream:
        return pickle.load(stream)


def source_digest(points: np.ndarray, masks: np.ndarray) -> str:
    digest = hashlib.sha256()
    digest.update(np.ascontiguousarray(points).tobytes())
    digest.update(np.ascontiguousarray(masks).tobytes())
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    project = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=project / "data" / "LASO_dataset",
        help="Directory containing objects_SPLIT.pkl and anno_SPLIT.pkl",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=project / "outputs" / "human_grasp_affordance",
    )
    parser.add_argument("--splits", nargs="+", choices=SPLITS, default=list(SPLITS))
    parser.add_argument(
        "--affordances",
        nargs="+",
        default=["grasp"],
        help="LASO affordance names to combine by per-point maximum",
    )
    parser.add_argument("--mask-threshold", type=float, default=0.5)
    parser.add_argument("--normal-neighbors", type=int, default=30)
    parser.add_argument("--objects", nargs="*", help="Optional LASO shape_id allow-list")
    parser.add_argument("--classes", nargs="*", help="Optional semantic-class allow-list")
    parser.add_argument("--max-objects", type=int)
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    if not 0.0 <= args.mask_threshold <= 1.0:
        parser.error("--mask-threshold must be in [0, 1]")
    if args.normal_neighbors < 3:
        parser.error("--normal-neighbors must be at least 3")
    if args.max_objects is not None and args.max_objects < 1:
        parser.error("--max-objects must be positive")
    return args


def main() -> None:
    args = parse_args()
    dataset_root = args.dataset.resolve()
    output_root = args.output_dir.resolve()
    selected_affordances = list(dict.fromkeys(args.affordances))
    object_filter = None if args.objects is None else set(args.objects)
    class_filter = None if args.classes is None else set(args.classes)

    manifest = {
        "schema": SCHEMA,
        "source_data_root": str(dataset_root),
        "settings": {
            "splits": args.splits,
            "affordances": selected_affordances,
            "mask_threshold": args.mask_threshold,
            "normal_neighbors": args.normal_neighbors,
            "objects": args.objects,
            "classes": args.classes,
        },
        "objects": [],
        "summary": {
            "exported": 0,
            "reused_existing": 0,
            "skipped_without_selected_affordance": 0,
        },
    }
    seen_shape_ids: set[str] = set()
    selected_count = 0

    for split in args.splits:
        object_path = dataset_root / f"objects_{split}.pkl"
        annotation_path = dataset_root / f"anno_{split}.pkl"
        if not object_path.is_file() or not annotation_path.is_file():
            raise FileNotFoundError(f"LASO split files are missing for {split!r}")

        objects = load_pickle(object_path)
        annotations = load_pickle(annotation_path)
        grouped: dict[str, list[dict]] = defaultdict(list)
        classes_by_shape: dict[str, str] = {}
        for annotation in annotations:
            shape_id = str(annotation["shape_id"])
            classes_by_shape[shape_id] = str(annotation["class"])
            if str(annotation["affordance"]) in selected_affordances:
                grouped[shape_id].append(annotation)

        for shape_id in sorted(objects):
            shape_id = str(shape_id)
            object_class = classes_by_shape.get(shape_id, "unknown")
            if object_filter is not None and shape_id not in object_filter:
                continue
            if class_filter is not None and object_class not in class_filter:
                continue
            selected_annotations = grouped.get(shape_id, [])
            if not selected_annotations:
                manifest["summary"]["skipped_without_selected_affordance"] += 1
                continue
            if shape_id in seen_shape_ids:
                raise ValueError(f"shape_id occurs in more than one selected split: {shape_id}")
            seen_shape_ids.add(shape_id)
            if args.max_objects is not None and selected_count >= args.max_objects:
                break
            selected_count += 1

            target = output_root / shape_id
            npz_path = target / "affordance.npz"
            ply_path = target / "affordance.ply"
            metadata_path = target / "metadata.json"
            if npz_path.is_file() and metadata_path.is_file() and not args.overwrite:
                metadata = json.loads(metadata_path.read_text())
                manifest["objects"].append(
                    {
                        "object_id": shape_id,
                        "class": object_class,
                        "split": split,
                        "status": "completed_existing",
                        "positive_points": metadata["positive_points"],
                        "positive_fraction": metadata["positive_fraction"],
                    }
                )
                manifest["summary"]["reused_existing"] += 1
                continue

            points = np.asarray(objects[shape_id], dtype=np.float32)
            if points.ndim != 2 or points.shape[1] < 3:
                raise ValueError(f"{split}/{shape_id}: invalid point array {points.shape}")
            points = np.ascontiguousarray(points[:, :3], dtype=np.float32)
            source_masks, score = combine_affordance_masks(
                [annotation["mask"] for annotation in selected_annotations], len(points)
            )
            mask = score >= args.mask_threshold
            normals = estimate_normals(points, args.normal_neighbors)
            affordance_names = np.asarray(
                [str(annotation["affordance"]) for annotation in selected_annotations]
            )

            atomic_npz(
                npz_path,
                points=points,
                normals=normals,
                affordance_score=score,
                affordance_mask=mask,
                source_affordance_masks=source_masks,
                source_affordance_names=affordance_names,
            )
            write_ply(ply_path, points, normals, score, mask)

            positive_points = int(mask.sum())
            metadata = {
                "schema": SCHEMA,
                "object_id": shape_id,
                "class": object_class,
                "split": split,
                "num_object_points": int(len(points)),
                "selected_affordances": affordance_names.tolist(),
                "mask_threshold": args.mask_threshold,
                "positive_points": positive_points,
                "positive_fraction": positive_points / float(len(points)),
                "minimum_affordance_score": float(score.min()),
                "maximum_affordance_score": float(score.max()),
                "normal_estimation": f"local PCA with k={min(args.normal_neighbors, len(points))}",
                "units": "LASO normalized source coordinates; physical scale is unavailable",
                "label_definition": (
                    "Source-provided LASO affordance mask; not hand-surface distance, "
                    "measured contact, pressure, or force. Multiple selected masks are "
                    "combined by per-point maximum."
                ),
                "arrays": {
                    "points": "float32 [N,3]",
                    "normals": "float32 [N,3], estimated",
                    "affordance_score": "float32 [N], source mask union",
                    "affordance_mask": "bool [N], affordance_score >= mask_threshold",
                    "source_affordance_masks": "float32 [A,N]",
                    "source_affordance_names": "unicode [A]",
                },
                "source_objects_pickle": str(object_path),
                "source_annotations_pickle": str(annotation_path),
                "source_sha256": source_digest(points, source_masks),
            }
            atomic_json(metadata_path, metadata)
            manifest["objects"].append(
                {
                    "object_id": shape_id,
                    "class": object_class,
                    "split": split,
                    "status": "completed",
                    "positive_points": positive_points,
                    "positive_fraction": metadata["positive_fraction"],
                }
            )
            manifest["summary"]["exported"] += 1
            print(
                f"[{split}] {object_class}/{shape_id}: "
                f"{positive_points}/{len(points)} positive points"
            )
        if args.max_objects is not None and selected_count >= args.max_objects:
            break

    manifest["summary"]["selected_objects"] = selected_count
    atomic_json(output_root / "manifest.json", manifest)
    print(json.dumps(manifest["summary"], sort_keys=True))
    print(f"Output: {output_root}")


if __name__ == "__main__":
    main()
