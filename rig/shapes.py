# SPDX-License-Identifier: GPL-3.0-or-later
"""Control shapes (wire meshes used as pose-bone custom shapes).

Shapes are unit-sized and drawn in bone space (Y runs along the bone).
They are shared by every rig in the file and are not linked into any
collection: the pose bones that use them keep them alive, so they never
clutter the scene or the outliner's View Layer.
"""

import math

import bpy

PREFIX = "WGT-CR-"
TAG = "creature_rig_shape"


def _ring(plane, segments=32, radius=1.0):
    verts = []
    for i in range(segments):
        a = 2.0 * math.pi * i / segments
        u, v = math.cos(a) * radius, math.sin(a) * radius
        verts.append({"XZ": (u, 0.0, v), "XY": (u, v, 0.0), "YZ": (0.0, u, v)}[plane])
    edges = [(i, (i + 1) % segments) for i in range(segments)]
    return verts, edges


def _merge(*parts):
    verts, edges = [], []
    for part_verts, part_edges in parts:
        offset = len(verts)
        verts.extend(part_verts)
        edges.extend((a + offset, b + offset) for a, b in part_edges)
    return verts, edges


def _square_xy():
    verts = [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)]
    return verts, [(0, 1), (1, 2), (2, 3), (3, 0)]


def _box():
    verts = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    edges = [(a, b) for a in range(8) for b in range(a + 1, 8)
             if sum(1 for i in range(3) if verts[a][i] != verts[b][i]) == 1]
    return verts, edges


def _diamond():
    verts = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    edges = [(a, b) for a in range(6) for b in range(a + 1, 6) if a // 2 != b // 2]
    return verts, edges


BUILDERS = {
    "circle": lambda: _ring("XZ"),
    "circle_xy": lambda: _ring("XY"),
    "square_xy": _square_xy,
    "box": _box,
    "sphere": lambda: _merge(_ring("XY", 24), _ring("XZ", 24), _ring("YZ", 24)),
    "diamond": _diamond,
}


def _is_shape(obj, name):
    return obj is not None and obj.type == 'MESH' and obj.get(TAG) == name and obj.library is None


def get_shape(name):
    """Return the shared shape object for `name`, creating it if needed."""
    obj = bpy.data.objects.get(PREFIX + name)
    if _is_shape(obj, name):
        return obj
    if obj is not None:
        # Something else took the name, so ours may exist as "WGT-CR-x.001";
        # only in this rare case look through the file's objects.
        found = next((o for o in bpy.data.objects
                      if o.name.startswith(PREFIX + name) and _is_shape(o, name)), None)
        if found is not None:
            return found
    verts, edges = BUILDERS[name]()
    mesh = bpy.data.meshes.new(PREFIX + name)
    mesh.from_pydata([tuple(map(float, v)) for v in verts], edges, [])
    mesh.update()
    obj = bpy.data.objects.new(PREFIX + name, mesh)
    obj[TAG] = name
    return obj
