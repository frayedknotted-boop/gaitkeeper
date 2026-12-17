# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate looping gait and idle Actions for a creature rig.

Everything is written as a few keys per cycle straight into F-curves with a
Cycles modifier, so the loop is seamless and stays hand-editable. Only
control bones are keyed.

Feet: plant (heel or paw), roll flat, slide back while on the ground (in
step with the root so nothing skates), roll onto the toes, lift, swing
forward. Body: sine oscillators from the gait file, all tied to the same
cycle phase. The torso is lowered just enough that no leg ever has to
stretch beyond its reach.
"""

import math

import bpy
from mathutils import Quaternion, Vector

from ..rig import names
from ..rig.loader import RigDataError
from . import fcurves, gaits as gaits_mod

FORWARD = Vector((0.0, -1.0, 0.0))
LEFT = Vector((1.0, 0.0, 0.0))
UP = Vector((0.0, 0.0, 1.0))
AXES = {
    "up": UP, "left": LEFT, "forward": FORWARD,
    "pitch": LEFT,                      # + tips the bone forward / down
    "yaw": UP,                          # + turns left
    "roll": Vector((0.0, 1.0, 0.0)),    # + leans left
}
# Legs may stretch to this fraction of their length (IK pops when fully straight).
REACH = 0.98
# Warn when the torso has to sit lower than this fraction of the hip height.
CROUCH_WARNING = 0.15
GAIT_TAG = "creature_rig_gait"
OWNER_TAG = "creature_rig_owner"
NAME_TAG = "creature_rig_name"   # the name Gaitkeeper gave the action
# Which way a gait travels, in the rig's own space (the rig faces -Y).
DIRECTIONS = {
    "forward": FORWARD,
    "back": -FORWARD,
    "left": LEFT,
    "right": -LEFT,
}


class MotionSettings:
    """User settings. Multipliers are 1.0 = as authored in the gait file."""

    def __init__(self, speed=1.0, stride=1.0, step_height=1.0, bounce=1.0,
                 weight=0.5, in_place=True, frame_start=1):
        self.speed = speed
        self.stride = stride
        self.step_height = step_height
        self.bounce = bounce
        self.weight = weight          # 0 = light and quick, 1 = heavy and slow
        self.in_place = in_place
        self.frame_start = frame_start


def available_gaits(body_plan, species=None):
    return gaits_mod.load_gaits(body_plan, species)


def generate(scene, obj, species, gait_id, settings):
    """Create the Action, assign it to `obj` and return (action, info)."""
    gaits = gaits_mod.load_gaits(species["body_plan"], species)
    if gait_id not in gaits:
        raise RigDataError(f"no gait {gait_id!r} for {species['body_plan']} rigs")
    gait = gaits[gait_id]
    params = gaits_mod.species_motion_params(species)
    limbs = {limb["name"]: limb for limb in species["controls"]["limbs"]}
    for leg in gait["legs"]:
        if leg not in limbs or names.ik(leg) not in obj.pose.bones:
            raise RigDataError(f"gait {gait_id!r} needs a limb {leg!r} this rig does not have")

    # The Weight slider shifts the gait's own weight (0.5 = as authored).
    heavy = min(max(gait["weight"] + settings.weight - 0.5, 0.0), 1.0) - 0.5
    frames = max(8, round(gait["frames"] / max(settings.speed, 0.05) * (1.0 + 0.3 * heavy)))
    distance = params["stride"] * gait["stride"] * settings.stride
    step_height = (params["step_height"] * gait["step_height"] * settings.step_height
                   * max(0.2, 1.0 - 0.6 * heavy))
    bounce = settings.bounce * gait["bounce"] * (1.0 + 0.8 * heavy)
    hip_height = params["hip_height"]
    f0 = int(settings.frame_start)
    per_frame = distance / frames if gait["legs"] else 0.0

    _reset_pose(obj)
    _remove_old_action(obj, gait_id)
    writer = fcurves.ActionWriter(f"{obj.name}_{gait_id}", obj)

    direction = DIRECTIONS[gait["direction"]]
    feet = {}
    for leg, phase in gait["legs"].items():
        # Per-leg overrides (e.g. a limp): own duty, step height and foot roll.
        own = gait["leg_overrides"].get(leg, {})
        leg_duty = min(0.9, max(0.15, own.get("duty", gait["duty"]) + 0.1 * heavy))
        leg_pitch = dict(gait["foot_pitch"], **own.get("foot_pitch", {}))
        feet[leg] = _write_foot(writer, obj, limbs[leg], phase, leg_duty, frames, f0, per_frame,
                                step_height * own.get("step_height", 1.0), gait, leg_pitch,
                                direction, gait["direction"] == "back")

    motion, skipped = _expand_motion(obj, gait["motion"], species.get("motion_scale") or {})

    # Two passes: write everything except the torso's location, evaluate the
    # rig to see how far each hip is from its foot, then key the torso low
    # enough that no leg overstretches. Moving the torso shifts every hip by
    # exactly the same amount, so one measurement is enough.
    def moves_torso(osc):
        return osc["bone"] == names.TORSO and osc["channel"] in gaits_mod.LOCATION_CHANNELS

    torso_motion = [o for o in motion if moves_torso(o)]
    _write_motion(writer, obj, [o for o in motion if not moves_torso(o)], frames, f0, hip_height, bounce)
    writer.finish(obj, f0, f0 + frames)
    drop = _required_drop(scene, obj, limbs.values(), torso_motion, frames, f0, hip_height, bounce)
    if drop > 0.0:
        torso_motion.append({"bone": names.TORSO, "channel": "up", "shape": "sine", "freq": 1,
                             "amp": 0.0, "offset": -drop / hip_height, "phase": 0.0,
                             "delay": 0.0, "width": 0.1})
    _write_motion(writer, obj, torso_motion, frames, f0, hip_height, bounce)

    travels = bool(feet) or gait["travel"]
    if travels and not settings.in_place:
        root = obj.data.bones[names.ROOT]
        travel = root.matrix_local.to_3x3().transposed() @ (direction * distance)
        path = fcurves.bone_path(names.ROOT, "location")
        for axis in range(3):
            if abs(travel[axis]) > 1e-9:
                writer.write(path, axis, names.ROOT,
                             [(f0, 0.0, fcurves.LINEAR, 'VECTOR'),
                              (f0 + frames, travel[axis], fcurves.LINEAR, 'VECTOR')],
                             offset_cycles=True)

    action = writer.finish(obj, f0, f0 + frames)
    tag_action(action, obj, gait_id)
    scene.frame_set(scene.frame_current)
    info = {"frames": frames, "distance": distance if travels else 0.0, "drop": drop,
            "skipped": skipped, "label": gait["label"], "warning": None}
    if drop > CROUCH_WARNING * hip_height:
        info["warning"] = (f"the body had to sit {drop * 100:.0f} cm lower to keep the legs in reach; "
                           "lower Stride for a more upright pose")
    return action, info


# -- helpers -------------------------------------------------------------------------

def _reset_pose(obj):
    for pb in obj.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.scale = (1.0, 1.0, 1.0)


def tag_action(action, obj, gait_id):
    """Mark a generated Action so the next generate of the same gait can
    replace it. The fake user keeps it in the file while unassigned."""
    action[GAIT_TAG] = gait_id
    action[OWNER_TAG] = obj.name
    action[NAME_TAG] = action.name
    action.use_fake_user = True


def _remove_old_action(obj, gait_id):
    """Replace this rig's previous generated Action for the same gait instead
    of piling up copies. Actions used by anything else are left alone, and a
    renamed Action is the user's: it is kept and no longer tagged."""
    anim = obj.animation_data
    for old in list(bpy.data.actions):
        if old.get(GAIT_TAG) != gait_id or old.get(OWNER_TAG) != obj.name or old.library:
            continue
        if anim and anim.action == old:
            anim.action = None
        given = old.get(NAME_TAG, f"{obj.name}_{gait_id}")   # older versions: the default name
        if old.name != given:
            for key in (GAIT_TAG, OWNER_TAG, NAME_TAG):
                del old[key]
            continue
        if old.users - int(old.use_fake_user) == 0:
            bpy.data.actions.remove(old)


