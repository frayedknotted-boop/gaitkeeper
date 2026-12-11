# SPDX-License-Identifier: GPL-3.0-or-later
"""Write keyframes straight into F-curves, on any Blender from 4.2.

Blender 4.4 introduced layered ("slotted") Actions, and 5.0 removed the old
`Action.fcurves`. This is the only module that knows the difference:
  4.4+     action -> slot + layer -> keyframe strip -> channelbag -> fcurves
  4.2-4.3  action.fcurves
"""

import bpy

LAYERED = bpy.app.version >= (4, 4, 0)


def bone_path(bone, prop):
    """F-curve data path for a pose bone property, with the name escaped."""
    return f'pose.bones["{bpy.utils.escape_identifier(bone)}"].{prop}'

# Keyframe tuples: (frame, value, interpolation, handle_type)
LINEAR = 'LINEAR'
BEZIER = 'BEZIER'


class ActionWriter:
    def __init__(self, name, obj):
        self.action = bpy.data.actions.new(name)
        self.slot = None
        self._bag = None
        if LAYERED:
            self.slot = self.action.slots.new(id_type='OBJECT', name=obj.name)
            layer = self.action.layers.new("Layer")
            strip = layer.strips.new(type='KEYFRAME')
            self._bag = strip.channelbag(self.slot, ensure=True)

    def fcurves(self):
        return self._bag.fcurves if LAYERED else self.action.fcurves

    def new_fcurve(self, data_path, index, group):
        if LAYERED:
            fcurve = self._bag.fcurves.new(data_path, index=index)
            grp = self._bag.groups.get(group) or self._bag.groups.new(group)
            fcurve.group = grp
            return fcurve
        return self.action.fcurves.new(data_path, index=index, action_group=group)

    def write(self, data_path, index, group, keys, offset_cycles=False, cyclic=True):
        """keys: list of (frame, value, interpolation, handle_type), sorted by
        frame. A cyclic curve repeats forever with a Cycles modifier; with
        offset_cycles each repeat continues from the last value (root motion).
        One-off actions pass cyclic=False."""
        fcurve = self.new_fcurve(data_path, index, group)
        points = fcurve.keyframe_points
        points.add(len(keys))
        for point, (frame, value, interpolation, handles) in zip(points, keys):
            point.co = (frame, value)
            point.interpolation = interpolation
            point.handle_left_type = handles
            point.handle_right_type = handles
        if cyclic:
            mode = 'REPEAT_OFFSET' if offset_cycles else 'REPEAT'
            cycles = fcurve.modifiers.new('CYCLES')
            cycles.mode_before = mode
            cycles.mode_after = mode
        fcurve.update()
        return fcurve

    def finish(self, obj, frame_start, frame_end, cyclic=True):
        action = self.action
        action.use_frame_range = True
        action.frame_start = frame_start
        action.frame_end = frame_end
        action.use_cyclic = cyclic
        anim = obj.animation_data or obj.animation_data_create()
        anim.action = action
        if LAYERED:
            anim.action_slot = self.slot
        return action


def fcurves_of(action):
    """All F-curves of an action, on any supported Blender version."""
    if not LAYERED:
        return list(action.fcurves)
    curves = []
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                curves.extend(bag.fcurves)
    return curves
