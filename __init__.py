# SPDX-License-Identifier: GPL-3.0-or-later
"""dR Gaitkeeper: ready-made, data-driven creature rigs with procedural motion.

Skeletons live in data/species/*.json, loops in data/gaits/*.json and
one-off actions in data/actions/*.json. Adding a species means adding a data
file; the code only knows about body plans (biped, quadruped, winged).
"""

from . import operators, props, ui


def register():
    props.register()
    operators.register()
    ui.register()


def unregister():
    ui.unregister()
    operators.unregister()
    props.unregister()
