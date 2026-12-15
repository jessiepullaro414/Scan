# OpenHandScan Pico firmware

MicroPython firmware for the scanner's Raspberry Pi Pico (RP2040) or Pico 2 (RP2350). It drives
the two line lasers and the dot projector (PWM), reads the trigger button and streams the
LSM6DSOX IMU to the PC over the Pico's USB serial port.

| File | Purpose |
|---|---|
| `main.py` | Serial protocol, emitter safety (watchdog), trigger debounce, IMU streaming. Runs at power-up. |
| `lsm6dsox.py` | Minimal LSM6DSOX I2C driver (+-1000 dps, +-8 g, 104-833 Hz). |

Requires MicroPython 1.20 or newer; run on a real Pico (RP2040) with MicroPython 1.29.0. The PC side is
`software/ohs/devices/pico.py`.

## 1. Flash MicroPython (once)

1. Download the MicroPython `.uf2` for your board from micropython.org:
   `RPI_PICO` for a Pico, `RPI_PICO2` for a Pico 2 (the `_W` builds work too).
2. Hold the **BOOTSEL** button and plug the Pico into USB. A drive called `RPI-RP2` (Pico) or
   `RP2350` (Pico 2) appears.
3. Copy the `.uf2` file onto that drive. The Pico reboots into MicroPython and shows up as a USB
   serial port (`COMx` on Windows, `/dev/ttyACM0` on Linux).

## 2. Copy the firmware files

**mpremote** (`pip install mpremote`), from the repository root:

```
mpremote connect auto cp firmware/lsm6dsox.py :lsm6dsox.py
mpremote connect auto cp firmware/main.py :main.py
mpremote connect auto reset
```

Use `connect COM5` (Windows) or `connect /dev/ttyACM0` (Linux) instead of `auto` if several
boards are attached. mpremote interrupts a running `main.py` with Ctrl-C by itself, and the
emitters switch off when that happens.

**Thonny**: *Tools > Options > Interpreter*: "MicroPython (Raspberry Pi Pico)" and the port. Press
**Stop** to interrupt the running program. Open each file, then *File > Save as... > Raspberry Pi
Pico*, keeping the names `main.py` and `lsm6dsox.py`. Unplug and replug (or press Stop/Restart)
to start it.

`main.py` starts automatically at every power-up. It only starts when it runs as the main
program, never when imported.

## 3. Quick manual test with a serial terminal

Close Thonny, mpremote and the `ohs` app first: only one program can hold the port.

```
python -m serial.tools.miniterm COM5 115200 --eol LF -e
```

(`-e` echoes what you type. Linux: `/dev/ttyACM0`, and your user must be in the `dialout` group.)
Then type:

```
HELLO          -> OK HELLO ohs-fw 1.4.0 imu=LSM6DSOX
STATUS         -> S emit=0,0,0 imu=0 btn=0 up=42.137
EMIT 0 0 20    -> OK EMIT 0 0 20      dot projector at 20 %; it switches off 1.5 s later (watchdog)
IMU 104        -> OK IMU 104 6.1086524e-04 2.3928226e-03, then a stream of "I <t_us> gx gy gz ax ay az"
                  and once a second "C <t_us> 2934" (the IMU chip at 29.34 degC)
STATUS         -> S emit=0,0,0 imu=104 btn=0 up=58.410 temp=29.34
IMU 0          -> OK IMU 0 ...        stream stops
EMIT 20 20 20  -> OK EMIT 20 20 20
ALT 16666667 3000 3000
               -> OK ALT 61203551 0 16666667 3000 3000   dots and lasers in turn, 3 ms each at 60 frames a
                  second (both look dimmer); the watchdog stops it 1.5 s later, as with EMIT
```

