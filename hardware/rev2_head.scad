// =====================================================================
//  OpenHandScan rev2 head: a brick with two cameras on a carbon bar
//  (rev2 option B, software/docs/REV2_STUDY.md). Units: mm. License: MIT (see LICENSE)
//
//  A first model to look at and to print-test: nothing in it is built or measured.
//
//  Front view (world X right, Z up, Y toward the object); everything on the cameras' level:
//
//     +-----------+--------------------------------------+-----------+
//     | (o) cam L |  [laser /]     (proj)    [laser \]   | cam R (o) |   brick about 203 x 54 x 72 mm
//     +-----------+--------------------------------------+-----------+
//        end cover               centre block                end cover
//
//  No handle: the brick is held in both hands like a camera (owner, 2026-12-12), so its back edges
//  are well rounded and the scan switch is on top of the right end, under the thumb, in a shallow
//  dish (r2_button_side = -1 puts it on the left). Nothing sits behind the tube (owner: no bulkier
//  than it needs to be): the Pico and the IMU lie flat under the tube and the projector, behind a
//  bottom cover, and the laser kill switch is on top of the centre block, behind the projector.
//  The depth is set by the projector's stack (lens to the end of its 20 mm heatsink) in front of the
//  tube; a 10 mm heatsink would let r2_front come back 10 mm.
//
//  The two line lasers make an X, not rev1's "+": each sheet is turned 45 degrees about its own
//  axis, both cross the centre line at work_dist, so each line has about 53 mm of baseline to both
//  cameras (75 / sqrt 2), as the professional scanners' crossed lines do. A "+" in a brick this low
//  would leave the horizontal line only about 30 mm from the cameras (rev1: 80).
//  ENGINE WORK NEEDED (not done): software/ohs/vision/laser.py extracts a "vertical" line (one
//  point per image row) and a "horizontal" one (one per column), each within 45 deg of nominal
//  (max_slope = 1). Lines at +-45 deg sit exactly on that limit, so the extraction needs a new
//  family (or rotated images) before this head can scan. Calibration of the two planes
//  (ohs/calib/laser_planes.py) takes any plane; the simulator's laser layout is a setting.
//
//  What sets the scanner's geometry, and on what (the study, C1 and E2):
//    * the baseline is the carbon tube between the two pods (about 2 ppm over 10 K);
//    * each camera stands about 45 mm forward of the tube in printed ASA (along Y only);
//    * the lasers and the projector sit in the printed centre block, 32 mm and less from its middle;
//    * the end covers carry nothing optical: they hang on the centre block and clear the pods.
//  Each part is held on the tube by two set screws from below; once the calibration is good, a
//  drop of epoxy at each part keeps it there.
//
//  Cameras: e-con Systems See3CAM_20CUG (OV2311, 1600 x 1300, USB 3, M12 lens), the owner's choice
//  of 2026-12-12. Its board is 30 x 30 mm (maker's page); its mounting holes, its depth and where its
//  USB-C plug comes out are NOT known here: r2_cam_hole_sp, r2_cam_depth and r2_cam_usb are
//  placeholders. Measure the camera and set them before printing the pods, caps and covers.
//
//  The wireless version is this brick with a pack bolted onto its back: rev2_wireless.scad.
//
//  This file includes scanner.scad for its parts and settings (grip, LED cartridge, screws, pins).
//  Parts (print orientation in the dispatch at the end):
//    openscad -D part=\"r2_center\"      -o rev2_center.stl      rev2_head.scad   lasers, projector, IMU, kill switch
//    openscad -D part=\"r2_lid\"         -o rev2_lid.stl         rev2_head.scad   vented lid over the projector
//    openscad -D part=\"r2_cam_pod\"     -o rev2_cam_pod.stl     rev2_head.scad   print two
//    openscad -D part=\"r2_cam_cap\"     -o rev2_cam_cap.stl     rev2_head.scad   with the LED ring, print two
//    openscad -D part=\"r2_cover_right\" -o rev2_cover_right.stl rev2_head.scad   (and r2_cover_left)
//    openscad -D part=\"r2_bottom\"      -o rev2_bottom.stl      rev2_head.scad   the Pico's cover
//    openscad -D part=\"led_cartridge\"  -o led_cartridge.stl    rev2_head.scad   rev1's, unchanged
//  Bought: a pultruded carbon tube r2_tube_od / r2_tube_id x r2_tube_len; two cameras; 16 x 3 mm LEDs;
//  rev1's two 12 x 35 mm line lasers, LED projector, Pico, IMU and toggle switch; a 12 x 12 mm tactile
//  switch with a round cap; a down-angled micro-USB cable for the Pico.
// =====================================================================

