# SPDX-License-Identifier: GPL-3.0-or-later
"""Load and validate species data files (data/species/*.json).

Pure Python on purpose (no bpy, no mathutils): a broken data file fails here
with a clear message, before any Blender data is created.

The returned dictionary is the only thing the builder reads. Mirrored ".R"
bones, controls and limbs are already expanded, and every deform bone has a
"driver": the control or mechanism bone it copies its transform from.
"""

import json
import math
from pathlib import Path

from . import names

SCHEMA_VERSION = 1
SPECIES_DIR = Path(__file__).resolve().parent.parent / "data" / "species"

BODY_PLANS = ("biped", "quadruped", "winged")
LIMB_TYPES = ("plantigrade", "digitigrade")
SHAPES = ("circle", "circle_xy", "square_xy", "box", "sphere", "diamond")

# Joints closer than this (metres) count as touching.
JOINT_TOLERANCE = 1e-4
# |cos| between a bone and its roll_to vector must stay below this,
# otherwise the roll is ill-defined.
ROLL_PARALLEL_LIMIT = 0.95


class RigDataError(ValueError):
    """A species data file is malformed. The message says where and why."""


# -- small vector helpers (tuples of 3 floats) -------------------------------

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _length(a):
    return math.sqrt(_dot(a, a))


def _normalized(a):
    n = _length(a)
    return _scale(a, 1.0 / n) if n > 1e-12 else (0.0, 0.0, 0.0)


def _mirror_vec(v):
    return (-v[0], v[1], v[2])


def limb_bend(head, mid, tip):
    """Offset of the middle joint from the head->tip line (not normalised)."""
    axis = _normalized(_sub(tip, head))
    along = _dot(_sub(mid, head), axis)
    return _sub(mid, _add(head, _scale(axis, along)))


# -- public API ---------------------------------------------------------------

def list_species():
    """Return (species, errors): species is a list of dicts with id, label and
    body_plan, sorted by label; errors lists files that failed to load."""
    found, errors = [], []
    for path in sorted(SPECIES_DIR.glob("*.json")):
        try:
            data = load_species(path.stem)
        except RigDataError as err:
            errors.append(str(err))
            continue
        found.append({"id": data["id"], "label": data["label"],
                      "body_plan": data["body_plan"]})
    found.sort(key=lambda s: s["label"])
    return found, errors


def load_species(species_id):
    if not (isinstance(species_id, str) and species_id.isidentifier()):
        raise RigDataError(f"invalid species id {species_id!r}")
    path = SPECIES_DIR / (species_id + ".json")
    if not path.is_file():
        raise RigDataError(f"no data file for species {species_id!r}")
    with open(path, "r", encoding="utf-8") as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as err:
            raise RigDataError(f"{path.name}: invalid JSON ({err})") from None
    data = normalise(raw, path.name)
    if data["id"] != species_id:
        raise RigDataError(f"{path.name}: id {data['id']!r} must match the file name")
    return data