Press the trigger: `B <t_us> 1` when pressed, `B <t_us> 0` when released. At rest, `az` should
read about +4100 counts (1 g, if the IMU's z axis points up).

The lasers are Class 3R. Never look into them, and point the scanner at a wall or a sheet of paper while testing.

### The trigger test, without any program (1.4.0+)

The lasers are Class 3R: point the scanner at a wall, never at a face, before you press.
Plug the board in and open no program at all. Point the scanner at a wall and press the trigger:
every laser and the dot projector light at full power. Press again: all off. They also go off by
themselves after 120 s. If nothing lights, check the kill toggle on the back cover first. This works
only while no program talks to the board: as soon as a program sends a line (even an empty one) the light goes off, and
a press then lights nothing until 10 s after the program's last line (the program decides): after
closing a program, wait 10 s, then the trigger test works; right after plugging in it works at once. A trigger
held down at power-up lights nothing; only a press after start-up counts.

## Pin map

| Function | GPIO | Pico pin | Notes |
|---|---|---|---|
| V-line laser | GP2 | 4 | PWM 10 kHz, 1 kOhm to the PN2222A base (low-side switch) |
| H-line laser | GP3 | 5 | same |
| Second V-line laser (4-laser build) | GP0 | 1 | same; 1.2.0+ |
| Second H-line laser (4-laser build) | GP1 | 2 | same; 1.2.0+ |
| Dot projector | GP6 | 9 | same |
| Trigger button | GP15 | 20 | to GND (pin 18), internal pull-up, 20 ms debounce |
| IMU SDA | GP4 | 6 | I2C0, 400 kHz, LSM6DSOX at 0x6A (fallback 0x6B) |
| IMU SCL | GP5 | 7 | |
| IMU VIN | 3V3(OUT) | 36 | |
| Laser supply | VBUS | 40 | through the kill toggle on the back cover |

## ESP32 instead of a Pico

The same two files run on an ESP32 with MicroPython. The pin map is written for the **Waveshare
ESP32-S3-Pico**, a board in the Pico's shape. It uses the **same physical pins** as the table
above, so the wiring is identical; only the GPIO numbers behind those pins differ, and the
firmware picks them by itself (`PINS` in `main.py`, chosen by `sys.platform`):

| Function | Pin (same as the Pico) | GPIO on the ESP32-S3-Pico |
|---|---|---|
| V-line laser | 4 | GP13 |
| H-line laser | 5 | GP14 |
| Second V / H-line laser (4-laser build) | 1 / 2 | GP11 / GP12 |
| Dot projector | 9 | GP17 |
| Trigger button | 20 (to GND, pin 18) | GP40 |
| IMU SDA / SCL | 6 / 7 | GP15 / GP16 |
| IMU VIN / laser supply | 36 (3V3) / 40 (VBUS) | |

- **Flash MicroPython:** take the ESP32-S3 build from micropython.org (generic ESP32-S3) and flash
  it with `esptool` as that page describes. Hold the board's BOOT button while plugging it in.
  Then copy the two files with mpremote as in section 2.
- **Port:** the app finds the board's native USB port by itself (Espressif's USB ID). This board
  also shows a second port from its USB-serial chip (CH343); if only that one answers, set the
  port by hand in the settings.
- **Another ESP32 board:** edit the `"esp32"` line of `PINS`. Avoid GPIO 0, 3, 45, 46 (boot
  pins), 19 and 20 (USB), and 26 to 37 (flash and RAM on many boards).
- **Status:** tested with the simulated board only (`software/tests/test_firmware.py`). Not yet
  tried on a real ESP32: the port behaviour and the clock-sync accuracy still need checking.

## Protocol

ASCII lines, `\n` terminated (`\r\n` accepted), 115200 baud nominal (USB CDC ignores the baud rate).
Commands are case-insensitive.