include <scanner.scad>
part = "r2_assembly"; // [r2_assembly, r2_inside, r2_center, r2_lid, r2_bottom,r2_cam_pod, r2_cam_cap, r2_cover_right, r2_cover_left, led_cartridge]
// (scanner.scad's own parts and assembly are not drawn: the last value of "part" holds for the whole file)

/* [Bar] */
r2_base     = 150;   // camera axis to camera axis (the study, B1: 150 mm with 83 deg lenses needs no toe-in)
r2_tube_od  = 20;    // pultruded carbon tube, outside ...
r2_tube_id  = 18;    // ... and inside (only drawn)
r2_tube_len = 196;   // cut to r2_base + r2_pod: flush with the pods' outer faces
r2_tube_fit = 0.3;   // bore = tube + this

/* [Brick] */
r2_front = 56;       // front face (world Y); work_dist is measured from here. The projector's stack
                     // (lens to heatsink, 42 mm) must end in front of the tube, which sets this
r2_back  = -16;      // back face (tube axis at y = 0, z = 0): just behind the tube; nothing else is back here
r2_h     = 54;      // height, z from -r2_h/2 to r2_h/2
r2_wall  = 2.5;      // end covers' walls
// Held in both hands like a camera: palms on the two ends, thumbs on top toward the back. So the
// back edges and corners are well rounded; the front ones only a little, to keep the camera windows
// on a flat face.
r2_r_front = 3;      // radius of the front edges and corners
r2_r_back  = 10;     // radius of the back edges and corners
r2_gap   = 0.2;      // between an end cover and the centre block

/* [Camera: e-con See3CAM_20CUG -- placeholders, measure yours] */
r2_cam_board    = 30;        // board, square (maker's page)
r2_cam_depth    = 12;        // board front face -> back of the camera's parts (NOT known: measure)
r2_cam_hole_sp  = 25;        // M2 holes on a square of this side (NOT known: measure)
r2_cam_pilot    = 1.8;       // M2 self-tapping
r2_cam_post_d   = 5;
r2_cam_standoff = 8;         // cap's back face -> board front face
r2_cam_lens_d   = 14;        // lens + holder (drawn only)
r2_cam_lens_len = 16;        // lens front above the board's front face: 16 - 8 - 4 = 4 mm proud of the cap
r2_cam_lens_hole = 16;
r2_cam_usb      = [14, 9];   // window in the pod's floor for the USB-C plug, X and Y (NOT known: where yours comes out)

/* [Camera pod] */
r2_pod       = 46;   // outer X and Z
r2_pocket    = 32;   // opening for the camera, X and Z
r2_cap_t     = 4;
r2_cap_screw = 19.5; // the cap's four M3 screws: this far from the lens axis in X and Z
r2_ring_r    = 10.5; // LED ring radius
r2_ring_ang  = [for (a = [0:45:315]) a];   // eight LEDs
r2_pod_set_dx = 12;  // the pod's two set screws, from below, this far either side of its axis

/* [Centre block] */
r2_mid_w    = 84;    // its visible width; a tongue on each side carries an end cover
r2_tongue   = 4.3;   // how far the tongue reaches into the cover
r2_lx       = 32;    // each line laser this far from the middle (X), on the cameras' level
r2_laser_rot = 45;   // each laser's line, turned this far from vertical: left +, right -  (an X)
r2_bay_back = 12;    // the projector's bay ends here (world Y), in front of the tube
r2_mid_set_dx = 38;  // the block's two set screws, from below (outside the bottom cover)

