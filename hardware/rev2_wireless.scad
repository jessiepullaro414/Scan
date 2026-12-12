// =====================================================================
//  OpenHandScan rev2, wireless: a pack that bolts onto the back of the rev2 brick
//  (rev2_head.scad). Units: mm. License: MIT (see LICENSE)
//
//  A first model to look at, like the brick: nothing in it is built or measured.
//
//  Owner's choices (2026-12-12): a bolt-on back pack, so the brick scans wired as it is or wireless
//  with the pack; a Raspberry Pi 5 or a Jetson Orin Nano; swappable 18650 cells.
//
//  Back view (world X right, Z up; the brick is behind this, toward +Y):
//
//     +---------------------------------------------------------------------------+
//     | [sw] |  2 x 18650 (2S), buck above, BMS below  |   Raspberry Pi 5   | plugs |   about 203 x 64 x 32 mm
//     +---------------------------------------------------------------------------+
//            ^ battery door in the back cover               ^ vents over its cooler
//
//  Why a Pi 5, not the Jetson: two USB 3 ports for the cameras, Wi-Fi, about 5-8 W, and a board
//  (85 x 56 mm) that stands up in a pack 64 mm tall and 32 mm deep. The Orin Nano developer kit is
//  100 x 79 mm with a taller cooler: standing up, the pack would be about 100 mm tall; lying flat,
//  about 85 mm deep. It only makes sense if scanning itself has to run in the scanner.
//
//  What the pack does (SOFTWARE NOT WRITTEN): two cameras at full rate are about 1 Gbit/s, more than
//  Wi-Fi carries. The Pi has to cut that down before sending: extract the laser lines in the pack
//  and send only their points, or compress the frames. Either is new work in the engine
//  (ohs/vision, the capture side) and a Wi-Fi link in the app; nothing for it exists yet.
//
//  Inside, from the brick back (the pack's front wall):
//    * a 6 mm channel along the whole front wall, for the left camera's cable and the Pico's wires;
//    * the Pi standing on 6 mm posts over the channel, its USB ports toward +x, where both cameras'
//      cables plug in (use right-angle USB-A plugs if straight ones are too long for r2w_plug_x);
//    * two 18650 cells (2S, about 25 Wh: roughly 1.5-2 hours) lying along X in saddles, a 5 V 5 A
//      buck (Pololu D36V50F5 size) above them feeding the Pi's GPIO 5 V pins and the brick, a 2S
//      protection board below. Cells come out through a door in the back cover, held by a hook and
//      a snap; charge them outside the scanner;
//    * a slide switch in the left end.
//  Cables: each camera's cable leaves its end cover's floor (as in the wired brick), runs back under
//  the brick and into a notch at the pack's front-bottom edge. The Pico talks to the Pi over UART
//  (GPIO), its wires coming the same way from the bottom cover's slot.
//
//  The pack is held by four M3 screws through its front wall into inserts in the centre block's back
//  face (r2_pack_screw). The two at +x are behind the Pi: put them in before the Pi.
//
//  Parts (print orientation in the dispatch at the end):
//    openscad -D part=\"r2w_tray\" -o rev2w_tray.stl rev2_wireless.scad   front wall on the bed
//    openscad -D part=\"r2w_back\" -o rev2w_back.stl rev2_wireless.scad   outside on the bed
//    openscad -D part=\"r2w_door\" -o rev2w_door.stl rev2_wireless.scad   outside on the bed
//  Bought: Raspberry Pi 5 + Active Cooler; two protected 18650 cells and four 18650 contacts; a 2S
//  protection board; a 5 V 5 A buck; a slide switch; two camera cables (USB-C to USB-A, about 25 cm).
// =====================================================================

include <rev2_head.scad>
part = "r2w_assembly"; // [r2w_assembly, r2w_inside, r2w_tray, r2w_back, r2w_door]
// (the brick's dispatch draws nothing: the last value of "part" holds for the whole file)

/* [Pack] */
r2w_d     = 32;        // depth (Y), behind the brick's back face
r2w_h     = 64;        // height (Z): the Pi's 56 mm board stands inside
r2w_wall  = 2.5;
r2w_split = 10;        // the back cover's depth: it carries the whole rounded back
r2w_chan  = 6;         // cable channel along the front wall