| Host -> Pico | Reply |
|---|---|
| `HELLO` | `OK HELLO ohs-fw <ver> imu=<LSM6DSOX\|NONE>` |
| `EMIT <v> <h> <d>` (percent, clamped to 0..100) | `OK EMIT <v> <h> <d>` (the values actually applied); the 4-laser build's second lasers follow V and H |
| `EMIT <v> <h> <d> <v2> <h2>` (1.2.0+) | `OK EMIT <v> <h> <d> <v2> <h2>`: each laser on its own (the 4-laser build's GP0 / GP1) |
| `IMU <rate_hz>` (0 = stop; 104/208/416/833) | `OK IMU <rate> <gyro_rad_per_lsb> <accel_ms2_per_lsb>` |
| `TIME` | `T <t_us>` |
| `HB` | (no reply, keeps the emitters alive) |
| `STATUS` | `S emit=<v>,<h>,<d> imu=<rate> btn=<0\|1> up=<s>`, plus ` temp=<degC>` once a temperature was read; `emit=` has five values while the second lasers differ from the first; while switching in turn (1.3.0+) also ` alt=<period_ns>,<dots_us>,<lasers_us> late=<mean_us>,<worst_us> sw=<n> miss=<n>` |
| `ALT <period_ns> <dots_us> <lasers_us>` (1.3.0+) | `OK ALT <start_us> <start_ns> <period_ns> <dots_us> <lasers_us>`: the dots and the lasers in turn (below); the first cycle starts at once, at the time given |
| `ALT 0` | `OK ALT 0`: stop switching, back to the steady `EMIT` levels |
| `ALTN <shift_us>` (signed, at most one period) | `OK ALTN <start_us> <start_ns> <period_ns> <dots_us> <lasers_us>`: the phase moves once, from the next cycle start on (the one given) |
| `ALTP <period_ns>` | `OK ALTP <start_us> <start_ns> <period_ns> <dots_us> <lasers_us>`: a new period from the next cycle start on; that start stays where it was |

Asynchronous lines: `I <t_us> <gx> <gy> <gz> <ax> <ay> <az>` (raw int16 counts, IMU frame),
`B <t_us> <0|1>`, `C <t_us> <centi_degC>`, `E <msg>`, `L <msg>`.

* `B` comes for every debounced press and release, whether or not a program is in control. With no
  program in control (no line end yet since power-up, or none for 10 s) a press also toggles the test
  light (1.4.0+, see Safety behaviour); it sends no line of its own. Any line end from the PC, an
  empty line included, switches it off before the line is handled (an empty line is not answered
  and does not feed the watchdog), so a program always starts with everything off and the
  protocol is unchanged.

* `C` (firmware 1.1.0+) is the IMU chip's temperature in hundredths of a degree Celsius. It comes
  right after the first IMU sample of a stream, then about once a second, and only while the IMU
  streams (the sensor is off otherwise). Every recording stores it, so drift with heat can be
  modelled later. If a temperature read fails, the firmware sends `E temp-read ...` once and stops
  reading it; the IMU and the emitters carry on.

* `t_us` is a 64-bit microsecond counter that never wraps. The firmware unwraps the 30-bit
  `ticks_us()` itself, so it is always increasing until the next reset.
* Errors caused by a command name it: `E EMIT bad args ...`, `E IMU unsupported rate 100 ...`,
  `E IMU no imu`, `E unknown <cmd>`. Lines longer than 64 characters give `E line too long`.
* When the firmware switches the emitters off by itself it logs `L emitters-off watchdog` or
  `L emitters-off exception`.
* IMU timestamps use data-ready polling. Each sample is stamped at the midpoint between the last
  "not ready" poll and the "ready" poll, so the error is typically < 0.2 ms and always < 1 ms;
  the reasoning is in `lsm6dsox.py`. The PC maps `t_us` to its own clock with the `TIME`
  sync in `ohs/devices/pico.py`.

### The dots and the lasers in turn (1.3.0+)

The projector's dots pull the laser line's centre, so the camera can take its frames in turn: one
with the dots only, the next with the lasers only. The camera has no sync output, so the Pico keeps
the camera's frame period on its own microsecond clock, and the PC steers the phase and the period
from what the pictures show.

* A cycle is two periods. In the first the dots are on for `dots_us` from the period's start, in the
  second the lasers (every laser channel) for `lasers_us`; outside those windows everything is off.
  The dots and the lasers are never on together: whatever goes off is switched before anything
  comes on. The levels are the `EMIT` levels; `EMIT` while switching changes them at once.
* `period_ns` is in nanoseconds (2 000 000 to 100 000 000, i.e. 2 to 100 ms), e.g. `16666667` for
  60 frames a second on the Pico's clock. Every period start keeps its part below a microsecond, so
  no rounding error builds up: a switch falls on the first whole microsecond at or after its exact
  time, plus the main loop's lateness. Each window must be shorter than the period (`0` leaves that
  window dark). Errors: `E ALT bad args ...`, `E ALT period out of range ...`, `E ALT window longer
  than the period`, `E ALTN not running`, `E ALTN shift larger than a period`, `E ALTP ...`.
* The answer's cycle start is `start_us + start_ns / 1000` microseconds on the clock that `TIME`
  reports; cycle n after it begins `2 n period_ns` later. `ALTN` and `ALTP` take hold at the next
  cycle start and answer with it: while a cycle runs, the one after it (the running cycle is not
  disturbed); in the dark gap after the lasers window, the cycle about to begin. Several `ALTN`
  before that start add up; for `ALTP` the last one counts.
