# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an armature from normalised species data (see loader.py).

Layers:
  Deform     DEF-* bones. Each copies the world transform of one control or
             mechanism bone ("driver"). Never animated directly.
  Mechanism  MCH-* bones: IK chains and helpers. Hidden.
  Controls   root, torso, hips, FK controls, IK feet and poles. The only
             bones animation touches.

The rig uses plain constraints only: no drivers, no scripts, no text blocks.
"""

import math

import bpy
from mathutils import Vector

from . import names, shapes

COLL_CONTROLS = "Controls"
COLL_DEFORM = "Deform"
COLL_MECHANISM = "Mechanism"
COLLECTIONS = (COLL_CONTROLS, COLL_DEFORM, COLL_MECHANISM)

COLOR_LEFT = 'THEME01'    # red
COLOR_RIGHT = 'THEME04'   # blue
COLOR_CENTER = 'THEME09'  # yellow
COLOR_ROOT = 'THEME03'    # green

UP = (0.0, 0.0, 1.0)
FORWARD = (0.0, -1.0, 0.0)


class RigBuildError(RuntimeError):
    pass


def _side_color(name):
    return {".L": COLOR_LEFT, ".R": COLOR_RIGHT}.get(names.split_suffix(name)[1], COLOR_CENTER)


def build_rig(context, species, location=(0.0, 0.0, 0.0)):
    """Create the armature object for `species` and return it."""
    if context.mode != 'OBJECT':
        raise RigBuildError("switch to Object Mode first")

    rig_name = "_".join(species["label"].split()) + "_rig"
    arm = bpy.data.armatures.new(rig_name)
    arm.display_type = 'OCTAHEDRAL'
    obj = bpy.data.objects.new(rig_name, arm)
    context.collection.objects.link(obj)
    obj.location = location
    obj.show_in_front = True
    obj["creature_rig_species"] = species["id"]
    obj["creature_rig_body_plan"] = species["body_plan"]

    bcolls = {name: arm.collections.new(name) for name in COLLECTIONS}
    bcolls[COLL_DEFORM].is_visible = False
    bcolls[COLL_MECHANISM].is_visible = False

    for other in context.view_layer.objects.selected:
        other.select_set(False)
    context.view_layer.objects.active = obj
    obj.select_set(True)

    bpy.ops.object.mode_set(mode='EDIT')
    try:
        plan = _build_edit_bones(arm, species, bcolls)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')

    _setup_pose(context, obj, species, plan)
    return obj


# -- edit mode -----------------------------------------------------------------

def _build_edit_bones(arm, species, bcolls):
    ebones = arm.edit_bones
    bones = species["bones"]
    ctl = species["controls"]
    parents = {}   # bone -> (parent, use_connect)
    display = {}   # control -> custom shape settings
    limbs = []     # data the pose stage needs per limb

    def new(name, head, tail, roll_to, coll, deform=False):
        bone = ebones.new(name)
        bone.head = Vector(head)
        bone.tail = Vector(tail)
        bone.align_roll(Vector(roll_to))
        bone.use_deform = deform
        bcolls[coll].assign(bone)
        return bone

    def copy_of(src, name, coll):
        b = bones[src]
        return new(name, b["head"], b["tail"], b["roll_to"], coll)

    def bone_len(src):
        b = bones[src]
        return (Vector(b["tail"]) - Vector(b["head"])).length

    def ring(name, shape, size, along, length, color=None):
        display[name] = {"shape": shape, "scale": (size, size, size),
                         "offset": (0.0, along * length, 0.0),
                         "color": color or _side_color(name)}

    # Deform layer mirrors the data hierarchy exactly.
    for name, b in bones.items():
        new(names.deform(name), b["head"], b["tail"], b["roll_to"], COLL_DEFORM, deform=True)
        if b["parent"]:
            parents[names.deform(name)] = (names.deform(b["parent"]), b["connect"])

    # Root on the ground at the rig origin, torso at the body pivot.
    size = ctl["root"]["size"]
    new(names.ROOT, (0, 0, 0), (0, size, 0), UP, COLL_CONTROLS)
    ring(names.ROOT, ctl["root"]["shape"], size, 0.0, 0.0, COLOR_ROOT)

    torso = ctl["torso"]
    at = Vector(bones[torso["at"]]["head"])
    new(names.TORSO, at, at + Vector((0, torso["size"], 0)), UP, COLL_CONTROLS)
    parents[names.TORSO] = (names.ROOT, False)
    ring(names.TORSO, torso["shape"], torso["size"], 0.0, 0.0)

    hips = ctl["hips"]
    copy_of(hips["bone"], names.HIPS, COLL_CONTROLS)
    parents[names.HIPS] = (names.TORSO, False)
    ring(names.HIPS, hips["shape"], hips["size"], hips["at"], bone_len(hips["bone"]))

    for fk in ctl["fk"]:
        copy_of(fk["bone"], fk["bone"], COLL_CONTROLS)
        parents[fk["bone"]] = (fk["parent"], False)
        ring(fk["bone"], fk["shape"], fk["size"], fk["at"], bone_len(fk["bone"]))

    for limb in ctl["limbs"]:
        limbs.append(_build_limb(limb, bones, new, copy_of, bone_len, parents, display))

    for child, (parent, connect) in parents.items():
        ebones[child].parent = ebones[parent]
        ebones[child].use_connect = connect

    # Pole angles depend on edit-bone axes, so take the first guess here.
    for info in limbs:
        upper = ebones[info["mch_upper"]]
        lower = ebones[info["mch_lower"]]
        info["pole_guess"] = _pole_angle(upper, lower, ebones[info["pole"]].head)

    return {"display": display, "limbs": limbs}


def _build_limb(limb, bones, new, copy_of, bone_len, parents, display):
    part = limb["bones"]
    lname = limb["name"]
    digitigrade = limb["type"] == "digitigrade"
    chain = limb["chain_length"]

    mch_upper, mch_lower = names.mch(part["upper"]), names.mch(part["lower"])
    copy_of(part["upper"], mch_upper, COLL_MECHANISM)
    copy_of(part["lower"], mch_lower, COLL_MECHANISM)
    parents[mch_upper] = (limb["parent"], False)
    parents[mch_lower] = (mch_upper, True)

    # IK foot control: at the ankle (plantigrade) or paw (digitigrade), lying
    # flat and pointing along the foot so its local Z is world up.
    foot = bones[part["foot"]]
    foot_head = Vector(foot["head"])
    flat = Vector(foot["tail"]) - foot_head
    flat.z = 0.0
    flat = flat.normalized() if flat.length > 1e-6 else Vector(FORWARD)
    ik = names.ik(lname)
    new(ik, foot_head, foot_head + flat * bone_len(part["foot"]), UP, COLL_CONTROLS)
    parents[ik] = (names.ROOT, False)

    tip = Vector(bones[part.get("toe", part["foot"])]["tail"])
    reach = max((tip - foot_head).dot(flat), bone_len(part["foot"]))
    display[ik] = {"shape": "square_xy",
                   "scale": (limb["foot_width"], reach * 0.6, 1.0),
                   "offset": (0.0, reach * 0.45, -foot_head.z),
                   "color": _side_color(ik)}

    target = names.ik_target(lname)
    if digitigrade:
        # The pastern/hock hangs off the foot control, reversed (paw -> joint),
        # so the foot control decides where the hock is and IK only solves the
        # upper two bones. That is what makes the hind leg bend at the hock.
        mid = bones[part["mid"]]
        rev = names.reverse(part["mid"])
        new(rev, mid["tail"], mid["head"], mid["roll_to"], COLL_MECHANISM)
        parents[rev] = (ik, False)
        joint = Vector(mid["head"])
        new(target, joint, joint + Vector((0, 0, chain * 0.1)), FORWARD, COLL_MECHANISM)
        parents[target] = (rev, False)
        mch_mid = names.mch(part["mid"])
        copy_of(part["mid"], mch_mid, COLL_MECHANISM)
        parents[mch_mid] = (mch_lower, True)
    else:
        new(target, foot_head, foot_head + Vector((0, 0, chain * 0.1)), FORWARD, COLL_MECHANISM)
        parents[target] = (ik, False)
        mch_mid = None

    mch_foot = names.mch(part["foot"])
    copy_of(part["foot"], mch_foot, COLL_MECHANISM)
    parents[mch_foot] = (ik, False)

    if "heel" in part:
        # Rides on the foot mechanism, so it turns with the foot.
        mch_heel = names.mch(part["heel"])
        copy_of(part["heel"], mch_heel, COLL_MECHANISM)
        parents[mch_heel] = (mch_foot, False)

    if "toe" in part:
        toe = part["toe"]
        copy_of(toe, toe, COLL_CONTROLS)
        parents[toe] = (mch_foot, False)
        display[toe] = {"shape": "circle", "scale": (limb["foot_width"] * 0.6,) * 3,
                        "offset": (0.0, bone_len(toe) * 0.5, 0.0), "color": _side_color(toe)}

    # Pole target in the plane of the limb, on the side the joint bends to.
    root_p = Vector(bones[part["upper"]]["head"])
    joint_p = Vector(bones[part["lower"]]["head"])
    tip_p = Vector(bones[part["lower"]]["tail"])
    axis = (tip_p - root_p).normalized()
    bend = (joint_p - (root_p + axis * (joint_p - root_p).dot(axis))).normalized()
    pole_pos = joint_p + bend * limb["pole_distance"]
    pole = names.pole(lname)
    new(pole, pole_pos, pole_pos + Vector((0, 0, chain * 0.1)), FORWARD, COLL_CONTROLS)
    parents[pole] = (names.ROOT, False)
    display[pole] = {"shape": "sphere", "scale": (chain * 0.04,) * 3,
                     "offset": (0.0, 0.0, 0.0), "color": _side_color(pole), "pole": True}

    return {"name": lname, "ik": ik, "pole": pole, "target": target,
            "mch_upper": mch_upper, "mch_lower": mch_lower, "mch_mid": mch_mid,
            "rest_joint": joint_p.copy(), "chain_length": chain}


def _signed_angle(u, v, normal):
    angle = u.angle(v)
    if u.cross(v).angle(normal) < 1.0:
        angle = -angle
    return angle


def _pole_angle(base, ik_bone, pole_location):
    pole_normal = (ik_bone.tail - base.head).cross(pole_location - base.head)
    projected = pole_normal.cross(base.tail - base.head)
    return _signed_angle(base.x_axis, projected, base.tail - base.head)


# -- pose mode -------------------------------------------------------------------

def _setup_pose(context, obj, species, plan):
    pbones = obj.pose.bones

    for name, d in plan["display"].items():
        pb = pbones[name]
        pb.custom_shape = shapes.get_shape(d["shape"])
        pb.use_custom_shape_bone_size = False
        pb.custom_shape_scale_xyz = d["scale"]
        pb.custom_shape_translation = d["offset"]
        pb.color.palette = d["color"]
        pb.rotation_mode = 'XYZ'
        if d.get("pole"):
            pb.lock_rotation = (True, True, True)
            pb.lock_rotation_w = True
            pb.lock_scale = (True, True, True)

    for bone, driver in species["drivers"].items():
        con = pbones[names.deform(bone)].constraints.new('COPY_TRANSFORMS')
        con.name = "Follow " + driver
        con.target = obj
        con.subtarget = driver

    for info in plan["limbs"]:
        ik = pbones[info["mch_lower"]].constraints.new('IK')
        ik.name = "IK"
        ik.target = obj
        ik.subtarget = info["target"]
        ik.pole_target = obj
        ik.pole_subtarget = info["pole"]
        ik.chain_count = 2
        ik.use_stretch = False
        info["constraint"] = ik
        if info["mch_mid"]:
            track = pbones[info["mch_mid"]].constraints.new('DAMPED_TRACK')
            track.name = "Point at foot"
            track.target = obj
            track.subtarget = info["ik"]
            track.track_axis = 'TRACK_Y'

    for info in plan["limbs"]:
        _fit_pole_angle(context, obj, info)


def _fit_pole_angle(context, obj, info):
    """Pick the pole angle that keeps the rest pose exactly where it is."""
    con = info["constraint"]
    joint = obj.pose.bones[info["mch_lower"]]

    def error(angle):
        con.pole_angle = angle
        context.view_layer.update()
        return (joint.head - info["rest_joint"]).length

    guess = info["pole_guess"]
    candidates = [guess, -guess, guess + math.pi, -guess + math.pi,
                  guess - math.pi / 2, guess + math.pi / 2]
    best = min(candidates, key=error)
    best_error = error(best)
    if best_error > 1e-3 * info["chain_length"]:
        raise RigBuildError(f"could not align the IK pole for {info['name']} "
                            f"(off by {best_error:.4f} m); check the limb's roll_to data")
    con.pole_angle = math.atan2(math.sin(best), math.cos(best))
    context.view_layer.update()
