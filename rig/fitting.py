# SPDX-License-Identifier: GPL-3.0-or-later
"""Fit a creature rig to a mesh: uniform scale + placement, then optional
binding with automatic (bone heat) weights. Only DEF- bones deform."""

import math

import bpy
from mathutils import Vector

FIT_MODES = (
    ('AUTO', "Auto", "Height for two-legged rigs, height and length for four-legged ones"),
    ('HEIGHT', "Height", "Match the mesh height"),
    ('LENGTH', "Length", "Match the mesh length along Y (nose to tail)"),
    ('BOTH', "Height and Length", "Average of the height and length fits"),
)


class FitError(RuntimeError):
    pass


def _bounds(points):
    points = list(points)
    lo = Vector((min(p.x for p in points), min(p.y for p in points), min(p.z for p in points)))
    hi = Vector((max(p.x for p in points), max(p.y for p in points), max(p.z for p in points)))
    return lo, hi


def mesh_bounds(context, meshes):
    depsgraph = context.evaluated_depsgraph_get()
    points = []
    for obj in meshes:
        evaluated = obj.evaluated_get(depsgraph)
        points.extend(obj.matrix_world @ Vector(corner) for corner in evaluated.bound_box)
    return _bounds(points)


def rig_bounds(rig):
    """Rest-pose extent of the deform skeleton in armature space; the root
    (origin) is on the ground, so the bottom is never above z = 0."""
    bones = [b for b in rig.data.bones if b.name.startswith("DEF-")]
    lo, hi = _bounds([b.head_local for b in bones] + [b.tail_local for b in bones])
    lo.z = min(lo.z, 0.0)
    return lo, hi


def fit_rig(context, rig, meshes, mode='AUTO', bind=True):
    """Returns {"scale": s, "weighted": fraction of vertices with weights or None}."""
    if not meshes:
        raise FitError("select the mesh to fit to")
    if rig.parent is not None:
        raise FitError("the rig must not be parented to another object")
    if rig.matrix_world.to_quaternion().angle > 1e-4:
        raise FitError("clear the rig's rotation first (Alt+R); the mesh should face -Y")

    mesh_lo, mesh_hi = mesh_bounds(context, meshes)
    rig_lo, rig_hi = rig_bounds(rig)
    mesh_size, rig_size = mesh_hi - mesh_lo, rig_hi - rig_lo
    by_height = mesh_size.z / rig_size.z
    by_length = mesh_size.y / rig_size.y
    if mode == 'AUTO':
        mode = 'HEIGHT' if rig.get("creature_rig_body_plan") == "biped" else 'BOTH'
    scale = {'HEIGHT': by_height, 'LENGTH': by_length,
             'BOTH': 0.5 * (by_height + by_length)}[mode]
    if not (math.isfinite(scale) and scale > 1e-4):
        raise FitError("the mesh has no size to fit to")

    mesh_mid = (mesh_lo + mesh_hi) * 0.5
    rig_mid = (rig_lo + rig_hi) * 0.5
    rig.scale = (scale, scale, scale)
    rig.location = (mesh_mid.x - scale * rig_mid.x,
                    mesh_mid.y - scale * rig_mid.y,
                    mesh_lo.z - scale * rig_lo.z)
    context.view_layer.update()

    weighted = _bind(context, rig, meshes) if bind else None
    return {"scale": scale, "weighted": weighted, "mode": mode}


def _bind(context, rig, meshes):
    view_layer = context.view_layer
    for mesh in meshes:
        for mod in [m for m in mesh.modifiers if m.type == 'ARMATURE' and m.object == rig]:
            mesh.modifiers.remove(mod)
        for group in [g for g in mesh.vertex_groups if g.name.startswith("DEF-")]:
            mesh.vertex_groups.remove(group)

    for obj in view_layer.objects.selected:
        obj.select_set(False)
    for mesh in meshes:
        mesh.select_set(True)
    rig.select_set(True)
    view_layer.objects.active = rig

    pose_position = rig.data.pose_position
    rig.data.pose_position = 'REST'   # bind in the rest pose, whatever frame we are on
    try:
        bpy.ops.object.parent_set(type='ARMATURE_AUTO', keep_transform=True)
    finally:
        rig.data.pose_position = pose_position

    total = weighted = 0
    for mesh in meshes:
        deform_groups = {g.index for g in mesh.vertex_groups if g.name.startswith("DEF-")}
        for vert in mesh.data.vertices:
            total += 1
            if any(g.group in deform_groups and g.weight > 0.0 for g in vert.groups):
                weighted += 1
    return weighted / total if total else 0.0
