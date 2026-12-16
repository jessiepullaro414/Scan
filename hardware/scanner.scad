// =====================================================================
//  OpenHandScan - open-source handheld 3D scanner (markerless + markers)
//  Parametric housing (OpenSCAD).  Units: mm.   License: MIT (see LICENSE)
//
//  Sensors in the head:
//    * hardware-synced stereo pair (ELP dual-lens OV9281, one USB cable)
//    * random-dot projector  (650 nm dot laser + 10k-dot DOE)  -> dense
//      stereo depth on plain surfaces = markerless tracking
//    * vertical-line laser  (right)  \  "+" pattern -> high-accuracy
//    * horizontal-line laser (top)   /   laser-plane triangulation
//    * IMU on the back cover (motion prior for tracking)
//
//  Two variants (parameter "lasers"):
//    lasers = 2  the build above (default).
//    lasers = 4  adds a second vertical-line laser on the LEFT (mirror of the
//                right one) and a second horizontal-line laser BELOW the cameras,
//                on the right, beside the yoke (see the note at "4-laser variant").
//                Aim of the four sheets: the right and the left vertical sheet both cross
//                the centre line at 250 mm (the left one is the exact mirror of the right
//                one). The top horizontal sheet crosses it at 250 mm too. The low
//                horizontal sheet does NOT: it points 5 degrees down from straight ahead,
//                away from the centre line, so the two horizontal lines do not meet
//                inside the working range (they would meet about 640 mm out) and never
//                lie on top of each other.
//                Two layouts of the 4-laser head (parameter "layout4"):
//                  wide     the one above (the default), head about 212 x 164 mm.
//                  compact  a smaller head, about 172 x 138 mm: both vertical lasers closer to the
//                           cameras (base_v4c instead of base_v), each still crossing the centre line
//                           at 250 mm, and the second horizontal laser ABOVE the cameras, left of the
//                           projector, pointing 21 degrees DOWN, more steeply than the top one, so its
//                           sheet stays below the top one's everywhere in front of the scanner (the two
//                           never meet ahead) and its line falls in the lower half of the picture.
//                           The price (simulator): the vertical-line points about 6-20 % noisier (a
//                           shorter baseline), and the second horizontal laser's about 1.3-1.4 times
//                           those of the wide head's low laser (its sheet runs closer to the cameras).
//
//  World frame: X = right, Y = forward (toward the object), Z = up.
//  Head front face is y = 0; the faceplate sits proud of it (y 0..fp_t).
//
//  lasers = 2:                         lasers = 4 adds the ones marked (+):
//
//          [H laser]                           [H laser]
//              |   \                               |   \
//          [dot proj]\  brace                  [dot proj]\  brace
//       [ L-cam   R-cam ]--[V laser]   (+)[V laser]--[ L-cam   R-cam ]--[V laser]
//              |                                   |        |
//            (grip)                              (grip)--(+)[H laser, low]
//
//  lasers = 4, layout4 = "compact":
//                [H laser]
//      (+)[H laser]  |  \
//            \  [dot proj]\  brace
//   (+)[V laser]--[ L-cam   R-cam ]--[V laser]      (V lasers closer to the cameras)
//                     |
//                   (grip)
//
//  The faceplate is a separate part so that ONLY it needs reprinting if
//  your stereo board's dimensions differ from the placeholders below.
//
//  Export:  openscad -D part=\"head\" -o head_led.stl scanner.scad            (2 lasers, LED projector)
//           openscad -D lasers=4 -D part=\"head\" -o head_led_4laser.stl scanner.scad  (4 lasers, LED projector)
//           openscad -D lasers=4 -D part=\"head\" -D holder_type=\"commonlands_cla020\" -o head_led_4laser_cla020.stl scanner.scad
//           openscad -D lasers=4 -D part=\"head\" -D projector=\"laser\" -o head_4laser.stl scanner.scad  (4 lasers, option A)
//           openscad -D lasers=4 -D layout4=\"compact\" -D part=\"head\" -o head_led_4laser_compact.stl scanner.scad  (4 lasers, compact head)
//           openscad -D led_rings=true -D part=\"faceplate\" -o faceplate_led_rings.stl scanner.scad  (rev2 option A: LED rings around the lenses)
//  The rev2 head (two cameras on a carbon bar) is in rev2_head.scad.
//  The faceplate, back cover, grip halves and LED cartridge are the same in all
//  variants and layouts; only the head changes.
// =====================================================================

part = "assembly"; // [assembly, head, faceplate, back_cover, grip_left, grip_right, led_cartridge, laser_cartridge, laser_nose]
show_fans = true;
lasers = 2; // [2, 4]  2 = one vertical + one horizontal line laser (the default build);  4 = adds a left vertical and a low horizontal one
layout4 = "wide"; // [wide, compact]  lasers = 4 only.  wide = as first built (the default);  compact = a smaller head, see "4-laser variant"
projector = "led"; // [led, laser]  led = LED + printed mask + M12 lens (the current build);  laser = dot laser + DOE disc
$fn = 72;
eps = 0.01;

/* [Optics] */
work_dist = 250;  // laser sheets cross here, in front of the faceplate
base_v    = 92;   // camera centre -> vertical-line laser block centre (X)
base_h    = 80;   // camera centre -> horizontal-line laser block centre (Z)
proj_z    = 42;   // dot projector height above camera centre

/* [4-laser variant (lasers = 4)] */
// The second vertical laser (left) is the mirror image of the first: same base_v, mirrored aim.
// The second horizontal laser cannot sit straight below the cameras at x = 0: the grip and its
// yoke are there, and a module in front of the grip would leave the hand no room. It sits beside
// the yoke instead: its block starts where the yoke's gusset ends (x = yoke_reach), so the hand
// keeps its room, and it is carried by a column hanging from the camera block.
// Its sheet is not aimed at the centre line. It points slightly down, away from it: if it crossed
// the centre line like the top horizontal sheet, the two horizontal lines would meet inside the
// working range and lie on top of each other on any surface near that distance. Pointing down
// keeps the low line below the top one everywhere (they meet only about 640 mm out).
work_dist_v2 = 250; // left vertical laser: where its sheet crosses the centre line. 250 = the exact
                    // mirror of the right one; other values are possible, e.g. 450
lowh_pitch = -5;    // low horizontal laser: pitch in degrees from straight ahead; positive = up toward
                    // the centre line, negative = down (the default build)
base_h2 = 56;   // camera centre -> low horizontal-line laser centre (Z, below). Keep >= 56: the
                // yoke's screw tunnel (z = -38.5) must stay clear of the bore wall
// The compact layout (layout4 = "compact") makes the head 40 mm narrower and 26 mm lower. A laser
// point is a camera ray meeting the laser's sheet, from the camera farther from the sheet, so a
// vertical-line laser measures better the farther it sits beside the cameras, and a horizontal-line
// laser the farther above or below them; its other coordinate does not matter.
//  * Both vertical lasers move in to base_v4c, each still aimed across the centre line at work_dist
//    (the left one at work_dist_v2). Shorter baseline: vertical-line points about 6-20 % noisier.
//  * The second horizontal laser leaves the low column beside the yoke (which made the head tall)
//    and sits ABOVE the cameras, left of the projector (beside the LED projector's block), base_h2c
//    above the camera centre, pitched DOWN by -toph_pitch (see there). Its block is a column standing
//    on the camera block, so its wire runs straight down the back face into the camera opening; the
//    column reaches higher than the block would (toph_top), because the tilted bore climbs toward
//    the back face.
//  * No extended yoke screw tunnel: it was there only for the low laser's block.
base_v4c   = 72;    // compact: camera centre -> each vertical laser block centre (X). 72 is the smallest
                    // whole mm at which each bore, where it leaves the front face, still stays outside the
                    // faceplate (x = 60), so the sheet passes beside the faceplate, not through it
