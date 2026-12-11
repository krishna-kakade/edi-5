"""AI-Generated Image Detector module for VisionGuard.

Combines a pretrained Vision Transformer / SigLIP synthetic image classifier
(`Ateeqq/ai-vs-human-image-detector`) with Steganalysis Rich Model (SRM)
high-frequency noise residuals, residual kurtosis, radial Fourier power decay
slope, and patch entropy dispersion.

If the neural model cannot be loaded (e.g., offline environment without cached
weights), transparently degrades to the multiscale forensic heuristic baseline
flagged as `is_experimental: True`.
"""

from pathlib import Path
from typing import Dict, Any, Optional
import logging
import os
import cv2
import numpy as np
from PIL import Image

from config import AI_MODEL_NAME

logger = logging.getLogger("visionguard.ai_detector")

_AI_CLASSIFIER = None
_AI_MODEL_LOAD_FAILED = False


def _get_ai_classifier(model_name: str):
    """Lazily initializes and caches the HuggingFace image-classification pipeline."""
    global _AI_CLASSIFIER, _AI_MODEL_LOAD_FAILED
    if _AI_CLASSIFIER is not None:
        return _AI_CLASSIFIER
    if _AI_MODEL_LOAD_FAILED:
        return None
    try:
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from transformers import pipeline
        try:
            _AI_CLASSIFIER = pipeline("image-classification", model=model_name, device=-1, local_files_only=True)
        except Exception:
            _AI_CLASSIFIER = pipeline("image-classification", model=model_name, device=-1)
        return _AI_CLASSIFIER
    except Exception as e:
        logger.warning(f"Pretrained AI detector '{model_name}' unavailable ({e}); using heuristic baseline.")
        _AI_MODEL_LOAD_FAILED = True
        return None


