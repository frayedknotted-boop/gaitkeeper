# SPDX-License-Identifier: GPL-3.0-or-later
"""One-off (non-looping) actions: jump, sit, turn on the spot, take off...

Defined in data/actions/<body_plan>.json as a few key poses over the
action's length (t = 0..1). Each key builds on the previous one, so a key
only lists what changes; "reset": true returns to the body plan's base pose
(the root keeps where it travelled to). Channels are the same as in the
gait files: up/left/forward in hip heights, pitch/yaw/roll in degrees about
the character's own axes.

Derived actions save authoring: "reverse_of" plays another action
backwards (stand up = sit reversed), "mirror_of" swaps left and right
(turn right = turn left mirrored).

"type": "turn" actions rotate the root while each foot stays planted in the
world until its step window, then steps to its new place.

As with gaits: only control bones are keyed, plain keyframes only, and the
torso is lowered just enough that no leg overstretches.
"""

import copy
import json
import math
from pathlib import Path

from mathutils import Matrix, Quaternion, Vector

from ..rig import names
from ..rig.loader import RigDataError
from . import fcurves, gaits as gaits_mod
from .generate import (AXES, CROUCH_WARNING, GAIT_TAG, OWNER_TAG, REACH, UP,
                       _remove_old_action, _reset_pose)

SCHEMA_VERSION = 1
ACTIONS_DIR = Path(__file__).resolve().parent.parent / "data" / "actions"
TYPES = ("pose", "turn")
ROOT_TRAVEL = ("forward", "left")
ACTION_KEYS = ("label", "type", "frames", "symmetric", "keys", "angle", "steps", "step_height",
               "reverse_of", "mirror_of")
# Frames between samples while a planted foot counter-rotates during a turn.
TURN_SAMPLE_STEP = 1


# -- loading -------------------------------------------------------------------------

def load_actions(body_plan):
    """Return {action_id: action} for a body plan ({} if it has no action file)."""
    path = ACTIONS_DIR / (body_plan + ".json")
    if not path.is_file():
        return {}
    with open(path, "r", encoding="utf-8") as handle:
        try:
            raw = json.load(handle)
        except json.JSONDecodeError as err:
            raise RigDataError(f"{path.name}: invalid JSON ({err})") from None
    return normalise(raw, body_plan, path.name)


def _mirror_pose(pose):
    out = {}
    for control, channels in pose.items():
        out[names.mirror(control)] = {ch: (-v if ch in gaits_mod.LATERAL else v)
                                      for ch, v in channels.items()}
    return out


