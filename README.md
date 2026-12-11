# dR Gaitkeeper (Blender 4.2+ extension)

*Creature rigs with procedural walks, runs and actions.*

Ready-made, simple armatures for a human and animals, built from data files.
No Rigify, no drivers, no scripts inside your .blend files.

**Status: v2 (bird).** Three body plans:
| Body plan | Species | Motions |
|---|---|---|
| biped | human | walk, run, jog, walk backwards, side step left/right, limp, idle |
| quadruped | dog, cat, horse | walk, trot, gallop, pace, canter, limp, idle |
| winged | bird | fly, hop, walk (pigeon head-bob), hover, idle |

Each body plan also has **style presets**, listed under *Styles* in the Motion menu:
| Body plan | Styles |
|---|---|
| biped | Walk · Sneak, Tired, Strut, Bouncy, Old; Idle · Alert, Tired |
| quadruped | Walk · Sniff, Stalk, Tired, Proud; Trot · Happy; Idle · Alert, Sleepy |
| winged | Fly · Glide, Flutter; Hop · Bouncy; Idle · Alert, Roost |

And **one-off actions** (listed under *Actions*; they play once instead of looping):
| Body plan | Actions |
|---|---|
| biped | Jump, Jump Forward, Turn Left/Right, Wave |
| quadruped | Jump, Sit, Stand Up, Shake Off, Rear Up, Turn Left/Right |
| winged | Take Off, Land, Turn Left/Right |

Plus the sidebar panel, Fit to Mesh, headless tests and the security scan.

## Use
Install `dist/gaitkeeper-<version>.zip` (Edit > Preferences > Get Extensions > Install from Disk),
then **Add > Armature > Human / Dog / Cat / Horse / Bird**. The rig is added at the 3D cursor.

Select the rig and open the sidebar (N), **Gaitkeeper** tab:
- **Motion** (the base loops) → **Style** (that motion's presets, "Normal" first; greyed out when it has
  none) → **Generate Loop**. Each rig remembers the last style you used with each motion.
- **Action** (one-offs: jump, sit, turn…) → **Generate Action**. Choosing an action doesn't change your
  loop selection.
- Speed, Stride, Step Height, Bounce, Weight, In Place and Start Frame apply to both. Bounce and Weight
  grey out after an action, which ignores them.
- Settings are saved on the rig. Each motion is its own Action (`<rig>_walk`, …), kept with a fake user.
  Regenerating replaces that rig's previous Action for the same motion. You get a warning if a long
  stride forces the body to crouch.
- **Add Proxy Body** (Body Mesh section): one click makes a stand-in mesh, one rounded segment per
  deform bone, rigidly bound to it. Good for blocking out animation before a real character exists.
  Click again to rebuild it. Thickness comes from the species file's `proxy` section (radius, or
  `[across, depth]` for oval and flat parts like wings).
- **Fit to Mesh** (Body Mesh section): model (or import) your character facing **-Y** with its feet on the ground. Select the
  mesh, Shift-click the rig so it is active, then click **Fit Rig to Mesh**. The rig is scaled uniformly
  (height for bipeds, height and length for four-legged rigs, or choose in the operator panel), placed,
  and bound with automatic weights (deform bones only). Running it again re-binds cleanly.
  Motion generated afterwards scales with the rig.
- **Display**: show/hide the Controls / Deform / Mechanism bone collections, Pose/Rest position.

## Procedural motion
- Keys are written straight into F-curves: a handful per channel, a Cycles modifier, first key = last key,
  whole frames only. The loop is seamless, and you can edit the curves by hand afterwards.
- Only controls are keyed: `root` (root motion, *Cycles with Offset*), `torso`, `hips`, FK bones, IK feet.
- Feet: heel/paw strike → roll flat → slide back in step with the root (no skating) → roll onto the toes →
  lift → swing. Legs are phase-offset per gait (`data/gaits/*.json`): walk 0/¼/½/¾, trot diagonal pairs,
  gallop staggered pairs.
- Body: sine oscillators tied to the same phase. They drive bob, sway, hip twist/tilt, spine wave,
  head counter-motion, tail follow-through (per-bone delay) and ear flicks (pulses). Whole-number
  frequencies keep every loop seamless.
- The torso is lowered just enough that no leg ever stretches past 98 % of its length, measured
  on the evaluated rig.
- New motions are data: add a gait to `data/gaits/<body_plan>.json`. Bones a species lacks are skipped.
- More gait options:
  - `"direction"`: `forward`, `back`, `left` or `right`. The feet and root motion travel that way. Walking
    backwards lands on the toes and lifts off over the heel.
  - `"leg_overrides"`: per-leg `duty`, `step_height` and `foot_pitch`, e.g. a limp with a short, stiff
    stance on one leg.
  - Wave `"shape"` can be `sine`, `pulse`, or `ramp` (a quick rise over `width` and a slow return; the
    bird's head-bob).
- One-off actions live in `data/actions/<body_plan>.json`: a few key poses over the action (t = 0..1) with
  eased, non-looping keys.
  - Each key builds on the previous one. `"reset": true` returns to the body plan's `base_pose` (the root
    keeps any distance travelled).
  - `reverse_of` plays another action backwards (Stand Up, Land); `mirror_of` swaps left and right
    (Turn Right).
  - `"type": "turn"` turns the root by `angle` while each foot stays planted in the world until its step
    window, then steps to its new place.
  - As with gaits, the torso is lowered automatically so no leg overstretches. The tests check every action
    on every species: legs in reach and bending the right way, no part of the body through the ground, turn
    feet planted, Stand Up = Sit reversed.
  - Chain actions with loops in the NLA editor, e.g. Bird Take Off → Fly → Land.
