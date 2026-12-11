"""Copy-Move Forgery Detection module for VisionGuard.

Uses keypoint feature matching (SIFT/ORB) with Lowe's ratio test, spatial distance
constraints, and translation displacement vector clustering to identify cloned regions.
"""

from pathlib import Path
from typing import Dict, Any, List, Tuple
import cv2
import numpy as np


def detect_copy_move(
    image_path: Path,
    output_dir: Path,
    min_spatial_distance: float = 35.0,
    max_features: int = 2000
) -> Dict[str, Any]:
    """Detects duplicated / cloned image regions using feature keypoint self-matching."""
    output_dir.mkdir(parents=True, exist_ok=True)
    vis_output_path = output_dir / "copy_move.png"

    try:
        img_bgr = cv2.imread(str(image_path))
        if img_bgr is None:
            return {
                "status": "unavailable",
                "score": None,
                "confidence": "low",
                "explanation": "Image file could not be decoded by OpenCV for copy-move analysis.",
                "visualization_path": None,
                "artifact_name": None
            }

        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)

        # Prefer SIFT if available, otherwise ORB
        detector = None
        matcher = None
        is_sift = False

        try:
            detector = cv2.SIFT_create(nfeatures=max_features, contrastThreshold=0.03)
            matcher = cv2.BFMatcher(cv2.NORM_L2)
            is_sift = True
        except Exception:
            detector = cv2.ORB_create(nfeatures=max_features)
            matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

        keypoints, descriptors = detector.detectAndCompute(gray, None)

        if descriptors is None or len(keypoints) < 15:
            cv2.imwrite(str(vis_output_path), img_bgr)
            return {
                "status": "success",
                "score": 85.0,
                "confidence": "low",
                "match_count": 0,
                "suspicious_clusters": 0,
                "explanation": "Insufficient feature keypoints detected for copy-move analysis (e.g. flat color or low texture).",
                "visualization_path": str(vis_output_path),
                "artifact_name": "copy_move.png"
            }

        # Find 3 nearest neighbors for each descriptor
        # match_group[0] is self (dist = 0)
        # match_group[1] is 1st closest other
        # match_group[2] is 2nd closest other
        knn_matches = matcher.knnMatch(descriptors, descriptors, k=min(4, len(descriptors)))

        valid_pairs: List[Tuple[cv2.KeyPoint, cv2.KeyPoint, np.ndarray]] = []
        vectors: List[Tuple[float, float]] = []

        ratio_thresh = 0.72 if is_sift else 0.75

        for match_group in knn_matches:
            if len(match_group) < 3:
                continue

            # Identify distinct neighbors excluding self
            other_matches = [m for m in match_group if m.queryIdx != m.trainIdx]
            if len(other_matches) < 2:
                continue

            m1 = other_matches[0]
            m2 = other_matches[1]

            # Lowe's ratio test on the two distinct closest neighbors
            if m1.distance >= ratio_thresh * m2.distance:
                continue

            kp1 = keypoints[m1.queryIdx]
            kp2 = keypoints[m1.trainIdx]

            pt1 = np.array(kp1.pt, dtype=np.float32)
            pt2 = np.array(kp2.pt, dtype=np.float32)
            spatial_dist = float(np.linalg.norm(pt1 - pt2))

            # Must be distinct locations across canvas (not adjacent pixel noise)
            if spatial_dist > min_spatial_distance:
                disp_vector = pt2 - pt1
                valid_pairs.append((kp1, kp2, disp_vector))
                vectors.append((float(disp_vector[0]), float(disp_vector[1])))

        # -------------------------------------------------------------
        # Spatial + Directional Displacement Vector Clustering + Patch NCC
        # Genuine copy-move forgeries possess multiple keypoint pairs that:
        # 1. Share an identical spatial translation vector (angle and length)
        # 2. Are spatially clustered in the source region (contiguous cloned patch)
        # 3. Exhibit high Normalized Cross-Correlation (NCC) in local texture
        # -------------------------------------------------------------
        def _patch_ncc(p1: np.ndarray, p2: np.ndarray, half: int = 7) -> float:
            x1, y1 = int(round(p1[0])), int(round(p1[1]))
            x2, y2 = int(round(p2[0])), int(round(p2[1]))
            gh, gw = gray.shape
            if (x1 - half < 0 or x1 + half + 1 > gw or y1 - half < 0 or y1 + half + 1 > gh or
                x2 - half < 0 or x2 + half + 1 > gw or y2 - half < 0 or y2 + half + 1 > gh):
                return 0.0
            a = gray[y1 - half:y1 + half + 1, x1 - half:x1 + half + 1].astype(np.float32)
            b = gray[y2 - half:y2 + half + 1, x2 - half:x2 + half + 1].astype(np.float32)
            a_std, b_std = float(np.std(a)), float(np.std(b))
            if a_std < 3.0 or b_std < 3.0:
                return 0.0
            a_norm = (a - np.mean(a)) / a_std
            b_norm = (b - np.mean(b)) / b_std
            return float(np.mean(a_norm * b_norm))

        ncc_verified_pairs: List[Tuple[cv2.KeyPoint, cv2.KeyPoint, np.ndarray]] = []
        ncc_vectors: List[Tuple[float, float]] = []
        for kp1, kp2, vec in valid_pairs:
            p1 = np.array(kp1.pt, dtype=np.float32)
            p2 = np.array(kp2.pt, dtype=np.float32)
            if _patch_ncc(p1, p2) >= 0.78:
                ncc_verified_pairs.append((kp1, kp2, vec))
                ncc_vectors.append((float(vec[0]), float(vec[1])))

        # Check whether image is a digital UI / document screenshot / infographic
        # (high flat-surface ratio with axis-aligned repeating buttons/icons/typography)
        lap_res = cv2.filter2D(gray.astype(np.float32), -1, np.array([[0, -1, 0], [-1, 4, -1], [0, -1, 0]], dtype=np.float32))
        flat_surface_ratio = float(np.mean(np.abs(lap_res) <= 1.0))
        is_flat_graphic = flat_surface_ratio >= 0.58

        clustered_count = 0
        clustered_pairs = []

        if len(ncc_vectors) >= 4:
            vec_arr = np.array(ncc_vectors, dtype=np.float32)
            pts1_arr = np.array([kp1.pt for kp1, _, _ in ncc_verified_pairs], dtype=np.float32)
            angles = np.arctan2(vec_arr[:, 1], vec_arr[:, 0])
            mags = np.linalg.norm(vec_arr, axis=1)

            for i in range(len(ncc_vectors)):
                dx, dy = abs(float(vec_arr[i, 0])), abs(float(vec_arr[i, 1]))
                # On flat digital UI/infographics, strictly horizontal/vertical shifts are normally grid templates/buttons/glyphs
                if is_flat_graphic and (dx <= 5.0 or dy <= 5.0):
                    continue

                consistent_matches = 0
                for j in range(len(ncc_vectors)):
                    if i != j:
                        # Require BOTH parallel displacement vector AND spatial proximity in source object
                        src_dist = float(np.linalg.norm(pts1_arr[i] - pts1_arr[j]))
                        if src_dist > 160.0 or src_dist < 4.0:
                            continue
                        angle_diff = np.abs(np.arctan2(np.sin(angles[i] - angles[j]), np.cos(angles[i] - angles[j])))
                        mag_diff = abs(mags[i] - mags[j]) / (max(mags[i], mags[j]) + 1e-5)
                        if angle_diff < 0.12 and mag_diff < 0.15:
                            consistent_matches += 1

                # At least 3 other nearby pairs must share the exact parallel translation
                if consistent_matches >= 3:
                    clustered_count += 1
                    clustered_pairs.append(ncc_verified_pairs[i])

        # Visualization output
        vis_img = img_bgr.copy()

        # Draw candidate lines in muted slate/blue, genuine clustered clones in distinct orange/crimson
        for kp1, kp2, _ in valid_pairs[:35]:
            p1 = (int(kp1.pt[0]), int(kp1.pt[1]))
            p2 = (int(kp2.pt[0]), int(kp2.pt[1]))
            cv2.line(vis_img, p1, p2, (180, 140, 60), 1, cv2.LINE_AA)
            cv2.circle(vis_img, p1, 3, (200, 160, 80), -1)
            cv2.circle(vis_img, p2, 3, (200, 160, 80), -1)

        for kp1, kp2, _ in clustered_pairs:
            p1 = (int(kp1.pt[0]), int(kp1.pt[1]))
            p2 = (int(kp2.pt[0]), int(kp2.pt[1]))
            cv2.line(vis_img, p1, p2, (30, 60, 225), 2, cv2.LINE_AA)
            cv2.circle(vis_img, p1, 5, (20, 40, 230), -1)
            cv2.circle(vis_img, p2, 5, (20, 40, 230), -1)

        cv2.imwrite(str(vis_output_path), vis_img)

        # Evaluate score
        if clustered_count >= 6:
            score = 25.0
            confidence = "high"
            explanation = (
                f"Suspicious cloned structures confirmed: {clustered_count} feature pairs share identical translation displacement vectors. "
                "Strong indication of copy-move cloning or duplicated visual objects."
            )
        elif clustered_count >= 3:
            score = 52.0
            confidence = "medium"
            explanation = (
                f"Possible duplicated regions detected: {clustered_count} feature pairs exhibit aligned spatial displacement. "
                "May indicate cloning or natural repetitive scene symmetry."
            )
        elif len(valid_pairs) > 18:
            score = 72.0
            confidence = "medium"
            explanation = (
                f"Detected {len(valid_pairs)} scattered keypoint matches across the image. "
                "Matches lack parallel vector clustering, characteristic of natural repetitive textures (brickwork, foliage, textiles)."
            )
        else:
            score = 92.0
            confidence = "high"
            explanation = (
                "Insufficient evidence for copy-move manipulation. "
                "Feature keypoint matching revealed no correlated duplicated regions."
            )

        return {
            "status": "success",
            "score": score,
            "confidence": confidence,
            "match_count": len(valid_pairs),
            "suspicious_clusters": clustered_count,
            "visualization_path": str(vis_output_path),
            "artifact_name": "copy_move.png",
            "explanation": explanation
        }

    except Exception as e:
        return {
            "status": "unavailable",
            "score": None,
            "confidence": "low",
            "explanation": f"Copy-move analysis encountered an error: {str(e)}",
            "visualization_path": None,
            "artifact_name": None
        }
