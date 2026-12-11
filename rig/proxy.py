# SPDX-License-Identifier: GPL-3.0-or-later
"""Proxy body: a quick stand-in mesh built from the deform bones.

One rounded segment per DEF bone, slightly overlapping its neighbours,
rigidly bound to that bone (weight 1.0) with an Armature modifier. Good for
blocking out animation before a real character exists; replace it with a
real mesh later (Fit to Mesh).

Thickness comes from the species file's "proxy" section: control name or
"prefix*" -> radius in metres, or [across, depth] for flat/oval parts
(across = the bone's local X, depth = its local Z, the roll_to direction).
.L names also cover the .R side. Bones not listed get a radius proportional
to their length.
"""

import math

import bmesh
import bpy

from . import names

TAG = "creature_rig_proxy_of"
DEFAULT_RATIO = 0.15
SEGMENTS = 10
# (position along the bone, radius factor); factor 0 = a pointed cap.
# The ends reach a little past head and tail so neighbouring segments overlap.
PROFILE = ((-0.12, 0.0), (0.0, 0.72), (0.25, 1.0), (0.75, 1.0), (1.0, 0.75), (1.12, 0.0))


def _radii(bone, proxy, length):
    """(across, depth) radii for a deform bone name without the DEF- prefix."""
    value = proxy.get(bone)
    if value is None:
        value = proxy.get(names.mirror(bone))
    if value is None:
        best = -1
        for key, candidate in proxy.items():
            if key.endswith("*") and bone.startswith(key[:-1]) and len(key) > best:
                best, value = len(key), candidate
    if value is None:
        value = max(DEFAULT_RATIO * length, 1e-3)
    if isinstance(value, (int, float)):
        return float(value), float(value)
    return float(value[0]), float(value[1])


def find_proxy(rig):
    """The rig's proxy body: a mesh child of the rig tagged as its proxy."""
    for obj in rig.children:
        if obj.type == 'MESH' and obj.get(TAG) == rig.name:
            return obj
    return None


def build_proxy(context, rig, species):
    """Create (or rebuild) the proxy body for `rig` and return the mesh object."""
    proxy = species.get("proxy") or {}
    verts, faces, groups = [], [], {}

    def add(co):
        verts.append(tuple(co))
        return len(verts) - 1

    for bone in rig.data.bones:
        if not bone.name.startswith("DEF-"):
            continue
        head, tail = bone.head_local, bone.tail_local
        axis = tail - head
        across_axis = bone.matrix_local.col[0].xyz.normalized()
        depth_axis = bone.matrix_local.col[2].xyz.normalized()
        across, depth = _radii(bone.name[4:], proxy, axis.length)
        rings, members = [], []
        for t, factor in PROFILE:
            centre = head + axis * t
            if factor == 0.0:
                ring = [add(centre)]
            else:
                ring = []
                for k in range(SEGMENTS):
                    angle = 2.0 * math.pi * k / SEGMENTS
                    offset = (across_axis * math.cos(angle) * across
                              + depth_axis * math.sin(angle) * depth) * factor
                    ring.append(add(centre + offset))
            rings.append(ring)
            members.extend(ring)
        for a, b in zip(rings, rings[1:]):
            if len(a) == 1:
                faces.extend((a[0], b[(k + 1) % SEGMENTS], b[k]) for k in range(SEGMENTS))
            elif len(b) == 1:
                faces.extend((a[k], a[(k + 1) % SEGMENTS], b[0]) for k in range(SEGMENTS))
            else:
                faces.extend((a[k], a[(k + 1) % SEGMENTS], b[(k + 1) % SEGMENTS], b[k])
                             for k in range(SEGMENTS))
        groups[bone.name] = members

    mesh = bpy.data.meshes.new(f"{rig.name}_body")
    mesh.from_pydata(verts, [], faces)
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(mesh)
    bm.free()
    for polygon in mesh.polygons:
        polygon.use_smooth = True
    mesh.update()

    obj = find_proxy(rig)
    if obj is None:
        obj = bpy.data.objects.new(f"{rig.name}_body", mesh)
        obj[TAG] = rig.name
        collection = rig.users_collection[0] if rig.users_collection else context.collection
        collection.objects.link(obj)
    else:
        old = obj.data
        obj.data = mesh
        if old.users == 0:
            bpy.data.meshes.remove(old)
        obj.vertex_groups.clear()

    # Vertices are in the rig's armature space, so the body sits exactly on
    # the rig, including any scale from Fit to Mesh.
    obj.parent = rig
    obj.matrix_parent_inverse.identity()
    obj.matrix_basis.identity()
    for bone_name, members in groups.items():
        obj.vertex_groups.new(name=bone_name).add(members, 1.0, 'REPLACE')
    modifier = next((m for m in obj.modifiers if m.type == 'ARMATURE'), None) \
        or obj.modifiers.new("Armature", 'ARMATURE')
    modifier.object = rig
    modifier.use_vertex_groups = True
    modifier.use_bone_envelopes = False
    return obj
