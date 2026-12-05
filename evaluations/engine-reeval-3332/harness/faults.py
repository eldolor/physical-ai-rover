# SPDX-License-Identifier: AGPL-3.0-only
# Copyright (C) 2026 Anshu Gaind
"""3.332.R1 (sensor layer, 3.339.A): E5's sensor faults and delays.

3.332's E5: "each fault can be switched on per sensor and is seeded":
* dropouts on dark and glossy surfaces;
* the floor band blind on glossy floor;
* the stand-in's recall and false positives per class (0.8 and 0.05,
  `[PLACEHOLDER]`s, 3.74);
* each sensor's age at decision time (perception median 61 ms and p90
  110 ms at 15 W, 3.33; under load 67-83 ms and 124-141 ms);
* the floor band's near blind zone.
"Threshold: every fault applies, and a seeded run is bit-identical in 10
fresh processes (H12)."

    f = faults.Faults(P, spec, seed)       # spec {sensor: {fault: on}}; sensors.Rig(faults=f)

Sensors and their faults (`FAULTS`); a fault missing from the spec is off,
an unknown one raises:

| sensor  | faults |
|---|---|
| scan    | `dropout_dark`, `dropout_glossy`, `age` |
| depth   | `dropout_dark`, `dropout_glossy`, `band_blind_on_gloss`, `near_blind`, `age` |
| camera  | `recall`, `false_positive`, `age` |
| imu     | `age` |
| wheels  | `age` |

The rates are `sensors.faults` in params.json (F4). How each applies:
* **dark and glossy dropouts:** a return off a material is lost with
  probability `1 - (1 - dropout_dark * dark) (1 - dropout_glossy * gloss)`
  (`dark` a bool, `gloss` 0..1, the material's tags);
* **the band blind on glossy floor:** a depth pixel on the floor is lost
  with probability `band_blind_on_gloss * gloss` (3.222: polished hardwood
  returned 0.01-0.35 of its near floor where the glare lay);
* **near blind zone:** the stereo's blind wedge (3.222 amendment 7): floor
  near on the right whose match in the left image falls past its edge never
  returns. Built by `robot/oakd_depth.py` itself (`DepthGeometry._wedge`)
  with the board's calibrated baseline `NEAR_BLIND_BASELINE_CM`;
* **recall / false positives:** each object in frame is kept with
  probability `recall`; per frame and per class a false detection appears
  with probability `false_positive`, a box at a seeded place in the frame;
* **age:** each decision reads the newest reading at least `age` old, the
  age drawn per read from a log-normal through the median and p90
  (`age: "nominal"`: 61 / 110 ms; `age: "load"`: a median and p90 drawn
  once per run, seeded, from 67-83 and 124-141 ms). `age: <ms>` fixes it.

Every draw comes from `rng(sensor, k)`: numpy's PCG64 seeded by (the run's
seed, the sensor, the frame or read index), so a run's faults depend only on
its seed and its own frame count -- never on the process, the clock or the
order other sensors were read in.
"""

from __future__ import annotations

import math
import zlib

import numpy as np

FAULTS = {
    "scan": ("dropout_dark", "dropout_glossy", "age"),
    "depth": ("dropout_dark", "dropout_glossy", "band_blind_on_gloss", "near_blind", "age"),
    "camera": ("recall", "false_positive", "age"),
    "imu": ("age",),
    "wheels": ("age",),
}
# 3.222's calibration: the OAK-D Lite's stereo baseline, 7.5 cm (the board's
# calibration, 2026-11-29, "calibration baseline 7.5 cm"). Not in params.json
# (the harness's file holds no stereo baseline); used only by `near_blind`.
NEAR_BLIND_BASELINE_CM = 7.5
Z90 = 1.2815515655446004            # the standard normal's 90th percentile


def _sid(sensor: str) -> int:
    return zlib.crc32(sensor.encode()) & 0x7FFFFFFF