base_h2c   = 56;    // compact: camera centre -> second horizontal laser centre (Z, ABOVE): as base_h2, mirrored
toph_pitch = -21;   // compact: its pitch in degrees, positive = up; -21 = 21 degrees DOWN, steeper than the top
                    // laser (16.4): the two horizontal sheets never meet in front of the scanner and stand 39 / 48 /
                    // 66 mm apart at 150 / 254 / 450 mm, and the line falls low in the picture, on the near
                    // surfaces. Compared on the simulator (2026-11-28): 5 up (the mirror of the low laser) put the
                    // line high in the picture on far surfaces, a quarter of the points at twice the error; 15
                    // down left the sheets 12-20 mm apart; 25 and 28 down gave more points but more error (the
                    // steeper the sheet, the closer it runs to the cameras); 21 down was the best

/* [Stereo camera board -- ELP OV9281 dual board, measured 2026-11-12] */
st_board      = [80, 16.5];  // PCB width (X), height (Z)
st_board_t    = 1.6;
st_base       = 60;        // lens centre-to-centre distance
// 4 M2 holes, one per corner. Measured with calipers on 2026-11-28, inside jaws in the holes: outer
// edge to outer edge 78.45 mm along the board and 14.99 mm across it, one hole 2.10 mm (inside jaws
// read a small hole a little small: taken as 2.15). Centres: 78.45 - 2.15 and 14.99 - 2.15.
// The first value here was 76.2 x 12.7 (from the board's size and the holes' distance to its edge):
// 0.1 mm off at every corner, and with the print's shrink too much for an M2 screw in a 2.15 mm
// hole, which has less than 0.1 mm of play (first build: the screws would not go in).
st_hole_sp    = [76.3, 12.85];   // hole centres: along the board (X), across it (Z)
st_holes      = [for (sx=[-1,1], sz=[-1,1]) [sx*st_hole_sp[0]/2, sz*st_hole_sp[1]/2]];
st_pilot_d    = 1.8;       // M2 self-tapping
// The two posts at +x have short slots instead of round holes: a print comes out a little short
// (ASA about 0.5 %, 0.4 mm over this length), which puts the board's holes outward of the posts'.
// The -x pair sets the board's place; the slots reach from st_slot[0] to st_slot[1] along X.
st_slot       = [-0.15, 0.65];
st_standoff_d = 4.4;       // clears the lens openings (posts sit ~10.3 mm from the lens axes)
st_lens_d     = 14;        // lens + holder, round
st_lens_len   = 16;        // lens front above the PCB front
st_standoff_h = 10;        // faceplate back -> PCB front; lenses stand 16 - 10 - fp_t = 2 mm proud, to grip for focus
st_lens_hole  = 16;        // M12 lenses pass through (focus from the front)
// Each lens holder has a square base on the PCB that reaches almost to the two mounting holes at
// its end of the board (found on the first print, 2026-11-16: the round posts hit it). So each
// post is notched at its top on the side of the lens, and made longer away from the lens to keep
// its strength.
st_base_gap   = 1.1;       // hole centre -> edge of the holder's base (estimated from a photo: measure yours)
st_base_h     = 2.5;       // height of that base above the PCB
st_base_clear = 0.3;       // gap left between the post and the base
st_post_ext   = 2.5;       // how far each post is stretched away from the lens

/* [LED rings around the lenses (rev2 option A, software/docs/REV2_STUDY.md)] */
// A ring of 3 mm through-hole LEDs around each lens, to light retro-reflective target dots: the
// dots send the light back toward its source, so the LEDs must sit as close to the lens axis as the
// faceplate allows (the study, A3: the closer the brighter; at 250 mm, 10.8 mm off axis is 2.5 deg).
// Off by default: with led_rings = false the faceplate is exactly the rev1 part.
// Each LED is pushed in from the back: its flange sits in a counterbore on the back face and its
// dome stands about 1 mm proud of the front. The lens opening loses its 45 deg flare (the LEDs sit
// where the flare was); the lens stands 2 mm proud as before, so focus is still turned from the front.
// The LEDs must not be the laser red if the dot frames are to stay free of them (the study, E3).
// Wiring: the board stands 10 mm behind the faceplate. Only the LEDs at 90 and 270 deg sit above and
// below the board; the leads of the other four are bent flat right behind the flange and soldered
// to a ring of wire, kept off the board and the lens holder (sleeve or tape them).
// Not built or measured.
led_rings     = false;
led_ring_r    = 10.8;     // lens axis -> LED axis
// LED positions around each lens, degrees, 0 = away from the board's centre, 90 = up. 45 and -45
// are left out: the board's mounting posts stand there, behind the faceplate.
led_ring_ang  = [0, 90, 135, 180, 225, 270];
led_hole_d    = 3.15;     // 3 mm LED body
led_flange_d  = 4.1;      // its flange (3.8 mm nominal) ...
led_flange_h  = 1.2;      // ... sunk into the back face this deep

/* [Camera cable] */
// The board's USB-C socket is on its FRONT (lens) face, in the middle, and opens over the bottom
// edge: the plug comes straight down, in front of the cable slot, and the opening's floor is only
// 11.75 mm below the board (found on the first build, 2026-11-28: the plug hit the floor). So the
// slot is carried forward under the socket, through the head's floor and the grip's solid top, and
// the plug hangs down into the grip. What stood there is moved or left out: the two front screws
// from the opening down into the grip (the yoke's four cross screws and the two rear ones hold the
// head), the faceplate's bottom-centre screw, and the grip halves' front pin.
cam_plug      = [14.5, 8];  // opening for the plug's body, X and Y (a USB-C plug is about 12.5 x 6.5 mm); [0, 0] = none
cam_usb_x     = 0;          // the socket's centre along the board
cam_usb_h     = 1.6;        // the socket's centre above the board's front face
cam_plug_len  = 22;         // the plug's hard body below the socket (dummy in the assembly view only: measure yours).
                            // The grip's front wall leans back under the head, so a body longer than about
                            // 26 mm touches it; the thinner strain relief and the cable pass further down.

/* [Head] */
head_d      = 36;
blk         = [120, 56];   // camera block outer X, Z
pocket      = [106, 40];   // through-opening X, Z (max stereo board size ~104 x 38)
fp_t        = 4;           // faceplate thickness
arm_w       = 16;
harm_w      = 22;          // vertical arm is wider: it carries the dot projector
lblk_w      = 28;
lblk_l      = 28;
brace_d     = 10;
brace_depth = 20;
groove_w    = 5;
groove_d    = 4;
cable_slot  = [16, 10];
cable_slit  = 6;           // slit from that slot to the back edge, so wires leave without desoldering (0 = none)

/* [12 x 35 mm laser modules] */
laser_d        = 12;
laser_len      = 35;
laser_clear    = 0.35;
setscrew_pilot = 1.8;      // M2 screw cuts its own thread and pinches the module (2.6 for an M3, as until 2026-11-28)
doe_d          = 5;        // DOE disc (Lasermate 5 mm PET)
doe_recess     = 0.5;
doe_lip        = 1.2;      // printed lip in front of the DOE
doe_aperture   = 4.5;

