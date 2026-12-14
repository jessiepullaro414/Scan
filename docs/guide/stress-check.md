# Stress check and lighter parts for 3D printing

This page is about an optional tool: a quick check of where a part is stressed under its load before you print it,
and a lighter version of it with a lattice inside. It is off until you turn it on, and it never changes your scan.

On this page:

- [Turn it on](#turn-it-on)
- [What you need](#what-you-need)
- [Run a stress check](#run-a-stress-check)
- [Read the result](#read-the-result)
- [Make it lighter](#make-it-lighter)
- [What the numbers are, and what they are not](#what-the-numbers-are-and-what-they-are-not)
- [Messages on this page](#messages-on-this-page)

## Turn it on

Open **Settings** and, under **For 3D printing**, turn on **Stress check and lighter parts**. The viewer then shows a
**Stress** button in its toolbar and a **For 3D printing** group with two panels, **Stress check** and **Make it
lighter**. A viewer that is already open shows them when you open it again. Turn the setting off the same way: the
tool disappears and nothing else changes.

The setting is `stress_check` in the `[process]` part of the settings file (see [Settings](settings.md)).

## What you need

- **A closed mesh.** The check fills the part with small cubes, so it must know what is inside. A scan straight from
  Make mesh usually has holes where the scanner could not see (under the part, in deep holes). Close them first:
  **Fill holes** with the outer borders too (see [Cleaning a mesh](editing.md)). The check tells you when the mesh is
  not closed.
- **Where the part is held**, for example the face of a bracket that is bolted to a wall.
- **Where it is pushed, and how hard**, in newtons (10 N is about the weight of 1 kg).

## Run a stress check

1. In the viewer, press **Stress** in the toolbar (or **Start a stress check** in the **Stress check** panel).
2. **Choose the material.** The list has typical values for printed PLA, PETG, ABS and nylon 12 (SLS or MJF), and for
   laser-printed AlSi10Mg aluminium, 316L stainless steel and Ti-6Al-4V titanium. You can change the stiffness, the
   yield strength, Poisson's ratio and the density if you know better values for your printer.
3. **Add a held face:** with **The next click adds: Held face** chosen, click on the part where it is held. The whole flat face around the click is picked (as you pick
   a face in CAD) and drawn in blue. For a round face, such as the inside of a bolt hole, choose **Curved**. To hold
   only part of a large face, give a radius (**Within … mm**). Add as many held faces as you need.
4. **Add a pushed face:** after the first held face the next click adds a **Pushed face** (drawn in magenta). Give
   the force in newtons (**Force, N**) and a **Direction**: **Into the face** (the default), or along one of the
   scan's axes.
5. Press **Run the check**. The check runs as a job: you see its progress, and you can cancel it. A part of about 60,000 cubes
   takes from a few seconds to a minute.

## Read the result

The view switches to the **Stress** colour map, with its legend; the value under the cursor is shown as you move.
Switch the map between:

- **Safety factor**: the material's yield strength divided by the stress. Under 1 the part would bend for good or
  break there; most designs want 2 or more. Red is under 1, orange from 1 to your target, green above it.
- **Stress**: the von Mises stress in MPa, the usual single number for "how hard the material works" at a point.
- **Movement**: how far each point moves under the load, in mm.

The panel also gives the largest stress and the lowest safety factor away from the held faces, the largest
displacement, and the part's mass.

**Look a little away from the held faces.** Right at the edge of a held face the stress always reads high: the model
holds that edge perfectly rigid, which no real bolt or clamp does. The panel gives the largest stress two cube
widths away from the held faces for this reason.

## Make it lighter

After a stress check, the **Make it lighter** panel writes a new STL: the same outside, a solid skin, and inside it a gyroid
lattice (a smooth, connected wall that curves through the whole inside). Where the stress is too high for the lattice,
the part stays solid.

| Setting | Default | What it does |
|---|---|---|
| Skin | 2 mm | The solid shell under the outside |
| Cell size | 8 mm | The size of one cell of the lattice |
| Lattice wall | 1 mm | The thickness of the lattice's wall |
| Target safety factor | 2 | Where the lattice could not keep this, the part stays solid |

The panel then gives the mass before and after, how much was saved, the lowest safety factor in the lattice and in
the solid parts, and the number of closed cavities. Download the STL with the button.

**Closed cavities.** The lattice divides the inside into closed spaces. A powder-bed print (metal, SLS or MJF nylon)
or a resin print keeps unused powder or resin trapped in them. Add drain holes in your CAD program before such a
print. A filament (FDM) print leaves them hollow; tell your slicer not to add its own infill inside the part.

**Thin walls.** Filament printers rarely print walls under about 0.8 mm well, metal printers under about 0.3 mm. The
panel warns you when the lattice's walls are thinner.

## What the numbers are, and what they are not

The check is an estimate, made to compare designs and find the weak spot before printing, not to certify a part.

- It is linear: it assumes the part moves only a little and springs back. It warns when the part moves a lot.
- It works on cubes. Details smaller than about two cubes are rough. The panel says the cube size.
- **Printed plastic is weaker across its layers**, often half as strong as along them. The table's values are along
  the layers. If the load pulls the layers apart, count on about half.
- The lattice's stiffness and strength come from published rules of thumb for lattices (the Gibson-Ashby scaling
  laws), chosen on the safe side.
- The material values are typical ones. Your printer, settings and heat treatment change them.

Test a printed part before you trust it with a load that matters.

## Messages on this page

| Message | What it means | What to do |
|---|---|---|
| The stress check is off in the settings. | The tool is turned off. | Turn on **Stress check and lighter parts** in Settings. |
| The mesh is not closed: it has N open edges... | The check cannot tell inside from outside. | Fill holes, with the outer borders too, and run the check again. |
| The part is not held anywhere. | No held face was picked. | Click on the part where it is held. |
| Nothing pushes on the part. | No pushed face was picked. | Click where the load goes in and give the force. |
| A piece of the part that is pushed is not held: it would fly away. | The mesh is in more than one piece, and a pushed piece has no held face. | Hold that piece too, or remove loose pieces first. |
| The mesh has changed since the stress check. | You edited the mesh after the check. | Run the check again. |
| Parts of it are only one cube thick at this pitch... | Thin parts are coarse at this cube size. | Read those places as rough. |
| The part moves more than a twentieth of its size... | The load bends the part a lot; the linear check is past its range. | Read the result as rough, or lower the force. |
| The lowest safety factor is ..., under the target ... | The lighter part is weaker than you asked for. | Make the walls or the skin thicker, or the cells smaller, and run it again. |
| N closed cavities... | The lattice leaves closed spaces inside. | Add drain holes for a powder or resin print. |