/* [Electronics: under the tube and the projector, behind a bottom cover] */
// Below the tube (z < -10) and the projector's bay (z < -15) the centre block has a flat space
// about 8 mm tall: the Pico lies there on the bottom cover, the IMU hangs from the block's ceiling
// (so it is on the same rigid part as the tube and the cameras, not on the removable cover).
r2_eb       = [54, -3, 41];    // the space: width (X), and from / to (world Y)
r2_eb_top   = -16.5;           // its ceiling (world Z): 1.5 mm under the projector's bay
r2_bot_t    = 2;               // bottom cover thickness (it lies in a rebate, flush)
r2_bot      = [67, -5, 44];    // the cover: width, from / to (world Y)
r2_bot_screw = [30.5, -1, 40]; // its four screws: x (+-), and the two y
r2_pico     = [0, 8];          // Raspberry Pi Pico on the cover, its centre (x, y), 51 mm along X, USB end at -x:
                               // a down-angled micro-USB plug goes out through a slot in the cover
r2_pico_so  = 2;               // its standoffs (the parts on its top side stand 4.2 mm)
r2_imu      = [0, 30];         // IMU breakout (rev1's), its centre (x, y), hanging from the ceiling
r2_imu_so   = 4;               // its standoffs

/* [Switches] */
// Scan button: a 12 x 12 mm tactile switch with a round cap, sitting in a pocket in the top of the
// camera pod, above the tube; the cap comes up through the end cover into a shallow thumb dish.
r2_button_side = 1;            // 1 = right end (right thumb), -1 = left
r2_tact     = 12.4;            // pocket for the switch body, square
r2_tact_h   = 11;              // switch + cap, base to top of the cap (MEASURE yours)
r2_tact_cap = 12;              // the cap's diameter (MEASURE): the cover's hole is this + 0.8
r2_tact_y   = 0;               // world Y (the pod's top, above the tube)
r2_dish     = [24, 1.2];       // the thumb dish: diameter, depth
// Laser kill switch (rev1's MTS-102): on top of the centre block, behind the projector's lid, its
// body in a pocket above the tube. Not under the hands.
r2_toggle   = [24, -2];        // x, y
r2_tog_body = [9, 14, 11];     // pocket for its body: x, y, depth below the top wall

/* [Wireless pack (rev2_wireless.scad)] */
r2_pack_screw = [36, 11];      // four inserts in the centre block's back face (x, z) for the bolt-on pack

// ------------------------------- derived -------------------------------
r2_cap_back = r2_front - r2_cap_t;                        // the pod's front face
r2_board_y  = r2_cap_back - r2_cam_standoff;              // camera board's front face
r2_pocket_y = r2_board_y - r2_cam_depth - 0.5;            // back of the camera opening
r2_laser_y  = r2_front - laser_len/2;                     // the line lasers' centres (modules flush with the front)
r2_yaw      = atan(r2_lx / (work_dist + r2_front - r2_laser_y));   // each laser turned in to cross the centre line at work_dist
r2_ledge_y  = r2_front - led_ledge;                       // the projector cartridge's seat
r2_w        = r2_base + r2_pod + 2*(1 + r2_wall);         // brick width
r2_cov_x0   = r2_mid_w/2 + r2_gap;                        // an end cover's inner end
r2_tongue_x = r2_mid_w/2 + r2_tongue;
r2_cam_holes = [for (sx=[-1,1], sz=[-1,1]) [sx*r2_cam_hole_sp/2, sz*r2_cam_hole_sp/2]];
r2_cov_screw_y = [-4, 40];                                // cover screws, top and bottom, into the tongue
r2_pod_back = r2_back + r2_wall + r2_gap + 0.3;           // the pods' back face, inside the covers
r2_tact_floor = r2_h/2 - r2_dish[1] + 1 - r2_tact_h;      // the switch's base: its cap stands 1 mm above the dish

assert(r2_pod_back - (-r2_tube_od/2 - r2_tube_fit/2) < -2.5, "pods' back wall behind the tube too thin (r2_back)");
assert(r2_tact_floor > r2_tube_od/2 + r2_tube_fit/2 + 3, "scan switch too tall for the pod above the tube (r2_tact_h)");
assert(r2_eb_top < -led_bay/2 - 1.2, "electronics space reaches the projector's bay");
assert(r2_bot[0]/2 + 0.2 < r2_mid_set_dx - ins_d/2 - 1, "bottom cover covers the block's set screws");

