# Speckle test: the dot laser through a diffuser

An experiment, not part of the build yet. The question: does a 5 mW red laser shining through a
cheap diffuser make a random pattern that the two cameras can match on plain surfaces, and is it
brighter than the LED projector?

**The idea.** A laser spot on frosted tape or film breaks into *speckle*: a random, high-contrast
grain of bright and dark spots, the kind of texture stereo matching needs. The grain's size is set
by how big the laser spot is on the diffuser: a smaller spot gives bigger grains. It stays the
same size in the picture at every distance, so the grain only has to be set once.

## What you need

- `stl/laser_cartridge.stl` (Arducam metal lens holder) or `stl/laser_cartridge_cla020.stl`
  (Commonlands CLA020). Print it front face down, with no supports; PLA is fine for a test.
- The 12 mm 650 nm dot laser.
- A diffuser: one layer of **Scotch Magic tape** (the frosted kind), or a 10 × 10 mm square of the
  white diffusion film from the LED kit.
- One M2 screw for the pinch (any length from 4 to 6 mm). The cartridge reuses the LED cartridge's
  four M2 × 8 screws and the lens holder's two screws.

## Fitting it

1. **Set the laser's focus first, on the bench.** Power it, aim it at paper about 10 mm in front of
   it, and turn its lens until the spot is small there. Never look into the beam.
2. Stick the diffuser over the window, in the square recess on the cartridge's front face.
3. Take out the LED cartridge. **Unscrew the lens from the M12 holder** and leave the empty holder
   in place.
4. Screw the laser cartridge in where the LED cartridge was (four M2 × 8), and the holder to it.
5. Wire the laser like the LED: its **red** lead where the LED's **+** went, its **black** lead
   where the LED's **−** went. The resistor in that line drops almost nothing at the laser's
   current, so the laser still gets about 5 V.
6. Slide the laser into its bore until its front is about 5 mm behind the window, and snug the
   M2 pinch screw lightly.

With the diffuser on, the light is spread wide and is far safer than the bare beam. Still, don't
look into the projector.

## Setting the grain

In Studio, aim at a plain surface (a wall, or the back of the front cover) at about 275 mm, turn on
the dots in **Lasers and dots**, and look at the camera picture.

- **Aim for grains about 2 to 4 pixels across**, with strong contrast.
- If they're too fine (a grey haze), move the laser so its focus lands nearer the diffuser.
- If they're big blotches, move it farther from that point.
- Both cameras should show the same blotches in the same places. If they look unrelated, that's
  the main risk of this idea; note it.

## The comparison

Scan the same plain part twice, with the same path: once with the dots off, once with them on.
Make mesh on both. Then save:

- a screenshot of each camera picture with the speckle on,
- both finished meshes, from the same angle,
- both scans' names, so the recordings can be measured.

**What would count as a win:** fewer holes and a smoother surface on the plain areas with the
speckle on. The recordings let the depth coverage be counted frame by frame, so the answer
doesn't rest on how the meshes look.

**What might go wrong:**

- Too dim: 5 mW spread over the whole view.
- Grain too fine to see.
- The two cameras seeing different speckle.
- The empty holder limits the pattern to about ±30° around the lens axis.