/* [LED pattern projector (projector = "led")] */
led_proj_z   = 46;    // lens axis height above the camera centre, on the front face
// M12 lens holder with 20 mm hole spacing:
//   arducam_metal      = Arducam metal holder (LHK01 kit, 10 mm tall U0756M10): round 14 mm base,
//                        two ears in line, M2 screws
//   commonlands_cla020 = Commonlands CLA020: 20 x 20 mm square, holes on the diagonal, M1.6 screws
holder_type  = "arducam_metal"; // [arducam_metal, commonlands_cla020]
holder_h     = 10;    // holder height; must match the holder you use
holder_hole_sp = 20;
cla          = holder_type == "commonlands_cla020";
holder_fp    = cla ? [20, 20] : [26, 15];     // footprint X x Z incl. ears
holder_holes = cla ? "diagonal" : "inline";
holder_screw = cla ? 1.9 : 2.4;               // M1.6 / M2 clearance
led_front_t  = 4.6;   // front wall (thicker because the bay is tilted)
led_lens_hole = 17;
led_cav      = [holder_fp[0] + 1.5, holder_fp[1] + 2.5];  // front cavity around the lens holder
led_bay      = 30;    // cartridge + 25 x 25 mm heatsink
led_block_w  = 40;
cart_plate_t = 2.0;   // clamps mask + diffuser under the holder
cart_gap     = 2.5;   // clearance for the LED dome
star_d       = 20.6;  // 20 mm LED star
star_t       = 1.7;
mask_win     = [6.4, 5.0];
// The star's solder pads are on its FRONT face (the LED side), one per lobe, and that face lies on
// the pocket's ledge. So the ledge is cut away under the lobes next to the lead notch: the solder
// joints and the wires sit in that recess and leave through a channel under the notch. A thin rim
// stays under the lobe tips so the star still lies flat.
pad_relief_r   = 9.5;   // outer radius of the recess (pads end about 9 mm from the centre)
pad_relief_ang = cla ? [62, 150] : [20, 160];  // degrees from +x; keeps clear of the holder screw heads
heatsink     = [25, 25, 20];

/* [Fasteners] */
ins_d     = 4.0;   // M3 x 5.7 heat-set insert (OD 4.6)
ins_depth = 6.5;
m3_clear  = 3.4;
m3_head_d = 6.5;
m3_head_h = 3.5;
cover_t   = 3;
flush_screws = true;  // faceplate and back cover: countersunk (flat-head) M3 screws, flush with the surface
csk_d     = 6.4;      // countersink diameter at the surface (90 degree cone)

/* [Back cover parts] */
toggle_d   = 6.6;        // MTS-102 mini toggle = laser kill switch (fits M6 or 1/4-40 thread)
toggle_pos = [40, -12];  // world [x, z]
imu_pos    = [-30, 0];   // world [x, z]; Adafruit 1.0 x 0.7 in breakout
imu_holes  = [20.32, 12.7];
imu_standoff_h = 5;

/* [Grip] */
grip_angle  = 15;
grip_len    = 120;
grip_x      = 30;
grip_y      = 34;
grip_r      = 5;    // leaves a 20 mm flat front face for the 16 mm button bezel
grip_wall   = 2.5;
ledge_t     = 14;   // solid top of the grip: takes the screws from above and from the yoke
grip_screws = [[7.5, -10], [-7.5, -10], [7.5, -26], [-7.5, -26]];  // the front two are left out where the camera's plug comes down (grip_screws_used)
button_d    = 16.2; // Adafruit 16 mm panel-mount momentary pushbutton (#1502-#1505)
button_z    = -30;  // the button's body tilts up inside: keep it below the ledge
pico_cz     = -64;
pico_standoff_h = 4;
boss_d      = 9;
grip_r_back = 8;    // rear (palm) corners
grip_ring_n = 8;    // shallow rings around the lower grip
grip_ring_pitch = 8;
grip_ring_w = 2;
grip_ring_d = 0.7;

/* [Yoke: the head's two cheeks that clamp the top of the grip] */
yoke_h      = 16;   // how far the cheeks reach down the grip
yoke_t      = 7;    // cheek thickness at its lower end
yoke_reach  = 44;   // where the gusset meets the head's underside (X from the centre)
yoke_fit    = 0.2;  // gap to the grip per side
yoke_screw_z = 10.5;        // cross screws: below the head's underside ...
yoke_screw_y = [-9, -31];   // ... at these world Y (clear of the cable slot and the top inserts)
yoke_cb_floor = 4.3;        // plastic left under the screw head (M3 x 10 reaches the insert)

/* [Alignment pins and edges] */
pin_d     = 3;      // printed pins: faceplate and back cover into the head
pin_h     = 3;
pin_fit   = 0.3;    // hole = pin + this
pin_pos   = [[-56, 9], [56, -9]];  // world x, z. The second hole is a short slot
gpin_d    = 4;      // pins between the grip halves
gpin_h    = 3;
gpin_pos  = [[-26.5, -11.5], [-31, -7]]; // world y, z below the head's underside; both behind the cable slot
                                         // (the front one stood at [-7, -7], where the camera's plug now comes down)
corner_r  = 3;      // outline radius of the head, faceplate and cover
edge_c    = 1.2;    // chamfer on the visible outer edges
logo      = "OpenHandScan";

// ------------------------------- derived -------------------------------
bw = blk[0];  bh = blk[1];
pw = pocket[0]; ph = pocket[1];
head_bot = -bh/2;
grip_cy  = -head_d/2;
compact4 = lasers == 4 && layout4 == "compact";        // the compact 4-laser head
v_x = compact4 ? base_v4c : base_v;                     // camera centre -> vertical laser(s) (X)
a_v = atan(v_x / (work_dist + fp_t + head_d/2));
a_h = atan(base_h / (work_dist + fp_t + head_d/2));
a_v2 = atan(v_x / (work_dist_v2 + fp_t + head_d/2));   // left vertical laser (= a_v with the default 250)
a_h2 = compact4 ? toph_pitch : lowh_pitch;              // second horizontal laser, positive = up
lowh_x = yoke_reach + lblk_l/2;                        // wide: its X, block starts at the end of the yoke gusset
// compact: its X, the block's inner side against the LED projector's block (left of it; either side
// is the same for the optics, this is the side the layout study measured)
toph_x = -(led_block_w/2 + lblk_l/2);
h2_x = compact4 ? toph_x : lowh_x;                      // second horizontal laser: block centre X ...
h2_z = compact4 ? base_h2c : -base_h2;                  // ... and Z
h2_gz = h2_z - (head_d/2)*sin(a_h2);                    // its bore centre where it leaves the back face (Z)
// compact: top of the second H laser's column. The tilted bore climbs (head_d/2)*tan(pitch) toward the
// back face, so the column reaches that much higher than an upright block would, keeping the same wall
toph_top = h2_z + lblk_w/2 + (head_d/2)*tan(abs(a_h2));
led_tilt   = atan(led_proj_z / (work_dist + fp_t));   // aim the pattern centre at the stereo axis
cart_t     = cart_plate_t + cart_gap + star_t;
led_ledge  = led_front_t + holder_h + 1;               // depth of the cartridge seat (local frame)
led_shift  = (head_d + 6) * sin(led_tilt);             // how far the tilted bay rises at the back
led_z0     = led_proj_z - led_bay/2 - 4;               // projector block extent (axis aligned)
led_z1     = led_proj_z + led_shift + led_bay/2 + 3;
holder_hole_pos = holder_holes == "diagonal"
    ? [[ holder_hole_sp/(2*sqrt(2)),  holder_hole_sp/(2*sqrt(2))], [-holder_hole_sp/(2*sqrt(2)), -holder_hole_sp/(2*sqrt(2))]]
    : [[ holder_hole_sp/2, 0], [-holder_hole_sp/2, 0]];
