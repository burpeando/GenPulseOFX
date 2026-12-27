# Plugin <-> bridge-daemon contract

What the daemon must implement so the OFX plugin works. Source of truth: `src/Constants.h`, `src/DaemonClient.cpp`, `src/FrameFile.h`.

The host sends frame inputs and the user builds the workflow in the ComfyUI window. **Save result** reads the latest completed matching ComfyUI run; it does not submit or rerun the workflow.

## Transport
Windows named pipe `\\.\pipe\genpulse-daemon`, byte mode, one connection per request.
Message = `uint32 little-endian length` + UTF-8 JSON, request then reply. Reply max 1 MB.
The daemon must answer immediately (normal plugin requests give up after 1.5 s); long work happens in the background.

## Inputs and retention
Host image captures are written directly to
`<ComfyUI>/input/genpulse_<input_key>_<slot>.cbf`. The daemon converts stills to
32-bit EXR in that same folder, then removes the temporary
CBF. Sequence EXRs are captured directly in
`<ComfyUI>/input/genpulse_<input_key>_<slot>/` and renamed in place for ComfyUI's
sequence loader. The plugin viewer displays a contact sheet of connected
sources on a project-sized canvas with the project's pixel aspect ratio. In
Natron, its output format also follows the project rather than an input format.
Connected slots are packed in numeric order into an automatic near-square grid;
Source3 alone works without Source1 or Source2 and keeps its Source3 name.
Each source is centered and fitted to its cell without stretching or cropping,
leaving padding where necessary. Preview layout includes all connected slots
even while updating only one. Each ComfyUI EXR loader receives its original
source file, never the contact sheet; workflow output dimensions are unchanged.
The `comfy_input_keep` and `comfy_output_keep` settings
(default 25 each) independently limit recent GenPulse-owned input groups
and output runs. If `comfy_input_keep` is absent, it inherits the existing
`comfy_output_keep` value. Unrelated ComfyUI files and user-saved results are
never pruned.

`session_keep` defaults to 50 project/node records. Records contain metadata
and workflow copies; pruning them does not remove inputs, outputs, or saved
results. A saved project path and the node's persistent ID identify a record.
Save As creates a separate history. Unsaved projects have no persistent record.

The Settings language selector saves `language` as `en` or `es`. Restart Natron
to reload node labels. Some status messages, errors, and choice names remain in
English; choice names remain stable for existing projects.

## Frame format CBF1 (little endian)
`"CBF1"` | `uint32 width` | `uint32 height` | `uint32 channels = 4` | `float32 RGBA` interleaved, rows TOP-TO-BOTTOM (ComfyUI order).
Write to a `.tmp` sibling, then rename: the daemon must never see a partial file.

## Requests
`send` — prepare the frame in ComfyUI's input folder, tell the ComfyUI extension
to show it in an ACES IO EXR loader, and open the browser:

```json
{"v":1,"cmd":"send","key":"333ecfa0371e4ece",
 "session_id":"...","instance_label":"My GenPulse",
 "inputs":{"Image1":"C:\\...\\ComfyUI\\input\\genpulse_333e..._Image1.cbf"}}
```

For current plugin requests the daemon converts still images to **32-bit float
EXR**, appends the captured timeline frame to the filename, writes the result in
ComfyUI's `input` folder, and removes the temporary CBF. It does not stage
images in a separate bridge inbox or use ComfyUI's upload endpoint.

`session` — is this node’s ComfyUI workflow tab still open? Nodes with copied
session IDs are assigned distinct IDs when they first issue a command. A closed
workflow tab releases that node’s reference to its browser window; other nodes
using the same window remain connected. Each status check reconciles all tracked
ComfyUI windows and closes a window when no registered GenPulse workflow
still uses it.
On node destruction the plugin queues `close` with `"release":true`; the
daemon waits for earlier jobs for that session and skips shutdown if the
session never opened. Other node sessions remain active.

```json
{"v":1,"cmd":"session","session_id":"<uuid from node comfySessionId>"}
```

Reply `message` is `open` or `closed` for **that** session only. Optional
`"refresh":true` (sent by Check Status) bypasses the short refresh cache so the
reply reflects the ComfyUI tabs that are open right now. Checking status never
shuts ComfyUI down. Check Status reports a closed workflow instead of an older
job message, and reports when the live state cannot be checked. For an open
workflow, it shows the latest job message.

`health` — check connectivity to the configured ComfyUI server without
changing workflow tabs: `{"v":2,"cmd":"health"}`. A successful response has
`message` equal to `reachable` or `unreachable`; an inconclusive check such as
a timeout returns `status: "error"` and a diagnostic message. The plugin
requests this on Check Status and after a failed bridge job, not periodically.

