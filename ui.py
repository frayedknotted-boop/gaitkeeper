# SPDX-License-Identifier: GPL-3.0-or-later
"""3D View sidebar panel (N-panel, "Gaitkeeper" tab)."""

import bpy

from . import operators, props


class CREATURE_RIG_PT_main(bpy.types.Panel):
    bl_label = "dR Gaitkeeper"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Gaitkeeper"

    def draw(self, context):
        layout = self.layout
        rig = props.active_rig(context)

        if rig is None:
            layout.label(text="Add a rig:")
            col = layout.column(align=True)
            col.enabled = context.mode == 'OBJECT'
            for entry in operators.species_list():
                op = col.operator(operators.CREATURE_RIG_OT_add.bl_idname, text=entry["label"],
                                  icon='OUTLINER_OB_ARMATURE')
                op.species = entry["id"]
            layout.label(text="Or select an existing creature rig.", icon='INFO')
            return

        species = rig.get(props.SPECIES_KEY, "?")
        layout.label(text=f"{rig.name}  ·  {species}", icon='ARMATURE_DATA')

        settings = rig.creature_rig_motion
        cat = props.catalog(species)
        generate_id = operators.CREATURE_RIG_OT_generate_motion.bl_idname
        layout.use_property_split = True
        layout.use_property_decorate = False

        # Loop: Motion -> Style
        layout.prop(settings, "motion")
        row = layout.row()
        row.enabled = len(cat["styles"].get(settings.motion, ())) > 1
        row.prop(settings, "style")

        col = layout.column(align=True)
        col.prop(settings, "speed", slider=True)
        col.prop(settings, "stride", slider=True)
        col.prop(settings, "step_height", slider=True)
        loop_only = col.column(align=True)
        loop_only.active = not props.is_action(species, settings.gait)   # actions ignore these
        loop_only.prop(settings, "bounce", slider=True)
        loop_only.prop(settings, "weight", slider=True)

        col = layout.column()
        col.prop(settings, "in_place")
        col.prop(settings, "frame_start")
        col.prop(settings, "set_scene_range")

        layout.use_property_split = False
        row = layout.row()
        row.scale_y = 1.4
        row.enabled = settings.motion != props.NONE
        row.operator_context = 'INVOKE_DEFAULT'
        op = row.operator(generate_id, text="Generate Loop", icon='FILE_REFRESH')
        op.gait = props.selected_loop(settings)

        # One-off: Action
        layout.separator()
        layout.use_property_split = True
        layout.prop(settings, "action")
        layout.use_property_split = False
        row = layout.row()
        row.scale_y = 1.4
        row.enabled = settings.action != props.NONE
        row.operator_context = 'INVOKE_DEFAULT'
        op = row.operator(generate_id, text="Generate Action", icon='PLAY')
        if settings.action != props.NONE:
            op.gait = settings.action

        action = rig.animation_data.action if rig.animation_data else None
        if action:
            layout.label(text=action.name, icon='ACTION')


class CREATURE_RIG_PT_fit(bpy.types.Panel):
    bl_label = "Body Mesh"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Gaitkeeper"
    bl_parent_id = "CREATURE_RIG_PT_main"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return props.active_rig(context) is not None

    def draw(self, context):
        layout = self.layout
        layout.label(text="No mesh yet? A stand-in for blocking:")
        layout.operator(operators.CREATURE_RIG_OT_add_proxy_body.bl_idname, icon='MESH_CAPSULE')
        layout.separator()
        layout.label(text="Your own mesh:")
        col = layout.column(align=True)
        col.label(text="1. Mesh facing -Y, feet on the ground")
        col.label(text="2. Select the mesh, then Shift-click")
        col.label(text="    the rig so it is active")
        layout.operator(operators.CREATURE_RIG_OT_fit_to_mesh.bl_idname, icon='MOD_ARMATURE')


class CREATURE_RIG_PT_display(bpy.types.Panel):
    bl_label = "Display"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Gaitkeeper"
    bl_parent_id = "CREATURE_RIG_PT_main"
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return props.active_rig(context) is not None

    def draw(self, context):
        rig = props.active_rig(context)
        layout = self.layout
        row = layout.row(align=True)
        for collection in rig.data.collections:
            row.prop(collection, "is_visible", text=collection.name, toggle=True)
        layout.row().prop(rig.data, "pose_position", expand=True)
        layout.prop(rig, "show_in_front")


CLASSES = (CREATURE_RIG_PT_main, CREATURE_RIG_PT_fit, CREATURE_RIG_PT_display)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