cart_screw_pos = [for (sx=[-1,1], sy=[-1,1]) [sx*12.6, sy*12.6]];
// faceplate / back cover screw positions (world x, z)
frame_screws = [for (sx=[-1,1], sz=[-1,1]) [sx*(bw/2 - 3.5), sz*(bh/2 - 4)],
                [0, bh/2 - 4], [0, -(bh/2 - 4)]];
// the back cover has no bottom-centre screw when the wire slit runs there
cover_screws = [for (p = frame_screws) if (!(cable_slit > 0 && p[0] == 0 && p[1] < 0)) p];
// the opening for the camera's plug (world): X centred on the socket, Y from the cable slot's front
// edge (y0) forward to just in front of the plug (y1)
cam_plug_on = cam_plug[0] > 0 && cam_plug[1] > 0;
cam_plug_y1 = -st_standoff_h + cam_usb_h + cam_plug[1]/2;
cam_plug_y0 = grip_cy + cable_slot[1]/2;
function near_cam_plug(x, y, r) = cam_plug_on && abs(x - cam_usb_x) - r < cam_plug[0]/2 + 1.2
                                  && y + r > cam_plug_y0 && y - r < cam_plug_y1 + 1.2;
// the screws from the camera opening down into the grip: not where the plug comes down
grip_screws_used = [for (s = grip_screws) if (!near_cam_plug(s[0], s[1], m3_head_d/2)) s];
// the faceplate's screws: not the bottom-centre one when its insert would stand in the plug's opening
face_screws = [for (p = frame_screws) if (!(p[1] < -ph/2 && near_cam_plug(p[0], -ins_depth, ins_d/2))) p];

// ------------------------------- helpers -------------------------------
module ycyl(d, h, center=false) rotate([-90,0,0]) cylinder(d=d, h=h, center=center);
module xcyl(d, h, center=false) rotate([0,90,0])  cylinder(d=d, h=h, center=center);
module rrect(x, y, r, h)
    hull() for (sx=[-1,1], sy=[-1,1])
        translate([sx*(x/2-r), sy*(y/2-r), 0]) cylinder(r=r, h=h);

module laser_v_frame() translate([v_x, -head_d/2, 0])  rotate([0,0,a_v])  children();
module laser_h_frame() translate([0, -head_d/2, base_h])  rotate([-a_h,0,0]) children();
module laser_v2_frame() translate([-v_x, -head_d/2, 0]) rotate([0,0,-a_v2]) children();  // lasers = 4: left, mirrored
module laser_h2_frame() translate([h2_x, -head_d/2, h2_z]) rotate([a_h2,0,0]) children(); // lasers = 4: wide: low, pitch lowh_pitch (down by default); compact: top left, pitch toph_pitch (21 down)
module proj_frame()   translate([0, -head_d/2, proj_z])  children();
// LED projector: local +Y = optical axis (tilted down), origin on the front face at the lens axis
module led_frame()     translate([0, 0, led_proj_z]) rotate([-led_tilt, 0, 0]) children();
module grip_frame()    translate([0, grip_cy, head_bot])  rotate([-grip_angle,0,0]) children();

// ---- shared small features ----
// a pin with a lead-in cone, standing on z = 0
module pin(d, h) { cylinder(d=d, h=h - d/4 + eps); translate([0, 0, h - d/4]) cylinder(d1=d, d2=d/2, h=d/4); }
// its hole (along +z from z = 0); slot > 0 makes it a short slot along x
module pin_hole(d, h, slot=0)
    hull() for (sx=[-1,1]) translate([sx*slot/2, 0, -eps]) cylinder(d=d + pin_fit, h=h + 0.6 + eps);
// an M3 hole through a plate of thickness t, from its z = 0 (outside) face: countersunk for a
// flat-head screw, or (flush_screws = false) as before: a shallow counterbore, or plain
module screw_seat(t, plain=false) {
    cylinder(d=m3_clear, h=t + 2*eps);
    if (flush_screws) cylinder(d1=csk_d + 2*eps, d2=m3_clear, h=(csk_d - m3_clear)/2 + eps);
    else if (!plain) cylinder(d=m3_head_d, h=1.8);
}
// the LED ring around one lens, in a plate of thickness t lying on z = 0 (front) .. t (back):
// cx = the lens axis (local x), out = +1 or -1, the side away from the board's centre
module led_ring_holes(cx, out, t, r=led_ring_r, angs=led_ring_ang)
    for (a = angs) translate([cx + out*r*cos(a), r*sin(a), 0]) {
        translate([0, 0, -eps]) cylinder(d=led_hole_d, h=t + 2*eps);
        translate([0, 0, t - led_flange_h]) cylinder(d=led_flange_d, h=led_flange_h + eps);
    }
// a flat plate with rounded corners and a chamfer around its z = 0 face
module plate(x, y, t) {
    n = 4;
    for (i=[0:n-1]) translate([0, 0, i*edge_c/n])
        linear_extrude(edge_c/n + eps) offset(delta=-(n - i)*edge_c/n) offset(r=corner_r) square([x - 2*corner_r, y - 2*corner_r], center=true);
    translate([0, 0, edge_c]) linear_extrude(t - edge_c) offset(r=corner_r) square([x - 2*corner_r, y - 2*corner_r], center=true);
}

// =============================== HEAD ==================================
// The head's outline, seen from the front (2D x = world x, 2D y = world z).
module head_outline_raw() {
    translate([-bw/2, -bh/2]) square([bw, bh]);                                   // camera block
    translate([bw/2 - 1, -arm_w/2]) square([v_x - bw/2, arm_w]);                  // V arm
    translate([v_x - lblk_l/2, -lblk_w/2]) square([lblk_l, lblk_w]);              // V laser block
    translate([-harm_w/2, bh/2 - 1]) square([harm_w, base_h - bh/2]);             // H arm (+projector)
    translate([-lblk_w/2, base_h - lblk_l/2]) square([lblk_w, lblk_l]);           // H laser block
    if (projector == "led")                                                        // LED projector block
        translate([-led_block_w/2, led_z0]) square([led_block_w, led_z1 - led_z0]);
    if (lasers == 4) {
        translate([-(v_x - 1), -arm_w/2]) square([v_x - bw/2, arm_w]);              // left V arm
        translate([-v_x - lblk_l/2, -lblk_w/2]) square([lblk_l, lblk_w]);           // left V laser block
        if (compact4)   // second H laser block on top, as a column standing on the camera block
            translate([h2_x - lblk_l/2, bh/2 - 1]) square([lblk_l, toph_top - bh/2 + 1]);
        else            // low H laser block + the column that carries it up to the camera block
            translate([lowh_x - lblk_l/2, -base_h2 - lblk_w/2])
                square([lblk_l, base_h2 + lblk_w/2 - bh/2 + 1]);
    }
    xi = grip_x/2 + yoke_fit;                                                      // yoke: cheeks + gussets
    for (sx=[-1,1]) scale([sx, 1])
        polygon([[xi, head_bot + 1], [xi, head_bot - yoke_h], [xi + yoke_t, head_bot - yoke_h],
                 [yoke_reach, head_bot], [yoke_reach, head_bot + 1]]);
}
// inside corners filled (stiffer arms), outside corners rounded; the grip's slot stays square
module head_outline() difference() {
    offset(r=corner_r) offset(r=-corner_r - 6) offset(r=6) head_outline_raw();
    translate([-grip_x/2 - yoke_fit, head_bot - yoke_h - 10]) square([grip_x + 2*yoke_fit, yoke_h + 10]);
}
module head_body() {
    n = 4;                                                                         // chamfered back edge
    rotate([90, 0, 0]) {
        linear_extrude(head_d - edge_c) head_outline();
        for (i=[0:n-1]) translate([0, 0, head_d - edge_c + i*edge_c/n - eps])
            linear_extrude(edge_c/n + eps) offset(delta=-(i + 1)*edge_c/n) head_outline();
    }
    brace();
    if (lasers == 4) mirror([1, 0, 0]) brace();                                           // left V block to the H block (compact: across the second H laser's column)
}
module brace() hull() {
    // ends sit 1 mm inside the laser blocks (a tangent contact makes a non-manifold vertex)
    translate([v_x - lblk_l/2 - brace_d/2 + 1, -brace_depth, lblk_w/2 - brace_d/2 + 1]) ycyl(brace_d, brace_depth);
    translate([lblk_w/2 - brace_d/2 + 1, -brace_depth, base_h - lblk_l/2 - brace_d/2 + 1]) ycyl(brace_d, brace_depth);
}