GenPulse sessions share one browser window by default. The ComfyUI extension
creates and remembers a workflow tab for each session, and the daemon routes
updates and captures using an opaque window ID. If the installed ComfyUI
frontend cannot create workflow tabs, that session is moved to a dedicated
fallback window.

`close` — close this node's workflow tab and release its session. When other
sessions share the browser window, only that tab is closed and ComfyUI stays
open for them; when it is the last session, the window and ComfyUI are closed
(or all windows if `session_id` is omitted):

```json
{"v":2,"cmd":"close","key":"<unique job key>","session_id":"<uuid>"}
```

Keyed close requests return `queued` immediately and use normal `status` polling,
so a native dirty-workflow confirmation does not block the named-pipe handler.
Legacy unkeyed close requests remain synchronous.

Before deciding whether ComfyUI can be stopped, the daemon refreshes tracked
workflow sessions from ComfyUI so sessions that are no longer active do not
prevent closing it.

For shared windows, the frontend verifies the target against live workflow
identities and node ownership. Closing the active tab uses ComfyUI's native
close command, including its confirmation and surviving-graph load. Closing
a background tab snapshots that tab's stored graph and removes only that tab,
without switching the active graph. Native ComfyUI tab-close controls retain
their normal behavior. Both paths reconcile actual remaining tabs before
unregistering a session; failed, cancelled, or unverifiable closes keep live
tabs registered. Owned frontend close-error feedback stops daemon polling
without releasing another node's session.

Before closing a browser window, the daemon asks its GenPulse frontend to
suppress the browser's unsaved-workflow confirmation for that explicit close.
If the frontend does not acknowledge, the window is left open.

Status text is the bridge's live progress: each daemon phase sets a specific line
(reading, converting, saving, waiting for the ComfyUI page, ...). The plugin adds
`[N s]` when a line has stayed the same for 3 seconds. A failed job reports its
error followed by `(while: <last progress line>)`, so the message says what was
running when it failed.

Status replies may also include `message_code`, a stable identifier for a
GenPulse-owned message (for example `job.check_session`). The human-readable
`message` remains available for older clients and external error details.
An empty code means the message has no structured GenPulse identifier.
Saved images and sequences use `job.saved_image` and `job.saved_sequence`;
their displayed text includes the destination folder.

`open` and `update` accept the same optional `session_id` and `instance_label` fields as `send`.
An `update` request may include only the selected source in `inputs` and `input_spec`;
the ComfyUI workflow's other input nodes are left unchanged.
Updates are acknowledged by the matching ComfyUI session and window before the
daemon reports success. An input may change between image and sequence when its
loader connections can be transferred safely. Otherwise the original loader
and connections are kept, and Status recommends putting the new source on a new
input. Missing acknowledgements and frontend errors are reported as failures.

`session_record` checks for an editable saved workflow for a project/node.
If available, the plugin offers Restore or Start fresh. `restore` prepares
current inputs, waits for the node's tab and canvas, loads that workflow into
that tab, and updates matching input loaders without replacing user links.
The transient frontend error `getCanvas: canvas is null` is retried within a
bounded readiness wait. Missing/corrupt recovery data or a failed graph load
opens a fresh bridge workflow with the current loaders and result saver.
The plugin Status displays `could not recover workflow` and
explains that a fresh workflow was opened. If even the starter cannot be built,
the operation fails explicitly rather than reporting a restored workflow.

The extension snapshots editable, unsaved graph changes and captures the
outgoing graph before supported workflow-switch/close operations. Candidates
must pass node/link checks and an isolated graph save/reload check before
`workflow_snapshot` writes the existing project/node session record. The
temporary JSON is read back and verified before atomic replacement. Invalid
or unwritten candidates leave the previous saved workflow intact and notify
the user through plugin Status and diagnostic logs, not ComfyUI popups.
Snapshots are suppressed throughout graph loads and bridge-tab initialization;
native editable state is captured only when the graph and its owning tab agree.
This validates editability, not successful AI execution.
`recovery_workflow` is separate from completed-output metadata: saving edits
does not change `latest_run` or `saved_result`. A newer completed/saved run may
supersede an older recovery snapshot, but not edits captured after that run
was queued/captured. A fallback starter is not automatically saved over the
previous good recovery snapshot.

Each input has a node/project-scoped cache key. Still keys include the bounds
and every pixel of the full-resolution image; sequence keys include every
full-resolution frame and its host frame number, range, and padding. Existing
CBF/EXR files are reused only when their decoded contents match the current
source exactly; missing or invalid files are rewritten. The request key remains
node-wide, but changing one input does not change the cache paths for the
other inputs.