class Faults:
    def __init__(self, P: dict, spec: dict | None, seed: int = 0):
        self.P, self.seed = P, int(seed)
        self.rates = P["sensors"]["faults"]
        self.spec = {}
        for sensor, faults in (spec or {}).items():
            if sensor not in FAULTS:
                raise ValueError(f"unknown sensor {sensor!r}; one of {sorted(FAULTS)}")
            for name, on in faults.items():
                if name not in FAULTS[sensor]:
                    raise ValueError(f"{sensor} has no fault {name!r}; one of {FAULTS[sensor]}")
            self.spec[sensor] = {k: v for k, v in faults.items() if v not in (False, None, 0)}
        self._age_params = {}
        for sensor in self.spec:
            a = self.spec[sensor].get("age")
            if a is not None:
                self._age_params[sensor] = self._age_dist(sensor, a)

    def on(self, sensor: str, fault: str) -> bool:
        return fault in self.spec.get(sensor, {})

    def rng(self, sensor: str, k: int, salt: int = 0) -> np.random.Generator:
        return np.random.default_rng([self.seed, _sid(sensor), int(k), int(salt)])

    # -- ages ------------------------------------------------------------------
    def _age_dist(self, sensor: str, how):
        """(median s, p90 s) or a fixed age (s, s)."""
        a = self.rates["age_ms"]
        if how is True or how == "nominal":
            return a["median"] / 1000.0, a["p90"] / 1000.0
        if how == "load":
            r = self.rng(sensor, 0, salt=1)
            med = r.uniform(*a["load_median"])
            p90 = r.uniform(*a["load_p90"])
            return med / 1000.0, p90 / 1000.0
        if isinstance(how, (int, float)) and not isinstance(how, bool):
            return float(how) / 1000.0, float(how) / 1000.0
        raise ValueError(f"age {how!r}: true, 'nominal', 'load' or milliseconds")

    def age(self, sensor: str, k: int) -> float:
        """The age (s) of the reading a decision k uses for this sensor; 0
        with the fault off."""
        if sensor not in self._age_params:
            return 0.0
        med, p90 = self._age_params[sensor]
        if p90 <= med:
            return med
        sigma = math.log(p90 / med) / Z90
        return float(med * math.exp(sigma * self.rng(sensor, k, salt=2).standard_normal()))

    # -- returns ---------------------------------------------------------------
    def drop_mask(self, sensor: str, k: int, materials, P_materials: dict,
                  floor=None) -> np.ndarray:
        """Which returns of frame k are lost (bool, the shape of
        `materials`, an array of material names; '' a miss, 'rover' the
        Rover). `floor`: which returns are the floor (for the band's glossy
        blindness)."""
        mats = np.asarray(materials, dtype=object)
        p = np.zeros(mats.shape)
        sp = self.spec.get(sensor, {})
        if not sp:
            return np.zeros(mats.shape, dtype=bool)
        dark = np.zeros(mats.shape)
        gloss = np.zeros(mats.shape)
        for name in set(mats.ravel().tolist()):
            if name in P_materials:
                sel = mats == name
                dark[sel] = 1.0 if P_materials[name]["dark"] else 0.0
                gloss[sel] = float(P_materials[name]["gloss"])
        keep = np.ones(mats.shape)
        if "dropout_dark" in sp:
            keep *= 1.0 - self.rates["dropout_dark"] * dark
        if "dropout_glossy" in sp:
            keep *= 1.0 - self.rates["dropout_glossy"] * gloss
        if "band_blind_on_gloss" in sp and floor is not None:
            keep *= 1.0 - self.rates["band_blind_on_gloss"] * gloss * np.asarray(floor, dtype=float)
        p = 1.0 - keep
        if not p.any():
            return np.zeros(mats.shape, dtype=bool)
        return self.rng(sensor, k).random(mats.shape) < p

    # -- the camera stand-in -----------------------------------------------------
    def detections(self, k: int, objects: list, classes: tuple, width: int,
                   height: int) -> list:
        """Frame k's detector output from the objects truly in frame."""
        sp = self.spec.get("camera", {})
        if not sp:
            return objects
        r = self.rng("camera", k)
        out = []
        for ob in objects:
            u = r.random()
            if "recall" in sp and ob.get("class") and u >= self.rates["recall"]:
                continue
            out.append(ob)
        if "false_positive" in sp:
            for c in classes:
                if r.random() < self.rates["false_positive"]:
                    u0, v0 = r.uniform(0, width * 0.8), r.uniform(height * 0.3, height * 0.9)
                    bw, bh = r.uniform(20, width * 0.2), r.uniform(20, height * 0.2)
                    out.append({"name": "", "class": c, "false_positive": True,
                                "box": (float(u0), float(v0), float(min(width - 1, u0 + bw)),
                                        float(min(height - 1, v0 + bh))),
                                "floor_point": None})
        return out