def normalise(raw, body_plan, source="<actions>"):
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

    def parse_pose(value, where, symmetric):
        need(isinstance(value, dict), f"{where} must be an object")
        pose = {}
        for control, channels in value.items():
            need(isinstance(control, str) and control, f"{where}: bad control name")
            need(isinstance(channels, dict), f"{where}.{control} must be an object of channels")
            pose[control] = {}
            for ch, v in channels.items():
                need(ch in gaits_mod.CHANNELS, f"{where}.{control}: unknown channel {ch!r}")
                pose[control][ch] = num(v, f"{where}.{control}.{ch}")
        if symmetric:   # .L entries also pose the .R side unless it is given
            for control in list(pose):
                if control.endswith(".L") and names.mirror(control) not in value:
                    pose.update(_mirror_pose({control: pose[control]}))
        return pose

    need(isinstance(raw, dict) and raw.get("schema") == SCHEMA_VERSION, f"schema must be {SCHEMA_VERSION}")
    need(raw.get("body_plan") == body_plan, f"body_plan must be {body_plan!r}")
    base = parse_pose(raw.get("base_pose", {}), "base_pose", True)
    need("root" not in base, "base_pose cannot move the root")
    raw_actions = raw.get("actions")
    need(isinstance(raw_actions, dict) and raw_actions, "actions must be a non-empty object")

    actions, derived = {}, []
    for action_id, a in raw_actions.items():
        where = f"action {action_id!r}"
        need(isinstance(action_id, str) and action_id.isidentifier(), f"{where}: bad id")
        need(isinstance(a, dict) and set(a) <= set(ACTION_KEYS),
             f"{where}: allowed keys are {', '.join(ACTION_KEYS)}")
        if "reverse_of" in a or "mirror_of" in a:
            derived.append((action_id, a))
            continue
        kind = a.get("type", "pose")
        need(kind in TYPES, f"{where}.type must be one of {TYPES}")
        symmetric = bool(a.get("symmetric", True))
        raw_keys = a.get("keys", [{"t": 0.0}, {"t": 1.0}])
        need(isinstance(raw_keys, list) and len(raw_keys) >= 2, f"{where}.keys needs at least two keys")
        timeline, current, last_t = [], copy.deepcopy(base), -1.0
        for index, k in enumerate(raw_keys):
            kw = f"{where}.keys[{index}]"
            need(isinstance(k, dict) and set(k) <= {"t", "pose", "reset"}, f"{kw}: keys are t, pose, reset")
            t = num(k.get("t"), kw + ".t", low=0.0, high=1.0)
            need(t > last_t, f"{kw}: t must increase")
            need(index > 0 or t == 0.0, f"{where}: the first key must be at t = 0")
            last_t = t
            if k.get("reset"):
                root = current.get("root")
                current = copy.deepcopy(base)
                if root:
                    current["root"] = root
            for control, channels in parse_pose(k.get("pose", {}), kw + ".pose", symmetric).items():
                current.setdefault(control, {}).update(channels)
            timeline.append((t, copy.deepcopy(current)))
        need(last_t == 1.0, f"{where}: the last key must be at t = 1")
        action = {"id": action_id, "label": str(a.get("label", " ".join(action_id.split("_")).title())),
                  "type": kind, "timeline": timeline,
                  "frames": int(num(a.get("frames"), where + ".frames", low=4, high=2000))}
        if kind == "turn":
            action["angle"] = num(a.get("angle"), where + ".angle", low=-360, high=360)
            need(action["angle"] != 0, f"{where}.angle must not be 0")
            steps = a.get("steps")
            need(isinstance(steps, dict) and steps, f"{where}.steps must map each leg to [start, end]")
            action["steps"] = {}
            for leg, window in steps.items():
                ok = (isinstance(window, list) and len(window) == 2
                      and 0.0 <= num(window[0], f"{where}.steps.{leg}") < num(window[1], f"{where}.steps.{leg}") <= 1.0)
                need(ok, f"{where}.steps.{leg} must be [start, end] with 0 <= start < end <= 1")
                action["steps"][leg] = (float(window[0]), float(window[1]))
            action["step_height"] = num(a.get("step_height"), where + ".step_height", 1.0, 0.0)
            need(all("root" not in pose and not any(c.startswith("ik_") for c in pose)
                     for _t, pose in timeline),
                 f"{where}: a turn moves the root and feet itself; leave them out of its keys")
        actions[action_id] = action

    for action_id, a in derived:
        where = f"action {action_id!r}"
        need(("reverse_of" in a) != ("mirror_of" in a), f"{where}: use reverse_of or mirror_of, not both")
        need(set(a) <= {"label", "frames", "reverse_of", "mirror_of"},
             f"{where}: a derived action only takes label, frames and reverse_of/mirror_of")
        source_id = a.get("reverse_of") or a.get("mirror_of")
        need(source_id in actions, f"{where}: {source_id!r} is not a (non-derived) action")
        action = copy.deepcopy(actions[source_id])
        action.update(id=action_id, label=str(a.get("label", " ".join(action_id.split("_")).title())))
        if "frames" in a:
            action["frames"] = int(num(a["frames"], where + ".frames", low=4, high=2000))
        if "reverse_of" in a:
            need(action["type"] == "pose", f"{where}: only pose actions can be reversed")
            action["timeline"] = [(1.0 - t, pose) for t, pose in reversed(action["timeline"])]
        else:
            action["timeline"] = [(t, _mirror_pose(pose)) for t, pose in action["timeline"]]
            if action["type"] == "turn":
                action["angle"] = -action["angle"]
                action["steps"] = {names.mirror(leg): w for leg, w in action["steps"].items()}
        actions[action_id] = action
    return actions


# -- generating ------------------------------------------------------------------------

def _controls(obj):
    return [b.name for b in obj.data.bones if not b.name.startswith(("DEF-", "MCH-"))]


def _expand(pose, controls):
    """Resolve 'prefix*' names; drop controls this rig does not have."""
    out = {}
    for control, channels in pose.items():
        targets = ([c for c in controls if c.startswith(control[:-1])] if control.endswith("*")
                   else [control] if control in controls else [])
        for target in targets:
            out.setdefault(target, {}).update(channels)
    return out