Before fetching any source image, Open/Send, Restore, and Update ask the Natron
hook for per-slot metadata identities. `input_cache` returns a `missing_slots`
string such as `|Source3||Source64|`; an empty string means all requested
inputs are reusable. All 64 slots are supported without numeric-mask precision
loss. `only_slot` restricts individual-input updates.

Prepared-input manifests live in the existing session record under
`prepared_inputs`. `input_identity` carries the current per-slot identities.
Entries record the prepared file paths, cache keys, format, complete sequence
range, and file size/timestamps. A verified hit uses the prepared EXRs directly:
no source-image fetch, render/capture, CBF read, EXR conversion/write, or
sequence re-preparation. Mixed requests export only missing, changed, or
unverifiable slots. Prepared files are protected from retention while in use.
Known metadata identities are rechecked before submitting the request;
detected edits during capture abort the operation instead of attaching a
stale identity. Unverifiable sources are never added to the reusable manifest.

Metadata-only verification is deliberately conservative. It currently covers
static Constant, Reformat, Transform, Grade, Blur, Merge, and OIIO/PNG reader
graphs with readable persistent parameters, relevant project/export settings,
and available external-file attributes. Natron's built-in Read wrapper is
supported only with those decoders. Project-path aliases are resolved before
file checks; OCIO configurations include metadata for their config-directory
files so LUT edits invalidate reuse. Animated/expression-driven parameters,
unsupported plugins, missing hook/identity, missing or modified prepared files,
and legacy records without manifests use the export path. Identities are
host-process scoped, so reopening Natron revalidates by exporting once.
Source files are checked by metadata, not decoded or pixel-hashed on this
fast path; changes that deliberately preserve all file attributes are outside
that identity guarantee. The normal export path still fingerprints pixels.
Cached sequences refer to their prepared `plate` filenames, not the original
host-numbered capture names.

Current `input_spec` entries include a `cache_key` (16 hexadecimal characters)
for each per-source cache path, for example:
`"Source3":{"kind":"image","frame":1,"cache_key":"ec83a1b28dc1e95d"}`.
The daemon validates the exact slot/key path inside the configured ComfyUI
input directory and uses that same key for the converted EXR. Sequence
directories use the same per-slot key. When `cache_key` is absent, the request
key is used for compatibility with existing and full-resolution fallback
requests. The job key remains node-wide and is not the per-source path key.

The daemon rejects simultaneous use of the same saved project/node identity by
different live sessions to avoid mixing their records. This is a safeguard, not
independent history for simultaneous copies of the same project in two hosts.

`status`: `{"v":1,"cmd":"status","key":"..."}`

`stop` — stop the current ComfyUI execution, clear queued ComfyUI prompts, and
cancel pending bridge jobs without closing the ComfyUI process or window:

```json
{"v":2,"cmd":"stop"}
```

`save_result`: `{"v":2,"cmd":"save_result","key":"...","session_id":"...","instance_label":"...","dest_root":"D:\\\\parent\\\\of\\\\project","plate_name":"ShotA","output_spec":{"kind":"sequence","first":1,"last":10,"start_number":1001,"padding":4}}`

Save result **never starts ComfyUI or opens its browser window**. The bridge
daemon may start to read local metadata. When ComfyUI is already reachable,
Save result captures the active workflow and API prompt, finds the latest
completed run with that prompt, then copies the existing ComfyUI outputs into a
`GenPulse_Results/<plate_name>` folder. If the saved workflow and every
output file match an existing result, that folder is reused and the status is
`Result already exists in folder`; otherwise a numbered folder is created.
It also writes that run's editable GUI workflow as `workflow.json` beside the
output. No render, upload, or new prompt submission occurs in this operation.

The current ComfyUI extension also watches submitted, session-tagged prompts and
asks the daemon to record successful completions. If ComfyUI is closed after
the completion was recorded, Save result can copy its recorded files or reuse
the matching saved result. A missing latest file is reported rather than
silently substituted with an older run. This requires the updated extension to
be installed and running and the daemon to acknowledge the record before
ComfyUI closes. Older, unrecorded completions cannot be recovered. Completed
but unsaved outputs are tracked for output retention and referenced in place;
their source files must still exist when they are saved. Active copies and
output folders belonging to open bridge sessions are protected from pruning.
Missing/busy/disconnected pipe connections are retried for a bounded period,
using the same recording request identity. Repeated `record_run` requests
acknowledge the existing queued/running/completed job. If recording ultimately
fails, plugin Status explicitly reports that the output was generated but recovery
metadata was not saved and the previous workflow was kept. The warning is
returned through session-status refresh to the plugin. GenPulse-generated
warnings do not open ComfyUI toasts or dialogs; native ComfyUI and other
extensions' notifications and confirmations remain unchanged. Save Result can
still find the matching live completed run; its success is independent of
the earlier automatic recording attempt. No persistent replay queue or
automatic daemon/ComfyUI restart is implied by these retries.
Offline saving requires the saved project's node record. Missing identity,
completion metadata, or latest output files produce an explicit error without
starting ComfyUI. A matching saved result is reused only in the requested save
location; changing that location copies the latest result there, using an
existing saved copy if the original ComfyUI output has already been cleaned up.