def _expand_motion(obj, motion, scales):
    """Resolve 'prefix*' patterns against this rig's controls, drop bones the
    rig does not have, and apply the species' motion_scale."""
    controls = [b.name for b in obj.data.bones if not b.name.startswith(("DEF-", "MCH-"))]
    out, skipped = [], set()
    for osc in motion:
        if osc.get("pattern"):
            prefix = osc["bone"][:-1]
            matches = sorted(c for c in controls if c.startswith(prefix))
            if not matches:
                skipped.add(osc["bone"])
            for j, name in enumerate(matches):
                out.append(dict(osc, bone=name, phase=osc["phase"] + j * osc["delay"], pattern=False))
        elif osc["bone"] in obj.pose.bones:
            out.append(osc)
        else:
            skipped.add(osc["bone"])
    scaled = []
    for osc in out:
        factor = gaits_mod.motion_scale_for(osc["bone"], scales)
        scaled.append(dict(osc, amp=osc["amp"] * factor, offset=osc["offset"] * factor))
    return scaled, sorted(skipped)


def _frame(f0, t, frames):
    return f0 + round(t * frames)


def _write_foot(writer, obj, limb, phase, duty, frames, f0, per_frame, step_height, gait,
                pitch, direction, backward):
    """Key one foot's cycle. `direction` is the travel direction (the foot
    slides the opposite way while planted); walking backward lands on the
    toes and lifts off over the heel, so the two roll pivots swap."""
    leg = limb["name"]
    ik_name = names.ik(leg)
    bone = obj.data.bones[ik_name]
    rest = bone.matrix_local.to_3x3()
    to_local = rest.transposed()
    side_axis = rest.col[0].normalized()   # toes-up rotation axis
    along = rest.col[1].normalized()       # along the foot, horizontal
    head = bone.head_local.copy()

    part = limb["bones"]
    toe_tip = obj.data.bones[names.deform(part.get("toe", part["foot"]))].tail_local
    toe_rel = toe_tip - head
    if limb["type"] == "plantigrade":
        heel_rel = Vector((0.0, 0.0, -head.z)) - along * 0.25 * toe_rel.dot(along)
    else:
        heel_rel = None   # a paw lands on the ball of the foot, under the control

    fc = _frame(f0, phase, frames)
    fl = fc + min(max(2, round(duty * frames)), frames - 3)
    f_end = fc + frames
    flat_t, heel_off_t = gait["roll_timing"]
    ff = fc + round(flat_t * (fl - fc))
    fh = fc + round(heel_off_t * (fl - fc))
    fs = fl + (f_end - fl) // 2

    stance = (fl - fc) * per_frame
    front = stance / 2.0 - gait["stance_shift"] * stance

    def planted(frame):
        return front - per_frame * (frame - fc)

    land_pivot, lift_pivot = (toe_rel, heel_rel) if backward else (heel_rel, toe_rel)
    # (frame, along travel, up, pitch_deg, pivot, interpolation)
    keys = [(fc, front, 0.0, pitch["contact"], land_pivot, fcurves.LINEAR)]
    if fc < ff < fh:
        keys.append((ff, planted(ff), 0.0, 0.0, None, fcurves.LINEAR))
    if keys[-1][0] < fh < fl:
        keys.append((fh, planted(fh), 0.0, 0.0, None, fcurves.LINEAR))
    # Halfway through the toe roll: linear keys between two pivot angles would
    # let the toe dip into the ground on long feet (hooves), so pin it here too.
    fm = (keys[-1][0] + fl) // 2
    if abs(pitch["liftoff"]) > 15.0 and keys[-1][0] < fm < fl:
        share = (fm - keys[-1][0]) / (fl - keys[-1][0])
        keys.append((fm, planted(fm), 0.0, pitch["liftoff"] * share, lift_pivot, fcurves.LINEAR))
    keys.append((fl, planted(fl), 0.0, pitch["liftoff"], lift_pivot, fcurves.BEZIER))
    keys.append((fs, (planted(fl) + front) / 2.0, step_height, pitch["swing"], None, fcurves.BEZIER))
    keys.append((f_end, front, 0.0, pitch["contact"], land_pivot, fcurves.LINEAR))

    loc_keys = ([], [], [])
    rot_keys = []
    for frame, along_travel, up, pitch_deg, pivot, interp in keys:
        angle = math.radians(pitch_deg)
        offset = direction * along_travel + UP * up
        if pivot is not None and angle:
            spin = Quaternion(side_axis, angle)
            offset += pivot - spin @ pivot
        local = to_local @ offset
        for axis in range(3):
            loc_keys[axis].append((frame, local[axis], interp, 'AUTO_CLAMPED'))
        rot_keys.append((frame, angle, interp, 'AUTO_CLAMPED'))

    curves = {"loc": [None, None, None], "rot": None}
    for axis in range(3):
        if any(abs(k[1]) > 1e-7 for k in loc_keys[axis]):
            curves["loc"][axis] = writer.write(fcurves.bone_path(ik_name, "location"), axis,
                                               ik_name, loc_keys[axis])
    if any(abs(k[1]) > 1e-7 for k in rot_keys):
        curves["rot"] = writer.write(fcurves.bone_path(ik_name, "rotation_euler"), 0,
                                     ik_name, rot_keys)
    return curves