assert(r2_pocket_y > r2_tube_od/2 + r2_tube_fit/2 + 1.5, "camera too deep: it reaches the tube (r2_cam_depth, r2_cam_standoff, r2_front)");
assert(r2_bay_back > r2_tube_od/2 + r2_tube_fit/2 + 1.5, "projector bay reaches the tube");
assert(r2_ledge_y - cart_t - heatsink[2] > r2_bay_back, "projector stack longer than its bay: move r2_front forward");
assert(r2_cam_hole_sp/2*sqrt(2) - r2_cam_post_d/2 > r2_cam_lens_hole/2 + 1, "camera posts in the lens opening");
assert(r2_base/2 - r2_pod/2 > r2_tongue_x + 2, "pods touch the centre block's tongue");
assert(r2_pod/2 + 1 < r2_h/2 - r2_wall, "pods do not fit inside the covers");
echo(str("rev2 brick: ", r2_w, " x ", r2_h, " x ", r2_front - r2_back, " mm (W x H x D); baseline ", r2_base,
         " mm; lasers ", 2*r2_lx, " mm apart, turned in ", r2_yaw, " deg, lines at +-", r2_laser_rot, " deg"));

// ------------------------------- helpers -------------------------------
// a box along Y from y0 to y1, x centred on 0, z from z0 to z1, its edges along Y rounded
module r2_box(w, z0, z1, y0, y1, r=corner_r)
    translate([0, y0, (z0 + z1)/2]) rotate([-90, 0, 0]) rrect(w, z1 - z0, r, y1 - y0);
// the brick's outside, every edge rounded (r2_r_front at the front, r2_r_back at the back); d > 0
// gives the same shape d smaller all round (its inside, for a wall d thick)
module r2_brick(d=0) hull() for (sx=[-1,1], sz=[-1,1], f=[0,1]) {
    r = f == 1 ? r2_r_front : r2_r_back;
    translate([sx*(r2_w/2 - r), f == 1 ? r2_front - r : r2_back + r, sz*(r2_h/2 - r)]) sphere(r=max(r - d, 0.05), $fn=36);
}
// the tube's bore through a part of width w, and two set screws from below at +-dx
module r2_tube_cuts(w, dx, zb) {
    xcyl(r2_tube_od + r2_tube_fit, w + 2, center=true);
    for (sx=[-1,1]) translate([sx*dx, 0, zb - eps]) {
        cylinder(d=ins_d, h=ins_depth + eps);                             // heat-set insert, M3 set screw
        cylinder(d=m3_clear, h=-zb);                                      // on to the tube
    }
}
module r2_laser_frame(sx)   // sx = -1 left, +1 right; local +Y along the beam
    translate([sx*r2_lx, r2_laser_y, 0]) rotate([0, 0, sx*r2_yaw]) children();

// =========================== CAMERA POD ================================
// World frame, lens axis at x = 0 (moved to each camera in the assembly). The same part on both sides.
module r2_cam_pod() {
    h = r2_pod;
    difference() {
        // its outer back corners follow the covers' rounding (one part for both sides: clipped on both)
        intersection() {
            r2_box(h, -h/2, h/2, r2_pod_back, r2_cap_back);
            translate([-r2_base/2, 0, 0]) r2_brick(r2_wall + r2_gap);      // (not a for(): its copies would be unioned)
            translate([ r2_base/2, 0, 0]) r2_brick(r2_wall + r2_gap);
        }
        translate([-r2_pocket/2, r2_pocket_y, -r2_pocket/2]) cube([r2_pocket, r2_cap_back - r2_pocket_y + 1, r2_pocket]);
        r2_tube_cuts(h, r2_pod_set_dx, -h/2);
        // the camera's USB-C plug comes out through the floor (where: measure yours)
        translate([-r2_cam_usb[0]/2, r2_pocket_y + 0.5, -h/2 - 1]) cube([r2_cam_usb[0], r2_cam_usb[1], h/2 - r2_pocket/2 + 2]);
        // wires (trigger, LED ring) leave through the side toward the centre block; a hole on each
        // side so that one part serves both cameras
        for (sx=[-1,1]) translate([0, r2_pocket_y + 6, r2_pocket/2 - 5]) scale([sx, 1, 1]) xcyl(6, h/2 + 1);
        // the scan switch's pocket in the top, above the tube (in both pods: one part), and its wires'
        // slot to each side
        translate([-r2_tact/2, r2_tact_y - r2_tact/2, r2_tact_floor]) cube([r2_tact, r2_tact, h]);
        for (sx=[-1,1]) translate([0, r2_tact_y, r2_tact_floor + 2]) scale([sx, 1, 1]) xcyl(4, h/2 + 1);
        for (sx=[-1,1], sz=[-1,1]) translate([sx*r2_cap_screw, r2_cap_back - ins_depth, sz*r2_cap_screw]) ycyl(ins_d, ins_depth + eps);
        for (i = [0:1]) translate([(i == 0 ? -1 : 1)*r2_cap_screw, r2_cap_back, (i == 0 ? 1 : -1)*(r2_cap_screw - 8)])
            rotate([90, 0, 0]) pin_hole(pin_d, pin_h, i*0.8);
    }
}