/* [Raspberry Pi 5] */
r2w_pi    = [85, 56];  // board, X and Z
r2w_pi_x0 = -14;       // its end opposite the USB ports (world X); the ports face +x
r2w_pi_hx = [3.5, 61.5];   // M2.5 holes from that end ...
r2w_pi_hz = [3.5, 52.5];   // ... and from its bottom edge
r2w_pi_h  = 18;        // board + Active Cooler, from the board's front face (MEASURE with your cooler)
r2w_plug_x = 99 - (r2w_pi_x0 + 85);   // room for the camera plugs beyond the ports (derived below as well)

/* [Battery] */
r2w_cell   = [18.6, 65.5];   // 18650: diameter, length (protected cells are longer: check)
r2w_bat_x  = [-90, -18];     // the battery bay, X (cells + contacts)
r2w_cell_z = 9.8;            // the two cells at z = +- this
r2w_door   = [-89, -19, 19]; // the door's opening in the back cover: x from, x to, z half height

/* [Cable notches, X] */
r2w_notch_x = [-r2_base/2, -25, r2_base/2];   // the two cameras' cables and the Pico's wires

// ------------------------------- derived -------------------------------
r2w_yf = r2_back;               // the pack's front face (against the brick)
r2w_yb = r2_back - r2w_d;       // its back face
r2w_ys = r2w_yb + r2w_split;    // where the back cover meets the tray
r2w_yc = r2w_yf - r2w_wall - r2w_chan;          // the channel's back: the Pi's board and the cells start here
r2w_cell_y = r2w_yc - r2w_cell[0]/2 - 0.3;      // the cells' axis
r2w_ix = r2_w/2 - r2w_wall;     // inside, X half width
r2w_iz = r2w_h/2 - r2w_wall;    // inside, Z half height

assert(r2w_pi[1] < 2*r2w_iz - 1, "the Pi does not stand up in the pack (r2w_h)");
assert(r2w_yc - 1.6 - r2w_pi_h > r2w_yb + r2w_wall + 0.5, "the Pi's cooler reaches the back cover (r2w_d)");
assert(r2w_cell_y - r2w_cell[0]/2 > r2w_yb + r2w_wall, "the cells reach the back cover (r2w_d)");
assert(r2w_pi_x0 > r2w_bat_x[1] + 2, "the Pi is in the battery bay");
assert(r2_w/2 - r2w_wall - (r2w_pi_x0 + r2w_pi[0]) > 25, "no room for the camera plugs beyond the Pi's ports");
assert(r2w_bat_x[1] - r2w_bat_x[0] > r2w_cell[1] + 5, "battery bay shorter than a cell + contacts");
echo(str("rev2 wireless pack: ", r2_w, " x ", r2w_h, " x ", r2w_d, " mm; with the brick ", r2_w, " x ", r2w_h, " x ",
         r2_front - r2w_yb, " mm; plug room beyond the Pi's ports ", r2_w/2 - r2w_wall - (r2w_pi_x0 + r2w_pi[0]), " mm"));

// ------------------------------- helpers -------------------------------
// the pack's outside, like the brick's: front edges r2_r_front, back edges r2_r_back; d > 0 = inset
module r2w_hull(d=0) hull() for (sx=[-1,1], sz=[-1,1], f=[0,1]) {
    r = f == 1 ? r2_r_front : r2_r_back;
    translate([sx*(r2_w/2 - r), f == 1 ? r2w_yf - r : r2w_yb + r, sz*(r2w_h/2 - r)]) sphere(r=max(r - d, 0.05), $fn=36);
}
module r2w_slab(y0, y1) translate([-200, y0, -100]) cube([400, y1 - y0, 200]);
function r2w_pi_holes() = [for (hx = r2w_pi_hx, hz = r2w_pi_hz) [r2w_pi_x0 + hx, -r2w_pi[1]/2 + hz]];
r2w_boss = [for (sx=[-1,1], sz=[-1,1]) [sx*(r2w_ix - 4), sz*(r2w_iz - 4)]];   // the back cover's four screws

