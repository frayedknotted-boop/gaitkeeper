# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless tests. Run from anywhere:

    blender --background --factory-startup --python-exit-code 1 --python tools/run_tests.py

Builds every species rig and checks bone counts, collections, roll, that the
rest pose is untouched by the constraints, that IK bends the right way, that
everything follows the root, mirroring, that no code ends up in the file,
and that the rig survives save/reload. Also runs the security scan.
"""

import importlib.util
import json
import math
import sys
import tempfile
import traceback
from pathlib import Path

import bpy
from mathutils import Vector

ADDON_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ADDON_DIR / "tools"))
import security_scan  # noqa: E402

PACKAGE = "gaitkeeper"
TOL = 1e-4


def load_addon():
    spec = importlib.util.spec_from_file_location(
        PACKAGE, ADDON_DIR / "__init__.py", submodule_search_locations=[str(ADDON_DIR)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    module.register()
    return module


addon = load_addon()
loader = sys.modules[PACKAGE + ".rig.loader"]
names = sys.modules[PACKAGE + ".rig.names"]

TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


def species_ids():
    found, errors = loader.list_species()
    assert not errors, errors
    return [s["id"] for s in found]


def clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for arm in list(bpy.data.armatures):
        bpy.data.armatures.remove(arm)
    for mesh in list(bpy.data.meshes):
        bpy.data.meshes.remove(mesh)
    for action in list(bpy.data.actions):
        bpy.data.actions.remove(action)


def build(species_id, clear=True):
    if clear:
        clear_scene()
    result = bpy.ops.creature_rig.add(species=species_id)
    assert result == {'FINISHED'}, f"operator returned {result}"
    obj = bpy.context.view_layer.objects.active
    assert obj is not None and obj.type == 'ARMATURE'
    return obj, loader.load_species(species_id)


def update():
    bpy.context.view_layer.update()


def matrix_diff(a, b):
    return max(abs(a[i][j] - b[i][j]) for i in range(4) for j in range(4))


# -- per-species checks ------------------------------------------------------------

def check_counts(obj, data):
    ctl = data["controls"]
    limbs = ctl["limbs"]
    expected = {
        "Deform": len(data["bones"]),
        "Controls": 3 + len(ctl["fk"]) + sum(2 + ("toe" in l["bones"]) for l in limbs),
        "Mechanism": sum((6 if l["type"] == "digitigrade" else 4) + ("heel" in l["bones"]) for l in limbs),
    }
    arm = obj.data
    got = {c.name: len(c.bones) for c in arm.collections_all}
    assert got == expected, f"bone counts {got} != expected {expected}"
    assert len(arm.bones) == sum(expected.values())
    for bone in arm.bones:
        assert len(bone.collections) == 1, f"{bone.name} is in {len(bone.collections)} collections"
        is_def = bone.name.startswith("DEF-")
        assert bone.use_deform == is_def, f"{bone.name}: use_deform={bone.use_deform}"
        assert (bone.collections[0].name == "Deform") == is_def
        assert (bone.collections[0].name == "Mechanism") == bone.name.startswith("MCH-")
    assert arm.collections_all["Controls"].is_visible
    assert not arm.collections_all["Deform"].is_visible
    assert not arm.collections_all["Mechanism"].is_visible


def check_rest_pose(obj, data):
    update()
    for pb in obj.pose.bones:
        diff = matrix_diff(pb.matrix, pb.bone.matrix_local)
        assert diff < TOL, f"{pb.name} moves away from its rest pose by {diff:.6f}"


def check_roll(obj, data):
    for name, b in data["bones"].items():
        bone = obj.data.bones[names.deform(name)]
        y = bone.matrix_local.col[1].xyz
        z = bone.matrix_local.col[2].xyz
        want = Vector(b["roll_to"])
        want = (want - y * want.dot(y)).normalized()
        assert z.dot(want) > 0.999, f"{bone.name}: Z axis {tuple(z)} != roll_to {tuple(want)}"


def check_ik_bend(obj, data):
    for limb in data["controls"]["limbs"]:
        part = limb["bones"]
        ik = obj.pose.bones[names.ik(limb["name"])]
        joint = obj.pose.bones[names.mch(part["lower"])]
        rest_joint = joint.head.copy()
        chain = limb["chain_length"]
        lift = Vector((0, 0, 0.25 * chain))
        ik.location = ik.bone.matrix_local.to_3x3().inverted() @ lift
        update()
        moved = joint.head - rest_joint
        bend = Vector(limb["bend"]).normalized()
        assert moved.dot(bend) > 0.02 * chain, \
            f"{limb['name']}: lifting the foot moved the joint {tuple(moved)}, expected towards {tuple(bend)}"
        target = obj.pose.bones[names.ik_target(limb["name"])]
        gap = (joint.tail - target.head).length
        assert gap < 1e-3, f"{limb['name']}: IK chain misses its target by {gap:.4f}"
        deform = obj.pose.bones[names.deform(part["lower"])]
        assert (deform.head - joint.head).length < TOL, f"{limb['name']}: deform bone does not follow"
        if "mid" in part:
            mid = obj.pose.bones[names.mch(part["mid"])]
            assert (mid.tail - ik.head).length < 1e-3, f"{limb['name']}: hock/pastern does not reach the foot"
        ik.location = (0, 0, 0)
        update()


def check_follows_root(obj, data):
    root = obj.pose.bones[names.ROOT]
    rest = {n: obj.pose.bones[names.deform(n)].head.copy() for n in data["bones"]}
    root.location = root.bone.matrix_local.to_3x3().inverted() @ Vector((0.5, -0.3, 0.2))
    update()
    for name, before in rest.items():
        moved = obj.pose.bones[names.deform(name)].head - before
        assert (moved - Vector((0.5, -0.3, 0.2))).length < 1e-3, f"DEF-{name} does not follow root"
    root.location = (0, 0, 0)
    update()


def check_mirror(obj, data):
    for bone in obj.data.bones:
        if not bone.name.endswith(".L"):
            continue
        other = obj.data.bones.get(names.mirror(bone.name))
        assert other is not None, f"{bone.name} has no .R twin"
        for a, b in ((bone.head_local, other.head_local), (bone.tail_local, other.tail_local)):
            assert (Vector((-a.x, a.y, a.z)) - b).length < TOL, f"{bone.name} is not mirrored"
        za, zb = bone.matrix_local.col[2].xyz, other.matrix_local.col[2].xyz
        assert (Vector((-za.x, za.y, za.z)) - zb).length < 1e-3, f"{bone.name} roll is not mirrored"


def check_no_code(obj, data):
    assert len(bpy.data.texts) == 0, "text blocks were created"
    for idblock in (obj, obj.data):
        ad = idblock.animation_data
        assert ad is None or len(ad.drivers) == 0, f"{idblock.name} has drivers"
    allowed = {'COPY_TRANSFORMS', 'IK', 'DAMPED_TRACK'}
    for pb in obj.pose.bones:
        for con in pb.constraints:
            assert con.type in allowed, f"{pb.name}: unexpected constraint {con.type}"


def check_shapes(obj, data):
    for pb in obj.pose.bones:
        is_control = pb.bone.collections[0].name == "Controls"
        assert (pb.custom_shape is not None) == is_control, f"{pb.name}: custom shape mismatch"
        if is_control:
            assert pb.rotation_mode == 'XYZ', f"{pb.name}: rotation mode {pb.rotation_mode}"


SPECIES_CHECKS = (check_counts, check_rest_pose, check_roll, check_ik_bend,
                  check_follows_root, check_mirror, check_no_code, check_shapes)


@test
def test_species_found():
    ids = species_ids()
    assert {"human", "dog", "cat", "horse", "bird"} <= set(ids), ids


@test
def test_bird_flies():
    obj, _data = build("bird")
    assert bpy.ops.creature_rig.generate_motion(gait="fly", in_place=True) == {'FINISHED'}
    scene = bpy.context.scene
    tips, toes = [], []
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        pb = obj.pose.bones
        tips.append((pb["DEF-wing_hand.L"].tail.z, pb["DEF-wing_hand.R"].tail.z))
        toes.append(min(pb["DEF-leg_foot.L"].tail.z, pb["DEF-leg_foot.R"].tail.z))
    left = [t[0] for t in tips]
    assert max(left) - min(left) > 0.15, f"wing tip only moves {max(left) - min(left):.3f} m"
    assert all(abs(a - b) < 1e-4 for a, b in tips), "wings do not flap together"
    hip = obj.pose.bones["MCH-leg_thigh.L"].head.z
    assert min(toes) > hip - 0.11, "feet are not tucked up in flight"


def make_species_test(species_id, check):
    def run():
        obj, data = build(species_id)
        check(obj, data)
    run.__name__ = f"{species_id}: {check.__name__}"
    return run


for _sid in species_ids():
    for _check in SPECIES_CHECKS:
        TESTS.append(make_species_test(_sid, _check))


# -- procedural motion ----------------------------------------------------------------

fcurves_mod = sys.modules[PACKAGE + ".anim.fcurves"]
gaits_mod = sys.modules[PACKAGE + ".anim.gaits"]
MAX_KEYS = 12


def generate_motion(species_id, gait_id, in_place):
    obj, data = build(species_id)
    result = bpy.ops.creature_rig.generate_motion(gait=gait_id, in_place=in_place, frame_start=1)
    assert result == {'FINISHED'}, f"generate returned {result}"
    action = obj.animation_data.action
    frames = bpy.context.scene.frame_end - bpy.context.scene.frame_start + 1
    return obj, data, action, frames


def check_curves(obj, action, frames):
    controls = {b.name for b in obj.data.bones if b.collections[0].name == "Controls"}
    curves = fcurves_mod.fcurves_of(action)
    assert curves, "action has no F-curves"
    for fc in curves:
        bone = fc.data_path.split('"')[1]
        assert bone in controls, f"{fc.data_path}: only controls may be animated"
        points = fc.keyframe_points
        assert 2 <= len(points) <= MAX_KEYS, f"{fc.data_path}[{fc.array_index}]: {len(points)} keys"
        assert any(m.type == 'CYCLES' for m in fc.modifiers), f"{fc.data_path}: no Cycles modifier"
        first, last = points[0].co, points[-1].co
        assert abs((last.x - first.x) - frames) < 1e-6, f"{fc.data_path}: keys span {last.x - first.x} frames"
        assert all(abs(p.co.x - round(p.co.x)) < 1e-6 for p in points), f"{fc.data_path}: sub-frame keys"
        if bone != names.ROOT:
            assert abs(last.y - first.y) < 1e-6, f"{fc.data_path}[{fc.array_index}]: loop does not close"


def sample_cycle(obj, data, frames, gait):
    """Frame-by-frame samples of everything the motion checks need."""
    scene = bpy.context.scene
    f0 = scene.frame_start
    limbs = data["controls"]["limbs"]
    samples = []
    for frame in range(f0, f0 + frames + 1):
        scene.frame_set(frame)
        pb = obj.pose.bones
        sample = {"frame": frame, "root": pb[names.ROOT].matrix.copy(),
                  "def": {b.name: b.matrix.copy() for b in pb if b.name.startswith("DEF-")}, "legs": {}}
        for limb in limbs:
            part = limb["bones"]
            ik = pb[names.ik(limb["name"])]
            foot = pb[names.mch(part["foot"])]
            sample["legs"][limb["name"]] = {
                "hip": pb[names.mch(part["upper"])].head.copy(),
                "joint": pb[names.mch(part["lower"])].head.copy(),
                "target": pb[names.ik_target(limb["name"])].head.copy(),
                "chain_tip": pb[names.mch(part["lower"])].tail.copy(),
                "ik_head": ik.head.copy(), "ik_rest": ik.bone.head_local.copy(),
                "ik_loc_up": ik.location.copy(), "ik_pitch": ik.rotation_euler.x,
                "foot_low": min(foot.head.z, foot.tail.z),
                "toe_low": min(pb[names.deform(b)].tail.z for b in part.values()),
            }
        samples.append(sample)
    return samples


def check_motion(obj, data, frames, gait, in_place, samples):
    first, last = samples[0], samples[-1]
    # Seamless loop: the pose at the end of the cycle equals the start (relative to the root).
    for name, m0 in first["def"].items():
        a = first["root"].inverted() @ m0
        b = last["root"].inverted() @ last["def"][name]
        assert matrix_diff(a, b) < 1e-4, f"{name}: loop start and end differ by {matrix_diff(a, b):.5f}"
    if not in_place and (gait["legs"] or gait["travel"]):
        travel = last["root"].translation - first["root"].translation
        expected = sys.modules[PACKAGE + ".anim.generate"].DIRECTIONS[gait["direction"]]
        assert travel.dot(expected) > 0.05 and travel.length - travel.dot(expected) < 1e-4, \
            f"root motion should travel {gait['direction']}, moved {tuple(travel)}"

    for limb in data["controls"]["limbs"]:
        name = limb["name"]
        bend = Vector(limb["bend"]).normalized()
        for s in samples:
            leg = s["legs"][name]
            reach = (leg["target"] - leg["hip"]).length
            assert reach <= limb["chain_length"] * 0.995, \
                f"{name} frame {s['frame']}: leg overstretched ({reach:.3f} > {limb['chain_length']:.3f})"
            assert (leg["chain_tip"] - leg["target"]).length < 2e-3, \
                f"{name} frame {s['frame']}: IK misses its target"
            offset = loader.limb_bend(tuple(leg["hip"]), tuple(leg["joint"]), tuple(leg["target"]))
            assert Vector(offset).dot(bend) > 0, f"{name} frame {s['frame']}: joint bends the wrong way"
            ground_tol = max(0.003, 0.004 * data["anim"]["hip_height"])
            assert leg["toe_low"] > -ground_tol, f"{name} frame {s['frame']}: foot {leg['toe_low']:.3f} m below ground"


def check_planted(data, gait, samples):
    """With root motion, a foot that is flat on the ground must not slide."""
    for leg_name in gait["legs"]:
        runs, current = [], []
        for s in samples:
            leg = s["legs"][leg_name]
            flat = abs(leg["ik_pitch"]) < 1e-5 and abs(leg["ik_head"].z - leg["ik_rest"].z) < 1e-4
            if flat:
                current.append(leg["ik_head"])
            elif current:
                runs.append(current)
                current = []
        if current:
            runs.append(current)
        runs = [r for r in runs if len(r) >= 2]
        assert runs, f"{leg_name}: never stands flat on the ground"
        for run in runs:
            drift = max((p - run[0]).length for p in run)
            assert drift < 2e-3, f"{leg_name}: planted foot slides {drift * 1000:.1f} mm"


def make_motion_test(species_id, gait_id, in_place):
    def run():
        obj, data, action, frames = generate_motion(species_id, gait_id, in_place)
        gait = gaits_mod.load_gaits(data["body_plan"], data)[gait_id]
        check_curves(obj, action, frames)
        samples = sample_cycle(obj, data, frames, gait)
        check_motion(obj, data, frames, gait, in_place, samples)
        if not in_place and gait["legs"]:
            check_planted(data, gait, samples)
        check_no_code(obj, data)
    run.__name__ = f"{species_id}: {gait_id} ({'in place' if in_place else 'root motion'})"
    return run


for _sid in species_ids():
    _plan = loader.load_species(_sid)["body_plan"]
    for _gid in gaits_mod.load_gaits(_plan):
        for _in_place in (True, False):
            TESTS.append(make_motion_test(_sid, _gid, _in_place))


# -- one-off actions -----------------------------------------------------------------

actions_mod = sys.modules[PACKAGE + ".anim.actions"]
MAX_ACTION_KEYS = 40
MAX_TURN_FOOT_KEYS = 64   # planted feet in a turn are sampled every frame


def check_action_reach(obj, data, samples):
    for limb in data["controls"]["limbs"]:
        name = limb["name"]
        bend = Vector(limb["bend"]).normalized()
        ground_tol = max(0.003, 0.004 * data["anim"]["hip_height"])
        for s in samples:
            leg = s["legs"][name]
            reach = (leg["target"] - leg["hip"]).length
            assert reach <= limb["chain_length"] * 0.995, \
                f"{name} frame {s['frame']}: leg overstretched ({reach:.3f} > {limb['chain_length']:.3f})"
            assert (leg["chain_tip"] - leg["target"]).length < 2e-3, f"{name} frame {s['frame']}: IK misses"
            offset = loader.limb_bend(tuple(leg["hip"]), tuple(leg["joint"]), tuple(leg["target"]))
            facing = s["root"].to_3x3() @ bend   # the bend turns with the creature
            assert Vector(offset).dot(facing) > 0, f"{name} frame {s['frame']}: joint bends the wrong way"
            assert leg["toe_low"] > -ground_tol, f"{name} frame {s['frame']}: foot below ground"


def check_turn(obj, act, samples, f0, frames):
    root_yaw = samples[-1]["root"].to_euler().z
    assert abs(math.degrees(root_yaw) - act["angle"]) < 0.5, (math.degrees(root_yaw), act["angle"])
    for leg, (start, end) in act["steps"].items():
        fs, fe = f0 + round(start * frames), f0 + round(end * frames)
        for window in ([s for s in samples if s["frame"] <= fs],
                       [s for s in samples if s["frame"] >= max(fe, fs + 2)]):
            heads = [s["legs"][leg]["ik_head"] for s in window]
            drift = max((h - heads[0]).length for h in heads) if heads else 0.0
            assert drift < 3e-3, f"{leg}: planted foot slides {drift * 1000:.1f} mm during the turn"


def make_action_test(species_id, action_id):
    def run():
        obj, data = build(species_id)
        result = bpy.ops.creature_rig.generate_motion(gait=action_id, in_place=False)
        assert result == {'FINISHED'}, result
        action = obj.animation_data.action
        assert not action.use_cyclic, "one-off actions must not loop"
        controls = {b.name for b in obj.data.bones if b.collections[0].name == "Controls"}
        for fc in fcurves_mod.fcurves_of(action):
            assert fc.data_path.split('"')[1] in controls, f"{fc.data_path}: only controls may be animated"
            assert not any(m.type == 'CYCLES' for m in fc.modifiers), f"{fc.data_path}: has a Cycles modifier"
            limit = MAX_TURN_FOOT_KEYS if '"ik_' in fc.data_path else MAX_ACTION_KEYS
            assert len(fc.keyframe_points) <= limit, f"{fc.data_path}: {len(fc.keyframe_points)} keys"
        scene = bpy.context.scene
        frames = scene.frame_end - scene.frame_start
        samples = sample_cycle(obj, data, frames, None)
        check_action_reach(obj, data, samples)
        # No part of the body (tails, heads...) may go through the ground.
        ground_tol = max(0.003, 0.004 * data["anim"]["hip_height"])
        for s in samples:
            for name, matrix in s["def"].items():
                tail = matrix @ Vector((0.0, obj.data.bones[name].length, 0.0))
                low = min(matrix.translation.z, tail.z)
                assert low > -ground_tol, f"{name} frame {s['frame']}: {low:.3f} m below the ground"
        act = actions_mod.load_actions(data["body_plan"])[action_id]
        if act["type"] == "turn":
            check_turn(obj, act, samples, scene.frame_start, frames)
        check_no_code(obj, data)
    run.__name__ = f"{species_id}: action {action_id}"
    return run


for _sid in species_ids():
    _plan = loader.load_species(_sid)["body_plan"]
    for _aid in actions_mod.load_actions(_plan):
        TESTS.append(make_action_test(_sid, _aid))


@test
def test_action_ids_do_not_clash_with_gaits():
    for plan in loader.BODY_PLANS:
        clash = set(actions_mod.load_actions(plan)) & set(gaits_mod.load_gaits(plan))
        assert not clash, f"{plan}: {clash}"


@test
def test_stand_up_is_sit_reversed():
    def pose_at(action_id, at_end):
        obj, _data = build("dog")
        bpy.ops.creature_rig.generate_motion(gait=action_id)
        scene = bpy.context.scene
        scene.frame_set(scene.frame_end if at_end else scene.frame_start)
        return {pb.name: pb.matrix.copy() for pb in obj.pose.bones if pb.name.startswith("DEF-")}
    sat, rising = pose_at("sit", True), pose_at("stand_up", False)
    worst = max(matrix_diff(sat[n], rising[n]) for n in sat)
    assert worst < 1e-4, f"stand up does not start where sit ends ({worst:.5f})"


@test
def test_action_loader_rejects_bad_data():
    for action, fragment in (({"frames": 10, "keys": [{"t": 0.2}, {"t": 1.0}]}, "first key"),
                             ({"frames": 10, "keys": [{"t": 0.0}, {"t": 0.5}]}, "last key"),
                             ({"frames": 10, "type": "turn", "angle": 90, "steps": {"leg.L": [0, 0.5]},
                               "keys": [{"t": 0.0, "pose": {"root": {"yaw": 5}}}, {"t": 1.0}]}, "leave them out"),
                             ({"reverse_of": "missing"}, "not a (non-derived) action")):
        raw = {"schema": 1, "body_plan": "biped", "actions": {"bad": action}}
        try:
            actions_mod.normalise(raw, "biped", "test")
        except loader.RigDataError as err:
            assert fragment in str(err), err
        else:
            raise AssertionError(f"bad action accepted (expected '{fragment}')")


props_mod = sys.modules[PACKAGE + ".props"]
proxy_mod = sys.modules[PACKAGE + ".rig.proxy"]


def make_proxy_test(species_id):
    def run():
        rig, data = build(species_id)
        assert bpy.ops.creature_rig.add_proxy_body() == {'FINISHED'}
        body = proxy_mod.find_proxy(rig)
        assert body is not None and body.parent == rig, "proxy body is not parented to the rig"
        mods = [m for m in body.modifiers if m.type == 'ARMATURE']
        assert len(mods) == 1 and mods[0].object == rig, "proxy body needs one Armature modifier on the rig"
        deform = {b.name for b in rig.data.bones if b.name.startswith("DEF-")}
        assert {g.name for g in body.vertex_groups} == deform, "one vertex group per deform bone"
        for vert in body.data.vertices:
            weights = [g.weight for g in vert.groups]
            assert weights == [1.0], f"vertex {vert.index} has weights {weights}"
        # The body moves with the rig.
        rest = [v.co.copy() for v in body.data.vertices]
        assert bpy.ops.creature_rig.generate_motion(gait="walk") == {'FINISHED'}
        bpy.context.scene.frame_set(bpy.context.scene.frame_start + 3)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        evaluated = body.evaluated_get(depsgraph)
        moved = max((rig.matrix_world.inverted() @ evaluated.matrix_world @ v.co - r).length
                    for v, r in zip(evaluated.data.vertices, rest))
        assert moved > 0.01 * data["anim"]["hip_height"], f"proxy body does not follow the rig ({moved:.4f} m)"
        # Rebuilding replaces it.
        count = len(body.data.vertices)
        assert bpy.ops.creature_rig.add_proxy_body() == {'FINISHED'}
        bodies = [o for o in bpy.data.objects if o.get(proxy_mod.TAG) == rig.name]
        assert len(bodies) == 1 and len(bodies[0].data.vertices) == count, "rebuild should replace the body"
        assert len([m for m in bodies[0].modifiers if m.type == 'ARMATURE']) == 1
    run.__name__ = f"{species_id}: proxy body"
    return run


for _sid in species_ids():
    TESTS.append(make_proxy_test(_sid))


@test
def test_loader_rejects_bad_proxy():
    raw = raw_human()
    raw["proxy"] = {"tentacle.L": 0.1}
    expect_error(raw, "unknown bone")
    raw["proxy"] = {"thigh.L": [0.1, -1]}
    expect_error(raw, "radius")


@test
def test_drill_down_selection():
    obj, _data = build("human")
    s = obj.creature_rig_motion
    motions = [i[0] for i in props_mod._motion_items(s, bpy.context)]
    assert "walk" in motions and "walk_sneak" not in motions and "jump" not in motions, motions
    s.motion = "walk"
    styles = [i[0] for i in props_mod._style_items(s, bpy.context)]
    assert styles[0] == props_mod.NORMAL and "walk_sneak" in styles and "idle_alert" not in styles, styles
    s.style = "walk_sneak"
    assert props_mod.selected_loop(s) == "walk_sneak"
    s.motion = "run"
    assert s.style == props_mod.NORMAL and props_mod.selected_loop(s) == "run", "run has no styles"
    s.motion = "walk"
    assert s.style == "walk_sneak", "switching back should restore the last style used with walk"
    assert [i[0] for i in props_mod._action_items(s, bpy.context)][:1] == ["jump"]


@test
def test_dropdowns_follow_what_was_generated():
    obj, _data = build("dog")
    s = obj.creature_rig_motion
    assert bpy.ops.creature_rig.generate_motion(gait="idle_sleepy") == {'FINISHED'}
    assert (s.motion, s.style) == ("idle", "idle_sleepy"), (s.motion, s.style)
    assert bpy.ops.creature_rig.generate_motion(gait="sit") == {'FINISHED'}
    assert s.action == "sit" and (s.motion, s.style) == ("idle", "idle_sleepy"), \
        "generating an action must not change the loop selection"


@test
def test_old_single_choice_settings_migrate():
    obj, _data = build("human")
    s = obj.creature_rig_motion
    s.gait = "walk_tired"            # what rigs saved before the drill-down stored
    assert s.get("motion") is None
    props_mod.migrate(s)
    assert (s.motion, s.style) == ("walk", "walk_tired"), (s.motion, s.style)


@test
def test_regenerate_replaces_action():
    obj, _data = build("human")
    for _ in range(3):
        assert bpy.ops.creature_rig.generate_motion(gait="walk") == {'FINISHED'}
    walk = [a for a in bpy.data.actions if a.name.startswith(obj.name + "_walk")]
    assert len(walk) == 1, [a.name for a in walk]
    assert bpy.ops.creature_rig.generate_motion(gait="idle") == {'FINISHED'}
    assert obj.animation_data.action.name == obj.name + "_idle"
    assert bpy.data.actions.get(obj.name + "_walk") is not None, "other gaits are kept"


@test
def test_settings_change_timing():
    obj, _data = build("dog")
    bpy.ops.creature_rig.generate_motion(gait="trot", speed=2.0)
    fast = bpy.context.scene.frame_end
    bpy.ops.creature_rig.generate_motion(gait="trot", speed=1.0, weight=1.0)
    heavy = bpy.context.scene.frame_end
    assert fast < heavy, (fast, heavy)


@test
def test_default_gaits_stay_upright():
    generate_mod = sys.modules[PACKAGE + ".anim.generate"]
    crouched = []
    for sid in species_ids():
        obj, data = build(sid)
        for gid in gaits_mod.load_gaits(data["body_plan"], data):
            _action, info = generate_mod.generate(bpy.context.scene, obj, data, gid,
                                                  generate_mod.MotionSettings())
            ratio = info["drop"] / data["anim"]["hip_height"]
            if info["warning"]:
                crouched.append(f"{sid} {gid}: {ratio:.0%}")
    assert not crouched, "default gaits crouch too much: " + ", ".join(crouched)


def flat_frames(obj, ik_name):
    """Frames in one cycle where a foot control is flat on the ground."""
    scene = bpy.context.scene
    pb = obj.pose.bones[ik_name]
    count = 0
    for frame in range(scene.frame_start, scene.frame_end + 1):
        scene.frame_set(frame)
        on_ground = abs(pb.head.z - pb.bone.head_local.z) < 1e-4
        if on_ground and abs(pb.rotation_euler.x) < 1e-5:
            count += 1
    return count


@test
def test_limp_favours_one_leg():
    obj, _data = build("human")
    bpy.ops.creature_rig.generate_motion(gait="limp")
    good, bad = flat_frames(obj, "ik_leg.L"), flat_frames(obj, "ik_leg.R")
    assert bad < good - 2, f"injured leg is on the ground {bad} frames, good leg {good}"


@test
def test_ramp_shape_rises_fast_falls_slow():
    gen_mod = sys.modules[PACKAGE + ".anim.generate"]
    osc = {"shape": "ramp", "freq": 1, "phase": 0.0, "width": 0.25, "amp": 1.0, "offset": 0.0,
           "channel": "pitch"}
    assert abs(gen_mod._osc_value(osc, 0.0, 1.0) + 1.0) < 1e-9
    assert abs(gen_mod._osc_value(osc, 0.25, 1.0) - 1.0) < 1e-9
    assert gen_mod._osc_value(osc, 0.125, 1.0) > -0.1 and gen_mod._osc_value(osc, 0.625, 1.0) < 0.1
    assert sorted(gen_mod._osc_times(osc)) == [0.0, 0.25]


@test
def test_walking_backwards_lands_on_the_toes():
    obj, _data = build("human")
    bpy.ops.creature_rig.generate_motion(gait="walk_back")
    scene = bpy.context.scene
    scene.frame_set(scene.frame_start)   # leg.L touches down at phase 0
    foot = obj.pose.bones["DEF-foot.L"]
    toe = obj.pose.bones["DEF-toe.L"]
    rest_tip = obj.data.bones["DEF-toe.L"].tail_local.z
    assert abs(toe.tail.z - rest_tip) < 0.003, \
        f"toe tip at {toe.tail.z:.3f} m, should stay at its rest height {rest_tip:.3f} m (the pivot)"
    assert foot.head.z > obj.data.bones["DEF-foot.L"].head_local.z + 0.005, "heel should be raised"


@test
def test_human_heel_turns_with_the_foot():
    obj, _data = build("human")
    bpy.ops.creature_rig.generate_motion(gait="walk")
    scene = bpy.context.scene
    bones, pb = obj.data.bones, obj.pose.bones
    for side in (".L", ".R"):
        heel = pb["DEF-heel" + side]
        assert heel.constraints[0].subtarget == "MCH-heel" + side
        assert bones["MCH-heel" + side].parent.name == "MCH-foot" + side
    for frame in range(scene.frame_start, scene.frame_end + 1, 3):
        scene.frame_set(frame)
        for side in (".L", ".R"):
            rest = bones["DEF-foot" + side].matrix_local.inverted() @ bones["DEF-heel" + side].matrix_local
            now = pb["DEF-foot" + side].matrix.inverted() @ pb["DEF-heel" + side].matrix
            assert matrix_diff(rest, now) < 1e-4, f"frame {frame}: heel{side} drifts from the foot"
            assert pb["DEF-heel" + side].tail.z > -0.01, f"frame {frame}: heel{side} below ground"


@test
def test_regenerating_keeps_renamed_actions():
    obj, _data = build("human")
    mine = lambda: sorted(a.name for a in bpy.data.actions if a.name.startswith(obj.name + "_"))
    for gait in ("walk", "jump"):   # a loop and a one-off action
        bpy.ops.creature_rig.generate_motion(gait=gait)
        bpy.ops.creature_rig.generate_motion(gait=gait)
        assert mine().count(f"{obj.name}_{gait}") == 1, f"{gait}: unrenamed action was not replaced {mine()}"
        edited = obj.animation_data.action
        edited.name = f"{obj.name}_{gait}_edited"
        bpy.ops.creature_rig.generate_motion(gait=gait)
        assert f"{obj.name}_{gait}_edited" in mine(), f"{gait}: renamed action was deleted"
        assert obj.animation_data.action.name == f"{obj.name}_{gait}", obj.animation_data.action.name
        bpy.ops.creature_rig.generate_motion(gait=gait)
        assert f"{obj.name}_{gait}_edited" in mine(), f"{gait}: renamed action was deleted the second time"
        assert len([n for n in mine() if n.startswith(f"{obj.name}_{gait}")]) == 2, mine()


@test
def test_loader_rejects_detached_heel():
    raw = raw_human()
    heel = next(b for b in raw["bones"] if b["name"] == "heel.L")
    heel["head"] = [0.11, 0.0, 0.09]
    expect_error(raw, "must start where 'foot.L' starts")
    heel["head"] = [0.11, 0.03, 0.09]
    heel["parent"] = "shin.L"
    expect_error(raw, "must have 'foot.L' as parent")


@test
def test_presets_build_on_their_base():
    human = gaits_mod.load_gaits("biped", loader.load_species("human"))
    walk, sneak = human["walk"], human["walk_sneak"]
    assert sneak["preset_of"] == "walk" and sneak["label"] == "Walk · Sneak", sneak["label"]
    assert sneak["frames"] == round(walk["frames"] * 1.4), sneak["frames"]
    assert len(sneak["motion"]) > len(walk["motion"])
    horse = gaits_mod.load_gaits("quadruped", loader.load_species("horse"))
    assert horse["walk_sneak"]["frames"] == round(horse["walk"]["frames"] * 1.4), \
        "presets must inherit the species' own timing"
    for raw_preset, fragment in (({"base": "nope"}, "base must name a gait"),
                                 ({"base": "walk", "speed": 2}, "allowed keys"),
                                 ({"base": "walk", "motion_scale": {"head": -1}}, "motion_scale")):
        raw = {"schema": 1, "body_plan": "biped",
               "gaits": {"walk": {"frames": 30}}, "presets": {"walk_x": raw_preset}}
        try:
            gaits_mod.normalise(raw, "biped", "test")
        except loader.RigDataError as err:
            assert fragment in str(err), err
        else:
            raise AssertionError(f"bad preset accepted: {raw_preset}")


@test
def test_sneak_is_lower_than_walk():
    def mean_torso_height(gait_id):
        obj, _data = build("human")
        bpy.ops.creature_rig.generate_motion(gait=gait_id)
        scene = bpy.context.scene
        heights = []
        for frame in range(scene.frame_start, scene.frame_end + 1):
            scene.frame_set(frame)
            heights.append(obj.pose.bones["torso"].head.z)
        return sum(heights) / len(heights)
    walk, sneak = mean_torso_height("walk"), mean_torso_height("walk_sneak")
    assert sneak < walk - 0.03, (walk, sneak)


@test
def test_settings_saved_on_rig():
    obj, _data = build("human")
    bpy.ops.creature_rig.generate_motion(gait="run", speed=1.5, weight=0.8, in_place=False)
    saved = obj.creature_rig_motion
    assert (saved.gait, round(saved.speed, 3), round(saved.weight, 3), saved.in_place) == \
        ("run", 1.5, 0.8, False), (saved.gait, saved.speed, saved.weight, saved.in_place)


@test
def test_species_gait_overrides():
    horse = loader.load_species("horse")
    gallop = gaits_mod.load_gaits("quadruped", horse)["gallop"]
    assert gallop["legs"]["leg_front.L"] == 0.45 and gallop["frames"] == 14, gallop["legs"]
    plain = gaits_mod.load_gaits("quadruped")["gallop"]
    assert plain["legs"]["leg_front.L"] == 0.55, "overrides must not leak into the shared gait file"
    assert gaits_mod.motion_scale_for("tail_03", {"tail_*": 0.5, "tail_03": 2.0}) == 2.0
    assert gaits_mod.motion_scale_for("tail_02", {"tail_*": 0.5}) == 0.5
    bad = dict(horse, gait_overrides={"walk": {"motion": []}})
    try:
        gaits_mod.load_gaits("quadruped", bad)
    except loader.RigDataError:
        pass
    else:
        raise AssertionError("overriding 'motion' should be rejected")


@test
def test_tail_pattern_reaches_every_tail_bone():
    obj, data = build("cat")
    bpy.ops.creature_rig.generate_motion(gait="walk")
    animated = {fc.data_path.split('"')[1] for fc in fcurves_mod.fcurves_of(obj.animation_data.action)}
    tails = sorted(b for b in data["bones"] if b.startswith("tail_"))
    assert len(tails) == 5 and set(tails) <= animated, (tails, sorted(animated))


def make_test_mesh(radii, center):
    import bmesh
    mesh = bpy.data.meshes.new("TestBody")
    bm = bmesh.new()
    bmesh.ops.create_uvsphere(bm, u_segments=32, v_segments=16, radius=1.0)
    for v in bm.verts:
        v.co = Vector((v.co.x * radii[0], v.co.y * radii[1], v.co.z * radii[2]))
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("TestBody", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = center
    return obj


@test
def test_fit_to_mesh_scales_places_and_binds():
    rig, _data = build("human")
    body = make_test_mesh((0.5, 0.15, 0.9), (3.0, 0.5, 0.9))   # 1.8 m tall, feet at z = 0
    body.select_set(True)
    bpy.context.view_layer.objects.active = rig
    rig.select_set(True)
    result = bpy.ops.creature_rig.fit_to_mesh(fit='AUTO', bind=True)
    assert result == {'FINISHED'}, result
    rig_lo, rig_hi = sys.modules[PACKAGE + ".rig.fitting"].rig_bounds(rig)
    expected = 1.8 / (rig_hi.z - rig_lo.z)
    assert abs(rig.scale.x - expected) < 1e-3, (tuple(rig.scale), expected)
    assert abs(rig.location.z) < 1e-3 and abs(rig.location.x - 3.0) < 0.05, tuple(rig.location)
    assert body.parent == rig, "mesh is not parented to the rig"
    mods = [m for m in body.modifiers if m.type == 'ARMATURE' and m.object == rig]
    assert len(mods) == 1, f"{len(mods)} armature modifiers"
    groups = {g.index for g in body.vertex_groups}
    assert all(body.vertex_groups[i].name.startswith("DEF-") for i in groups), "non-deform vertex groups"
    weighted = sum(1 for v in body.data.vertices if any(g.weight > 0 for g in v.groups))
    assert weighted / len(body.data.vertices) > 0.9, f"only {weighted} vertices weighted"
    # Fitting again must not stack modifiers, and motion still works on a scaled rig.
    assert bpy.ops.creature_rig.fit_to_mesh(bind=True) == {'FINISHED'}
    assert len([m for m in body.modifiers if m.type == 'ARMATURE']) == 1
    bpy.context.view_layer.objects.active = rig
    assert bpy.ops.creature_rig.generate_motion(gait="walk") == {'FINISHED'}


@test
def test_fit_rejects_rotated_rig():
    rig, _data = build("dog")
    body = make_test_mesh((0.2, 0.5, 0.35), (0, 0, 0.35))
    body.select_set(True)
    bpy.context.view_layer.objects.active = rig
    rig.rotation_euler.z = 1.0
    try:
        bpy.ops.creature_rig.fit_to_mesh()
    except RuntimeError as err:   # operators that report an error raise from bpy.ops
        assert "rotation" in str(err), err
    else:
        raise AssertionError("a rotated rig was fitted")


@test
def test_gait_files_reject_bad_freq():
    raw = {"schema": 1, "body_plan": "biped", "gaits": {"walk": {"frames": 30, "motion": [
        {"bones": ["torso"], "channel": "up", "amp": 0.1, "freq": 1.5}]}}}
    try:
        gaits_mod.normalise(raw, "biped", "test")
    except loader.RigDataError as err:
        assert "whole number" in str(err)
    else:
        raise AssertionError("non-integer frequency accepted (would break the loop)")


# -- loader rejects bad data --------------------------------------------------------

def raw_human():
    with open(loader.SPECIES_DIR / "human.json", "r", encoding="utf-8") as handle:
        return json.load(handle)


def expect_error(raw, fragment):
    try:
        loader.normalise(raw, "test")
    except loader.RigDataError as err:
        assert fragment in str(err), f"wrong error: {err}"
        return
    raise AssertionError(f"bad data was accepted (expected '{fragment}')")


def bone(raw, name):
    return next(b for b in raw["bones"] if b["name"] == name)


@test
def test_loader_rejects_undriven_bone():
    raw = raw_human()
    raw["controls"]["fk"] = [f for f in raw["controls"]["fk"] if f["bone"] != "neck"]
    expect_error(raw, "have no control")


@test
def test_loader_rejects_straight_leg():
    raw = raw_human()
    bone(raw, "thigh.L")["tail"] = [0.11, 0.02, 0.52]
    bone(raw, "shin.L")["head"] = [0.11, 0.02, 0.52]
    bone(raw, "shin.L")["tail"] = [0.11, 0.02, 0.09]
    bone(raw, "foot.L")["head"] = [0.11, 0.02, 0.09]
    bone(raw, "heel.L")["head"] = [0.11, 0.02, 0.09]
    expect_error(raw, "slightly bent")


@test
def test_loader_rejects_wrong_bend():
    raw = raw_human()
    raw["controls"]["limbs"][0]["bend"] = [0, 1, 0]
    expect_error(raw, "bends the joint away")


@test
def test_loader_rejects_parallel_roll():
    raw = raw_human()
    bone(raw, "neck")["roll_to"] = [0, 0, 1]
    expect_error(raw, "parallel")


@test
def test_loader_rejects_unknown_parent():
    raw = raw_human()
    bone(raw, "head")["parent"] = "skull"
    expect_error(raw, "must be listed before")


# -- file round trip and security -----------------------------------------------------

@test
def test_save_and_reload():
    clear_scene()
    ids = species_ids()
    for sid in ids:
        build(sid, clear=False)
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "rigs.blend")
        bpy.ops.wm.save_as_mainfile(filepath=path, copy=True)
        bpy.ops.wm.open_mainfile(filepath=path)
        rigs = [o for o in bpy.data.objects if o.get("creature_rig_species")]
        assert len(rigs) == len(ids), f"{len(rigs)} rigs after reload"
        for rig in rigs:
            for pb in rig.pose.bones:
                if pb.bone.collections[0].name == "Controls":
                    assert pb.custom_shape is not None, f"{rig.name}/{pb.name} lost its shape"
        assert len(bpy.data.texts) == 0
        bpy.ops.wm.read_homefile(use_empty=True)


@test
def test_lint():
    import lint   # tools/lint.py (tools/ is on sys.path)
    findings = lint.lint()
    assert not findings, "\n".join(findings)


@test
def test_security_scan():
    findings = security_scan.scan()
    assert not findings, "\n".join(findings)


def main():
    failures = 0
    for fn in TESTS:
        try:
            fn()
        except Exception:  # noqa: BLE001 - report every failure, keep going
            failures += 1
            print(f"FAIL  {fn.__name__}")
            traceback.print_exc()
        else:
            print(f"ok    {fn.__name__}")
    print(f"\n{len(TESTS) - failures}/{len(TESTS)} passed")
    addon.unregister()
    if failures:
        raise SystemExit(1)


main()
