# GenPulse technical documentation

For the user-facing overview, see [README.md](README.md).

GenPulse is an OpenFX plugin that connects compositing workflows to ComfyUI.
It sends images or sequences to ComfyUI workflows and brings generated
results back into the host. A Python bridge and a ComfyUI custom node are
included in this repository.

Created by Mildred. GenPulse is licensed under the [MIT license](LICENSE).
The bundled OpenFX SDK has its own license.

## Supported hosts and platform

The Windows plugin and installer target 64-bit systems and support:

- Nuke
- Natron
- DaVinci Resolve (Fusion page)

In Resolve, the GenPulse Fusion script must be started once per session; see
the installation instructions below. Host version compatibility has not been
specified. macOS and Linux installation are not documented or verified here.

## Requirements

To use GenPulse:

- Windows, a supported host, and an existing ComfyUI installation.
- ComfyUI's Python environment with the packages listed in
  [requirements.txt](requirements.txt).
- [ComfyUI-ACES-IO](https://github.com/BISAM20/ComfyUI-ACES-IO) for new image
  and sequence workflows.

The Windows installer can install the Python packages and ComfyUI-ACES-IO; it
does not install ComfyUI itself.

To build the plugin and installer from source:

- Git, CMake 3.25 or newer, and Visual Studio C++ build tools with a C++17
  compiler and Windows SDK.
- Inno Setup 6 to create the Windows installer.

The modified OpenFX SDK is included in `openfx`; its changes and licenses are
described below.

## OpenFX SDK modifications

The included `openfx` sources are based on AcademySoftwareFoundation/OpenFX
commit `6e81b934556ad8f30987009d85341b51d993cb16` and contain changes to
its C++ support library:

- `Support/Library/ofxsImageEffect.cpp` and `Support/include/ofxsImageEffect.h`
  add `ClipPreferencesSetter::setNatronOutputFormat`, used to set Natron's
  output format.
- `Support/Library/ofxsParams.cpp` and `Support/include/ofxsParam.h` add
  `Param::setIsHidden`, used by GenPulse to hide disconnected input controls
  in Nuke. The same source file also changes `setPageParamOrder` so property
  access failures are logged without throwing an exception.

`Documentation/build.sh` also has a spelling change in a comment; it does
not affect the plugin. GenPulse depends on the added functions and will not
compile against the unmodified SDK without adapting its code. Preserve the
support-library changes when updating or distributing OpenFX, and test the
plugin in each supported host. The SDK and its support library retain their
own BSD 3-Clause licenses.

The modified sources are included in this repository. Referencing only the
original base commit as a submodule would omit these changes.

## Build and install on Windows

After the repository is published, clone it and open its directory in a Visual
Studio Developer PowerShell configured for 64-bit builds:

```powershell
git clone https://github.com/burpeando/GenPulseOFX.git
cd GenPulseOFX
```

Configure the build directory, build the Release plugin, and package the
installer:

```powershell
cmake -S . -B build -G "NMake Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_CXX_FLAGS=/D_SILENCE_EXPERIMENTAL_COROUTINE_DEPRECATION_WARNINGS
.\scripts\rebuild-and-sync.ps1
.\installer\build-installer.ps1
```

The compiler flag suppresses an experimental coroutine deprecation error in
the Windows SDK headers with recent MSVC versions.

Run `dist\GenPulse-0.7.0-Setup.exe`. Setup asks for administrator permission
because it copies `GenPulseOFX.ofx.bundle` to
`%CommonProgramFiles%\OFX\Plugins\`. Building the exe needs Inno Setup 6
(`ISCC.exe`). The packaged folder still includes the PowerShell fallback
`Install-GenPulse.cmd`.

The installer artwork and icon are in `installer\GenPulse-Wizard.png`,
`installer\GenPulse-Logo.png`, and `installer\GenPulse-Setup.ico`.

ComfyUI must already be installed. Setup does not install ComfyUI itself.
Choose the ComfyUI folder once in the installer. Setup writes
`%LOCALAPPDATA%\GenPulse\config.json`, and the plugin Settings dialog reuses
that folder, Python and bridge path.

If you later install another host, run the same installer again. It detects the
new host, adds only the missing hook, and keeps existing `menu.py`, `initGui.py`
and `config.json` preferences.

In DaVinci Resolve the hook stays manual. After setup, open the Fusion page and
run **Workspace > Scripts > GenPulse > genpulse_fusion** once per Resolve
session.

### Installer functions

Keep this list when writing a future installer. A new setup must still do every
item, or the plugin will look installed and then fail in a host.

1. Require administrator permission for the OFX copy, and keep the original
   user's `%USERPROFILE%`, `%APPDATA%` and `%LOCALAPPDATA%` even after elevation.
2. Find `GenPulseOFX.ofx.bundle` beside the packaged setup or in `build\`.
3. Copy the whole bundle to `%CommonProgramFiles%\OFX\Plugins\GenPulseOFX.ofx.bundle`,
   including the `.ofx`, Resources, hooks, sounds, icons and `Contents\Resources\bridge`.
   Skip `__pycache__`, `.pyc` and `.copied`.
4. Detect Nuke, Natron and DaVinci Resolve from the uninstall registry and the
   usual folders on every fixed drive.
5. If a host is missing or lives on another drive, let the user Browse to
   `Nuke*.exe`, `Natron.exe` or `Resolve.exe`, and allow skipping a host.
6. Install the Nuke hook by creating or patching `%USERPROFILE%\.nuke\menu.py`
   with one marked block that adds the bundle `Contents\Resources` path and
   imports `genpulse_nuke`. Do not delete the rest of `menu.py`. Re-running
   setup must replace that block, not duplicate it.
7. Install the Natron hook by copying `natron_initgui_snippet.py` to
   `%LOCALAPPDATA%\GenPulse\` and appending one loader to
   `%USERPROFILE%\.Natron\initGui.py`. Remove older ComfyBridge or GenPulse
   loader lines first. Re-running setup must not duplicate the loader.
8. Copy `genpulse_fusion.py` to
   `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\GenPulse\`
   so Resolve shows **Workspace > Scripts > GenPulse > genpulse_fusion**.
   Do not auto-start the Resolve hook and do not install a `.scriptlib`.
9. Detect ComfyUI from existing `config.json`, `GENPULSE_COMFY_DIR`, or
   `ComfyUI` / portable folders on each fixed drive. If it is elsewhere, let
   the user Browse to the folder that contains `main.py` and `custom_nodes`.
10. Ask for the ComfyUI folder only once. Write or merge
    `%LOCALAPPDATA%\GenPulse\config.json` with `comfy_dir`, detected
    `comfy_python` (`venv`, `.venv` or `python_embeded`), the same
    `daemon_python`, `daemon_src` pointing at the installed bundle bridge,
    and the same defaults Settings uses. Prefill ComfyUI from an existing
    config on reinstall. Do not overwrite language, retention, color aliases
    or other saved preferences. Update `comfy_dir` only when the user chooses
    another folder. Always refresh `daemon_src` to the installed bridge.
11. Copy `bridge\GenPulse` to `<ComfyUI>\custom_nodes\GenPulse\`.
12. Install `requirements.txt` into ComfyUI's Python: `requests`, `pillow`,
    `numpy` and `OpenEXR`.
13. Check for the ComfyUI-ACES-IO EXR loader implementation. If selected and
    missing, install https://github.com/BISAM20/ComfyUI-ACES-IO into
    `custom_nodes\ComfyUI-ACES-IO` and install its requirements and
    `opencolorio>=2.3.0` into ComfyUI's Python. If it is already present,
    leave it. Report errors instead of claiming installation succeeded.
14. Allow a reinstall or repair run: update the bundle, refresh hooks and the
    ComfyUI extension, detect hosts added later, and keep user files that are
    not GenPulse's.
15. Warn if Nuke, Natron or Resolve is running, because the `.ofx` copy can fail
    while a host has the plugin loaded.
16. Copy the uninstall scripts to `%LOCALAPPDATA%\GenPulse\installer\` and
    register **GenPulse OFX** in Windows Apps & Features. The `.exe` setup
    uses the Inno Setup uninstaller for that entry.
17. Uninstall must remove the OFX bundle, the Nuke `menu.py` block, the Natron
    loader and copied snippet, the Resolve hook file, and
    `custom_nodes\GenPulse`. It must keep `config.json`, logs, saved results,
    other `menu.py` / `initGui.py` content, and ComfyUI-ACES-IO.
18. After install, tell the user to restart Nuke and Natron, restart ComfyUI if
    it was open, and start the Resolve hook from the Scripts menu.
19. In the `.exe` wizard, do not expand `{app}` until files have been copied.
    Host detection runs from the temporary `{tmp}` scripts. Expanding `{app}`
    earlier raises Inno Setup runtime error 485.
20. After the language dialog closes, show a wait window that says setup is
    searching for hosts. Keep that window visible until detection finishes,
    then open the Hosts page.

`.\installer\test-installer.ps1` checks the hook, config and path helpers
without writing to Program Files. A future installer must still produce a
Windows `.exe` that the user can run, not only a `.cmd` or `.ps1` launcher.

The node's **Controls** page contains the existing workflow controls. Use the
**Settings** page to open the existing configuration dialog, see the installed
version and find tutorials and releases. The
**Debug** page opens the `input` and `output` folders under the configured
ComfyUI directory. The `GENPULSE_COMFY_DIR` environment variable overrides
that directory, as it does for input capture. Missing folders are not created.
In Nuke, these are group tabs inside the plugin's main properties panel;
Nuke's built-in Node tab remains separate.
In Nuke, connected input controls each appear in an expandable group so that
disconnected inputs do not leave gaps in the panel. Natron's layout is unchanged.
In DaVinci Resolve, GenPulse provides five optional image inputs, each with its
own image/sequence mode and update control. Its normal OFX node declares
collapsible Controls, Settings and Debug groups for Fusion. Nuke and Natron
retain 64 inputs.
Fusion's Settings group shows the update status, installed version and credits
in read-only text fields. Fusion hides two spacer rows between Output and the
sequence frame range. With no inputs connected, Open in Comfy opens a
starter workflow immediately even when Output is Sequence; no input EXRs need
to be rendered.
In Fusion, First frame and Last frame accept values from -1,000,000,000 to
1,000,000,000; their slider range is 0 to 100. Enter values outside the slider
range in the number field.
Fusion rounds fractional First frame and Last frame values to the nearest whole
frame (halfway values round away from zero).

Open in Comfy shows a Pulse message while checking the connection and when the
workflow is ready. Close reports the time of death only when a local ComfyUI server's
shutdown can be verified; closing one node's tab does not imply server shutdown.
If shutdown cannot be verified, the status says so instead.
Deleting a node also closes its ComfyUI session, without closing other nodes'
sessions.

The Controls page also shows an ECG Pulse indicator. Fusion displays a
three-line text trace in a read-only field, with spacing adjusted for a
proportional font. Fusion's animation uses approximate character widths, so
alignment can vary with the host font. Other hosts display the original
three-line waveform. New waveforms
slide in from the right, replacing the previous waveform. A low pulse appears
while opening or after an error, a high pulse after a successful operation or
connection, and a flat line when disconnected. Operation results remain for
one second after their entrance before returning to the connection state. The
indicator is static between changes. External disconnection is detected on a
status check or a failed bridge operation, not by continuous health polling.
Check Status uses the check result rather than a separate checking waveform.
Closing one node's tab does not by itself mean the server is disconnected.
On Windows, Natron uses fixed-width text and adjusted spacing to keep the three
rows synchronized. Fonts, alignment and multiline display size depend on the host.
Nuke uses a compact fixed-width label with a blank padding row; its animation
requires the Nuke Python hook described below. Without the hook it stays flat.
On Windows, the hook also converts backslashes in the Save path to forward
slashes before Nuke evaluates the path. Install the hook to use either separator;
without it, enter forward slashes.
The hook also applies Nuke's project first and last frames when **Use project
range** is clicked.
In Nuke, the update notice uses a read-only field.
Restart the GenPulse bridge after installing an updated bundle so it supports
the Pulse connection check.

### Nuke hook

The Windows installer writes this hook. The bundle includes
`Contents/Resources/genpulse_nuke.py`. If you install by hand, add the bundle's
`Contents/Resources` directory to Nuke's Python plugin path and import the hook
from your existing `.nuke/menu.py` (create it if needed; do not replace its
other contents). For a default Windows installation:

```python
import nuke
nuke.pluginAddPath(r"C:\Program Files\Common Files\OFX\Plugins\GenPulseOFX.ofx.bundle\Contents\Resources")
import genpulse_nuke
```

On macOS or Linux, substitute the actual installed bundle's resources path.
Restart Nuke after updating both the bundle and hook. The plugin publishes a
snapshot of upcoming waveform frames only when the pulse state changes. The
Python timer plays this snapshot and only writes changed display text; it never
executes a Nuke button or command or calls the plugin to advance the animation.
Nuke's snapshot-change notification starts playback. The animation timer stops
after the last frame of every active node; it does not poll or scan the node
graph while idle. Playback visits only nodes with unfinished animations.
The separate 400 ms native status/job-completion timer is unchanged and remains
available to receive results and trigger the next animation.
Display updates pause during rendering, modal dialogs and GenPulse callbacks,
and nested timer calls are ignored. Save-path normalization runs on path changes,
not animation ticks.
With the current hook, sequence exports run in short main-thread slices so Nuke
can repaint between frames. Slices pause during rendering, modal dialogs and
GenPulse callbacks. A separate timer checks the hidden export request on tracked
GenPulse nodes while any are open; it stops when the last node is deleted. This
allows native plugin requests to be detected even when Nuke does not issue a
Python knob-change notification. If the hook is unavailable when an export starts, the
existing all-at-once export and its progress window remain the fallback. If an
active sliced export fails or stalls, Status
reports the error rather than starting another export inside a timer callback.
After a successful Save result, the Nuke hook inserts a Read node for the saved
image or sequence, sets the sequence range from the saved frames, and selects
the recorded output color space when it matches Nuke's options or configured
`color_space_aliases`. If the space cannot be matched, the Read keeps Nuke's
default and the status reports a warning. Without the hook, the result is still
saved, but no Read is inserted.
The hook runs on Nuke's main thread and reports errors in the Script Editor;
if playback fails, its timer stops and pending animation frames are discarded.
It does not change Natron. An old hook must not be used with the updated bundle:
it still attempts the unsafe recurring button execution. The hidden legacy ECG
button remains for script compatibility but no longer performs an action.

### DaVinci Resolve/Fusion hook

The Windows installer copies the hook into the Resolve Scripts folder. The
bundle includes `Contents/Resources/genpulse_fusion.py`. If you install by
hand, copy it to
`%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Comp\GenPulse\`
(create the `GenPulse` folder if needed), then restart Resolve. In the Fusion
page, run **Workspace > Scripts > GenPulse > genpulse_fusion** once per
Resolve session to start the hook. The installer does not start this hook
automatically. While it is running, Save result imports the
saved image or sequence into the project media pool and adds a `MediaIn` node
for it to the active Fusion composition. The hook also syncs GenPulse node
names for ComfyUI workflow tabs; allow a polling interval after creating or
renaming a node before opening its workflow. Without the hook, the tab uses the
available OFX label instead. The hook reports insertion errors in
the node's Status field. If the hook is not running, the output is still saved
and Status instructs you to run the hook. Sequences must have consecutive
frames and the Media Pool's **Show Individual Frames** option must be off.
Replace any older installed copy of the hook when updating the plugin.

Fusion inputs are exported from node renders, not from the Open in Comfy or
Update inputs button callback. With the Fusion hook running, it first requests
a full-resolution targeted render of GenPulse, without changing the viewer or
playhead. For a sequence, it requests the frames as a batch; if some frames are
missing it requests the remainder. If Fusion cannot render the node or does not capture the frame, the
hook reports the fallback in Status and displays GenPulse in the first viewer;
for sequences it then advances the playhead through the requested frames.
Keep the Fusion composition active. For viewer fallback, use full-resolution
viewer renders. Without the hook, display the node in a viewer manually;
sequence capture also requires advancing through the range.
With no inputs connected, Open in Comfy still opens the starter workflow
immediately.

When GenPulse opens a new ComfyUI window, it closes unrelated restored workflow
tabs after loading the requested workflow. Unsaved edits in those restored tabs
are discarded; saved workflow files are not deleted. Workflows opened later and
other active GenPulse node tabs are kept. This requires a ComfyUI frontend that
exposes workflow-tab restoration status.

Choose English or Spanish in the configuration dialog and restart the host to
apply the language to node labels and hints.

Status-message customization is split between these source files:

- `src/StatusMessages.h`: plugin messages. Each `Message` contains a code,
  English text and Spanish text, in that order. Edit only the last two strings.
  Keep spaces at the edges of message fragments.
- `daemon/status_messages.py`: bridge job messages and translations. Edit
  `english`, `spanish` and, where present, `spanish_with_phase`; leave `code`
  unchanged. Preserve named placeholders such as `{folder}`.
- `core/status_messages.py`: messages shared by the bridge and core operations.
  Edit `english` and `spanish`, keeping codes and placeholders unchanged.
- `resources/natron_initgui_snippet.py`: the `_STATUS_MESSAGES` section contains
  English Natron hook text; leave its dictionary keys unchanged. These hook
  messages did not previously have separate Spanish translations.

Some messages remain outside these catalogs, and
details supplied by the host, operating system or ComfyUI are not editable
here. Rebuild and deploy the bundle and restart the host after making changes;
an installed Natron hook also needs to be updated from the changed snippet.
The plugin and Natron hook must be updated together: their hook-error file now
uses coded JSON rather than plain text. Stop the old bridge and replace the
installed hook before restarting Natron.

On Windows, the plugin's settings and export progress windows follow the system
light or dark app preference and use system colors in high-contrast mode.
Natron messages and Windows file pickers retain their own appearance.
When launching ComfyUI on Windows, the bridge clears the inherited DLL search
directory in the ComfyUI process to avoid conflicts with host libraries.

The plugin checks the public GitHub releases for updates in the background when
a node is opened. It sends a request for release metadata to GitHub; it does not
send project files, images or ComfyUI configuration. A notice appears when a
newer stable version is available. The releases button opens the browser; it
does not download or install anything. Offline, rate-limited, malformed-release
and no-public-release states are shown separately from an up-to-date result.
Release tags must use `vMAJOR.MINOR` or `vMAJOR.MINOR.PATCH` (the `v` is
optional); the current OFX major/minor version is compared with patch zero.

## Tests

From the repository root, one command rebuilds the C++ test executables and runs every
suite selected for this machine:

```
.\scripts\run-tests.ps1
```

The default run is the unit and component layers. Each suite is listed in
`tests/suite.json` with a layer (`unit`, `component`, `integration`, or
`visual`), an operating system (`any`, `windows`, `macos`, or `linux`), and a
host (`any`, or a host name such as `natron`). A suite that does not match the
run is counted as skipped. Host loads and visual checks stay out of the default
run:

```
.\scripts\run-tests.ps1 -Layer integration -Host natron
.\scripts\run-tests.ps1 -Layer integration -Host nuke
.\scripts\run-tests.ps1 -Layer all
.\scripts\run-tests.ps1 -Os windows
```

Put new tests in `tests/` and add a row to `tests/suite.json`. A suite must run
without a host unless its `host` field names one. The C++ executables stay out
of the plugin build; `genpulse_tests` builds them, and CTest runs them.
The Windows installer helper tests are `tests.test_installer`. They call
`installer\test-installer.ps1` and do not install into Program Files.
For Nuke integration tests, set `GENPULSE_NUKE_EXE` to the Nuke executable and
`GENPULSE_OFX_BUILD` to the directory containing the plugin bundle. If another
copy of the plugin is installed, make sure Nuke loads the build being tested.