// ============================== TRAY ===================================
// Front wall, sides, top and bottom; open at the back (r2w_ys), where the back cover goes on.
module r2w_tray() {
    difference() {
        union() {
            difference() {
                intersection() { r2w_hull(); r2w_slab(r2w_ys, r2w_yf + 1); }
                intersection() { r2w_hull(r2w_wall); r2w_slab(r2w_ys - 1, r2w_yf - r2w_wall); }
            }
            intersection() {
                r2w_hull(1);
                union() {
                    // corner bosses for the back cover's screws
                    for (b = r2w_boss) translate([b[0] - 4, r2w_ys, b[1] - 4]) cube([8, r2w_yf - r2w_ys - 1, 8]);
                    // the Pi's posts, over the channel
                    for (p = r2w_pi_holes()) translate([p[0], r2w_yc, p[1]]) ycyl(6, r2w_chan + r2w_wall/2);
                    // battery: two end plates (the contacts go on them) and a saddle between, over the channel
                    for (x = [r2w_bat_x[0] - 2, r2w_bat_x[1]]) translate([x, r2w_cell_y - 6, -20]) cube([2, r2w_yf - r2w_wall/2 - (r2w_cell_y - 6), 40]);
                    difference() {
                        translate([(r2w_bat_x[0] + r2w_bat_x[1])/2 - 1.5, r2w_cell_y, -20]) cube([3, r2w_yf - r2w_wall/2 - r2w_cell_y, 40]);
                        for (sz=[-1,1]) translate([0, r2w_cell_y, sz*r2w_cell_z]) xcyl(r2w_cell[0] + 0.6, 400, center=true);
                    }
                }
            }
        }
        // the cells (clear of everything printed)
        for (sz=[-1,1]) translate([r2w_bat_x[0], r2w_cell_y, sz*r2w_cell_z]) xcyl(r2w_cell[0] + 0.6, r2w_bat_x[1] - r2w_bat_x[0]);
        // the contacts' tabs through the end plates
        for (x = [r2w_bat_x[0] - 2, r2w_bat_x[1]], sz=[-1,1]) translate([x - 1, r2w_cell_y - 3, sz*r2w_cell_z - 4]) cube([4, 6, 8]);
        // the Pi's pilots (M2.5 self-tapping)
        for (p = r2w_pi_holes()) translate([p[0], r2w_yc - eps, p[1]]) ycyl(2.1, r2w_chan);
        // the back cover's inserts
        for (b = r2w_boss) translate([b[0], r2w_ys - eps, b[1]]) ycyl(ins_d, ins_depth + eps);
        // four screws into the brick, heads countersunk in the channel
        for (sx=[-1,1], sz=[-1,1]) translate([sx*r2_pack_screw[0], r2w_yf - r2w_wall - eps, sz*r2_pack_screw[1]]) rotate([-90, 0, 0]) screw_seat(r2w_wall);
        // cable notches in the front-bottom edge, into the channel
        for (x = r2w_notch_x) translate([x - 5, r2w_yc, -r2w_h/2 - 1]) cube([10, r2w_yf - r2w_yc + 1, r2w_wall + 5]);
        // slide switch in the left end (actuator slot and two M2 screws)
        translate([-r2_w/2 - 1, r2w_yf - 16, 0]) {
            translate([0, -5, -2.5]) cube([r2w_wall + 2, 10, 5]);
            for (s=[-1,1]) translate([0, s*7.5, 0]) xcyl(2.2, r2w_wall + 2);
        }
        // vents over the Pi, in the top and the bottom
        for (sz=[-1,1], i=[0:6]) translate([r2w_pi_x0 + 18 + i*8, r2w_ys + 3, sz > 0 ? r2w_h/2 - r2w_wall - 1 : -r2w_h/2 - 1])
            cube([3, r2w_yc - r2w_ys - 6, r2w_wall + 2]);
    }
}

// =========================== BACK COVER ================================
// World frame. A shallow tray: the rounded back, four screws into the tray's bosses, vents over the
// Pi's cooler, and the battery door's opening with a ledge for the door.
module r2w_back() {
    difference() {
        union() {
            difference() {
                intersection() { r2w_hull(); r2w_slab(r2w_yb - 1, r2w_ys); }
                intersection() { r2w_hull(r2w_wall); r2w_slab(r2w_yb + r2w_wall, r2w_ys + 1); }
            }
            intersection() {
                r2w_hull(1);
                for (b = r2w_boss) translate([b[0] - 4, r2w_yb + 1, b[1] - 4]) cube([8, r2w_ys - r2w_yb - 1, 8]);
            }
            // a frame inside the door's opening: the ledge the door lies on
            translate([r2w_door[0] - 2, r2w_yb + r2w_wall - eps, -r2w_door[2] - 2]) cube([r2w_door[1] - r2w_door[0] + 4, 1.5, 2*r2w_door[2] + 4]);
        }
        for (b = r2w_boss) translate([b[0], r2w_yb - eps, b[1]]) rotate([-90, 0, 0]) screw_seat(r2w_ys - r2w_yb + eps);
        // the door: its outline through the outer skin, a smaller hole through the ledge
        translate([r2w_door[0], r2w_yb - 1, -r2w_door[2]]) cube([r2w_door[1] - r2w_door[0], r2w_wall + 1 + eps, 2*r2w_door[2]]);
        translate([r2w_door[0] + 1.5, r2w_yb, -r2w_door[2] + 1.5]) cube([r2w_door[1] - r2w_door[0] - 3, r2w_wall + 3, 2*r2w_door[2] - 3]);
        // the door's hook slot (at +x) and the snap's catch (at -x) are the ledge's edges
        // vents over the Pi's cooler
        for (i = [0:7]) translate([r2w_pi_x0 + 12 + i*7, r2w_yb - 1, -18]) cube([3, r2w_wall + 2, 36]);
    }
}