* While switching, the main loop leaves out the IMU read and the temperature read when a switch is
  due within 0.6 ms, and the garbage collection when one is due within 5 ms, so neither delays a
  switch (the IMU sample waits in the sensor; its time stamp can then be about 0.3 ms further off).
  A command costs the loop 0.6 to 2.6 ms on a real Pico, so while switching (1.3.2) the loop takes in
  two characters a pass and a complete line waits until no switch is due within 3 ms, at most 20 ms.
  Lines are answered in the order they came; without `ALT` nothing waits.
  A window the loop reaches only after its end is skipped whole and counted as missed; a late loop
  never moves the grid. `STATUS` reports the mean and the worst lateness in microseconds of the
  switches since the last `STATUS` (`late=`), their number (`sw=`) and the missed windows (`miss=`),
  then counts afresh.
* Without an `ALT` command the firmware behaves exactly as 1.2.0.
* **Status:** on the simulated board (`software/tests/test_firmware.py`) the windows stay within 2 us
  of their exact times over 10 000 cycles. On a real Pico (RP2040, MicroPython 1.29.0, firmware 1.3.2,
  2026-11-28; no IMU and no emitter wired, every level at 0, the PC asking `STATUS` once a second and
  syncing the clock): the switches are 0.2 ms late on average and 1.2 to 1.9 ms at worst, and 2 windows
  of 5400 were missed (2 of 1800 in 30 s at 60 frames a second, none of 3600 at 120). Firmware 1.3.0
  missed four in five there (its main loop asked `gc.mem_free()` on every pass, 7 ms on the real
  board), 1.3.1 about 1 in 100 (a command falling on a window). Not measured yet: with the IMU
  streaming (I2C reads and a line per sample), and on an ESP32. Read `late=` and `miss=` in `STATUS`.

## Safety behaviour

* Emitters are off at boot, on any exception (reported as an `E` line), whenever the main loop
  exits (including Ctrl-C), and **1.5 s after the last complete line from the PC**. The PC client
  sends `HB` every 0.4 s while an emitter is on, so a crashed or unplugged PC turns them off, and
  every 3 s while everything is off (longer than the 1.5 s watchdog, so a board lit behind the PC's
  back still goes dark; shorter than the test light's 10 s).
  Since 2026-12-14 the PC client sends no 0.4 s `HB` after an all-off `EMIT` whose reply was lost, until an
  `EMIT` succeeds again. Before, a lost reply left the client believing the emitters were on, its `HB` kept
  feeding the watchdog, and the emitters could stay lit for as long as the program ran. The watchdog is fed
  by any line from the PC, so a clock re-sync in that moment can delay the switch-off by a second or two.
* Each of these also stops the switching in turn (1.3.0+), with everything off. The watchdog stops
  a running switching even with every level at 0 and logs `L emitters-off watchdog`, so the PC
  learns it has stopped; the PC client keeps sending `HB` while the switching runs.
* The one case where the board lights the emitters without a command, the test light (1.4.0+):
  with no program in control (no line end from the PC since power-up, an empty line included, or
  none for the last 10 s), a
  debounced trigger press lights every laser channel (the 4-laser build's second lasers too) and
  the dots at 100 %, and the next press puts them out. It lights only when everything is off and
  only on a press seen after start-up (a trigger held at power-up does nothing). It goes off by
  itself after 120 s, and at once on any line end from the PC, before that line is handled. The 1.5 s
  watchdog does not apply to it (no program is talking); its limits are the next press and the 120 s.
* Values outside 0..100 % are clamped.
* The hardware kill toggle is still the primary safety. Optional hardening: a 10 kOhm resistor from
  each transistor base to GND keeps the emitters off while the Pico is held in reset or in BOOTSEL.

## Troubleshooting

* `imu=NONE`: check the wiring and scan the bus:
  `mpremote exec "import machine; print([hex(a) for a in machine.I2C(0, sda=machine.Pin(4), scl=machine.Pin(5)).scan()])"`
  should list `0x6a` or `0x6b`. The boot log line `L imu init failed: ...` gives the reason.
* No reply to `HELLO`: `main.py` is not running. Run `mpremote connect COM5 repl`, then press
  Ctrl-D (soft reset) to watch it start and see any traceback.
* The firmware logic is unit-tested on the PC with fake hardware:
  `python -m pytest software/tests/test_firmware.py software/tests/test_firmware_test_light.py software/tests/test_devices_pico.py -q`.