def _smooth(x):
    return x * x * (3.0 - 2.0 * x)


def _osc_value(osc, t, bounce):
    if osc["shape"] == "pulse":
        dt = ((t - osc["phase"] + 0.5) % 1.0) - 0.5
        width = osc["width"]
        window = 0.5 * (1.0 + math.cos(math.pi * dt / width)) if abs(dt) < width else 0.0
        wave = window
    elif osc["shape"] == "ramp":
        # Quick rise over `width` of each period, slow fall for the rest
        # (e.g. a pigeon's head: thrust forward, then hold while the body catches up).
        u = (osc["freq"] * (t - osc["phase"])) % 1.0
        width = osc["width"]
        wave = (-1.0 + 2.0 * _smooth(u / width)) if u < width \
            else (1.0 - 2.0 * _smooth((u - width) / (1.0 - width)))
    else:
        wave = math.cos(2.0 * math.pi * osc["freq"] * (t - osc["phase"]))
    amp = osc["amp"] * (bounce if osc["channel"] == "up" else 1.0)
    return osc["offset"] + amp * wave


def _osc_times(osc):
    if not osc["amp"]:
        return []
    if osc["shape"] == "pulse":
        p, w = osc["phase"], osc["width"]
        return [(p - w) % 1.0, p % 1.0, (p + w) % 1.0]
    f = osc["freq"]
    if osc["shape"] == "ramp":
        return [((osc["phase"] + (k + s) / f) % 1.0) for k in range(f) for s in (0.0, osc["width"])]
    return [(osc["phase"] + k / (2.0 * f)) % 1.0 for k in range(2 * f)]