// The battery door: lies in the back cover's opening on the ledge; a hook under the ledge at +x,
// a snap tongue at -x. Modelled flat, outside face on z = 0; local x = world x, local y = world z.
module r2w_door() {
    L = r2w_door[1] - r2w_door[0] - 0.4;
    W = 2*r2w_door[2] - 0.4;
    t = r2w_wall;
    x0 = r2w_door[0] + 0.2;
    difference() {
        union() {
            translate([x0, -W/2, 0]) cube([L, W, t]);
            translate([x0 + L - 3, -8, t - eps]) cube([1, 16, 1.5 + eps]);           // hook: through the ledge's hole ...
            translate([x0 + L - 3, -8, t + 1.5]) cube([3.5, 16, 1]);                 // ... and under the ledge
            translate([x0 + 1.5, -5, t - eps]) cube([1.2, 10, 3 + eps]);             // snap tongue (flexes)
            translate([x0 + 0.6, -5, t + 1.6]) cube([2.1, 10, 1]);                   // its catch, under the ledge
        }
        translate([x0 + L/2, 0, -eps]) linear_extrude(0.6) mirror([1, 0, 0])
            text("2 x 18650", size=5, font="Liberation Sans:style=Bold", halign="center", valign="center");
        translate([x0 + 3, -6, -eps]) cube([3, 12, 1.2]);                            // a grip for a fingernail
    }
}

// ============================== DUMMIES ================================
module r2w_dummies() {
    // Raspberry Pi 5 and its cooler; the USB ports at +x
    translate([r2w_pi_x0, r2w_yc - 1.6, -r2w_pi[1]/2]) color("#1f6f3f") cube([r2w_pi[0], 1.6, r2w_pi[1]]);
    translate([r2w_pi_x0 + 10, r2w_yc - 1.6 - r2w_pi_h + 1.6, -20]) color("silver") cube([40, r2w_pi_h - 1.6, 40]);
    translate([r2w_pi_x0 + r2w_pi[0] - 18, r2w_yc - 1.6 - 16, -r2w_pi[1]/2 + 2]) color("#a0a0a8") cube([21, 16, 52]);
    // cells, buck above, protection board below, switch
    for (sz=[-1,1]) translate([r2w_bat_x[0] + 2.5, r2w_cell_y, sz*r2w_cell_z]) color("#2f62b8") xcyl(r2w_cell[0], r2w_cell[1]);
    translate([-66, r2w_cell_y - 12, 21]) color("#3a6a9a") cube([25.4, 25.4, 6]);
    translate([-64, r2w_cell_y - 8, -27]) color("#3a6a3a") cube([40, 14, 4]);
    translate([-r2_w/2 - 2, r2w_yf - 16 - 2, -1.5]) color("silver") cube([4, 4, 3]);
}

module r2w_assembly(covers=true) {
    r2_assembly(covers=covers);
    color("#3b4048") r2w_tray();
    if (covers) { color("#3b4048") r2w_back(); color("#17181b") translate([0, r2w_yb, 0]) rotate([-90, 0, 0]) r2w_door(); }
    r2w_dummies();
}

// ============================ DISPATCH =================================
if (part == "r2w_assembly") r2w_assembly();
if (part == "r2w_inside")   r2w_assembly(covers=false);
if (part == "r2w_tray")     translate([0, 0, r2w_yf]) rotate([-90, 0, 0]) r2w_tray();    // front wall on the bed
if (part == "r2w_back")     translate([0, 0, -r2w_yb]) rotate([90, 0, 0]) r2w_back();    // outside on the bed
if (part == "r2w_door")     r2w_door();
