# SPDX-License-Identifier: GPL-3.0-or-later
"""Operators and menu entries."""

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from . import props
from .anim import actions, generate
from .rig import builder, fitting, loader, proxy

# Species found in data/species when the add-on was registered.
_species_cache = []

active_rig = props.active_rig


def species_list():
    return list(_species_cache)


def _op_gait_items(self, context):
    rig = active_rig(context) if context else None
    return props.gait_items(rig.get(props.SPECIES_KEY) if rig else None)


class CREATURE_RIG_OT_add(bpy.types.Operator):
    """Add a ready-made creature armature at the 3D cursor"""

    bl_idname = "creature_rig.add"
    bl_label = "Add Creature Rig"
    bl_options = {'REGISTER', 'UNDO'}

    species: StringProperty(name="Species", description="Data file name in data/species",
                            default="human")

    @classmethod
    def poll(cls, context):
        return context.mode == 'OBJECT'

    def execute(self, context):
        try:
            data = loader.load_species(self.species)
            obj = builder.build_rig(context, data, location=context.scene.cursor.location.copy())
        except (loader.RigDataError, builder.RigBuildError) as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Added {obj.name}")
        return {'FINISHED'}


class CREATURE_RIG_OT_generate_motion(bpy.types.Operator):
    """Generate a looping motion cycle for the active creature rig (replaces its previous action for that motion)"""

    bl_idname = "creature_rig.generate_motion"
    bl_label = "Generate Creature Motion"
    bl_options = {'REGISTER', 'UNDO'}

    gait: EnumProperty(name="Motion", items=_op_gait_items)
    speed: props.speed_prop()
    stride: props.stride_prop()
    step_height: props.step_height_prop()
    bounce: props.bounce_prop()
    weight: props.weight_prop()
    in_place: props.in_place_prop()
    frame_start: props.frame_start_prop()
    set_scene_range: props.scene_range_prop()

    @classmethod
    def poll(cls, context):
        return active_rig(context) is not None and context.mode in {'OBJECT', 'POSE'}

    def invoke(self, context, event):
        # From the panel: the button sets which motion; the sliders come from
        # the settings saved on the rig.
        saved = active_rig(context).creature_rig_motion
        props.migrate(saved)
        self.speed = saved.speed
        self.stride = saved.stride
        self.step_height = saved.step_height
        self.bounce = saved.bounce
        self.weight = saved.weight
        self.in_place = saved.in_place
        self.frame_start = saved.frame_start
        self.set_scene_range = saved.set_scene_range
        return self.execute(context)

    def _save_to_rig(self, rig):
        saved = rig.creature_rig_motion
        saved.gait = self.gait
        props.sync_selection(saved, self.gait)   # keep the dropdowns on what was made
        saved.speed = self.speed
        saved.stride = self.stride
        saved.step_height = self.step_height
        saved.bounce = self.bounce
        saved.weight = self.weight
        saved.in_place = self.in_place
        saved.frame_start = self.frame_start
        saved.set_scene_range = self.set_scene_range

    def execute(self, context):
        rig = active_rig(context)
        if self.gait == 'NONE':
            self.report({'ERROR'}, "No motions are defined for this rig")
            return {'CANCELLED'}
        settings = generate.MotionSettings(
            speed=self.speed, stride=self.stride, step_height=self.step_height,
            bounce=self.bounce, weight=self.weight, in_place=self.in_place,
            frame_start=self.frame_start)
        one_off = props.is_action(rig[props.SPECIES_KEY], self.gait)
        try:
            species = loader.load_species(rig[props.SPECIES_KEY])
            make = actions.generate_action if one_off else generate.generate
            action, info = make(context.scene, rig, species, self.gait, settings)
        except loader.RigDataError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        self._save_to_rig(rig)
        if self.set_scene_range:
            # A loop shows each frame once; a one-off action includes its last frame.
            context.scene.frame_start = self.frame_start
            context.scene.frame_end = self.frame_start + info["frames"] - (0 if one_off else 1)
        message = f"{action.name}: {info['frames']} frames"
        if info["distance"]:
            message += f", {info['distance']:.2f} m per cycle"
        if info["warning"]:
            self.report({'WARNING'}, f"{message}. Note: {info['warning']}")
        else:
            self.report({'INFO'}, message)
        return {'FINISHED'}


class CREATURE_RIG_OT_fit_to_mesh(bpy.types.Operator):
    """Scale and place the active creature rig to fit the selected mesh (facing -Y), then bind it with automatic weights"""

    bl_idname = "creature_rig.fit_to_mesh"
    bl_label = "Fit Rig to Mesh"
    bl_options = {'REGISTER', 'UNDO'}

    fit: EnumProperty(name="Fit", items=fitting.FIT_MODES, default='AUTO')
    bind: BoolProperty(name="Bind with Automatic Weights", default=True,
                       description="Parent the mesh to the rig with automatic weights (deform bones only)")

    @classmethod
    def poll(cls, context):
        return (context.mode == 'OBJECT' and active_rig(context) is not None
                and any(o.type == 'MESH' for o in context.selected_objects))

    def execute(self, context):
        rig = active_rig(context)
        meshes = [o for o in context.selected_objects if o.type == 'MESH']
        try:
            result = fitting.fit_rig(context, rig, meshes, self.fit, self.bind)
        except fitting.FitError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        message = f"Fitted {rig.name} at scale {result['scale']:.3f}"
        weighted = result["weighted"]
        if weighted is not None:
            message += f", {weighted:.0%} of vertices weighted"
            if weighted < 0.9:
                self.report({'WARNING'}, message + ". Check the mesh faces -Y and has no loose "
                            "or overlapping parts; you can fix weights in Weight Paint mode.")
                return {'FINISHED'}
        self.report({'INFO'}, message)
        return {'FINISHED'}


class CREATURE_RIG_OT_add_proxy_body(bpy.types.Operator):
    """Add a simple stand-in body mesh to the active creature rig (rebuilds it if there is one)"""

    bl_idname = "creature_rig.add_proxy_body"
    bl_label = "Add Proxy Body"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        return active_rig(context) is not None and context.mode in {'OBJECT', 'POSE'}

    def execute(self, context):
        rig = active_rig(context)
        try:
            species = loader.load_species(rig[props.SPECIES_KEY])
        except loader.RigDataError as err:
            self.report({'ERROR'}, str(err))
            return {'CANCELLED'}
        body = proxy.build_proxy(context, rig, species)
        self.report({'INFO'}, f"{body.name}: {len(body.data.vertices)} vertices, bound to {rig.name}")
        return {'FINISHED'}


def draw_add_menu(self, context):
    layout = self.layout
    layout.separator()
    for entry in _species_cache:
        op = layout.operator(CREATURE_RIG_OT_add.bl_idname, text=entry["label"],
                             icon='OUTLINER_OB_ARMATURE')
        op.species = entry["id"]


CLASSES = (CREATURE_RIG_OT_add, CREATURE_RIG_OT_generate_motion, CREATURE_RIG_OT_fit_to_mesh,
           CREATURE_RIG_OT_add_proxy_body)


def register():
    found, errors = loader.list_species()
    _species_cache[:] = found
    for message in errors:
        print("dR Gaitkeeper: skipped species file:", message)
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.VIEW3D_MT_armature_add.append(draw_add_menu)


def unregister():
    bpy.types.VIEW3D_MT_armature_add.remove(draw_add_menu)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _species_cache.clear()