// Cap, modelled flat like rev1's faceplate: z = 0 is the front (bed side), local XY = world XZ.
module r2_cam_cap() {
    t = r2_cap_t;
    difference() {
        union() {
            plate(r2_pod, r2_pod, t);
            for (h = r2_cam_holes) translate([h[0], h[1], t - eps]) cylinder(d=r2_cam_post_d, h=r2_cam_standoff + eps);
            for (i = [0:1]) translate([(i == 0 ? -1 : 1)*r2_cap_screw, (i == 0 ? 1 : -1)*(r2_cap_screw - 8), t - eps]) pin(pin_d, pin_h);
        }
        translate([0, 0, -eps]) cylinder(d=r2_cam_lens_hole, h=t + 2*eps);
        translate([0, 0, -eps]) cylinder(d1=r2_cam_lens_hole + 1.2, d2=r2_cam_lens_hole, h=0.6 + eps);
        led_ring_holes(0, 1, t, r2_ring_r, r2_ring_ang);
        for (h = r2_cam_holes) translate([h[0], h[1], t + 1]) cylinder(d=r2_cam_pilot, h=r2_cam_standoff);
        for (sx=[-1,1], sz=[-1,1]) translate([sx*r2_cap_screw, sz*r2_cap_screw, -eps]) screw_seat(t);
    }
}