module head() {
    difference() {
        head_body();
        // through-opening for the stereo board (faceplate in front, cover behind)
        translate([-pw/2, -head_d - 1, -ph/2]) cube([pw, head_d + 2, ph]);
        // line-laser bores + pinch screws
        laser_v_frame() ycyl(laser_d + laser_clear, 120, center=true);
        laser_h_frame() ycyl(laser_d + laser_clear, 120, center=true);
        translate([v_x, -head_d/2, 0]) cylinder(d=setscrew_pilot, h=lblk_w/2 + 1);
        translate([0, -head_d/2, base_h]) xcyl(setscrew_pilot, lblk_w/2 + 1);
        if (lasers == 4) {
            laser_v2_frame() ycyl(laser_d + laser_clear, 120, center=true);
            laser_h2_frame() ycyl(laser_d + laser_clear, 120, center=true);
            translate([-v_x, -head_d/2, 0]) cylinder(d=setscrew_pilot, h=lblk_w/2 + 1);             // pinch screw from the top, like the right one
            // second H laser: pinch screw from the outside (wide: +x, beside the yoke; compact: -x, the column's free side)
            if (compact4) translate([h2_x, -head_d/2, h2_z]) mirror([1, 0, 0]) xcyl(setscrew_pilot, lblk_w/2 + 1);
            else          translate([h2_x, -head_d/2, h2_z]) xcyl(setscrew_pilot, lblk_w/2 + 1);
        }
        // LED projector: lens opening, holder cavity, cartridge + heatsink bay (tilted)
        if (projector == "led") led_cuts();
        // laser dot projector: bore from the back, DOE pocket + lip + flared aperture at the front
        if (projector == "laser") proj_frame() {
            translate([0, -head_d/2 - 1, 0]) ycyl(laser_d + laser_clear, head_d + 1 - doe_lip - doe_recess);
            translate([0, head_d/2 - doe_lip - doe_recess - eps, 0]) ycyl(doe_d + 0.4, doe_recess + 2*eps);
            translate([0, head_d/2 - doe_lip - eps, 0]) rotate([-90,0,0])
                cylinder(d1=doe_aperture, d2=doe_aperture + 2*doe_lip + 2*eps, h=doe_lip + 2*eps);
            xcyl(setscrew_pilot, harm_w/2 + 1);
        }
        // wire channels on the back face
        translate([pw/2 - 1, -head_d - eps, -groove_w/2]) cube([v_x - pw/2 + 7, groove_d + eps, groove_w]);
        translate([-groove_w/2, -head_d - eps, ph/2 - 1]) cube([groove_w, groove_d + eps, base_h - ph/2 + 7]);
        if (lasers == 4) {
            // left V laser: wire channel, mirror of the right one
            translate([-(pw/2 - 1) - (v_x - pw/2 + 7), -head_d - eps, -groove_w/2])
                cube([v_x - pw/2 + 7, groove_d + eps, groove_w]);
            if (compact4)   // second H laser (top): straight down its column into the stereo opening's upper edge
                translate([h2_x - groove_w/2, -head_d - eps, ph/2 - 1])
                    cube([groove_w, groove_d + eps, h2_gz + groove_w/2 - ph/2 + 1]);
            else {          // low H laser: across to x = lowh_gx, then up into the stereo opening's lower edge
                lowh_gx = 50;
                translate([lowh_gx - groove_w/2, -head_d - eps, h2_gz - groove_w/2])
                    cube([lowh_x + 7 - lowh_gx + groove_w/2, groove_d + eps, groove_w]);
                translate([lowh_gx - groove_w/2, -head_d - eps, h2_gz - groove_w/2])
                    cube([groove_w, groove_d + eps, -ph/2 + 1 - h2_gz + groove_w/2]);
            }
        }
        // cable slot down into the grip
        translate([-cable_slot[0]/2, grip_cy - cable_slot[1]/2, head_bot - eps])
            cube([cable_slot[0], cable_slot[1], bh/2 - ph/2 + 2*eps]);
        // ... and a slit from it to the back edge, between the two rear grip screws: with the back cover
        // off, the wires slide out to the back one by one and the head comes away with nothing desoldered
        if (cable_slit > 0) translate([-cable_slit/2, -head_d - eps, head_bot - eps])
            cube([cable_slit, head_d + grip_cy + eps, bh/2 - ph/2 + 2*eps]);
        // ... and forward under the camera's USB-C socket: its plug drops through the floor into the grip
        if (cam_plug_on) translate([cam_usb_x - cam_plug[0]/2, cam_plug_y0 - eps, head_bot - eps])
            cube([cam_plug[0], cam_plug_y1 - cam_plug_y0 + eps, bh/2 - ph/2 + 2*eps]);
        // grip screws: M3 x 12 dropped in from the opening, counterbored
        for (s = grip_screws_used) {
            translate([s[0], s[1], head_bot - eps]) cylinder(d=m3_clear, h=bh/2 - ph/2 + 2*eps);
            translate([s[0], s[1], -ph/2 - 3]) cylinder(d=m3_head_d, h=3 + eps);
        }
        // heat-set inserts: faceplate (front) and back cover (back)
        for (p = face_screws) translate([p[0], -ins_depth, p[1]]) ycyl(ins_d, ins_depth + eps);
        for (p = cover_screws) translate([p[0], -head_d - eps, p[1]]) ycyl(ins_d, ins_depth + eps);
        // alignment pin holes: faceplate pins (front), back cover pins (back, mirrored in z)
        for (i = [0:1]) {
            translate([pin_pos[i][0], 0, pin_pos[i][1]]) rotate([90, 0, 0]) pin_hole(pin_d, pin_h, i*0.8);
            translate([pin_pos[i][0], -head_d, pin_pos[i][1]]) rotate([-90, 0, 0]) pin_hole(pin_d, pin_h, i*0.8);
        }
        // yoke cross screws: M3 x 10 from each side into the grip's ledge
        for (sx=[-1,1], y = yoke_screw_y) translate([0, y, head_bot - yoke_screw_z]) scale([sx, 1, 1]) {
            xcyl(m3_clear, yoke_reach + 1);
            // lasers = 4, wide: on the right the low laser's block stands in the way, so the screwdriver tunnel runs on through it
            translate([grip_x/2 + yoke_fit + yoke_cb_floor, 0, 0]) xcyl(m3_head_d, (lasers == 4 && !compact4 && sx == 1) ? yoke_reach + lblk_l : yoke_reach);
        }
    }
}