def normalise(raw, source="<data>"):
    """Validate raw JSON data and expand it into the builder's format."""
    def fail(msg):
        raise RigDataError(f"{source}: {msg}")

    def need(cond, msg):
        if not cond:
            fail(msg)

    def vec3(value, where):
        ok = (isinstance(value, list) and len(value) == 3
              and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value))
        need(ok, f"{where}: expected [x, y, z], got {value!r}")
        return tuple(float(v) for v in value)

    def number(value, where, default=None):
        if value is None and default is not None:
            return float(default)
        need(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0,
             f"{where}: expected a positive number, got {value!r}")
        return float(value)

    def shape(value, where, default):
        value = default if value is None else value
        need(value in SHAPES, f"{where}: unknown shape {value!r} (use one of {', '.join(SHAPES)})")
        return value

    need(isinstance(raw, dict), "top level must be an object")
    need(raw.get("schema") == SCHEMA_VERSION,
         f"schema must be {SCHEMA_VERSION}, got {raw.get('schema')!r}")
    species_id = raw.get("id")
    need(isinstance(species_id, str) and species_id.isidentifier(), "id must be a simple name")
    label = raw.get("label")
    need(isinstance(label, str) and label.strip(), "label must be a non-empty string")
    body_plan = raw.get("body_plan")
    need(body_plan in BODY_PLANS, f"body_plan must be one of {BODY_PLANS}, got {body_plan!r}")

    # -- bones -------------------------------------------------------------
    raw_bones = raw.get("bones")
    need(isinstance(raw_bones, list) and raw_bones, "bones must be a non-empty list")
    bones = {}

    def add_bone(name, head, tail, roll_to, parent, connect, where):
        need(name not in bones, f"{where}: duplicate bone {name!r}")
        need(name not in names.RESERVED and not name.startswith(names.RESERVED_PREFIXES),
             f"{where}: {name!r} is a reserved name")
        direction = _sub(tail, head)
        need(_length(direction) > JOINT_TOLERANCE, f"{where}: bone has zero length")
        need(_length(roll_to) > 1e-6, f"{where}: roll_to must not be zero")
        cos = abs(_dot(_normalized(direction), _normalized(roll_to)))
        need(cos < ROLL_PARALLEL_LIMIT,
             f"{where}: roll_to is (almost) parallel to the bone, so the roll is undefined")
        if parent is not None:
            need(parent in bones, f"{where}: parent {parent!r} must be listed before this bone")
        if connect:
            need(parent is not None, f"{where}: connect needs a parent")
            need(_length(_sub(head, bones[parent]["tail"])) < JOINT_TOLERANCE,
                 f"{where}: connected bone must start at its parent's tail")
        bones[name] = {"head": head, "tail": tail, "roll_to": roll_to,
                       "parent": parent, "connect": connect}

    for index, entry in enumerate(raw_bones):
        need(isinstance(entry, dict), f"bones[{index}] must be an object")
        name = entry.get("name")
        need(isinstance(name, str) and name, f"bones[{index}]: missing name")
        where = f"bone {name!r}"
        head = vec3(entry.get("head"), where + " head")
        tail = vec3(entry.get("tail"), where + " tail")
        roll_to = vec3(entry.get("roll_to"), where + " roll_to")
        parent = entry.get("parent")
        need(parent is None or isinstance(parent, str), f"{where}: parent must be a name or null")
        connect = bool(entry.get("connect", False))
        add_bone(name, head, tail, roll_to, parent, connect, where)
        if entry.get("mirror", name.endswith(".L")):
            need(name.endswith(".L"), f"{where}: only .L bones can be mirrored")
            add_bone(names.mirror(name), _mirror_vec(head), _mirror_vec(tail),
                     _mirror_vec(roll_to), names.mirror(parent) if parent else None,
                     connect, f"bone {names.mirror(name)!r} (mirrored)")

    def bone_ref(value, where):
        need(isinstance(value, str) and value in bones, f"{where}: unknown bone {value!r}")
        return value

    # -- controls ----------------------------------------------------------
    raw_controls = raw.get("controls")
    need(isinstance(raw_controls, dict), "controls must be an object")
    drivers = {}

    def drive(bone, driver, where):
        need(bone not in drivers, f"{where}: bone {bone!r} is already driven by {drivers.get(bone)!r}")
        drivers[bone] = driver

    root_raw = raw_controls.get("root", {})
    root = {"size": number(root_raw.get("size"), "controls.root.size", 0.5),
            "shape": shape(root_raw.get("shape"), "controls.root", "circle_xy")}

    torso_raw = raw_controls.get("torso")
    need(isinstance(torso_raw, dict), "controls.torso is required")
    torso = {"at": bone_ref(torso_raw.get("at"), "controls.torso.at"),
             "size": number(torso_raw.get("size"), "controls.torso.size"),
             "shape": shape(torso_raw.get("shape"), "controls.torso", "circle_xy")}

    hips_raw = raw_controls.get("hips")
    need(isinstance(hips_raw, dict), "controls.hips is required")
    hips = {"bone": bone_ref(hips_raw.get("bone"), "controls.hips.bone"),
            "size": number(hips_raw.get("size"), "controls.hips.size"),
            "shape": shape(hips_raw.get("shape"), "controls.hips", "circle"),
            "at": float(hips_raw.get("at", 0.5))}
    drive(hips["bone"], names.HIPS, "controls.hips")

    # FK controls (parents resolved after limbs, since a parent may be a limb bone)
    fk = []
    raw_fk = raw_controls.get("fk", [])
    need(isinstance(raw_fk, list), "controls.fk must be a list")
    for index, entry in enumerate(raw_fk):
        if isinstance(entry, str):
            entry = {"bone": entry}
        need(isinstance(entry, dict), f"controls.fk[{index}] must be a name or an object")
        where = f"controls.fk[{index}]"
        bone = bone_ref(entry.get("bone"), where)
        item = {"bone": bone, "parent": entry.get("parent"),
                "shape": shape(entry.get("shape"), where, "circle"),
                "size": number(entry.get("size"), where + ".size", 0.5 * _bone_length(bones[bone])),
                "at": float(entry.get("at", 0.5))}
        items = [item]
        if bone.endswith(".L") and entry.get("mirror", True):
            mirrored = dict(item, bone=bone_ref(names.mirror(bone), where + " (mirrored)"))
            if item["parent"]:
                mirrored["parent"] = names.mirror(item["parent"])
            items.append(mirrored)
        for it in items:
            drive(it["bone"], it["bone"], where)
            fk.append(it)

    # IK limbs
    limbs = []
    raw_limbs = raw_controls.get("limbs", [])
    need(isinstance(raw_limbs, list), "controls.limbs must be a list")
    for index, entry in enumerate(raw_limbs):
        need(isinstance(entry, dict), f"controls.limbs[{index}] must be an object")
        limb_name = entry.get("name")
        where = f"limb {limb_name!r}"
        need(isinstance(limb_name, str) and limb_name, f"controls.limbs[{index}]: missing name")
        limb_type = entry.get("type")
        need(limb_type in LIMB_TYPES, f"{where}: type must be one of {LIMB_TYPES}")
        parts = entry.get("bones")
        need(isinstance(parts, dict), f"{where}: bones must be an object")
        required = ("upper", "lower", "foot") + (("mid",) if limb_type == "digitigrade" else ())
        allowed = set(required) | {"toe", "heel"}
        need(set(parts) <= allowed and all(k in parts for k in required),
             f"{where}: bones needs {', '.join(required)} (and optional toe, heel)")
        variants = [(limb_name, dict(parts), vec3(entry.get("bend"), where + " bend"))]
        if limb_name.endswith(".L"):
            variants.append((names.mirror(limb_name),
                             {k: names.mirror(v) for k, v in parts.items()},
                             _mirror_vec(variants[0][2])))
        for name, part_names, bend in variants:
            lwhere = f"limb {name!r}"
            for key, bone in part_names.items():
                bone_ref(bone, f"{lwhere}.{key}")
            _check_chain(bones, part_names, limb_type, lwhere, need)
            upper, lower = bones[part_names["upper"]], bones[part_names["lower"]]
            offset = limb_bend(upper["head"], lower["head"], lower["tail"])
            chain_length = _bone_length(upper) + _bone_length(lower)
            need(_length(offset) > 0.01 * chain_length,
                 f"{lwhere}: the {part_names['upper']}/{part_names['lower']} joint must be "
                 "slightly bent in the rest pose so IK knows which way to bend")
            need(_dot(_normalized(offset), _normalized(bend)) > 0.5,
                 f"{lwhere}: the rest pose bends the joint away from 'bend' {bend}")
            limb = {"name": name, "type": limb_type, "bones": part_names, "bend": bend,
                    "chain_length": chain_length,
                    "pole_distance": number(entry.get("pole_distance"), lwhere + ".pole_distance",
                                            0.7 * chain_length),
                    "foot_width": number(entry.get("foot_width"), lwhere + ".foot_width",
                                         0.25 * _bone_length(bones[part_names["foot"]])),
                    "parent": entry.get("parent")}
            drive(part_names["upper"], names.mch(part_names["upper"]), lwhere)
            drive(part_names["lower"], names.mch(part_names["lower"]), lwhere)
            if "mid" in part_names:
                drive(part_names["mid"], names.mch(part_names["mid"]), lwhere)
            drive(part_names["foot"], names.mch(part_names["foot"]), lwhere)
            if "toe" in part_names:
                drive(part_names["toe"], part_names["toe"], lwhere)
            if "heel" in part_names:
                drive(part_names["heel"], names.mch(part_names["heel"]), lwhere)
            limbs.append(limb)

    # -- coverage and parent resolution ------------------------------------
    undriven = [b for b in bones if b not in drivers]
    need(not undriven, "these bones have no control (add them to controls.fk or a limb): "
         + ", ".join(undriven))

    valid_parents = set(drivers.values()) | {names.ROOT, names.TORSO, names.HIPS}

    def default_parent(bone):
        parent = bones[bone]["parent"]
        return drivers[parent] if parent else names.TORSO

    for item in fk:
        if item["parent"] is None:
            item["parent"] = default_parent(item["bone"])
        need(item["parent"] in valid_parents,
             f"FK control {item['bone']!r}: unknown parent {item['parent']!r}")
    for limb in limbs:
        if limb["parent"] is None:
            limb["parent"] = default_parent(limb["bones"]["upper"])
        need(limb["parent"] in valid_parents,
             f"limb {limb['name']!r}: unknown parent {limb['parent']!r}")

    gait_overrides = raw.get("gait_overrides", {})
    need(isinstance(gait_overrides, dict) and all(isinstance(v, dict) for v in gait_overrides.values()),
         "gait_overrides must map gait names to objects")
    motion_scale = raw.get("motion_scale", {})
    need(isinstance(motion_scale, dict) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0
        for v in motion_scale.values()), "motion_scale must map control names to numbers >= 0")

    proxy = raw.get("proxy", {})
    need(isinstance(proxy, dict), "proxy must map bone names to radii")
    clean_proxy = {}
    for key, value in proxy.items():
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = [value, value]
        need(isinstance(value, list) and len(value) == 2
             and all(isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 for v in value),
             f"proxy.{key}: expected a radius or [across, depth] in metres")
        need(key.endswith("*") or key in bones, f"proxy.{key}: unknown bone")
        clean_proxy[key] = (float(value[0]), float(value[1]))

    return {
        "proxy": clean_proxy,
        "gait_overrides": gait_overrides,
        "motion_scale": {k: float(v) for k, v in motion_scale.items()},
        "id": species_id,
        "label": label.strip(),
        "body_plan": body_plan,
        "bones": bones,
        "drivers": drivers,
        "controls": {"root": root, "torso": torso, "hips": hips, "fk": fk, "limbs": limbs},
        "anim": dict(raw.get("anim", {})),
    }


def _bone_length(bone):
    return _length(_sub(bone["tail"], bone["head"]))


def _check_chain(bones, parts, limb_type, where, need):
    order = ["upper", "lower"] + (["mid"] if limb_type == "digitigrade" else []) + ["foot"]
    if "toe" in parts:
        order.append("toe")
    for a, b in zip(order, order[1:]):
        gap = _length(_sub(bones[parts[b]]["head"], bones[parts[a]]["tail"]))
        need(gap < JOINT_TOLERANCE,
             f"{where}: {parts[b]!r} must start where {parts[a]!r} ends")
    if "heel" in parts:
        # The heel branches off the ankle: it starts where the foot starts.
        heel, foot = bones[parts["heel"]], bones[parts["foot"]]
        gap = _length(_sub(heel["head"], foot["head"]))
        need(gap < JOINT_TOLERANCE, f"{where}: {parts['heel']!r} must start where {parts['foot']!r} starts")
        need(heel["parent"] == parts["foot"], f"{where}: {parts['heel']!r} must have {parts['foot']!r} as parent")