// =========================== CENTRE BLOCK ==============================
module r2_center() {
    zt = r2_h/2;
    // the IMU's four standoffs, hanging from the electronics space's ceiling (M2.5 self-tapping)
    imu = [for (sx=[-1,1], sy=[-1,1]) [r2_imu[0] + sx*imu_holes[0]/2, r2_imu[1] + sy*imu_holes[1]/2]];
    difference() {
        union() {
            r2_center_body();
            for (p = imu) translate([p[0], p[1], r2_eb_top - r2_imu_so]) cylinder(d=5, h=r2_imu_so + eps);
        }
        for (p = imu) translate([p[0], p[1], r2_eb_top - r2_imu_so - eps]) cylinder(d=2.1, h=r2_imu_so - 0.5);
    }
}
module r2_center_body() {
    zt = r2_h/2;
    lid = [2*(led_bay/2 + 6.5), r2_ledge_y + 5 - (r2_bay_back - 4.5)];   // the lid's rebate, X and Y
    difference() {
        union() {
            intersection() { r2_brick(); translate([-r2_mid_w/2, -100, -100]) cube([r2_mid_w, 300, 200]); }
            // tongues: each end cover slides over one
            intersection() {
                r2_box(2*r2_tongue_x, -zt, zt, r2_back, r2_front, 1);
                r2_brick(r2_wall + r2_gap);
            }
        }
        // electronics space underneath, the bottom cover's rebate and its four inserts
        translate([-r2_eb[0]/2, r2_eb[1], -zt - 1]) cube([r2_eb[0], r2_eb[2] - r2_eb[1], r2_eb_top + zt + 1]);
        translate([-r2_bot[0]/2 - 0.2, r2_bot[1] - 0.2, -zt - 1]) cube([r2_bot[0] + 0.4, r2_bot[2] - r2_bot[1] + 0.4, r2_bot_t + 1]);
        for (sx=[-1,1], y = [r2_bot_screw[1], r2_bot_screw[2]]) translate([sx*r2_bot_screw[0], y, -zt + r2_bot_t - eps]) cylinder(d=ins_d, h=ins_depth + eps);
        // wires: from the projector's bay down into the electronics space
        translate([-10, 18, r2_eb_top - 1]) cylinder(d=8, h=4);
        // laser kill switch: its bushing through the top, its body in a pocket above the tube; its
        // wires forward into the pods' wire hole, which opens into the projector's bay
        translate([r2_toggle[0], r2_toggle[1], 0]) {
            translate([0, 0, zt - r2_wall - 1]) cylinder(d=toggle_d, h=r2_wall + 2);
            translate([-r2_tog_body[0]/2, -r2_tog_body[1]/2, zt - r2_wall - r2_tog_body[2]]) cube([r2_tog_body[0], r2_tog_body[1], r2_tog_body[2]]);
        }
        translate([r2_toggle[0] - 2, r2_toggle[1], 17]) ycyl(5, 20 - r2_toggle[1] + 1);
        // inserts for the wireless pack's four screws (rev2_wireless.scad), in the back face
        for (sx=[-1,1], sz=[-1,1]) translate([sx*r2_pack_screw[0], r2_back - eps, sz*r2_pack_screw[1]]) ycyl(ins_d, ins_depth + eps);
        r2_tube_cuts(2*r2_tongue_x, r2_mid_set_dx, -zt);
        // line lasers: bores through to the front, turned in; wire holes inward into the projector's bay
        for (sx=[-1,1]) {
            r2_laser_frame(sx) translate([0, -laser_len/2 - 0.5, 0]) ycyl(laser_d + laser_clear, laser_len + 10);
            translate([0, r2_laser_y - laser_len/2 - 1, 0]) scale([sx, 1, 1]) xcyl(5, r2_lx);
            translate([sx*r2_lx, r2_laser_y, 0]) cylinder(d=setscrew_pilot, h=zt + 1);           // pinch screw (M2) from the top
            // index marks for the line's angle: two dots on the front face, on the line's direction
            for (e=[-1,1]) translate([sx*r2_lx + e*9*sin(sx*r2_laser_rot), r2_front - 0.8, e*9*cos(sx*r2_laser_rot)]) ycyl(1.6, 2);
        }
        // dot projector: rev1's lens opening, holder cavity and cartridge pilots, aimed straight ahead
        // (it is on the cameras' level); its bay reaches back to r2_bay_back and up through the top,
        // where the cartridge and heatsink go in from above under a vented lid
        translate([0, r2_front, 0]) {
            translate([0, -led_front_t - 1, 0]) ycyl(led_lens_hole, led_front_t + 12);
            translate([-led_cav[0]/2, -led_ledge, -led_cav[1]/2]) cube([led_cav[0], led_ledge - led_front_t, led_cav[1]]);
            for (p = cart_screw_pos) translate([p[0], -led_ledge - eps, p[1]]) ycyl(1.7, 5);
        }
        translate([-led_bay/2, r2_bay_back, -led_bay/2]) cube([led_bay, r2_ledge_y - r2_bay_back + eps, led_bay/2 + zt + 1]);
        translate([-lid[0]/2, r2_bay_back - 4.5, zt - r2_wall]) cube([lid[0], lid[1], r2_wall + 1]);   // the lid's rebate
        for (sx=[-1,1], y=[r2_bay_back - 2, r2_ledge_y + 2.5]) translate([sx*(led_bay/2 + 3.5), y, zt - r2_wall - ins_depth]) cylinder(d=ins_d, h=ins_depth + eps);
        // wires from the pods: through each tongue into the bay, above the tube
        for (sx=[-1,1]) translate([0, 20, 17]) scale([sx, 1, 1]) xcyl(6, r2_tongue_x + 1);
        // inserts for the end covers' screws, top and bottom of each tongue
        for (sx=[-1,1], sz=[-1,1], y = r2_cov_screw_y)
            translate([sx*(r2_mid_w/2 + r2_tongue/2 + r2_gap/2), y, sz*(zt - r2_wall - r2_gap)]) scale([1, 1, -sz]) cylinder(d=ins_d, h=ins_depth);
    }
}

