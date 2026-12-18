# Settings

This page lists every setting you can change in OpenHandScan Studio, what it does and its default, and where the app keeps its files. Most settings are on the Settings page; a few live on other pages.

On this page:

- [The Settings page](#the-settings-page)
- [Appearance](#appearance)
- [After a scan](#after-a-scan)
- [While scanning](#while-scanning)
- [Assistant](#assistant)
- [Making the mesh](#making-the-mesh)
- [Line lasers](#line-lasers)
- [About](#about)
- [Advanced: what the settings file says](#advanced-what-the-settings-file-says)
- [Change the settings file](#change-the-settings-file)
- [All settings at a glance](#all-settings-at-a-glance)
- [Settings on other pages](#settings-on-other-pages)
- [Where files are kept](#where-files-are-kept)
- [Messages on this page](#messages-on-this-page)

## The Settings page

**Settings** in the sidebar opens the page. A change is saved right away and used from the next scan or mesh on.

The settings you change come first, in boxes: **Appearance**, **After a scan**, **While scanning**, **Assistant**, **Making the mesh**, **Line lasers** and **About**. At the bottom, a closed box called **Advanced: what the settings file says** shows everything in the settings file, read only.

![The Settings page with its boxes](images/settings-page.png)

*The Settings page.*

Some settings are kept by the app window on this computer (theme, after a scan, while scanning). The others are saved in the **settings file**, `~/.ohs/config.toml` by default, which the command-line tool `ohs` reads too.

## Appearance

**Theme**: **Dark** or **Light**. Dark is easier on the eyes in a dim garage; light suits a bright shop. The default is Dark. The sun or moon button in the top bar changes it too.

## After a scan

**Make the mesh as soon as a scan stops**: when on, the app makes the mesh as soon as you press Stop, at the quality the scan's preset names (Standard when it names none). Turn it off to choose the quality yourself each time. The job can always be cancelled. The default is on. See [scanning.md](scanning.md#after-you-stop) and [make-mesh.md](make-mesh.md).

## While scanning

**Show the tracking numbers**: when on, the tracking badge and the Live panel on the Scan page show two numbers: how well each frame matched the model, and how far apart the surfaces were. It is for finding out why tracking is weak; the words say the same for everyday scans. The default is off. See [scanning.md](scanning.md#tracking).

## Assistant

The assistant explains a scan's report in plain words: what went well, what went wrong and what to do next time. It never changes a measurement, a scan or a mesh. It is **off** until you choose one, and nothing is sent while it is off. You ask it on the Edit mesh page: see [What happened in this scan?](make-mesh.md#what-happened-in-this-scan).

**Assistant**: which one answers.

- **Off** (the default): the app shows its own findings instead.
- **A local model**: a model program such as Ollama or LM Studio, on this computer or on another one in your network. It is free, and with the model on this computer nothing leaves it.
- **Claude** or **ChatGPT**: over the internet, paid per use with your own API key.

To set it up:

1. Choose the assistant.
2. For a local model, enter its **Address** (empty uses Ollama on this computer) and the **Model** name your model program shows. For ChatGPT enter a model name; for Claude you can leave it empty.
3. Click **Save**.
4. For Claude or ChatGPT, paste your **API key** and click **Keep**. Windows protects the key on this computer, it is never shown again, and it goes only to the service it belongs to. **Remove** deletes it.
5. Click **Test**. The app says which model answered and how long it took.

**Longest wait, in seconds** is how long the app waits for an answer: 5 to 600, normally 300. A large local model can take a minute or two.

**What is sent.** The line at the bottom of the box says what leaves this computer and who receives it: the measurements and warnings in the scan's report, and no pictures, recordings or meshes. A warning can contain a scan's name. When a local model on another computer is reached without encryption, the line says that too.

**Claude** needs an extra part, the `anthropic` package. When it is missing, the box says so.

## Making the mesh

**Thin walls and edges**: **Automatic**, **On** or **Off**. It keeps sheet metal, ribs and edges from coming out too thick. **Automatic** uses it for scans without markers. If a mesh shows dents or many more pinholes, set it to **Off** and make the mesh again. The default is **Automatic**.

It needs a graphics card. Without one it has no effect, and thin walls can come out thicker (see [getting-started.md](getting-started.md#what-this-computer-can-do)).

It is saved in the settings file as `[process] thin_walls`.

## Cameras

**The cameras are mounted upside down** (off): turn it on if the cameras sit upside down inside your scanner, so that every camera picture is upside down although you hold the scanner the right way up. The app then shows the pictures and the 3D view upright, with left and right as you see them. This holds for every scan you open, also for those you already have. Measuring, scans and the calibration stay as they are; there is no need to calibrate again. It takes effect at once.

It is saved in the settings file as `[camera] upside_down`. After a scan or a calibration step the app may notice that the cameras are upside down and offer **Show them upright**, which turns this setting on. If you only held the scanner upside down (to reach under a part, for example), close the offer: the setting is about how the cameras are mounted.

## Line lasers

**Line lasers**: how many line lasers your scanner has.

- **Two (standard)**: one vertical and one horizontal laser. This is the default.
- **Four**: the 4-laser build adds a second vertical laser on the left and a second horizontal laser low on the right.
- **Custom** (greyed out): shown when the settings file lists its own lasers. Pick **Two** or **Four** to replace that list; otherwise it stays as it is.

Below the choice, the configured lasers are listed with their colour in the camera picture (with four: **Vertical**, **Horizontal**, **Vertical 2** and **Horizontal 2**).

After a change, calibrate the lasers again (Setup, step 5: see [setup.md](setup.md#step-5-lasers)). The lasers you calibrated before keep their calibration.

It is saved in the settings file as `[lasers] lines`.

![The Line lasers box with Four chosen, the wiring switch and the brightness sliders](images/settings-four-lasers.png)

*Line lasers set to Four, with the brightness of each laser.*

With two lasers in a family (the 4-laser build), more settings appear:

- **Each laser has its own wire (firmware 1.2.0 or later)**: lets each laser have its own brightness, and lets the laser calibration light them one at a time. The default is on. Turn it off if each pair of lasers shares one wire. Saved as `[lasers] own_channels`.
- **Brightness**: one slider per laser (**Vertical**, **Vertical 2**, **Horizontal**, **Horizontal 2**), in percent of its family's level. The family's level is the lasers and dots slider on the Device page, shown once the camera and the control board are connected. Turn down a laser whose line looks brighter than the others. The default is 100 %. When each pair shares one wire, there is one slider per pair (**Vertical lasers**, **Horizontal lasers**). Saved as `[lasers] brightness`.
- **Wiring** (closed at first; only while each laser has its own wire): which wire of the control board lights each laser. You need it only if your lasers are wired differently from the build guide, for example when the Lasers step says **The two vertical lasers are wired the other way round from what their names say.** The calibration is right without it; with it, the brightness sliders and the self-test name the right laser. Picking a wire that another laser has swaps the two. It needs firmware 1.2.0 or later: with older firmware the app lights no laser and says so. If you also turned or swapped a laser, run the [Lasers step](setup.md#step-5-lasers) again before you scan. Saved as `[lasers] channels`.

## About

The **About** box tells you what this computer and this copy of the app are:

- one line on what this computer can do: with a graphics card, **This computer: graphics card found. Every feature works.**; without one, why and what is not available (see [getting-started.md](getting-started.md#what-this-computer-can-do));
- **Studio UI**: the version of the app's pages;
- **Engine**: the engine's name and version;
- **Graphics card**: the card in use, whether it is a separate card or built in, and its memory; or **None in use**;
- **Engine libraries**: the versions of the main libraries;
- **Live link**: **Connected**, **Connecting** or **Offline**;
- **Mode**: **Demo (in-browser mock engine)**, only in demo mode.

Two buttons help when something goes wrong:

- **Open the log folder** opens the folder with the app's log in your file manager.
- **Save a log for a bug report…** saves the log as a text file. Attach it to your bug report.

## Advanced: what the settings file says

Open this box to see everything in the settings file, read only, with plain labels (for example **Camera format** instead of `fourcc`). The settings at the top of the page are saved there for you. To change any other, edit the file and start the app again.

![The Advanced box open, showing the settings file's sections](images/settings-advanced.png)

*The settings file's values under Advanced.*

| Button | What it does |
|---|---|
| **Open the settings folder** | Opens the folder of the settings file. |
| **Read the file again** | Asks the engine again for the settings it is using, and shows them. |

### Change the settings file

The engine reads the settings file once, when the app starts. The engine's code does not read it again while it runs, so **Read the file again** shows the settings the running engine holds, not your new edits:

- A setting of the file that you change in the app (**Thin walls and edges**, **Line lasers** and **The cameras are mounted upside down** on this page, the camera and **Swap left and right** in Setup) is saved to the file and used by the running engine at once, from the next scan or mesh on. The camera choice and **Swap left and right** take effect when the camera connects again.
- A setting you change by editing the file takes effect only after you restart the app: close its window (or press Ctrl-C in the terminal) and run `ohs app` again.

To edit the file:

1. Close Studio.
2. Open the file (**Open the settings folder** shows where it is; by default `~/.ohs/config.toml`) in a text editor. If there is none yet, `ohs config --init` writes one with every setting in it, commented.
3. Change the value and save the file.
4. Start the app again.

A key the engine does not know is ignored with a warning; a value of the wrong type stops it with an error that names the key (see section 4 of [software/README.md](../../software/README.md)). Under **Advanced**, the row **Warnings** lists what the engine found wrong in the file when it started.

### The sections

The sections and their main values, with the defaults:

| Section in the app | In the file | Main values (default) |
|---|---|---|
| **Folders and files** | not a section of the file | **Source**: the settings file the engine read (when there is no file and every value is its default, it shows *auto*); **Warnings**: what the engine found wrong in it. (The demo shows **Projects folder** and **Settings file** here instead.) |
| **Folders** | `[paths]` | **Calibration file** (`~/.ohs/calibration.json`), **Recordings folder** (`~/OpenHandScan/scans`): where calibration recordings and command-line scans go; with the real engine also **Projects folder** (`~/OpenHandScan/projects`), the data folder (`~/.ohs/studio`) and the printables folder (`~/OpenHandScan/printables`) |
| **Cameras** | `[camera]` | which camera (counted from 0), width and height (2560 × 800), **Camera format** (MJPG), exposure and gain (the camera's own), **Swap left and right** (off); **The cameras are mounted upside down** is listed while it is on |
| **Control board (Pico or ESP32)** | `[pico]` | serial port (automatic), **Motion sensor (IMU) rate** (416 Hz) |
| **Lasers and dots** | `[emitters]` | **Dots in markers mode** (25 %), and the levels of the vertical laser, horizontal laser and dots for each use |
| **Live preview** | `[live]` | scale (0.5), **Nearest depth** (150 mm; at 150 a scan without markers searches closer where the part comes nearer, down to about 104 mm, and the gauge says **Too close** under about 114 mm; any other value is kept as the nearest depth, and **Too close** starts 10 mm past it), **Farthest depth** (450 mm), **Preview mesh detail** (automatic: 2 mm), **Most memory waiting for the disk** (1024 MB) and **Most time waiting for the disk** (20 s): while you record, frames wait in memory until they are saved to the disk. If the disk is too slow and more than this waits, the recording stops and keeps every frame saved so far. The smallest values allowed are 64 MB and 1 second. |
| **Making the mesh** | `[process]` | **Mesh detail** (automatic: 1 mm), **Thin walls and edges** (auto), **Watertight surface (Poisson)** (off), **Files written** (ply, stl) |
| **Calibration board** | `[board]` | **Squares across** (11), **Squares down** (8), **Square size** (20 mm), **Marker size** (15 mm), paper (letter) |
| **Markers** | `[markers]` | **Tag size** (20 mm): the side of the black square of the printed AprilTags |
| **Line lasers** | `[lasers]` | **Line lasers** (vertical, horizontal), **Each laser has its own wire** (on), brightness |
| **App** | `[app]` | where the engine listens: host (`127.0.0.1`) and port (8765). See [getting-started.md](getting-started.md#start-the-app). |
| **Compute** | `[compute]` | device (`auto`): `auto` uses a graphics card when there is one, `cpu` turns it off, part of a card's name picks one. See [Settings on other pages](#settings-on-other-pages). |

The **App** and **Compute** sections come from the real engine; the demo does not show them.

The full list of settings, with what each one does, is in [software/README.md](../../software/README.md), section 4, "Settings". `ohs config --init` writes a settings file with every setting in it, commented.

## All settings at a glance

| Setting | Where | What it does | Default |
|---|---|---|---|
| **Theme** | Settings, Appearance | Dark or light colours. | Dark |
| **Make the mesh as soon as a scan stops** | Settings, After a scan | Makes the mesh after Stop, at the quality the scan's preset names (Standard when it names none). | On |
| **Show the tracking numbers** | Settings, While scanning | Shows the match numbers beside the tracking state. | Off |
| **Assistant** | Settings, Assistant | Who explains a scan's report: nobody, a local model, Claude or ChatGPT. | Off |
| **Thin walls and edges** | Settings, Making the mesh | Keeps thin walls, ribs and edges from coming out too thick. Needs a graphics card. | Automatic |
| **The cameras are mounted upside down** | Settings, Cameras | Shows the camera pictures and the 3D view upright when both cameras are upside down in the scanner. Measuring does not change. | Off |
| **Line lasers** | Settings, Line lasers | Two or four line lasers. | Two (standard) |
| **Stress check and lighter parts** | Settings, For 3D printing | Shows the viewer's stress check and "Make it lighter" for 3D printing. See [Stress check and lighter parts](stress-check.md). | Off |
| **Each laser has its own wire** | Settings, Line lasers (4 lasers) | Each laser gets its own brightness; the laser calibration lights them one at a time. | On |
| **Brightness** | Settings, Line lasers (4 lasers) | Each laser's level within its family. | 100 % |
| **Show the setup card on Home** | Setup overview, Reminder | Shows the **Set up your scanner** card on Home until the camera calibration is done. | On |
| **Use this camera** | Setup, Connect | Which camera of the computer is the scanner. | Camera 0 |
| **Swap left and right** | Setup, Connect | Swaps the left and right pictures. Use it only if the calibration says they are swapped. | Off |
| **Paper size** | Setup, Print targets | Letter or A4 for the printables and the laser calibration. | Letter |
| **Use my measurement** | Setup, Print targets | Scales the board for calibration to your measured print. | Not used |
| **Auto-capture** | Setup, calibration capture | Takes a view by itself when the board is steady at a new spot. | |
| **Capture click** | Setup, calibration capture | Plays a click on each capture. | On |
| **Tracking mode** | Scan page, Scan setup | **Markerless** or **Markers**. The page remembers your last choice. | Markerless |
| **What are you scanning?** | Scan page | The preset for the scan. | General |
| **Preset** | Edit mesh page, Preset box | Changes a scan's preset after scanning. | The preset it was scanned with |
| **Mesh detail** | Edit mesh page, Preset box (per scan) | The size of the smallest cell the surface is built from. Set here only. | Automatic: 1 mm |
| **Thin walls and edges** (per scan) | Edit mesh page, Preset box | This scan's own choice, in place of the Settings page's. | As on the Settings page |
| **Quality** | Edit mesh page, Preset box (when the preset names it or you change it) | Standard, Best or Preview for the next Make mesh. | Standard |
| **Recipe after meshing** | Edit mesh page, Preset box (when named or changed) | The recipe Make mesh runs after it. | Default |
| **Tolerance** | Edit mesh page, Preset box (when named or changed) | What the Scan check starts with. | The Scan check's own |
| **Lasers and dots** | Device page, Scan page | The levels of the vertical laser, horizontal laser and dots, on the scanner only. | |

Some of these are described on their own pages: [setup.md](setup.md), [scanning.md](scanning.md).

## Settings on other pages

- **Graphics card on or off.** The app uses a graphics card when it finds one. To turn it off, set `device = "cpu"` in the `[compute]` section of the settings file; part of a card's name (for example `"RTX"`) picks one of several. The `OHS_COMPUTE` environment variable overrides it for one run. The **About** box then says why no graphics card is in use. See [software/README.md](../../software/README.md), sections 4 and 8.
- **Where the engine listens.** `[app]` `host` and `port` (default `127.0.0.1` and `8765`), or `ohs app --host` and `--port`. See [getting-started.md](getting-started.md#start-the-app).
- **Folders.** `[paths]` `projects_dir`, `data_dir`, `printables_dir`, `scans_dir` and `calibration`. See the next section.
- **Per scan: the Preset box.** Each scan carries its own values in the **Preset** box on the Edit mesh page: **Mesh detail** and **Thin walls and edges** always, and **Quality**, **Recipe after meshing** and **Tolerance** when the preset names them or you changed them. Each is marked as from the preset, as in General, or changed by hand. The next Make mesh, "Follow the camera" and "Build the surface" use them. Mesh detail is set there only, not on the Settings page. A value a preset does not name is General's, which is the app's own setting. See [make-mesh.md](make-mesh.md#presets-and-mesh-detail).

## Where files are kept

| What | Default place | Setting |
|---|---|---|
| Projects: one folder per project, with its scans and results | `~/OpenHandScan/projects` | `paths.projects_dir` |
| Deleted projects and scans (the trash) | `.trash` in the projects folder | |
| The settings file | `~/.ohs/config.toml` | `--config` or the `OHS_CONFIG` environment variable |
| The calibration of the scanner | `~/.ohs/calibration.json`, the previous version as `calibration.json.bak`, and a dated copy of every replaced file as `calibration.json.<time>.bak` (never deleted) | `paths.calibration` |
| The app's own data: the wizard's state, the simulator's calibration sandbox, presets | `~/.ohs/studio` | `paths.data_dir` |
| The app's log | `logs/studio.log` in the app's data folder | |
| The printables (board, tags, mask) | `~/OpenHandScan/printables` | `paths.printables_dir` |
| Calibration recordings, and scans made with the command line | `~/OpenHandScan/scans` (calibration captures in its `calibration` folder) | `paths.scans_dir` |

`~` is your home folder, for example `C:\Users\you` on Windows. All lengths in the files are in millimetres.

## Messages on this page

| Message | What it means | What to do |
|---|---|---|
| **Couldn't load the settings** | The engine did not send its settings. | Press **Try again**. The line under it says why. |
| **Couldn't save the setting:** … | The engine refused or could not save the change. | Read the reason that follows, then try again. |
| **Couldn't open the folder** | The file manager could not be opened. | Open the folder by hand; the places are in [Where files are kept](#where-files-are-kept). |
| **In the demo, no folder opens** | You are in demo mode. | With the app on your computer, the folder opens in your file manager. |
| **This computer: … Scans still work, with these limits:** | No graphics card is in use. | See [getting-started.md](getting-started.md#what-this-computer-can-do). |
| **Custom** (greyed out) under Line lasers | The settings file lists its own lasers. | Pick **Two (standard)** or **Four** to replace the list, or leave it. |
| **There is no API key for …** | Claude or ChatGPT is chosen, but no key is kept. | Paste the key in the Assistant box and click **Keep**. |
| **No model is chosen.** | The assistant does not know which model to ask. | Enter the model's name in the Assistant box. |
| **Studio could not reach …** | The model program or the service did not answer. | Local model: start the program and check the address. Claude or ChatGPT: check the internet connection. |
| **… did not answer in time.** | The answer took longer than the longest wait. | Try again, or raise **Longest wait**. Claude or OpenAI may still finish the question and charge for it. |
| **… did not accept the API key.** | The key is wrong or was withdrawn. | Enter it again in the Assistant box. |
| **Claude needs an extra part, the anthropic package, which is not there.** | The package is not installed. | Read the line under it, or choose another assistant. |
| **Meshing settings saved: the next mesh uses them.** | **Thin walls and edges** was saved. | Nothing. |
| **Line lasers saved: N lasers.** (with **Calibrate the lasers (the Lasers step in Setup) for the new ones.**) | The line lasers were saved; some have no calibration yet. | Run the Lasers step in Setup. |
| **Laser wiring saved: …** / **Laser brightness saved.** | The wiring switch or a brightness was saved. | Nothing. |
| **A scan is running.** (with **Stop the scan before changing the line lasers.**) | The line lasers or the camera cannot change during a scan. | Stop the scan, then change it. |
| **The … could not be saved to the settings file …** | The engine could not write the settings file. | Check that no other program has the file open and that it is not read-only. |
| **Live link: Offline** | The window has lost its live connection to the engine. | See [getting-started.md](getting-started.md#if-the-app-cannot-reach-the-engine). |

For problems not listed here, see [troubleshooting.md](troubleshooting.md).
