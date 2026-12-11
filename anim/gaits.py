# SPDX-License-Identifier: GPL-3.0-or-later
"""Load and validate gait files (data/gaits/<body_plan>.json). Pure Python."""

import json
from pathlib import Path

from ..rig import names
from ..rig.loader import RigDataError

SCHEMA_VERSION = 1
GAITS_DIR = Path(__file__).resolve().parent.parent / "data" / "gaits"

LOCATION_CHANNELS = ("up", "left", "forward")
ROTATION_CHANNELS = ("pitch", "yaw", "roll")
CHANNELS = LOCATION_CHANNELS + ROTATION_CHANNELS
# Channels that flip sign on the mirrored (.R) side.
LATERAL = ("left", "yaw", "roll")
SHAPES = ("sine", "pulse", "ramp")
DIRECTIONS = ("forward", "back", "left", "right")
LEG_OVERRIDE_KEYS = ("duty", "step_height", "foot_pitch")


# Gait settings a species file may override (see "gait_overrides" in species data).
OVERRIDABLE = ("label", "frames", "duty", "stride", "step_height", "stance_shift", "legs",
               "foot_pitch", "travel", "leg_overrides")


PRESET_KEYS = ("label", "base", "pace", "stride", "step_height", "bounce", "duty", "weight",
               "stance_shift", "foot_pitch", "motion_scale", "motion")


def load_gaits(body_plan, species=None):
    """Return {gait_id: gait} for a body plan, in file order. With `species`,
    its gait_overrides are merged in first (e.g. a horse's own timing)."""
    path = GAITS_DIR / (body_plan + ".json")
    if not path.is_file():
        raise RigDataError(f"no gait file for body plan {body_plan!r}")
    with open(path, "r", encoding="utf-8") as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as err:
            raise RigDataError(f"{path.name}: invalid JSON ({err})") from None
    source = path.name
    if species is not None:
        raw = _merge_overrides(raw, species)
        source = f"{path.name} + {species['id']}.json"
    return normalise(raw, body_plan, source)


def _merge_overrides(raw, species):
    overrides = species.get("gait_overrides") or {}
    where = f"{species['id']}.json gait_overrides"
    if not isinstance(overrides, dict):
        raise RigDataError(f"{where} must be an object")
    gaits = dict(raw.get("gaits") or {})
    for gait_id, changes in overrides.items():
        if gait_id not in gaits:
            raise RigDataError(f"{where}: unknown gait {gait_id!r}")
        if not isinstance(changes, dict) or set(changes) - set(OVERRIDABLE):
            raise RigDataError(f"{where}.{gait_id}: only {', '.join(OVERRIDABLE)} can be overridden")
        merged = dict(gaits[gait_id])
        for key, value in changes.items():
            if key == "foot_pitch" and isinstance(value, dict):
                merged[key] = dict(merged.get(key, {}), **value)
            else:
                merged[key] = value
        gaits[gait_id] = merged
    return dict(raw, gaits=gaits)


def motion_scale_for(bone, scales):
    """Species motion_scale: exact control name first, then the longest 'prefix*'."""
    if bone in scales:
        return scales[bone]
    best, factor = -1, 1.0
    for key, value in scales.items():
        if key.endswith("*") and bone.startswith(key[:-1]) and len(key) > best:
            best, factor = len(key), value
    return factor