On done, the reply includes `saved_dir` and `plate_path` for Natron Read. For a
saved sequence, `plate_path` is a padded frame pattern (for example
`ShotA.%04d.exr`) so Natron reads the whole sequence. Files are copied, not
moved, and saved result folders are not removed by Comfy output retention.
The Natron hook and plugin use process-start-specific files for Read insertion,
project discovery, sequence capture, and hook errors so that separate Natron
processes do not consume each other's requests. Hook error files are JSON with
`message_code` and `message` fields; the code identifies timer failures
independently of their display text. Deploy the new plugin and hook together
before restarting Natron. Request and acknowledgement envelopes match the host
identity, node owner, and unique request ID. A Read
request is marked as processing before `createReader`; if Natron restarts in
that window, the hook reports an uncertain outcome instead of replaying the
insertion. After updating the hook, restart Natron before using automatic Read
insertion. Full-resolution and slice requests also carry a live node nonce in
their filenames. The hook selects one request at a time for each capture type
and only triggers or renders the named node; a missing node is an error. The
plugin uses only matching acknowledgements, and project discovery accepts a
project path only from a live, identity-validated hook heartbeat. On Windows,
the process identity combines the PID and process creation time to prevent a
stale request being consumed after PID reuse.
When the ComfyUI saver exposes a known file color space, the Natron Read node's
File Colorspace is set to match it. The machine config's `color_space_aliases`
maps canonical names to ordered host option aliases, matched by normalized exact
name, and are edited in GenPulse Settings (one `name = alias, alias` line each).
Unknown, ambiguous, or unavailable spaces leave Natron's default unchanged
and report the fallback in the GenPulse node's Status.

Still inputs are fetched over their full region of definition and checked
against the expected pixel dimensions before export. Sequence inputs are
captured one host frame at a time across the configured first-to-last range;
each frame is checked the same way, and a resolution mismatch stops the send
with actual and expected dimensions in the status. The plugin first captures
the whole range while handling the button click, where Natron hands out
full-resolution images as it does for a still. If the host refuses that, capture
continues from `render()`, which only accepts renders at full scale: below 100%
viewer zoom it sets `"blocked":1` in the process-specific full-resolution request and shows
a 100% viewer-zoom prompt in Status. While blocked, the
Natron hook shows a similar prompt in red bold in the node's `userTextArea`, turns
the node red, and restores both when capture continues or ends.

Temporary input files are replaced with a retry of up to about 15 seconds (then
a copy) because virus scanners can hold large new files briefly; leftover
`*.tmp.*` files next to the target are removed before the next write.

`send` replaces this node’s ComfyUI workflow tab with a blank bridge workflow
when the extension receives `replace_workflow: true` on `/genpulse/arm`.
Current requests require ComfyUI-ACES-IO and create its EXR loader and saver for
both images and sequences. Loader mode is `single` for a still or `range` for a
sequence. Sequence filenames and loader frame numbers use the host timeline
range; the loader preview FPS comes from the host project. The first loader's
`first_frame` output is connected to the saver's `start_frame`, if an input
exists. Loader colorspace and output transform, and saver input transform and
colorspace, are `Output - sRGB`; they only apply if an OCIO config is connected.
Inputs are written directly to
the configured ComfyUI `input` folder; sequence outputs are written to a
GenPulse-owned directory under ComfyUI `output`. Save result copies output
files directly from ComfyUI into `GenPulse_Results`. The configured input
and output limits retain their respective GenPulse-owned groups and runs.

## Protocol v2

Daemon accepts `v` 1 or 2. The plugin sends **v2** when using current builds.

`send` and `update` may include:

- `input_spec` — per-slot `{ "kind": "image" }` or `{ "kind": "sequence", "first", "last", "start_number", "padding" }`
- Current requests add `"io_format":"aces_exr"`, project `fps`, and image
  `frame` metadata; older requests retain their legacy behavior.
- `inputs` — image slots: path to one temporary `*.cbf`; sequence slots: directory of host-frame `*.exr` files inside ComfyUI `input`

`save_result` accepts `session_id`, `instance_label`, `plate_name`, `dest_root`,
and `output_spec` (`{ "kind": "image" }` or sequence range fields). The
`comfy_output_keep` setting retains that many tracked source output runs;
every frame of a sequence is treated as one run and pruned together.

## Replies
`{"status":"queued|running|done|error|unknown","message":"human readable"}`