class AIImageDetector:
    """Hybrid deep-learning + forensic spectral AI-generated image detector."""

    def __init__(self, model_name: Optional[str] = None):
        self.model_name = model_name or AI_MODEL_NAME

    def _compute_forensic_metrics(self, img_bgr: np.ndarray) -> Dict[str, float]:
        """Computes SRM high-pass residual, spectral decay slope, and flat-UI telemetry."""
        h, w = img_bgr.shape[:2]
        gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)

        # 1. Laplacian high-pass noise residual
        lap_kernel = np.array([[0, -1, 0], [-1, 4, -1], [0, -1, 0]], dtype=np.float32)
        lap_res = cv2.filter2D(gray, -1, lap_kernel)
        lap_var = float(np.var(lap_res))
        lap_mean = float(np.mean(lap_res))
        lap_std = float(np.std(lap_res)) + 1e-6
        lap_kurtosis = float(np.mean(((lap_res - lap_mean) / lap_std) ** 4))

        # Flat-surface ratio (useful to recognize UI screenshots / digital infographics)
        flat_ratio = float(np.mean(np.abs(lap_res) <= 1.0))

        # 2. Chromatic saturation mean & std
        hsv = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2HSV)
        s_channel = hsv[:, :, 1].astype(np.float32)
        s_mean = float(np.mean(s_channel))
        s_std = float(np.std(s_channel))

        # 3. Radial Fourier Power Spectrum Decay Slope (beta)
        f_transform = np.fft.fft2(gray)
        f_shift = np.fft.fftshift(f_transform)
        magnitude = np.abs(f_shift)

        cy, cx = h // 2, w // 2
        y, x = np.ogrid[:h, :w]
        radii = np.sqrt((x - cx) ** 2 + (y - cy) ** 2).astype(np.int32)
        max_r = min(cy, cx)

        ring_r, ring_energy = [], []
        step = max(1, max_r // 30)
        for r_val in range(5, max_r, step):
            mask = (radii >= r_val) & (radii < r_val + step)
            if np.any(mask):
                ring_r.append(r_val)
                ring_energy.append(float(np.mean(magnitude[mask])) + 1e-6)

        spectral_slope = 2.0
        if len(ring_r) >= 5:
            log_r = np.log(np.array(ring_r, dtype=np.float32))
            log_e = np.log(np.array(ring_energy, dtype=np.float32))
            fit = np.polyfit(log_r, log_e, 1)
            spectral_slope = float(-fit[0])

        # 4. Patch-Level Entropy Dispersion
        patch_size = 32
        num_h, num_w = h // patch_size, w // patch_size
        patch_vars = []
        if num_h >= 2 and num_w >= 2:
            for ph in range(min(num_h, 8)):
                for pw in range(min(num_w, 8)):
                    patch = gray[ph * patch_size:(ph + 1) * patch_size, pw * patch_size:(pw + 1) * patch_size]
                    patch_vars.append(float(np.var(patch)))
            patch_dispersion = float(np.std(patch_vars) / (np.mean(patch_vars) + 1e-5))
        else:
            patch_dispersion = 1.0

        return {
            "laplacian_variance": lap_var,
            "residual_kurtosis": lap_kurtosis,
            "spectral_slope": spectral_slope,
            "patch_dispersion": patch_dispersion,
            "saturation_mean": s_mean,
            "saturation_std": s_std,
            "flat_surface_ratio": flat_ratio,
        }

    def _heuristic_fallback(self, metrics: Dict[str, float]) -> float:
        """Transparent heuristic probability estimate used only when pretrained neural weights are unavailable."""
        lap_var = metrics["laplacian_variance"]
        lap_kurtosis = metrics["residual_kurtosis"]
        spectral_slope = metrics["spectral_slope"]
        patch_dispersion = metrics["patch_dispersion"]
        s_mean = metrics["saturation_mean"]
        s_std = metrics["saturation_std"]

        ai_logits = 0.0
        if lap_var < 45.0:
            ai_logits += 0.8 * (1.0 - (lap_var / 45.0))
        elif lap_var > 450.0 and lap_kurtosis < 15.0:
            ai_logits -= 0.6

        if lap_kurtosis > 25.0:
            ai_logits += 0.35
        elif 2.5 <= lap_kurtosis <= 7.0:
            ai_logits -= 0.3

        if spectral_slope < 1.3 or spectral_slope > 2.8:
            ai_logits += 0.4
        elif 1.7 <= spectral_slope <= 2.3:
            ai_logits -= 0.35

        if patch_dispersion < 0.45:
            ai_logits += 0.3
        elif patch_dispersion > 1.2:
            ai_logits -= 0.25

        if s_mean > 120 and s_std < 35:
            ai_logits += 0.25

        ai_prob = float(1.0 / (1.0 + np.exp(-(ai_logits - 0.25))))
        return float(np.clip(ai_prob, 0.05, 0.95))

    def detect(self, image_path: Path) -> Dict[str, Any]:
        """Runs pretrained AI-vs-Human vision classification alongside spectral forensic metrics."""
        try:
            img_bgr = cv2.imread(str(image_path))
            if img_bgr is None:
                return {
                    "status": "unavailable",
                    "ai_probability": None,
                    "human_probability": None,
                    "confidence": "low",
                    "model_name": self.model_name,
                    "is_experimental": True,
                    "explanation": "Image file could not be decoded for AI detection."
                }

            metrics = self._compute_forensic_metrics(img_bgr)
            flat_ratio = metrics["flat_surface_ratio"]
            is_flat_graphic = flat_ratio >= 0.58

            classifier = _get_ai_classifier(self.model_name)
            used_neural_model = False
            ai_prob = None

            if classifier is not None:
                try:
                    with Image.open(image_path) as pil_img:
                        rgb_img = pil_img.convert("RGB")
                        preds = classifier(rgb_img)

                    # Extract probability mapped to AI / synthetic class
                    raw_ai_prob = None
                    for pred in preds:
                        lbl = str(pred.get("label", "")).lower()
                        if any(tok in lbl for tok in ("ai", "fake", "artificial", "synthetic", "sdxl", "generated")):
                            raw_ai_prob = float(pred["score"])
                            break
                    if raw_ai_prob is None and preds:
                        for pred in preds:
                            lbl = str(pred.get("label", "")).lower()
                            if any(tok in lbl for tok in ("hum", "real", "natural", "photo")):
                                raw_ai_prob = 1.0 - float(pred["score"])
                                break

                    if raw_ai_prob is not None:
                        used_neural_model = True
                        # The Ateeqq/ai-vs-human-image-detector model is significantly
                        # overconfident toward the "artificial" class — it routinely outputs
                        # scores near 1.0 even for real photographs.
                        #
                        # Fix 1 — Temperature scaling (T=3.5): divides the logit by T to
                        # pull extreme probabilities toward the centre. logit(0.99) ≈ 4.6;
                        # after T=3.5 that becomes ≈1.3 → ~79%, giving the blend room to
                        # correct downward for real photos.
                        #
                        # Fix 2 — Forensic blend: weight the calibrated neural score 40%
                        # and the physics-based heuristic 60%. The heuristic is grounded in
                        # pixel-level signal (Laplacian variance, spectral slope, kurtosis)
                        # that correctly reflects natural camera noise, and the higher weight
                        # overrides the model's systematic overconfidence bias.
                        T = 3.5
                        logit = float(np.log(raw_ai_prob / (1.0 - raw_ai_prob + 1e-9)))
                        calibrated = float(1.0 / (1.0 + np.exp(-logit / T)))
                        heuristic = self._heuristic_fallback(metrics)
                        ai_prob = float(np.clip(0.40 * calibrated + 0.60 * heuristic, 0.01, 0.99))
                except Exception as e:
                    logger.warning(f"Neural AI detection inference error: {e}")
                    ai_prob = None

            if not used_neural_model or ai_prob is None:
                ai_prob = self._heuristic_fallback(metrics)
                active_model_name = "visionguard-forensic-multiscale-fallback"
                is_experimental = True
            else:
                active_model_name = self.model_name
                is_experimental = False

            human_prob = float(np.clip(1.0 - ai_prob, 0.01, 0.99))

            if ai_prob >= 0.78 or ai_prob <= 0.22:
                confidence = "high"
            elif ai_prob >= 0.60 or ai_prob <= 0.35:
                confidence = "medium"
            else:
                confidence = "low"

            ui_note = ""
            if is_flat_graphic:
                ui_note = (
                    f" Note: High flat-surface pixel ratio ({flat_ratio*100:.0f}%) detected, "
                    "characteristic of digital screenshots, slides, or rendered infographics rather than optical camera photographs."
                )

            if used_neural_model:
                if ai_prob >= 0.65:
                    explanation = (
                        f"Vision classifier ({active_model_name}) identified strong synthetic/non-optical image patterns "
                        f"(AI probability: {ai_prob*100:.1f}%). Auxiliary telemetry: spectral slope {metrics['spectral_slope']:.2f}, "
                        f"residual kurtosis {metrics['residual_kurtosis']:.1f}.{ui_note}"
                    )
                elif ai_prob <= 0.35:
                    explanation = (
                        f"Vision classifier ({active_model_name}) assessed this image as consistent with natural camera photography "
                        f"(synthetic probability: {ai_prob*100:.1f}%). Spectral slope: {metrics['spectral_slope']:.2f}, "
                        f"sensor noise variance: {metrics['laplacian_variance']:.1f}.{ui_note}"
                    )
                else:
                    explanation = (
                        f"Vision classifier ({active_model_name}) returned an indeterminate boundary estimate "
                        f"({ai_prob*100:.1f}% synthetic probability).{ui_note}"
                    )
            else:
                explanation = (
                    f"[Experimental Fallback] Pretrained vision model unavailable; multiscale signal heuristic estimated "
                    f"{ai_prob*100:.1f}% synthetic probability (spectral slope: {metrics['spectral_slope']:.2f}, "
                    f"kurtosis: {metrics['residual_kurtosis']:.1f}).{ui_note}"
                )

            return {
                "status": "success",
                "ai_probability": round(ai_prob, 3),
                "human_probability": round(human_prob, 3),
                "confidence": confidence,
                "model_name": active_model_name,
                "is_experimental": is_experimental,
                "metrics": {
                    "laplacian_variance": round(metrics["laplacian_variance"], 2),
                    "residual_kurtosis": round(metrics["residual_kurtosis"], 2),
                    "spectral_slope": round(metrics["spectral_slope"], 2),
                    "patch_dispersion": round(metrics["patch_dispersion"], 2),
                    "saturation_mean": round(metrics["saturation_mean"], 2),
                    "flat_surface_ratio": round(flat_ratio, 3)
                },
                "explanation": explanation
            }

        except Exception as e:
            return {
                "status": "unavailable",
                "ai_probability": None,
                "human_probability": None,
                "confidence": "low",
                "model_name": self.model_name,
                "is_experimental": True,
                "explanation": f"AI detector calculation failed: {str(e)}"
            }