def normalise(raw, body_plan, source="<gaits>"):
    def need(cond, msg):
        if not cond:
            raise RigDataError(f"{source}: {msg}")

    def num(value, where, default=None, low=None, high=None):
        if value is None:
            need(default is not None, f"{where} is required")
            return float(default)
        need(isinstance(value, (int, float)) and not isinstance(value, bool), f"{where} must be a number")
        need(low is None or value >= low, f"{where} must be >= {low}")
        need(high is None or value <= high, f"{where} must be <= {high}")
        return float(value)

    need(isinstance(raw, dict) and raw.get("schema") == SCHEMA_VERSION, f"schema must be {SCHEMA_VERSION}")
    need(raw.get("body_plan") == body_plan, f"body_plan must be {body_plan!r}")
    raw_gaits = raw.get("gaits")
    need(isinstance(raw_gaits, dict) and raw_gaits, "gaits must be a non-empty object")

    def parse_motion(raw_motion, where):
        motion = []
        need(isinstance(raw_motion, list), f"{where}.motion must be a list")
        for index, m in enumerate(raw_motion):
            mw = f"{where}.motion[{index}]"
            need(isinstance(m, dict), f"{mw} must be an object")
            bones = m.get("bones")
            need(isinstance(bones, list) and bones and all(isinstance(b, str) for b in bones),
                 f"{mw}.bones must be a list of control names")
            channel = m.get("channel")
            need(channel in CHANNELS, f"{mw}.channel must be one of {CHANNELS}")
            shape = m.get("shape", "sine")
            need(shape in SHAPES, f"{mw}.shape must be one of {SHAPES}")
            freq = m.get("freq", 1)
            need(isinstance(freq, int) and not isinstance(freq, bool) and 1 <= freq <= 16,
                 f"{mw}.freq must be a whole number 1-16 (so the cycle loops)")
            osc = {
                "channel": channel, "shape": shape, "freq": freq,
                "amp": num(m.get("amp"), mw + ".amp", 0.0),
                "offset": num(m.get("offset"), mw + ".offset", 0.0),
                "phase": num(m.get("phase"), mw + ".phase", 0.0),
                "delay": num(m.get("delay"), mw + ".delay", 0.0),
                "width": num(m.get("width"), mw + ".width", 0.1, 0.01, 0.9 if shape == "ramp" else 0.45),
            }
            mirror = m.get("mirror")
            for i, bone in enumerate(bones):
                # "tail_*" means every control starting with "tail_", in name
                # order, each `delay` later than the one before it.
                pattern = bone.endswith("*")
                need(not (pattern and mirror is not None), f"{mw}: patterns cannot be mirrored")
                motion.append(dict(osc, bone=bone, phase=osc["phase"] + i * osc["delay"],
                                   pattern=pattern))
                if mirror is not None:
                    need(bone.endswith(".L"), f"{mw}: only .L bones can be mirrored")
                    sign = -1.0 if channel in LATERAL else 1.0
                    motion.append(dict(
                        osc, bone=names.mirror(bone), pattern=False,
                        phase=osc["phase"] + i * osc["delay"] + num(mirror, mw + ".mirror"),
                        amp=sign * osc["amp"], offset=sign * osc["offset"]))
        return motion

    def parse_leg_overrides(value, legs, where):
        """Per-leg duty (replaces), step_height (multiplies) and foot_pitch
        (replaces per key), e.g. to make one leg limp."""
        need(isinstance(value, dict), f"{where}.leg_overrides must be an object")
        out = {}
        for leg, o in value.items():
            lw = f"{where}.leg_overrides[{leg}]"
            need(leg in legs, f"{lw}: no such leg in this gait")
            need(isinstance(o, dict) and set(o) <= set(LEG_OVERRIDE_KEYS),
                 f"{lw}: allowed keys are {', '.join(LEG_OVERRIDE_KEYS)}")
            entry = {}
            if "duty" in o:
                entry["duty"] = num(o["duty"], lw + ".duty", low=0.1, high=0.95)
            if "step_height" in o:
                entry["step_height"] = num(o["step_height"], lw + ".step_height", low=0.0)
            pitch = o.get("foot_pitch", {})
            need(isinstance(pitch, dict) and set(pitch) <= {"contact", "liftoff", "swing"},
                 f"{lw}.foot_pitch keys are contact, liftoff, swing")
            entry["foot_pitch"] = {k: num(v, f"{lw}.foot_pitch.{k}", low=-120, high=120)
                                   for k, v in pitch.items()}
            out[leg] = entry
        return out

    def parse_scales(value, where):
        value = {} if value is None else value
        need(isinstance(value, dict) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 for v in value.values()),
            f"{where}.motion_scale must map control names (or 'prefix*') to numbers >= 0")
        return {k: float(v) for k, v in value.items()}

    gaits = {}
    for gait_id, g in raw_gaits.items():
        where = f"gait {gait_id!r}"
        need(isinstance(gait_id, str) and gait_id.isidentifier(), f"{where}: bad id")
        need(isinstance(g, dict), f"{where} must be an object")
        legs = g.get("legs", {})
        need(isinstance(legs, dict), f"{where}.legs must be an object")
        pitch = g.get("foot_pitch", {})
        need(isinstance(pitch, dict), f"{where}.foot_pitch must be an object")
        gaits[gait_id] = {
            "id": gait_id,
            "label": str(g.get("label", gait_id.title())),
            "frames": int(num(g.get("frames"), where + ".frames", low=4, high=1000)),
            "duty": num(g.get("duty"), where + ".duty", 0.6, 0.1, 0.95),
            "stride": num(g.get("stride"), where + ".stride", 1.0, 0.0),
            "step_height": num(g.get("step_height"), where + ".step_height", 1.0, 0.0),
            "stance_shift": num(g.get("stance_shift"), where + ".stance_shift", 0.0, -0.5, 0.5),
            "bounce": num(g.get("bounce"), where + ".bounce", 1.0, 0.0),
            "weight": num(g.get("weight"), where + ".weight", 0.5, 0.0, 1.0),
            "legs": {limb: num(p, f"{where}.legs[{limb}]", low=0.0, high=1.0) % 1.0
                     for limb, p in legs.items()},
            "foot_pitch": {k: num(pitch.get(k), f"{where}.foot_pitch.{k}", 0.0, -120, 120)
                           for k in ("contact", "liftoff", "swing")},
            "roll_timing": (0.15, 0.65),
            # Move the root forward (when not In Place) even without a foot
            # cycle, e.g. flying.
            "travel": bool(g.get("travel", False)),
            "direction": g.get("direction", "forward"),
            "leg_overrides": parse_leg_overrides(g.get("leg_overrides", {}), legs, where),
            "motion": parse_motion(g.get("motion", []), where),
            "preset_of": None,
        }
        need(gaits[gait_id]["direction"] in DIRECTIONS,
             f"{where}.direction must be one of {', '.join(DIRECTIONS)}")

    # Style presets: a named variant of a gait. pace/stride/step_height/bounce
    # multiply the base; duty/weight/stance_shift/foot_pitch replace it;
    # motion_scale scales the base motion per control; motion is added on top.
    raw_presets = raw.get("presets", {})
    need(isinstance(raw_presets, dict), "presets must be an object")
    for preset_id, p in raw_presets.items():
        where = f"preset {preset_id!r}"
        need(isinstance(preset_id, str) and preset_id.isidentifier(), f"{where}: bad id")
        need(preset_id not in gaits, f"{where}: id clashes with a gait or another preset")
        need(isinstance(p, dict), f"{where} must be an object")
        need(set(p) <= set(PRESET_KEYS), f"{where}: allowed keys are {', '.join(PRESET_KEYS)}")
        base = gaits.get(p.get("base"))
        need(base is not None and base["preset_of"] is None, f"{where}.base must name a gait")
        scales = parse_scales(p.get("motion_scale"), where)
        style_label = str(p.get("label", preset_id.title()))
        preset = dict(base, id=preset_id, preset_of=base["id"], style_label=style_label,
                      label=f"{base['label']} · {style_label}")
        preset["frames"] = max(4, round(base["frames"] * num(p.get("pace"), where + ".pace", 1.0, 0.1, 10.0)))
        for key in ("stride", "step_height", "bounce"):
            preset[key] = base[key] * num(p.get(key), f"{where}.{key}", 1.0, 0.0, 10.0)
        preset["duty"] = num(p.get("duty"), where + ".duty", base["duty"], 0.1, 0.95)
        preset["weight"] = num(p.get("weight"), where + ".weight", base["weight"], 0.0, 1.0)
        preset["stance_shift"] = num(p.get("stance_shift"), where + ".stance_shift",
                                     base["stance_shift"], -0.5, 0.5)
        pitch = p.get("foot_pitch", {})
        need(isinstance(pitch, dict), f"{where}.foot_pitch must be an object")
        preset["foot_pitch"] = {k: num(pitch.get(k), f"{where}.foot_pitch.{k}", v, -120, 120)
                                for k, v in base["foot_pitch"].items()}
        scaled = []
        for osc in base["motion"]:
            factor = motion_scale_for(osc["bone"], scales)
            scaled.append(dict(osc, amp=osc["amp"] * factor, offset=osc["offset"] * factor))
        preset["motion"] = scaled + parse_motion(p.get("motion", []), where)
        gaits[preset_id] = preset
    return gaits


def species_motion_params(species):
    """Validated anim block of a species: hip_height, stride, step_height (metres)."""
    anim = species.get("anim", {})
    out = {}
    for key in ("hip_height", "stride", "step_height"):
        value = anim.get(key)
        if not (isinstance(value, (int, float)) and value > 0):
            raise RigDataError(f"species {species['id']!r}: anim.{key} must be a positive number")
        out[key] = float(value)
    return out