// ======================= LED PATTERN PROJECTOR =========================
// Stack along the (tilted) optical axis, front to back:
//   M12 lens | M12 lens holder (in the front cavity) | mask film + diffuser film |
//   cartridge (clamps the films, carries the LED star) | 25 x 25 mm heatsink (vents out the back)
module led_cuts() led_frame() {
    translate([0, -led_front_t - 1, 0]) ycyl(led_lens_hole, led_front_t + 12);                  // lens opening
    translate([-led_cav[0]/2, -led_ledge, -led_cav[1]/2]) cube([led_cav[0], led_ledge - led_front_t, led_cav[1]]); // holder cavity
    translate([-led_bay/2, -led_ledge - 60, -led_bay/2]) cube([led_bay, 60 + eps, led_bay]);    // cartridge bay
    for (p = cart_screw_pos)                                                                     // M2 pilots in the ledge
        translate([p[0], -led_ledge - eps, p[1]]) ycyl(1.7, 5);
}

// Cartridge, modelled flat: z = 0 is its front face (against the lens holder), print it that way.
module led_cartridge() {
    s = led_bay - 0.6;
    difference() {
        translate([-s/2, -s/2, 0]) cube([s, s, cart_t]);
        translate([-5.2, -5.2, -eps]) cube([10.4, 10.4, 0.3 + eps]);                             // film locating recess
        translate([-mask_win[0]/2, -mask_win[1]/2, -eps])
            cube([mask_win[0], mask_win[1], cart_plate_t + 2*eps]);                              // light window
        translate([0, 0, cart_plate_t]) cylinder(d=14, h=cart_gap + eps);                        // LED dome clearance
        translate([0, 0, cart_plate_t + cart_gap]) cylinder(d=star_d, h=star_t + eps);           // LED star pocket
        for (p = holder_hole_pos) translate([p[0], p[1], -eps]) {                                // M2 (or M1.6) x 6 into the holder
            cylinder(d=holder_screw, h=cart_t + 2*eps);
            translate([0, 0, cart_plate_t + 0.6]) cylinder(d=3.4, h=cart_t);
        }
        for (p = cart_screw_pos) translate([p[0], p[1], -eps]) {                                 // M2 x 8 into the ledge
            cylinder(d=2.4, h=cart_t + 2*eps);
            translate([0, 0, cart_plate_t + 1.0]) cylinder(d=4.2, h=cart_t);
        }
        translate([-2, s/2 - 4, cart_plate_t + cart_gap]) cube([4, 5, star_t + eps]);            // LED lead notch
        translate([0, 0, cart_plate_t]) linear_extrude(cart_gap + eps)                           // recess for the solder pads
            polygon(concat([[0, 0]], [for (a = [pad_relief_ang[0] : 5 : pad_relief_ang[1]]) pad_relief_r * [cos(a), sin(a)]]));
        translate([-2, 6, cart_plate_t]) cube([4, s/2 - 6 + 1, cart_gap + eps]);                 // wire channel under the notch
    }
}

// Laser speckle cartridge (an experiment, 2026-12-15): goes in the LED cartridge's place, same four M2 x 8
// screws into the ledge. It carries the 12 mm dot laser behind a diffuser (Scotch Magic tape, or the white
// diffusion film) that sits on the front face, over the window. A laser spot on a diffuser makes a random
// speckle pattern; its grain is set by the spot's size on the diffuser, so the laser slides in its bore
// (front 2.7 to about 14 mm behind the film) and an M2 screw pinches it where the grain looks right.
// Take the lens out of the M12 holder; the empty holder can stay and clamp the film.
lc_plate_t  = 3.0;
lc_window   = 8;      // round window behind the film (smaller than the laser, so it is also the laser's stop)
lc_boss_d   = 15.6;   // clears the holder screws' heads (inline holes at +-10 mm)
lc_boss_h   = 22;
lc_screw_z  = 11;     // pinch screw height above the plate's back face
module laser_cartridge() {
    s = led_bay - 0.6;
    difference() {
        union() {
            translate([-s/2, -s/2, 0]) cube([s, s, lc_plate_t]);
            translate([0, 0, lc_plate_t - eps]) cylinder(d=lc_boss_d, h=lc_boss_h + eps);
            translate([-3.5, 0, lc_plate_t - eps]) cube([7, lc_boss_d/2 + 3, lc_screw_z + 4]);  // pad for the pinch screw
        }
        translate([-5.2, -5.2, -eps]) cube([10.4, 10.4, 0.3 + eps]);                               // film locating recess
        translate([0, 0, -eps]) cylinder(d=lc_window, h=lc_plate_t + 2*eps);                         // window
        translate([0, 0, lc_plate_t]) cylinder(d=laser_d + laser_clear, h=lc_boss_h + 1);           // laser bore
        translate([0, 0, lc_plate_t + lc_screw_z]) rotate([-90, 0, 0]) cylinder(d=setscrew_pilot, h=lc_boss_d/2 + 4); // M2 pinch
        for (p = holder_hole_pos) translate([p[0], p[1], -eps])                                     // M2 x 6 into the (empty) lens holder
            cylinder(d=holder_screw, h=lc_plate_t + 2*eps);
        for (p = cart_screw_pos) translate([p[0], p[1], -eps])                                      // M2 x 8 into the ledge (5 mm of it)
            cylinder(d=2.4, h=lc_plate_t + 2*eps);
    }
}

// Laser nose (the same experiment, an easier fit): a sleeve that pushes into the LED projector's 17 mm
// lens hole from the front and holds the 12 mm dot laser on the projector's axis. Take out the LED
// cartridge and the M12 holder first; the laser's back and its wires reach into the bay behind. The collar
// stands in front of the head, so the diffuser (tape over the front window) can be changed and the laser
// slid (its front 1.5 to about 12 mm behind the diffuser) and pinched with an M2 screw without opening
// anything. Modelled with its front face on z = 0, which is how it prints.
ln_in      = led_front_t + 3;    // length inside the lens hole
ln_in_d    = led_lens_hole - 0.4; // push fit; wrap a turn of tape round it if it is loose
ln_collar  = 18;                 // length in front of the head
ln_collar_d = 22;
ln_front_t = 1.5;
ln_screw_z = 13;                 // pinch screw, from the front face
module laser_nose() {
    difference() {
        union() {
            cylinder(d=ln_collar_d, h=ln_collar);
            translate([0, 0, ln_collar - eps]) cylinder(d=ln_in_d, h=ln_in + eps);
            translate([0, 0, ln_collar + ln_in - 0.8]) cylinder(d1=ln_in_d, d2=ln_in_d - 1.2, h=0.8);  // lead-in
        }
        translate([0, 0, -eps]) cylinder(d=lc_window, h=ln_front_t + 2*eps);                      // window (and the laser's stop)
        translate([0, 0, -eps]) cylinder(d=14, h=0.3 + eps);                                       // recess for a film disc
        translate([0, 0, ln_front_t]) cylinder(d=laser_d + laser_clear, h=ln_collar + ln_in);      // laser bore
        translate([0, 0, ln_screw_z]) rotate([-90, 0, 0]) cylinder(d=setscrew_pilot, h=ln_collar_d); // M2 pinch
    }
}