def _torso_offset(motion, t, hip_height, bounce):
    offset = Vector()
    for osc in motion:
        if osc["bone"] == names.TORSO and osc["channel"] in gaits_mod.LOCATION_CHANNELS:
            offset += AXES[osc["channel"]] * _osc_value(osc, t, bounce) * hip_height
    return offset


def _required_drop(scene, obj, limbs, torso_motion, frames, f0, hip_height, bounce):
    """How far the torso must sit lower so every IK chain stays within reach.

    Evaluates the rig frame by frame (without the torso's own location keys),
    so spine and hip rotations are taken into account exactly."""
    saved_frame = scene.frame_current
    pbones = obj.pose.bones
    drop = 0.0
    try:
        for frame in range(f0, f0 + frames):
            scene.frame_set(frame)
            lift = _torso_offset(torso_motion, (frame - f0) / frames, hip_height, bounce)
            for limb in limbs:
                hip = pbones[names.mch(limb["bones"]["upper"])].head + lift
                target = pbones[names.ik_target(limb["name"])].head
                reach = REACH * limb["chain_length"]
                v = target - hip
                flat = math.hypot(v.x, v.y)
                if flat >= reach:
                    raise RigDataError(
                        f"{limb['name']}: the stride is too long for this rig (foot {flat:.2f} m "
                        f"from the hip, the leg reaches {reach:.2f} m). Lower Stride or raise Speed.")
                drop = max(drop, -math.sqrt(reach * reach - flat * flat) - v.z)
    finally:
        scene.frame_set(saved_frame)
    return drop


def _write_motion(writer, obj, motion, frames, f0, hip_height, bounce):
    groups = {}
    for osc in motion:
        kind = "loc" if osc["channel"] in gaits_mod.LOCATION_CHANNELS else "rot"
        groups.setdefault((osc["bone"], kind), []).append(osc)

    for (bone_name, kind), oscs in groups.items():
        to_local = obj.data.bones[bone_name].matrix_local.to_3x3().transposed()
        key_frames = sorted({_frame(f0, t, frames) for o in oscs for t in _osc_times(o)})
        key_frames = [f for f in key_frames if f < f0 + frames] or [f0]
        key_frames.append(key_frames[0] + frames)
        handles = 'AUTO_CLAMPED' if len(oscs) == 1 else 'AUTO'

        channels = ([], [], [])
        for frame in key_frames:
            t = (frame - f0) / frames
            total = Vector()
            for osc in oscs:
                value = _osc_value(osc, t, bounce)
                scale = hip_height if kind == "loc" else math.radians(1.0)
                total += AXES[osc["channel"]] * value * scale
            if kind == "loc":
                values = to_local @ total
            elif total.length < 1e-12:
                values = (0.0, 0.0, 0.0)
            else:
                values = Quaternion(to_local @ total.normalized(), total.length).to_euler('XYZ')
            for axis in range(3):
                channels[axis].append((frame, values[axis], fcurves.BEZIER, handles))

        prop = "location" if kind == "loc" else "rotation_euler"
        for axis in range(3):
            if any(abs(k[1]) > 1e-7 for k in channels[axis]):
                writer.write(fcurves.bone_path(bone_name, prop), axis, bone_name, channels[axis])