// The lid over the projector's bay, modelled flat (outside face on z = 0). Vent slots over the heatsink.
module r2_lid() {
    lid = [2*(led_bay/2 + 6.5) - 0.4, r2_ledge_y + 5 - (r2_bay_back - 4.5) - 0.4];
    difference() {
        translate([-lid[0]/2, -lid[1]/2, 0]) cube([lid[0], lid[1], r2_wall]);
        for (sx=[-1,1], y=[r2_bay_back - 2, r2_ledge_y + 2.5]) translate([sx*(led_bay/2 + 3.5), y - (r2_bay_back - 4.5) - lid[1]/2 - 0.2, -eps]) screw_seat(r2_wall);
        for (i = [-3:3]) translate([i*3.6 - 1, -10, -eps]) cube([2, 20, r2_wall + 2*eps]);
    }
}

// =========================== BOTTOM COVER ==============================
// World X and Y; z = 0 is its outside face (bed side), at the brick's bottom. Carries the Pico.
module r2_bottom() {
    t = r2_bot_t;
    difference() {
        union() {
            translate([-r2_bot[0]/2, r2_bot[1], 0]) cube([r2_bot[0], r2_bot[2] - r2_bot[1], t]);
            for (sx=[-1,1], sy=[-1,1]) translate([r2_pico[0] + sx*47/2, r2_pico[1] + sy*11.4/2, t - eps])
                cylinder(d=5, h=r2_pico_so + eps);
        }
        translate([0, 30, -eps]) mirror([1, 0, 0]) linear_extrude(0.6)        // the name, read from below
            text(logo, size=5, font="Liberation Sans:style=Bold", halign="center", valign="center", spacing=1.05);
        for (sx=[-1,1], y = [r2_bot_screw[1], r2_bot_screw[2]]) translate([sx*r2_bot_screw[0], y, -eps]) screw_seat(t);
        for (sx=[-1,1], sy=[-1,1]) translate([r2_pico[0] + sx*47/2, r2_pico[1] + sy*11.4/2, t + 0.5])
            cylinder(d=1.8, h=r2_pico_so);                                       // M2 self-tapping
        translate([r2_pico[0] - 25.5 - 4, r2_pico[1] - 6, -eps]) cube([8, 12, t + 2*eps]);   // the Pico's USB plug, down
    }
}

// =========================== END COVERS ================================
// The right one in the world frame; the left one is its mirror. Each slides over its pod from the
// outside, onto the centre block's tongue, and is held by four screws into the tongue.
module r2_cover_right(button = r2_button_side > 0) {
    zt = r2_h/2;
    cx = r2_base/2;
    slab = [r2_cov_x0, -100, -100];
    difference() {
        intersection() { r2_brick(); translate(slab) cube([200, 300, 200]); }
        intersection() { r2_brick(r2_wall); translate(slab - [1, 0, 0]) cube([200, 300, 200]); }
        if (button) translate([cx, r2_tact_y, 0]) {                                             // the scan switch's cap
            translate([0, 0, -1]) cylinder(d=r2_tact_cap + 0.8, h=zt + 2);
            R = (pow(r2_dish[0]/2, 2) + pow(r2_dish[1], 2)) / (2*r2_dish[1]);                     // thumb dish
            translate([0, 0, zt - r2_dish[1] + R]) sphere(r=R, $fn=96);
        }
        translate([cx - r2_pod/2 - 0.5, r2_front - r2_wall - 1, -r2_pod/2 - 0.5]) cube([r2_pod + 1, r2_wall + 2, r2_pod + 1]);   // window for the camera's cap
        translate([cx - 10, r2_pocket_y - 1, -zt - 1]) cube([20, r2_cam_usb[1] + 6, r2_wall + 2]);                           // the camera's cable
        for (sz=[-1,1], y = r2_cov_screw_y)
            translate([r2_mid_w/2 + r2_tongue/2 + r2_gap/2, y, sz*zt]) scale([1, 1, -sz]) translate([0, 0, -eps]) screw_seat(r2_wall);
    }
}
module r2_cover_left() mirror([1, 0, 0]) r2_cover_right(button = r2_button_side < 0);