def _to_channels(obj, control, channels, hip_height):
    """Channel values -> (local location, local euler) for one control."""
    to_local = obj.data.bones[control].matrix_local.to_3x3().transposed()
    loc, rot = Vector(), Vector()
    for ch, value in channels.items():
        if ch in gaits_mod.LOCATION_CHANNELS:
            loc += AXES[ch] * value * hip_height
        else:
            rot += AXES[ch] * math.radians(value)
    euler = (0.0, 0.0, 0.0) if rot.length < 1e-12 else \
        Quaternion(to_local @ rot.normalized(), rot.length).to_euler('XYZ')
    return to_local @ loc, euler


def _write_channels(writer, control, keys_loc, keys_rot, handles='AUTO_CLAMPED', vertical=None):
    """keys: (frame, vector) pairs. `vertical` overrides the handle type of
    the location Z channel (the controls' local Z is world up)."""
    for prop, keys in (("location", keys_loc), ("rotation_euler", keys_rot)):
        for axis in range(3):
            kind = vertical if (vertical and prop == "location" and axis == 2) else handles
            values = [(f, v[axis], fcurves.BEZIER, kind) for f, v in keys]
            if any(abs(k[1]) > 1e-7 for k in values):
                writer.write(fcurves.bone_path(control, prop), axis, control, values, cyclic=False)


def generate_action(scene, obj, species, action_id, settings):
    """Create the one-off Action, assign it to `obj` and return (action, info)."""
    actions = load_actions(species["body_plan"])
    if action_id not in actions:
        raise RigDataError(f"no action {action_id!r} for {species['body_plan']} rigs")
    act = actions[action_id]
    params = gaits_mod.species_motion_params(species)
    hip_height = params["hip_height"]
    frames = max(4, round(act["frames"] / max(settings.speed, 0.05)))
    f0 = int(settings.frame_start)
    f_end = f0 + frames
    controls = _controls(obj)

    _reset_pose(obj)
    _remove_old_action(obj, action_id)
    writer = fcurves.ActionWriter(f"{obj.name}_{action_id}", obj)

    key_frames, last = [], None
    for t, _pose in act["timeline"]:
        frame = f0 + round(t * frames)
        frame = frame if last is None else max(frame, last + 1)
        key_frames.append(frame)
        last = frame

    poses = [_expand(pose, controls) for _t, pose in act["timeline"]]
    for pose in poses:
        if "root" in pose:
            root = pose["root"]
            for ch in ROOT_TRAVEL:
                if ch in root:
                    root[ch] = 0.0 if settings.in_place else root[ch] * settings.stride
    touched = sorted({c for pose in poses for c in pose})
    if act["type"] == "turn":
        touched = [c for c in touched if c != names.ROOT and not c.startswith("ik_")]
    for control in touched:
        keys_loc, keys_rot = [], []
        for frame, pose in zip(key_frames, poses):
            loc, rot = _to_channels(obj, control, pose.get(control, {}), hip_height)
            keys_loc.append((frame, loc))
            keys_rot.append((frame, rot))
        _write_channels(writer, control, keys_loc, keys_rot)

    if act["type"] == "turn":
        _write_turn(writer, obj, species, act, settings, f0, f_end)

    action = writer.finish(obj, f0, f_end, cyclic=False)
    drop = _settle_torso(scene, obj, writer, species, f0, f_end)
    action[GAIT_TAG] = action_id
    action[OWNER_TAG] = obj.name
    action.use_fake_user = True
    scene.frame_set(scene.frame_current)
    info = {"frames": frames, "drop": drop, "label": act["label"], "warning": None,
            "distance": 0.0}
    if drop > CROUCH_WARNING * hip_height:
        info["warning"] = (f"the body had to sit {drop * 100:.0f} cm lower to keep the legs in reach")
    return action, info


