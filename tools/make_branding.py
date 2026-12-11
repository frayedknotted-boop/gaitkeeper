# SPDX-License-Identifier: GPL-3.0-or-later
"""Render the extension-platform graphics with the add-on itself.

    blender --background --factory-startup --python tools/make_branding.py -- [icon|featured|previews|all]

Writes into branding/ (not shipped in the add-on zip):
  icon_256.png, icon_1024.png      square PNG icon, transparent corners
  featured_1920x1080.png           featured image (16:9)
  preview_1..4_*.png               listing previews (16:9)
"""

import importlib.util
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector

ADDON_DIR = Path(__file__).resolve().parent.parent
OUT = ADDON_DIR / "branding"
PACKAGE = "gaitkeeper"

ACCENT = (1.0, 0.478, 0.102)        # #FF7A1A
INK = (0.07, 0.08, 0.1)             # cool near-black
GROUND = (0.1, 0.115, 0.14)
BODY = (0.93, 0.9, 0.855)           # warm off-white
TAGLINE = "Creature rigs with procedural walks, runs and actions"


def linear(rgb):
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)


def load_addon():
    spec = importlib.util.spec_from_file_location(
        PACKAGE, ADDON_DIR / "__init__.py", submodule_search_locations=[str(ADDON_DIR)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = module
    spec.loader.exec_module(module)
    module.register()
    return module


def fresh_scene():
    bpy.ops.wm.read_homefile(use_empty=True)
    scene = bpy.context.scene
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    return scene


def material(name, rgb, emission=False, roughness=0.55):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*linear(rgb), 1.0)       # used by Workbench
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    bsdf = nodes.get("Principled BSDF")
    if bsdf is not None:
        bsdf.inputs["Base Color"].default_value = (*linear(rgb), 1.0)
        bsdf.inputs["Roughness"].default_value = roughness
        if emission:
            bsdf.inputs["Emission Color"].default_value = (*linear(rgb), 1.0)
            bsdf.inputs["Emission Strength"].default_value = 1.0
    return mat


def mesh_object(name, bm, mat, collection):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    collection.objects.link(obj)
    return obj


def eevee_engine():
    engines = bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items.keys()
    return 'BLENDER_EEVEE_NEXT' if 'BLENDER_EEVEE_NEXT' in engines else 'BLENDER_EEVEE'


# -- icon ---------------------------------------------------------------------------

# Prints are drawn in local units with +y pointing the way the creature walks
# and +x to its right, then placed on the trail by _place.

def _place(centre, angle, scale, x, y, z=0.01):
    c, s = math.cos(angle), math.sin(angle)
    return Vector((centre[0] + (x * c - y * s) * scale, centre[1] + (x * s + y * c) * scale, z))


def _ellipse(bm, centre, angle, scale, offset, rx, ry, z=0.01):
    geom = bmesh.ops.create_circle(bm, cap_ends=True, segments=48, radius=1.0)
    for v in geom["verts"]:
        v.co = _place(centre, angle, scale, v.co.x * rx + offset[0], v.co.y * ry + offset[1], z)


def paw(bm, centre, angle, scale):
    """A paw print: a rounded pad and four toes."""
    _ellipse(bm, centre, angle, scale, (0.0, -0.18), 0.34, 0.29)          # pad
    for x, y, r in ((-0.33, 0.17, 0.12), (-0.12, 0.33, 0.125),
                    (0.12, 0.33, 0.125), (0.33, 0.17, 0.12)):
        _ellipse(bm, centre, angle, scale, (x, y), r * 0.95, r * 1.18)  # toes


def human_foot(bm, centre, angle, scale):
    """A left human footprint: heel, outer edge, ball and five toes, the big
    toe on the inner (right) side."""
    for offset, rx, ry in (((0.0, -0.38), 0.16, 0.18),      # heel
                           ((-0.02, -0.26), 0.15, 0.16),     # heel into sole
                           ((-0.05, -0.12), 0.14, 0.2),      # outer edge (the arch side stays narrow)
                           ((0.02, 0.1), 0.21, 0.17)):       # ball
        _ellipse(bm, centre, angle, scale, offset, rx, ry)
    for x, y, r in ((0.15, 0.36, 0.085), (0.02, 0.38, 0.06), (-0.08, 0.35, 0.055),
                    (-0.16, 0.3, 0.05), (-0.22, 0.22, 0.045)):
        _ellipse(bm, centre, angle, scale, (x, y), r, r * 1.15)  # toes, big toe first


def horseshoe(bm, holes, centre, angle, scale):
    """A horse's print as a horseshoe: a thick U open towards the heel, with
    rounded ends and nail holes (drawn into `holes`, in the tile colour)."""
    cx, cy, outer, inner = 0.0, 0.04, 0.38, 0.19
    start, end, steps = math.radians(-42), math.radians(222), 48
    arc = [start + (end - start) * k / steps for k in range(steps + 1)]
    ring = [(cx + outer * math.cos(a), cy + outer * math.sin(a)) for a in arc]
    ring += [(cx + inner * math.cos(a), cy + inner * math.sin(a)) for a in reversed(arc)]
    bm.faces.new([bm.verts.new(_place(centre, angle, scale, x, y)) for x, y in ring])
    middle, half_band = (outer + inner) / 2.0, (outer - inner) / 2.0
    for a in (start, end):   # rounded ends
        _ellipse(bm, centre, angle, scale, (cx + middle * math.cos(a), cy + middle * math.sin(a)),
                 half_band, half_band)
    for degrees in (8, 42, 138, 172):
        a = math.radians(degrees)
        _ellipse(holes, centre, angle, scale, (cx + middle * math.cos(a), cy + middle * math.sin(a)),
                 0.032, 0.032, z=0.02)


def render_icon():
    scene = fresh_scene()
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'FLAT'
    scene.display.shading.color_type = 'MATERIAL'
    scene.display.render_aa = '32'
    scene.render.film_transparent = True
    col = scene.collection

    # Rounded square: straight edges joined by quarter-circle corners.
    tile = bmesh.new()
    radius, half, steps = 0.36, 1.0, 16
    outline = []
    for cx, cy, start in ((half - radius, half - radius, 0), (-half + radius, half - radius, 90),
                          (-half + radius, -half + radius, 180), (half - radius, -half + radius, 270)):
        for k in range(steps + 1):
            a = math.radians(start + 90.0 * k / steps)
            outline.append(tile.verts.new((cx + radius * math.cos(a), cy + radius * math.sin(a), 0.0)))
    tile.faces.new(outline)
    mesh_object("Tile", tile, material("Accent", ACCENT), col)

    prints, holes = bmesh.new(), bmesh.new()
    # A walking trail from bottom-left to top-right, alternating sides:
    # a human footprint, a horse's shoe, then a paw.
    direction = math.radians(45)
    c, s = math.cos(direction), math.sin(direction)
    heading = direction - math.radians(90)   # local +y along the trail
    for along, side, draw in ((-0.56, 1, "foot"), (0.0, -1, "shoe"), (0.56, 1, "paw")):
        offset = 0.16 * side
        centre = (along * c - offset * s, along * s + offset * c)
        if draw == "foot":
            human_foot(prints, centre, heading, 0.52)
        elif draw == "shoe":
            horseshoe(prints, holes, centre, heading, 0.5)
        else:
            paw(prints, centre, heading, 0.4)
    mesh_object("Prints", prints, material("White", (1.0, 1.0, 1.0)), col)
    mesh_object("NailHoles", holes, material("AccentHoles", ACCENT), col)

    cam_data = bpy.data.cameras.new("Camera")
    cam_data.type = 'ORTHO'
    cam_data.ortho_scale = 2.0
    cam = bpy.data.objects.new("Camera", cam_data)
    col.objects.link(cam)
    cam.location = (0, 0, 5)
    scene.camera = cam

    for size in (1024, 256):
        scene.render.resolution_x = scene.render.resolution_y = size
        scene.render.filepath = str(OUT / f"icon_{size}.png")
        bpy.ops.render.render(write_still=True)


# -- shared stage for the featured image and previews ---------------------------------

def _mod(name):
    return sys.modules[PACKAGE + "." + name]


# Armatures don't show in final renders, so the rig is drawn with stand-ins
# that look like Blender's armature display and follow the pose exactly:
# octahedral deform bones, and the real control shapes as thin tubes.
BONE_GREY = (0.82, 0.82, 0.84)
CONTROL_COLOURS = {'THEME01': (0.93, 0.27, 0.25),   # left: red
                   'THEME04': (0.28, 0.55, 0.98),   # right: blue
                   'THEME09': (1.0, 0.78, 0.18),    # centre: yellow
                   'THEME03': (0.35, 0.85, 0.4)}    # root: green


def bone_display(rig, mat):
    """Octahedral deform bones with joint spheres, each rigidly bound to its bone."""
    bm = bmesh.new()
    groups = {}
    for bone in rig.data.bones:
        if not bone.name.startswith("DEF-"):
            continue
        head, tail = bone.head_local, bone.tail_local
        axis = tail - head
        length = axis.length
        x_axis = bone.matrix_local.col[0].xyz.normalized()
        z_axis = bone.matrix_local.col[2].xyz.normalized()
        width = 0.1 * length
        neck = head + axis * 0.1
        first = len(bm.verts)   # this bone's vertices are added in one run
        h, t = bm.verts.new(head), bm.verts.new(tail)
        ring = [bm.verts.new(neck + (x_axis * math.cos(a) + z_axis * math.sin(a)) * width)
                for a in (0.0, math.pi / 2, math.pi, 1.5 * math.pi)]
        for i in range(4):
            a, b = ring[i], ring[(i + 1) % 4]
            bm.faces.new((h, b, a))
            bm.faces.new((a, b, t))
        for centre, radius in ((head, 0.06 * length), (tail, 0.045 * length)):
            sphere = bmesh.ops.create_icosphere(bm, subdivisions=2, radius=radius)
            for v in sphere["verts"]:
                v.co += centre
        groups[bone.name] = (first, len(bm.verts))
    indices = {name: list(range(a, b)) for name, (a, b) in groups.items()}
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(rig.name + "_bones")
    bm.to_mesh(mesh)
    bm.free()
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(rig.name + "_bones", mesh)
    rig.users_collection[0].objects.link(obj)
    obj.parent = rig
    for name, members in indices.items():
        obj.vertex_groups.new(name=name).add(members, 1.0, 'REPLACE')
    obj.modifiers.new("Armature", 'ARMATURE').object = rig
    return obj


def control_display(rig, mats, thickness):
    """Each control's custom shape as thin tubes, parented to its bone."""
    for pb in rig.pose.bones:
        if pb.custom_shape is None or pb.bone.collections[0].name != "Controls":
            continue
        shape = pb.custom_shape.data
        scale, offset = Vector(pb.custom_shape_scale_xyz), Vector(pb.custom_shape_translation)
        curve = bpy.data.curves.new(pb.name + "_ctl", 'CURVE')
        curve.dimensions = '3D'
        curve.bevel_depth = thickness
        curve.bevel_resolution = 2
        for edge in shape.edges:
            spline = curve.splines.new('POLY')
            spline.points.add(1)
            for point, index in zip(spline.points, edge.vertices):
                co = shape.vertices[index].co
                local = Vector((co.x * scale.x, co.y * scale.y, co.z * scale.z)) + offset
                point.co = (local.x, local.y, local.z, 1.0)
        curve.materials.append(mats.get(pb.color.palette, mats['THEME09']))
        obj = bpy.data.objects.new(pb.name + "_ctl", curve)
        rig.users_collection[0].objects.link(obj)
        # Bone parenting places children at the bone's tail; cancel that so the
        # tube sits in bone space, where Blender draws custom shapes.
        obj.parent = rig
        obj.parent_type = 'BONE'
        obj.parent_bone = pb.name
        obj.matrix_parent_inverse = Matrix.Translation((0.0, -pb.bone.length, 0.0))


class Stage:
    """Dark backdrop, an orange ground line, key + rim light and a side-on
    orthographic camera. Creatures walk towards screen-right (-Y)."""

    def __init__(self, ortho_scale, cam_y, cam_z, frame=30):
        self.scene = scene = fresh_scene()
        scene.render.engine = eevee_engine()
        scene.render.resolution_x, scene.render.resolution_y = 1920, 1080
        scene.render.film_transparent = False
        self.col = col = scene.collection
        self.frame = frame
        self.bone_mat = material("Bone", BONE_GREY, roughness=0.45)
        self.control_mats = {key: material("Control" + key, colour, emission=True)
                             for key, colour in CONTROL_COLOURS.items()}

        world = bpy.data.worlds.new("World")
        world.use_nodes = True
        world.node_tree.nodes["Background"].inputs["Color"].default_value = (*linear(INK), 1.0)
        scene.world = world

        ground = bmesh.new()
        bmesh.ops.create_grid(ground, x_segments=1, y_segments=1, size=40.0)
        mesh_object("Ground", ground, material("Ground", GROUND, roughness=0.9), col)
        stripe = bmesh.new()
        bmesh.ops.create_grid(stripe, x_segments=1, y_segments=1, size=1.0)
        for v in stripe.verts:   # the line the creatures walk on
            v.co = Vector((v.co.x * 0.02 + 0.05, v.co.y * 12.0, 0.002))
        mesh_object("Stripe", stripe, material("AccentLine", ACCENT, emission=True), col)

        for name, energy, colour, rot, shadow in (
                ("Key", 3.2, (1.0, 1.0, 1.0), (50, 0, -108), True),      # shadows fall behind, right
                ("Rim", 1.2, ACCENT, (70, 0, 75), False)):
            light = bpy.data.lights.new(name, 'SUN')
            light.energy = energy
            light.color = linear(colour)
            light.use_shadow = shadow
            light.angle = math.radians(8)
            obj = bpy.data.objects.new(name, light)
            col.objects.link(obj)
            obj.rotation_euler = tuple(math.radians(a) for a in rot)

        cam_data = bpy.data.cameras.new("Camera")
        cam_data.type = 'ORTHO'
        cam_data.ortho_scale = ortho_scale
        self.cam = cam = bpy.data.objects.new("Camera", cam_data)
        col.objects.link(cam)
        cam.location = (-12.0, cam_y, cam_z)
        cam.rotation_euler = (math.radians(81), 0.0, math.radians(-90))
        scene.camera = cam

    def creature(self, species_id, y, motion, moment=0.0, x=0.0, scale=1.0, turn=0.0):
        """Add a rig with a proxy body at (x, y) showing `motion` at `moment`
        (0..1 of its cycle or action) on the stage's frame."""
        loader, builder = _mod("rig.loader"), _mod("rig.builder")
        generate, actions = _mod("anim.generate"), _mod("anim.actions")
        context = bpy.context
        data = loader.load_species(species_id)
        rig = builder.build_rig(context, data, location=(x, y, 0.0))
        rig.scale = (scale, scale, scale)   # previews only: make small creatures readable
        rig.rotation_euler.z = math.radians(turn)   # previews only: e.g. face the viewer
        bone_display(rig, self.bone_mat)
        control_display(rig, self.control_mats, thickness=0.006 * data["anim"]["hip_height"])
        one_offs = actions.load_actions(data["body_plan"])
        if motion in one_offs:
            frames = one_offs[motion]["frames"]
            start = self.frame - round(moment * frames)
            actions.generate_action(self.scene, rig, data, motion,
                                    generate.MotionSettings(frame_start=start, in_place=True))
        else:
            gait = generate.available_gaits(data["body_plan"], data)[motion]
            start = self.frame - round(moment * gait["frames"])
            generate.generate(self.scene, rig, data, motion, generate.MotionSettings(frame_start=start))
        rig.hide_render = True
        for other in context.view_layer.objects.selected:
            other.select_set(False)
        return rig

    def text(self, body, size, colour, x, y, align='LEFT'):
        """Text in camera-plane coordinates (centre 0,0; x right, y up)."""
        curve = bpy.data.curves.new("Text", 'FONT')
        curve.body = body
        curve.size = size
        curve.align_x = align
        obj = bpy.data.objects.new("Text", curve)
        self.col.objects.link(obj)
        obj.data.materials.append(material("Text", colour, emission=True))
        obj.parent = self.cam
        obj.location = (x, y, -6.0)
        return obj

    def label_under(self, world_y, body, world_x=0.0):
        """A centred caption just below the ground line under a creature."""
        bpy.context.view_layer.update()
        local = self.cam.matrix_world.inverted() @ Vector((world_x, world_y, 0.0))
        return self.text(body, 0.11, (0.85, 0.86, 0.88), local.x, local.y - 0.2, align='CENTER')

    def title(self, heading, subheading, x, y, size=0.2):
        self.text(heading, size, ACCENT, x, y)
        self.text(subheading, size * 0.5, (0.78, 0.79, 0.82), x + 0.01, y - size * 0.75)

    def render(self, name):
        self.scene.frame_set(self.frame)
        self.scene.render.filepath = str(OUT / name)
        bpy.ops.render.render(write_still=True)


def render_featured():
    stage = Stage(ortho_scale=4.6, cam_y=-0.15, cam_z=2.7)
    for species_id, y, moment in (("human", 1.3, 0.28), ("dog", -0.25, 0.1), ("cat", -1.05, 0.43),
                                  ("bird", -1.55, 0.3)):
        stage.creature(species_id, y, "walk", moment)
    stage.text("dR", 0.15, (1.0, 1.0, 1.0), 0.32, 0.84)
    stage.text("Gaitkeeper", 0.36, ACCENT, 0.3, 0.52)
    stage.text(TAGLINE.replace(" with ", "\nwith "), 0.1, (0.78, 0.79, 0.82), 0.33, 0.31)
    stage.render("featured_1920x1080.png")


# -- listing previews -----------------------------------------------------------------

def render_previews():
    # 1. One stride of the walk, six moments laid out left to right.
    stage = Stage(ortho_scale=5.8, cam_y=-1.05, cam_z=2.85)
    for i in range(6):
        stage.creature("human", 0.9 - i * 0.78, "walk", moment=i / 6.0)
    stage.title("Procedural walk cycles", "Feet stay planted, loops are seamless, every key is editable",
                -2.75, 1.2)
    stage.render("preview_1_walk_cycle.png")

    # 2. Styles of the same walk.
    stage = Stage(ortho_scale=5.6, cam_y=-1.6, cam_z=2.75)
    for i, (motion, label) in enumerate((("walk_sneak", "Sneak"), ("walk", "Normal"), ("walk_proud", "Strut"),
                                         ("walk_old", "Old"), ("walk_tired", "Tired"))):
        y = 0.55 - i * 1.05
        stage.creature("human", y, motion, moment=0.02)
        stage.label_under(y, label)
    stage.title("Styles", "Pick a motion, then a style: one click changes its character", -2.65, 1.15)
    stage.render("preview_2_styles.png")

    # 3. Four-legged gaits.
    stage = Stage(ortho_scale=5.9, cam_y=-1.6, cam_z=2.6)
    for i, (motion, label, moment) in enumerate((("walk", "Walk", 0.1), ("trot", "Trot", 0.15),
                                                 ("canter", "Canter", 0.45), ("gallop", "Gallop", 0.6))):
        y = 0.25 - i * 1.25
        stage.creature("dog", y, motion, moment)
        stage.label_under(y, label)
    stage.title("Four-legged gaits", "Dog, cat and horse: walk, trot, pace, canter, gallop, limp", -2.8, 1.2)
    stage.render("preview_3_gaits.png")

    # 4. One-off actions at their key moments.
    stage = Stage(ortho_scale=5.6, cam_y=-1.5, cam_z=3.0)
    for y, species_id, motion, moment, label in ((0.6, "human", "jump", 0.55, "Jump"),
                                                 (-0.75, "dog", "sit", 1.0, "Sit"),
                                                 (-2.1, "dog", "rear_up", 0.6, "Rear Up"),
                                                 (-3.25, "human", "wave", 0.44, "Wave")):
        stage.creature(species_id, y, motion, moment, turn=-90.0 if motion == "wave" else 0.0)
        stage.label_under(y, label)
    stage.title("One-off actions", "Jump, sit, shake off, rear up, take off, land and stepping turns",
                -0.25, 1.15)
    stage.render("preview_4_actions.png")


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else ["all"]
    what = args[0] if args else "all"
    OUT.mkdir(exist_ok=True)
    load_addon()
    if what in ("icon", "all"):
        render_icon()
    if what in ("featured", "all"):
        render_featured()
    if what in ("previews", "all"):
        render_previews()
    print("branding written to", OUT)


main()