// ============================= FACEPLATE ===============================
// Modelled flat: z = 0 is the front (bed side), local XY = world XZ.
module faceplate() {
    difference() {
        union() {
            plate(bw, bh, fp_t);
            for (h = st_holes) translate([0, 0, fp_t - eps]) linear_extrude(st_standoff_h + eps) hull() // posts, stretched outward
                for (e = [0, st_post_ext]) translate([h[0] + sign(h[0])*e, h[1]]) circle(d=st_standoff_d);
            for (p = pin_pos) translate([p[0], p[1], fp_t - eps]) pin(pin_d, pin_h);   // into the head's front
        }
        for (sx=[-1,1]) translate([sx*st_base/2, 0, -eps])               // lens openings, 45 deg flare
            if (led_rings) cylinder(d1=st_lens_hole + 1.2, d2=st_lens_hole, h=0.6 + eps);  // (LED rings: a small chamfer only)
            else cylinder(d1=st_lens_hole + 2*fp_t, d2=st_lens_hole, h=fp_t + 2*eps);
        if (led_rings) for (sx=[-1,1]) {
            translate([sx*st_base/2, 0, -eps]) cylinder(d=st_lens_hole, h=fp_t + 2*eps);
            led_ring_holes(sx*st_base/2, sx, fp_t);
        }
        for (h = st_holes) hull() for (e = (h[0] > 0 ? st_slot : [0, 0])) translate([h[0] + e, h[1], fp_t + 1])
            cylinder(d=st_pilot_d, h=st_standoff_h);
        for (h = st_holes)                                               // notch for the lens holder's base
            translate([h[0] - sign(h[0])*(st_base_gap - st_base_clear + 2), h[1], fp_t + st_standoff_h - (st_base_h + 0.5)/2 + eps])
                cube([4, st_standoff_d + 2, st_base_h + 0.5], center=true);
        for (p = face_screws) translate([p[0], p[1], -eps]) screw_seat(fp_t);
    }
}

// ============================ BACK COVER ===============================
// Modelled flat: z = 0 is the outside (bed side). Local x = world x,
// local y = -world z (the part is flipped when installed).
module back_cover() {
    difference() {
        union() {
            plate(bw, bh, cover_t);
            for (sx=[-1,1], sy=[-1,1])
                translate([imu_pos[0] + sx*imu_holes[0]/2, -imu_pos[1] + sy*imu_holes[1]/2, cover_t - eps])
                    cylinder(d=5, h=imu_standoff_h + eps);
            for (p = pin_pos) translate([p[0], -p[1], cover_t - eps]) pin(pin_d, pin_h);   // into the head's back
        }
        // name, sunk into the outside (flipped here, like the part itself, so it reads from behind the scanner)
        translate([0, -14, -eps]) mirror([0, 1, 0]) linear_extrude(0.6)
            text(logo, size=5.5, font="Liberation Sans:style=Bold", halign="center", valign="center", spacing=1.05);
        for (p = cover_screws) translate([p[0], -p[1], -eps]) screw_seat(cover_t, plain=true);
        translate([toggle_pos[0], -toggle_pos[1], -eps]) cylinder(d=toggle_d, h=cover_t + 2*eps);
        for (sx=[-1,1], sy=[-1,1])
            translate([imu_pos[0] + sx*imu_holes[0]/2, -imu_pos[1] + sy*imu_holes[1]/2, cover_t + 1])
                cylinder(d=2.1, h=imu_standoff_h);     // M2.5 self-tapping
    }
}

// =============================== GRIP ==================================
// The grip is lofted through sections along its length (local frame, z along the grip). Its width
// (X) stays constant, so each half still prints flat on its outer face; the shape is in the side
// view: straight at the top (yoke, button), a relief for the fingers under the button, a swell
// for the palm, and a hook at the bottom that keeps the hand from sliding off.
grip_st = [  // [z, front y, rear y]
    [  25,   grip_y/2, -grip_y/2], [ -16,   grip_y/2, -grip_y/2], [ -40,   grip_y/2, -18.5],
    [ -52,   16,       -20],       [ -68,   16.3,     -21],       [ -88,   16.5,     -20],
    [-104,   17.5,     -18],       [-113,   20,       -17.5],     [-117.5, 19.5,     -17],
    [-grip_len, 17,    -14.5]];
// one thin section: flat front for the button, rounder at the palm
module grip_slice(s, inset) translate([0, 0, s[0]]) linear_extrude(0.01) hull() for (sx=[-1,1]) {
    translate([sx*(grip_x/2 - grip_r), s[1] - grip_r]) circle(r=grip_r - inset);
    translate([sx*(grip_x/2 - grip_r_back), s[2] + grip_r_back]) circle(r=grip_r_back - inset);
}
module grip_loft(inset=0) for (i=[0:len(grip_st)-2])
    hull() { grip_slice(grip_st[i], inset); grip_slice(grip_st[i+1], inset); }
module grip_outer_l() difference() {
    grip_loft();
    difference() {                                                                  // grip rings
        for (i=[0:grip_ring_n-1]) translate([-50, -50, -grip_len + 14 + i*grip_ring_pitch]) cube([100, 100, grip_ring_w]);
        grip_loft(grip_ring_d);
    }
}
module grip_inner_l() intersection() {
    grip_loft(grip_wall);
    translate([-50, -50, -grip_len + grip_wall]) cube([100, 100, grip_len + 40]);
}
module below_head() translate([-100, -150, head_bot - 300]) cube([200, 300, 300]);
module boss_pos() for (sy=[-1,1])
    translate([0, sy*(grip_y/2 - grip_wall - 3), -grip_len + grip_wall + boss_d/2 - 0.5]) children(); // sunk 0.5 mm into the floor (avoids a tangent, non-manifold contact)
module pico_pos() for (sy=[-1,1], sz=[-1,1])
    translate([0, sy*5.7, pico_cz + sz*23.5]) children();

module grip_full() {
    difference() {
        union() {
            difference() {
                intersection() { grip_frame() grip_outer_l(); below_head(); }
                intersection() {                               // hollow stops below the top ledge
                    grip_frame() grip_inner_l();
                    translate([-100, -150, head_bot - ledge_t - 300]) cube([200, 300, 300]);
                }
            }
            grip_frame() {
                intersection() {                               // bosses stay inside the rounded shell
                    boss_pos() xcyl(boss_d, grip_x - grip_wall, center=true);
                    grip_outer_l();
                }
                pico_pos() translate([grip_x/2 - grip_wall - pico_standoff_h, 0, 0])
                    xcyl(5, pico_standoff_h + 0.5);
            }
        }
        translate([-cable_slot[0]/2, grip_cy - cable_slot[1]/2, head_bot - ledge_t - 1])
            cube([cable_slot[0], cable_slot[1], ledge_t + 2]);
        if (cam_plug_on) intersection() {                      // the camera's plug comes down in front of the slot
            translate([cam_usb_x - cam_plug[0]/2, cam_plug_y0 - eps, head_bot - ledge_t - 1])
                cube([cam_plug[0], cam_plug_y1 - cam_plug_y0 + eps, ledge_t + 2]);
            grip_frame() grip_loft(grip_wall);                 // the leaning front wall keeps its thickness
        }
        for (s = grip_screws_used)
            translate([s[0], s[1], head_bot - ins_depth]) cylinder(d=ins_d, h=ins_depth + eps);
        for (sx=[-1,1], y = yoke_screw_y)                      // inserts for the yoke's cross screws
            translate([sx*(grip_x/2 - ins_depth + 0.3), y, head_bot - yoke_screw_z]) scale([sx, 1, 1]) xcyl(ins_d, ins_depth);
        grip_frame() {
            translate([-cable_slot[0]/2, -cable_slot[1]/2, -grip_len - 1])
                cube([cable_slot[0], cable_slot[1], grip_wall + 2]);
            translate([0, grip_y/2 - grip_wall - 1, button_z]) ycyl(button_d, grip_wall + 2);
            pico_pos() translate([grip_x/2 - grip_wall - pico_standoff_h - 1, 0, 0])
                xcyl(1.8, pico_standoff_h);
        }
    }
}

