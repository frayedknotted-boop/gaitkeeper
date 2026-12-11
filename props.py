# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-rig motion settings, stored on the armature object as plain data
(Object.creature_rig_motion). No code is stored in the .blend file.

The panel drills down: Motion (a base loop) -> Style (that loop's presets,
"Normal" first) and, separately, Action (one-off). Each rig remembers the
last style used with each motion."""

import bpy
from bpy.props import (BoolProperty, EnumProperty, FloatProperty, IntProperty, PointerProperty,
                       StringProperty)

from .anim import actions, generate
from .rig import loader

SPECIES_KEY = "creature_rig_species"
BODY_PLAN_KEY = "creature_rig_body_plan"
NORMAL = "NORMAL"
NONE = "NONE"

# Enum items must stay referenced while Blender uses them, so everything the
# enum callbacks return is built once per species and kept here.
_catalogs = {}


def active_rig(context):
    obj = context.active_object
    if obj is not None and obj.type == 'ARMATURE' and obj.get(SPECIES_KEY):
        return obj
    return None


def catalog(species_id):
    """Everything a species can do, grouped for the panel (cached)."""
    if species_id not in _catalogs:
        try:
            species = loader.load_species(species_id)
            gaits = generate.available_gaits(species["body_plan"], species)
            one_offs = actions.load_actions(species["body_plan"])
        except loader.RigDataError:
            gaits, one_offs = {}, {}
        motions = [(gid, g["label"], f"Generate a looping {g['label'].lower()} cycle")
                   for gid, g in gaits.items() if g["preset_of"] is None]
        styles = {gid: [(NORMAL, "Normal", f"{label} as authored")] for gid, label, _d in motions}
        for gid, g in gaits.items():
            if g["preset_of"] is not None:
                styles[g["preset_of"]].append(
                    (gid, g["style_label"], f"{g['label']}: a style of {g['preset_of']}"))
        action_items = [(aid, a["label"], f"{a['label']}: plays once (does not loop)")
                        for aid, a in one_offs.items() if aid not in gaits]
        flat = list(motions)
        presets = [item for gid, _l, _d in motions for item in styles[gid][1:]]
        if presets:
            flat += [("", "Styles", "")] + presets   # empty id = heading in a menu
        if action_items:
            flat += [("", "Actions", "")] + action_items
        _catalogs[species_id] = {
            "motions": motions or [(NONE, "No motions", "")],
            "styles": styles,
            "no_styles": [(NORMAL, "Normal", "")],
            "actions": action_items or [(NONE, "No actions", "")],
            "all": flat or [(NONE, "No motions", "")],
            "style_base": {gid: g["preset_of"] for gid, g in gaits.items() if g["preset_of"]},
            "action_ids": set(one_offs),
            "motion_ids": {gid for gid, _l, _d in motions},
        }
    return _catalogs[species_id]


def gait_items(species_id):
    """Every motion, style and action as one flat list (used by the operator)."""
    return catalog(species_id)["all"]


def is_action(species_id, motion_id):
    """True if motion_id is a one-off action rather than a looping gait."""
    return motion_id in catalog(species_id)["action_ids"]


def _species(settings):
    return settings.id_data.get(SPECIES_KEY)


def _motion_items(self, context):
    return catalog(_species(self))["motions"]


def _style_items(self, context):
    cat = catalog(_species(self))
    return cat["styles"].get(self.motion, cat["no_styles"])


def _action_items(self, context):
    return catalog(_species(self))["actions"]


def _memory(settings):
    pairs = (item.split("=", 1) for item in settings.style_memory.split(";") if "=" in item)
    return dict(pairs)


def _on_motion(self, context):
    """Switching motion brings back the style last used with it."""
    remembered = _memory(self).get(self.motion, NORMAL)
    valid = {item[0] for item in _style_items(self, context)}
    self.style = remembered if remembered in valid else NORMAL


def _on_style(self, context):
    memory = _memory(self)
    memory[self.motion] = self.style
    self.style_memory = ";".join(f"{k}={v}" for k, v in sorted(memory.items()))


def selected_loop(settings):
    """The gait id the Motion and Style dropdowns point at."""
    return settings.motion if settings.style in (NORMAL, "") else settings.style


def sync_selection(settings, motion_id):
    """Point the dropdowns at motion_id (a gait, style or action id)."""
    cat = catalog(_species(settings))
    if motion_id in cat["action_ids"]:
        settings.action = motion_id
    elif motion_id in cat["style_base"]:
        settings.motion = cat["style_base"][motion_id]
        settings.style = motion_id
    elif motion_id in cat["motion_ids"]:
        settings.motion = motion_id
        settings.style = NORMAL


def migrate(settings):
    """Rigs saved before the drill-down panel only stored one 'gait' choice."""
    if settings.get("motion") is None and settings.get("gait") is not None:
        sync_selection(settings, settings.gait)


# Shared by the property group and the operator so the two never drift apart.
def speed_prop():
    return FloatProperty(name="Speed", default=1.0, min=0.25, max=4.0,
                         description="Cycles per second relative to the motion's natural pace")


def stride_prop():
    return FloatProperty(name="Stride", default=1.0, min=0.2, max=2.5,
                         description="Distance covered per cycle (or per jump), relative to the default")


def step_height_prop():
    return FloatProperty(name="Step Height", default=1.0, min=0.0, max=3.0,
                         description="How high the feet lift, relative to the default")


def bounce_prop():
    return FloatProperty(name="Bounce", default=1.0, min=0.0, max=3.0,
                         description="Up and down body motion, relative to the default (loops only)")


def weight_prop():
    return FloatProperty(name="Weight", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
                         description="0 = light and quick, 1 = heavy: slower, lower steps, more bounce (loops only)")


def in_place_prop():
    return BoolProperty(name="In Place", default=True,
                        description="Keep the rig in place; off moves the root forward")


def frame_start_prop():
    return IntProperty(name="Start Frame", default=1, description="First frame of the motion")


def scene_range_prop():
    return BoolProperty(name="Set Scene Range", default=True,
                        description="Set the scene's frame range to exactly this motion")


def _rig_all_items(self, context):
    return gait_items(_species(self))


class CreatureRigMotionSettings(bpy.types.PropertyGroup):
    motion: EnumProperty(name="Motion", items=_motion_items, update=_on_motion,
                         description="Which looping motion to generate")
    style: EnumProperty(name="Style", items=_style_items, update=_on_style,
                        description="A style of the chosen motion")
    action: EnumProperty(name="Action", items=_action_items,
                         description="A one-off action (plays once)")
    # Last thing generated (also what rigs from earlier versions stored).
    gait: EnumProperty(name="Last Generated", items=_rig_all_items, options={'HIDDEN'})
    style_memory: StringProperty(options={'HIDDEN'},
                                 description="Last style used with each motion")
    speed: speed_prop()
    stride: stride_prop()
    step_height: step_height_prop()
    bounce: bounce_prop()
    weight: weight_prop()
    in_place: in_place_prop()
    frame_start: frame_start_prop()
    set_scene_range: scene_range_prop()


CLASSES = (CreatureRigMotionSettings,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Object.creature_rig_motion = PointerProperty(type=CreatureRigMotionSettings)


def unregister():
    del bpy.types.Object.creature_rig_motion
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
    _catalogs.clear()