// ============================== DUMMIES ================================
module r2_dummy_camera() {
    color("darkgreen") translate([-r2_cam_board/2, r2_board_y - r2_cam_depth, -r2_cam_board/2]) cube([r2_cam_board, r2_cam_depth, r2_cam_board]);
    color("black") translate([0, r2_board_y, 0]) ycyl(r2_cam_lens_d, r2_cam_lens_len);
    for (a = r2_ring_ang) color("white") translate([r2_ring_r*cos(a), r2_front, r2_ring_r*sin(a)]) ycyl(3, 1.2);
}
module r2_tube() color("#202020") difference() {
    xcyl(r2_tube_od, r2_tube_len, center=true);
    xcyl(r2_tube_id, r2_tube_len + 1, center=true);
}
module r2_sheet(sx) {          // one laser's sheet, turned about the beam by the line's angle
    L = work_dist + 60;
    w = 2 * L * tan(30);
    color([1, 0, 0, 0.18]) hull() {
        translate([0, laser_len/2, 0]) cube(0.4, center=true);
        translate([0, laser_len/2 + L, 0]) rotate([0, sx*r2_laser_rot, 0]) cube([0.4, 0.4, w], center=true);
    }
}

module r2_assembly(covers=true) {
    r2_tube();
    color("#3b4048") r2_center();
    color("#17181b") translate([0, 0, r2_h/2 - r2_wall]) translate([0, (r2_bay_back - 4.5) + (r2_ledge_y + 5 - (r2_bay_back - 4.5))/2, 0]) r2_lid();
    for (x = [-r2_base/2, r2_base/2]) translate([x, 0, 0]) {
        color("#3b4048") r2_cam_pod();
        color("#17181b") translate([0, r2_front, 0]) rotate([90, 0, 0]) r2_cam_cap();
        r2_dummy_camera();
    }
    if (covers) { color("#3b4048") r2_cover_right(); color("#3b4048") r2_cover_left(); }
    color("#17181b") translate([0, 0, -r2_h/2]) r2_bottom();
    translate([r2_button_side*r2_base/2, r2_tact_y, r2_tact_floor]) {                          // the scan switch and its cap
        color("#202020") translate([-6, -6, 0]) cube([12, 12, 3.6]);
        color("#c03030") translate([0, 0, 3.6]) cylinder(d=r2_tact_cap, h=r2_tact_h - 3.6);
    }
    color("silver") translate([r2_toggle[0], r2_toggle[1], r2_h/2]) rotate([-20, 0, 0]) cylinder(d=3, h=10);   // kill switch's lever
    color("#1f5f3f") translate([r2_pico[0] - 25.5, r2_pico[1] - 10.5, -r2_h/2 + r2_bot_t + r2_pico_so]) cube([51, 21, 1]);   // Pico
    color("#5a3f8f") translate([r2_imu[0] - 12.7, r2_imu[1] - 8.9, r2_eb_top - r2_imu_so - 1]) cube([25.4, 17.8, 1]);     // IMU
    for (sx=[-1,1]) r2_laser_frame(sx) { dummy_laser(); if (show_fans) r2_sheet(sx); }
    translate([0, r2_ledge_y, 0]) {
        color("#4a6fa5") rotate([90, 0, 0]) led_cartridge();
        color("gray") translate([-heatsink[0]/2, -cart_t - heatsink[2], -heatsink[1]/2]) cube([heatsink[0], heatsink[2], heatsink[1]]);
    }
    if (show_fans) color("yellow") translate([0, r2_front + work_dist, 0]) sphere(d=6);
}

// ============================ DISPATCH =================================
if (part == "r2_assembly")    r2_assembly();
if (part == "r2_inside")      r2_assembly(covers=false);
if (part == "r2_center")      translate([0, 0, -r2_back]) rotate([90, 0, 0]) r2_center();       // back face on the bed, laser bores upright
if (part == "r2_lid")         r2_lid();                                                        // outside face on the bed
if (part == "r2_bottom")      r2_bottom();                                                     // outside face on the bed
if (part == "r2_cam_pod")     translate([0, 0, -r2_pod_back]) rotate([90, 0, 0]) r2_cam_pod();   // back face on the bed
if (part == "r2_cam_cap")     r2_cam_cap();                                                    // front face on the bed
if (part == "r2_cover_right") translate([0, 0, r2_w/2]) rotate([0, 90, 0]) r2_cover_right();   // closed end on the bed
if (part == "r2_cover_left")  translate([0, 0, r2_w/2]) rotate([0, -90, 0]) r2_cover_left();
if (part == "r2_section")     intersection() { r2_center(); translate([-100, -100, -0.5]) cube([200, 300, 1]); }   // a check: the centre block cut at z = 0