module grip_left() {
    difference() {
        intersection() { grip_full(); translate([-100, -150, -400]) cube([100, 300, 500]); }
        grip_frame() boss_pos() translate([-ins_depth, 0, 0]) xcyl(ins_d, ins_depth + eps);
        for (p = gpin_pos) translate([0, p[0], head_bot + p[1]])                 // holes for the right half's pins
            rotate([0, -90, 0]) hull() for (s=[-1,1]) translate([0, 0, -eps]) cylinder(d=gpin_d + pin_fit, h=gpin_h + 0.6);
    }
}

module grip_right() {
    difference() {
        intersection() { grip_full(); translate([0, -150, -400]) cube([100, 300, 500]); }
        grip_frame() boss_pos() {
            translate([-eps, 0, 0]) xcyl(m3_clear, grip_x);
            translate([grip_x/2 - m3_head_h, 0, 0]) xcyl(m3_head_d, m3_head_h + 1);
        }
    }
    for (p = gpin_pos) translate([eps, p[0], head_bot + p[1]]) rotate([0, -90, 0]) pin(gpin_d, gpin_h);  // into the left half
}

// ============================= DUMMIES =================================
module dummy_stereo() {
    yb = -st_standoff_h;
    color("darkgreen") translate([-st_board[0]/2, yb - st_board_t, -st_board[1]/2])
        cube([st_board[0], st_board_t, st_board[1]]);
    for (sx=[-1,1]) translate([sx*st_base/2, 0, 0])
        color("black") translate([0, yb, 0]) ycyl(st_lens_d, st_lens_len);
}
// a USB-C plug in the camera's socket: its hard body, then the strain relief and the first of the cable
module dummy_cam_plug() {
    y = -st_standoff_h + cam_usb_h;
    z = -st_board[1]/2 - 1;                                   // the socket's mouth, about 1 mm below the board's edge
    color("dimgray") translate([cam_usb_x - 6.25, y - 3.25, z - cam_plug_len]) cube([12.5, 6.5, cam_plug_len]);
    color("gray") translate([cam_usb_x, y, z - cam_plug_len - 10]) cylinder(d=5, h=10 + eps);
}
module dummy_laser(c="silver") {
    color(c) translate([0, -laser_len/2, 0]) ycyl(laser_d, laser_len);
}
module fan(vertical, a=undef, wd=work_dist) {
    L = (wd + head_d/2) / cos(is_undef(a) ? (vertical ? a_v : a_h) : a) + 40;
    w = 2 * L * tan(30);
    color([1, 0, 0, 0.18]) hull() {
        translate([0, laser_len/2, 0]) cube(0.4, center=true);
        translate([0, laser_len/2 + L, 0]) cube(vertical ? [0.4, 0.4, w] : [w, 0.4, 0.4], center=true);
    }
}
module dot_cone() {
    L = work_dist + head_d/2;
    color([1, 0.3, 0.3, 0.10]) hull() {
        translate([0, head_d/2, 0]) cube(0.4, center=true);
        translate([0, L, 0]) cube([2*L*tan(40), 0.4, 2*L*tan(32)], center=true);
    }
}
module dummy_pico() {
    color("green") grip_frame()
        translate([grip_x/2 - grip_wall - pico_standoff_h - 1, -10.5, pico_cz - 25.5]) cube([1, 21, 51]);
}

module assembly() {
    color("#3b4048") head();
    color("#17181b") translate([0, fp_t, 0]) rotate([90,0,0]) faceplate();
    color("#17181b") translate([0, -head_d - cover_t, 0]) rotate([-90,0,0]) back_cover();
    color("#e8762c") grip_left();
    color("#e8762c") grip_right();
    dummy_stereo();
    if (led_rings) for (sx=[-1,1], a = led_ring_ang)                     // the LEDs' domes, in front of the faceplate
        color("white") translate([sx*(st_base/2 + led_ring_r*cos(a)), fp_t, led_ring_r*sin(a)]) ycyl(3, 1.2);
    if (cam_plug_on) dummy_cam_plug();
    laser_v_frame() { dummy_laser(); if (show_fans) fan(true); }
    laser_h_frame() { dummy_laser(); if (show_fans) fan(false); }
    if (lasers == 4) {
        laser_v2_frame() { dummy_laser(); if (show_fans) fan(true, a_v2, work_dist_v2); }
        laser_h2_frame() { dummy_laser(); if (show_fans) fan(false, a_h2, work_dist); }
    }
    if (projector == "laser")
        proj_frame() { translate([0, -0.5 - doe_lip - doe_recess, 0]) dummy_laser("gold"); if (show_fans) dot_cone(); }
    if (projector == "led") led_frame() {
        color("#4a6fa5") translate([0, -led_ledge, 0]) rotate([90, 0, 0]) led_cartridge();
        color("dimgray") translate([-holder_fp[0]/2, -led_ledge, -holder_fp[1]/2]) cube([holder_fp[0], holder_h, holder_fp[1]]);
        color("black") translate([0, -led_ledge + holder_h - 5, 0]) ycyl(14, 18);
        color("white") translate([0, -led_ledge - cart_plate_t - cart_gap - star_t, 0]) ycyl(20, star_t);
        color("gray") translate([-heatsink[0]/2, -led_ledge - cart_t - heatsink[2], -heatsink[1]/2])
            cube([heatsink[0], heatsink[2], heatsink[1]]);
        if (show_fans) {
            L = work_dist + fp_t;
            color([1, 0.4, 0.3, 0.12]) hull() {
                translate([0, 12, 0]) cube(0.4, center=true);
                translate([0, L, 0]) cube([2*L*tan(37.9), 0.4, 2*L*tan(30.3)], center=true); // 3.6 mm lens, 5.6 x 4.2 mm mask
            }
        }
    }
    dummy_pico();
    color("black") grip_frame() translate([0, grip_y/2, button_z]) ycyl(11, 4);
    color("silver") translate([toggle_pos[0], -head_d - cover_t, toggle_pos[1]]) rotate([90,0,0]) cylinder(d=3, h=10);
    color("purple") translate([imu_pos[0] - 12.7, -head_d + imu_standoff_h, imu_pos[1] - 8.9]) cube([25.4, 1.6, 17.8]);
    if (show_fans) color("yellow") translate([0, work_dist + fp_t, 0]) sphere(d=6);
}

// ============================ DISPATCH =================================
if (part == "assembly")   assembly();
if (part == "head")       rotate([-90,0,0]) head();                                   // front face on bed
if (part == "faceplate")  faceplate();
if (part == "back_cover") back_cover();
if (part == "led_cartridge") led_cartridge();                                         // front face on bed
if (part == "laser_cartridge") laser_cartridge();                                     // front face on bed
if (part == "laser_nose") laser_nose();                                               // front face on bed
if (part == "grip_left")  translate([0,0,grip_x/2]) rotate([0,-90,0]) grip_left();   // outer face on bed
if (part == "grip_right") translate([0,0,grip_x/2]) rotate([0, 90,0]) grip_right();  // outer face on bed