def _write_turn(writer, obj, species, act, settings, f0, f_end):
    limbs = {limb["name"]: limb for limb in species["controls"]["limbs"]}
    missing = sorted(set(limbs) - set(act["steps"]))
    if missing:
        raise RigDataError(f"turn {act['id']!r} has no step window for {', '.join(missing)}")
    frames = f_end - f0
    angle = math.radians(act["angle"])

    root = obj.data.bones[names.ROOT]
    root_local = root.matrix_local.to_3x3().transposed()
    end_euler = Quaternion(root_local @ UP, angle).to_euler('XYZ')
    yaw_curve = None
    for axis in range(3):
        if abs(end_euler[axis]) > 1e-7:
            curve = writer.write(fcurves.bone_path(names.ROOT, "rotation_euler"), axis, names.ROOT,
                                 [(f0, 0.0, fcurves.BEZIER, 'AUTO_CLAMPED'),
                                  (f_end, end_euler[axis], fcurves.BEZIER, 'AUTO_CLAMPED')],
                                 cyclic=False)
            if yaw_curve is None or abs(end_euler[axis]) > abs(end_euler[yaw_curve[1]]):
                yaw_curve = (curve, axis)
    sign = 1.0 if end_euler[yaw_curve[1]] * angle >= 0 else -1.0

    def yaw_at(frame):
        return sign * yaw_curve[0].evaluate(frame)

    step_height = (gaits_mod.species_motion_params(species)["step_height"]
                   * act["step_height"] * settings.step_height)
    for leg, (start, end) in act["steps"].items():
        if leg not in limbs:
            continue
        control = names.ik(leg)
        bone = obj.data.bones[control]
        to_local = bone.matrix_local.to_3x3().transposed()
        p0 = bone.head_local.copy()
        fs = f0 + round(start * frames)
        fe = max(fs + 2, f0 + round(end * frames))

        def planted(frame, anchor):
            """Keep the foot where it stands in the world while the root
            turns under it. `anchor` is the root yaw the foot was placed at:
            0 before its step, the full turn angle after it."""
            spin = anchor - yaw_at(frame)
            loc = to_local @ (Matrix.Rotation(spin, 3, UP) @ p0 - p0)
            rot = Quaternion(to_local @ UP, spin).to_euler('XYZ') if spin else (0.0, 0.0, 0.0)
            return Vector(loc), Vector(rot)

        # Dense samples while planted follow the turn smoothly ('AUTO'); only
        # the height channel is clamped, so the foot never dips below the
        # ground during its step.
        keys_loc, keys_rot = [], []
        before = list(range(f0, fs, TURN_SAMPLE_STEP)) + [fs]
        after = [fe] + list(range(fe + TURN_SAMPLE_STEP, f_end, TURN_SAMPLE_STEP)) \
            + ([f_end] if f_end > fe and (f_end - fe) % TURN_SAMPLE_STEP else [])
        for frame in before:
            loc, rot = planted(frame, 0.0)
            keys_loc.append((frame, loc))
            keys_rot.append((frame, rot))
        lift_loc, lift_rot = planted(fs, 0.0)
        land_loc, land_rot = planted(fe, angle)
        mid = (fs + fe) // 2
        keys_loc.append((mid, (lift_loc + land_loc) * 0.5 + to_local @ (UP * step_height)))
        keys_rot.append((mid, (lift_rot + land_rot) * 0.5))
        for frame in after:
            loc, rot = planted(frame, angle)
            keys_loc.append((frame, loc))
            keys_rot.append((frame, rot))
        _write_channels(writer, control, keys_loc, keys_rot, handles='AUTO', vertical='AUTO_CLAMPED')


def _settle_torso(scene, obj, writer, species, f0, f_end):
    """Lower the torso (shift its keys) so no leg ever overstretches."""
    pbones = obj.pose.bones
    saved = scene.frame_current
    drop = 0.0
    try:
        for frame in range(f0, f_end + 1):
            scene.frame_set(frame)
            for limb in species["controls"]["limbs"]:
                hip = pbones[names.mch(limb["bones"]["upper"])].head
                target = pbones[names.ik_target(limb["name"])].head
                reach = REACH * limb["chain_length"]
                v = target - hip
                flat = math.hypot(v.x, v.y)
                if flat >= reach:
                    raise RigDataError(f"{limb['name']}: the action puts the foot out of reach "
                                       f"({flat:.2f} m from the hip, the leg reaches {reach:.2f} m)")
                drop = max(drop, -math.sqrt(reach * reach - flat * flat) - v.z)
    finally:
        scene.frame_set(saved)
    if drop <= 0.0:
        return 0.0
    shift = obj.data.bones[names.TORSO].matrix_local.to_3x3().transposed() @ (UP * -drop)
    path = fcurves.bone_path(names.TORSO, "location")
    existing = {fc.array_index: fc for fc in fcurves.fcurves_of(writer.action) if fc.data_path == path}
    for axis in range(3):
        if abs(shift[axis]) < 1e-9:
            continue
        curve = existing.get(axis)
        if curve is None:
            writer.write(path, axis, names.TORSO,
                         [(f0, shift[axis], fcurves.BEZIER, 'AUTO_CLAMPED'),
                          (f_end, shift[axis], fcurves.BEZIER, 'AUTO_CLAMPED')], cyclic=False)
            continue
        for point in curve.keyframe_points:
            point.co.y += shift[axis]
            point.handle_left.y += shift[axis]
            point.handle_right.y += shift[axis]
        curve.update()
    return drop
