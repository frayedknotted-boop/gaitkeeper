**Ready-made armatures for a human and animals, with procedural walks, runs and actions you can keep editing.**

Add a rig from **Add › Armature**, open the **Gaitkeeper** tab in the sidebar, choose a motion and a style, and click **Generate Loop**. For one-off moves, choose an action and click **Generate Action**. Gaitkeeper writes the motion as plain keyframes, only a few per curve, so you can hand-edit it in the Graph Editor like any other animation.

### Creatures
| Body plan | Creatures |
|---|---|
| Two legs | Human |
| Four legs | Dog, Cat, Horse |
| Wings | Bird |

### Motions
- **Loops:** walk, run, jog, walk backwards, side step, limp, idle (human); walk, trot, pace, canter, gallop, limp, idle (dog, cat, horse); fly, hover, hop, walk with head-bob, idle (bird)
- **Styles:** variants of a loop, e.g. Sneak, Tired, Strut, Bouncy and Old walks, a Stalk or Sniff walk for four-legged creatures, a Happy trot, Alert and Sleepy idles, and Glide and Flutter flight
- **One-off actions:** jump, jump forward, wave, sit, stand up, shake off, rear up, take off, land, and turns that step around on the spot
- **Settings:** speed, stride, step height, bounce, weight (light to heavy), and in place or moving forward

### The rig
- Deform bones are kept separate from controls, sorted into *Controls*, *Deform* and *Mechanism* bone collections
- IK legs with pole targets: animal hind legs bend at the hock, the way real ones do
- Simple rotate controls for the spine, neck, head, tail, ears, arms and wings
- Coloured control shapes: left red, right blue, centre yellow
- Built directly from data, with no Rigify required

### How the motion works
- Feet stay planted while they're on the ground; with root motion on, they don't slide
- Loops are seamless, and legs are never stretched past their reach
- Secondary motion (body bob, hip sway, spine wave, head and tail follow-through) comes from the same timing as the legs

### Bring your own character
- **Fit to Mesh** scales and places the rig to fit your model (facing -Y), then binds it with automatic weights
- **Add Proxy Body** gives a quick stand-in mesh for blocking out animation before your character is ready

### Add your own creatures
Every skeleton, motion and action is a small data file. Adding a species with an existing body plan means adding a data file, with no programming. The [README](https://github.com/frayedknotted-boop/gaitkeeper#readme) explains the format.

### Safe to share
Rigs and motions use only constraints and keyframes, with no drivers and no scripts stored in your .blend files. Files never ask anyone to enable Auto Run, and they play back without the add-on installed. The extension asks for no permissions and never goes online.

### Requirements
Blender 4.2 or newer. Tested on 4.2 LTS and 5.3.

### Known limitations
- The human has no finger controls, and the foot has no separate heel bone yet
- Fit to Mesh scales the rig uniformly, so joints line up best on characters with similar proportions
- Motions are made for flat ground; walking up stairs or along a path isn't automated yet

### Support
Report problems or suggest features on [GitHub Issues](https://github.com/frayedknotted-boop/gaitkeeper/issues). Please include your Blender version, the creature and the motion.
