# SPDX-License-Identifier: GPL-3.0-or-later
"""Bone naming rules shared by the loader, the builder and (later) animation.

Data files name deform bones without a prefix ("spine_01", "thigh.L").
The built rig uses:
  DEF-<bone>        deform bones (the only bones that deform a mesh)
  MCH-<bone>        mechanism bones (IK chains, helpers), hidden
  <bone>            FK controls keep the plain bone name
  root, torso, hips fixed body controls
  ik_<limb>         IK foot control, e.g. ik_leg_back.L
  pole_<limb>       IK pole target, e.g. pole_leg_back.L
"""

ROOT = "root"
TORSO = "torso"
HIPS = "hips"
RESERVED = (ROOT, TORSO, HIPS)
RESERVED_PREFIXES = ("DEF-", "MCH-", "ik_", "pole_")


def split_suffix(name):
    """'thigh.L' -> ('thigh', '.L'); 'spine_01' -> ('spine_01', '')."""
    if name.endswith((".L", ".R")):
        return name[:-2], name[-2:]
    return name, ""


def mirror(name):
    base, suffix = split_suffix(name)
    return base + {".L": ".R", ".R": ".L"}.get(suffix, "")


def deform(bone):
    return "DEF-" + bone


def mch(bone):
    return "MCH-" + bone


def ik(limb):
    return "ik_" + limb


def pole(limb):
    return "pole_" + limb


def ik_target(limb):
    base, suffix = split_suffix(limb)
    return "MCH-ik_target_" + base + suffix


def reverse(bone):
    base, suffix = split_suffix(bone)
    return "MCH-" + base + "_rev" + suffix