- Pitch convention: **+ pitch = nose down / tail up**. It tips a forward-pointing bone down and a
  backward-pointing one (a tail) up.
- Style presets are data too: the `presets` section of a gait file. A preset names a `base` gait and can:
  - multiply its `pace` (cycle length), `stride`, `step_height` and `bounce`;
  - replace `duty`, `weight`, `stance_shift` and `foot_pitch`;
  - scale the base motion per control (`motion_scale`, e.g. `"upper_arm.*": 0.3`);
  - add its own `motion` (offsets and waves) on top.

  Presets inherit the species' own timing, and the panel sliders still multiply on top. Every preset
  goes through the same tests as the base motions.
- Birds: wings are FK chains (`wing_upper/lower/hand`) built spread out in the rest pose (good for skinning).
  Hop and idle fold them with constant keys. Fly flaps them, with the forearm and hand lagging and
  sweeping back on the upstroke, and lifts the root. It tucks the feet by keying the IK foot controls.
  `"travel": true` gives fly root motion without a foot cycle. The legs use the same digitigrade IK
  as the dog (the bird's "backwards knee" is its ankle).

## Rig layout
| Bone collection | Bones | Purpose |
|---|---|---|
| Controls | `root`, `torso`, `hips`, FK controls (plain bone names), `ik_<limb>`, `pole_<limb>`, `toe.L/R` | the only bones you (and the animation generator) move |
| Deform | `DEF-<bone>` | skin the mesh to these; each copies one control/mechanism bone |
| Mechanism | `MCH-<bone>` | IK chains and helpers, hidden |

- Legs are IK with a pole target. Spine, neck, head, tail, ears, shoulders and arms are FK.
- Hind legs (`digitigrade`): thigh → shin → hock → foot. The hock hangs off the foot control, so IK solves only thigh + shin, and the "backwards knee" (the ankle) always bends the right way.
- Roll convention: every bone's local **Z** points to its `roll_to` vector, so a positive **X** rotation moves the bone tip that way (legs and arms: forward; dog spine: up).
- Left is red, right is blue, centre is yellow.

## Adding a species
Copy `data/species/dog.json` (quadruped) or `human.json` (biped) to a new file and change it:
- `bones`: deform bones with `head`, `tail`, `roll_to`, `parent`, `connect`. `.L` bones are mirrored to `.R` automatically.
- `controls`: `root`, `torso` (pivot bone), `hips`, the `fk` list, and `limbs` (`plantigrade` or `digitigrade`, with an expected `bend` direction).
- Every bone must be controlled by something, and every limb must be slightly bent in the rest pose in its `bend` direction. The loader rejects the file with a clear message otherwise.

- `anim`: `hip_height`, `stride` (metres per walk cycle), `step_height`.
- Optional `gait_overrides`: per-gait `frames`, `duty`, `stride`, `step_height`, `stance_shift`, `legs`
  (phase per limb) or `foot_pitch`. Example: the horse's transverse gallop.
- Optional `motion_scale`: multiply the shared gait motion per control (`"spine_02": 0.3`, `"tail_*": 0.5`).

There's no code to write. The file shows up in the Add menu the next time the add-on loads.
`cat.json` and `horse.json` are the dog's body plan with new proportions and these overrides.

## Development
```
blender --background --factory-startup --python-exit-code 1 --python tools/run_tests.py
python tools/security_scan.py
python tools/lint.py
blender --background --factory-startup --python tools/make_branding.py -- all   # icon, featured image, previews -> branding/
blender --command extension validate .
blender --command extension build --source-dir . --output-dir dist
```
For editor autocomplete: `pip install -r requirements-dev.txt` (fake-bpy-module).
`tools/`, `dist/` and `requirements-dev.txt` are excluded from the built zip.

## Security
- No `[permissions]` in the manifest: no network, no files outside the add-on.
- Rigs and generated motion use constraints and plain keyframes only: no drivers, no text blocks,
  nothing that needs Auto Run.
- `tools/security_scan.py` (also run by the tests) fails on process, network, native-code or dynamic-import modules, `exec`/`eval` and similar, driver/text/handler APIs, writes to files, long encoded literals, and any non-text file in the package.

## Support
- Report a bug or request a feature: [GitHub Issues](https://github.com/frayedknotted-boop/gaitkeeper/issues).
  Include your Blender version, the creature and motion you used, and any error message.
- Source code: <https://github.com/frayedknotted-boop/gaitkeeper>

## Licence
GPL-3.0-or-later (see LICENSE).
