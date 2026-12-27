# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


_SCRIPT = r"""
import os
import html
import json
import time
import nuke
try:
    from PySide6.QtCore import QCoreApplication
except ImportError:
    from PySide2.QtCore import QCoreApplication

expected_pulse = ('<span style="font-family:Consolas;font-size:6px">' +
                  '&nbsp;' * 32 + '<br>' + '&nbsp;' * 33 + '<br>' +
                  '_' * 33 + '<br>' + '&nbsp;' * 33 + '</span>')
low_rows = (' ' * 33, r'_/\____  /\______/\____  /\______',
            ' ' * 7 + r'\/' + ' ' * 14 + r'\/' + ' ' * 8)
low_pulse = ('<span style="font-family:Consolas;font-size:6px">' +
             '&nbsp;' * 32 + '<br>' +
             '<br>'.join(row.replace(' ', '&nbsp;') for row in low_rows) + '</span>')
nuke.pluginAddPath(os.environ["GENPULSE_NUKE_HOOK_DIR"])
import genpulse_nuke

genpulse_nuke.start()
old_timer = getattr(QCoreApplication.instance(), "_genpulse_ecg_timer")
genpulse_nuke.start()
assert not old_timer.isActive()
assert not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
node = nuke.createNode(os.environ.get("GENPULSE_NUKE_NODE", "GenPulse"), inpanel=False)
other = nuke.createNode(os.environ.get("GENPULSE_NUKE_NODE", "GenPulse"), inpanel=False)
QCoreApplication.processEvents()
assert node["genPulseNukeSliceReady"].value()
node["genPulseEcgBusy"].setValue(True)
node["genPulseNukeSliceRequest"].setValue("slice-probe")
deadline = time.monotonic() + 2
while time.monotonic() < deadline:
    QCoreApplication.processEvents()
    if node["genPulseNukeSliceAck"].value():
        break
    time.sleep(0.01)
assert json.loads(node["genPulseNukeSliceAck"].value())["status"] == "paused"
node["genPulseEcgBusy"].setValue(False)
deadline = time.monotonic() + 2
while time.monotonic() < deadline:
    QCoreApplication.processEvents()
    if json.loads(node["genPulseNukeSliceAck"].value())["status"] == "running":
        break
    time.sleep(0.01)
assert json.loads(node["genPulseNukeSliceAck"].value())["status"] == "running"
node["genPulseNukeSliceRequest"].setValue("")
assert not genpulse_nuke._SLICES
knobs = node.allKnobs()

def index(name):
    matches = [i for i, knob in enumerate(knobs) if knob.name() == name]
    assert len(matches) == 1, (name, matches)
    return matches[0]

def tab(label):
    matches = [i for i, knob in enumerate(knobs)
               if knob.Class() == "Tab_Knob" and knob.label() == label]
    assert len(matches) == 1, (label, matches)
    return matches[0]

controls, settings, debug, node_tab = (tab(name) for name in
                                      ("Controls", "Settings", "Debug", "Node"))
assert controls < index("outputMode") < index("sequenceFirst") < index("status") < index("pulse") < settings
assert node["pulse"].Class() == "Text_Knob"
assert node["pulse"].value() == expected_pulse
node.forceValidate()
assert node["pulse"].value() == expected_pulse
for slot in range(1, 65):
    group = index("Source" + str(slot))
    assert knobs[group].Class() == "Tab_Knob"
    assert node["inputMode" + str(slot)].label() == "Type"
    assert controls < group < index("inputMode" + str(slot)) < index("updateInput" + str(slot)) < index("sequenceFirst")
assert any(knob.Class() == "Tab_Knob" and knob.name() == "Per-input mode"
           for knob in knobs[controls:index("inputMode1")])
for name in ("settings", "displayInputNames", "tutorialLink", "releasesLink", "pluginUpdateNotice"):
    assert settings < index(name) < debug, name
for name in ("sequenceLast", "sequencePadding", "send", "updateInputs", "stopProcesses",
             "saveResult", "savedTo", "plateName", "openSavedFolder", "closeComfy", "refresh"):
    assert controls < index(name) < settings, name
assert debug < index("comfyInputsFolder") < index("comfyOutputsFolder") < node_tab
assert index("useProjectSequenceRange") < index("sequenceFirst") < index("sequenceLast")
for name in ("useProjectSequenceRange", "sequenceFirst", "sequenceLast"):
    assert node[name].getFlag(0x1000), name
for name in ("releasesLink", "comfyOutputsFolder", "updateInputs", "stopProcesses",
             "saveResult", "status"):
    assert not node[name].getFlag(0x1000), name

other["genPulseEcgBusy"].setValue(True)
nuke.root().setModified(False)
node["comfyInputsFolder"].execute()
assert not node["genPulseEcgBusy"].value()
assert not nuke.root().modified()
time.sleep(0.1)
genpulse_nuke._tick()
assert [genpulse_nuke._pulse_label(frame) for frame in
        json.loads(node["genPulseEcgFrame"].value())["frames"]] == [expected_pulse]
assert node["pulse"].value() == expected_pulse
other["genPulseEcgBusy"].setValue(False)
nuke.root().setModified(False)
frames = set()
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    QCoreApplication.processEvents()
    frames.add(node["pulse"].value())
    if (node["pluginUpdateNotice"].value() != "Checking for updates..." and
            low_pulse in frames and node["pulse"].value() == expected_pulse and
            not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()):
        break
    time.sleep(0.05)
assert len(frames) >= 8 and low_pulse in frames, frames
assert all(frame.startswith('<span style="font-family:Consolas;font-size:6px">') and
           frame.count('<br>') == 3 for frame in frames), frames
for frame in frames:
    rows = frame.split('>', 1)[1].rsplit('</span>', 1)[0].split('<br>')
    assert [len(html.unescape(row)) for row in rows] == [32, 33, 33, 33], rows
assert node["pulse"].value() == expected_pulse
assert other["pulse"].value() == expected_pulse
assert not nuke.root().modified()
assert not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
assert not genpulse_nuke._ANIMATIONS
notice = node["pluginUpdateNotice"].value()
assert (notice in ("No newer version available.",
                   "No public release found; check the repository.",
                   "Could not check for updates; visit the releases page.")
        or notice.startswith("NEW VERSION AVAILABLE! ")), notice

# The separate native status timer must publish another result and wake ECG
# playback after its timer has stopped, without Python polling for snapshots.
previous_snapshot = node["genPulseEcgFrame"].value()
node["comfyInputsFolder"].execute()
assert not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
frames = set()
deadline = time.monotonic() + 10
while time.monotonic() < deadline:
    QCoreApplication.processEvents()
    frames.add(node["pulse"].value())
    if (node["genPulseEcgFrame"].value() != previous_snapshot and
            low_pulse in frames and node["pulse"].value() == expected_pulse and
            not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()):
        break
    time.sleep(0.05)
assert node["genPulseEcgFrame"].value() != previous_snapshot
assert low_pulse in frames
assert node["pulse"].value() == expected_pulse
assert not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
assert not genpulse_nuke._ANIMATIONS
assert not nuke.root().modified()

# Exercise a native node callback with nested event processing while the ECG
# timer is running. The animation must not execute another Nuke button.
tracker = nuke.nodes.Tracker4()
probe = nuke.PyScript_Knob("ecgNativeCallback", "ECG native callback")
tracker.addKnob(probe)
probe.setCommand(
    "import time\n"
    "from " + QCoreApplication.__module__ + " import QCoreApplication\n"
    "import genpulse_nuke\n"
    "deadline = time.monotonic() + 0.3\n"
    "while time.monotonic() < deadline:\n"
    "    genpulse_nuke._tick()\n"
    "    QCoreApplication.processEvents()\n"
    "    time.sleep(0.01)\n"
)
node["genPulseEcgFrame"].setValue(json.dumps({
    "generation": 999, "frames": ["\n".join(low_rows)],
}))
node["pulse"].setValue(expected_pulse)
nuke.root().setModified(False)
probe.execute()
assert node["pulse"].value() == low_pulse
assert not nuke.root().modified()
nuke.delete(tracker)

node["genPulseEcgFrame"].setValue(json.dumps({
    "generation": 1000, "frames": ["\n".join(low_rows), " " * 33 + "\n" +
                                  "_" * 33 + "\n" + " " * 33],
}))
assert getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
node["name"].setValue("RenamedDuringEcg")
deadline = time.monotonic() + 1
while getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive() and time.monotonic() < deadline:
    QCoreApplication.processEvents()
    time.sleep(0.01)
assert node["pulse"].value() == expected_pulse
assert not genpulse_nuke._ANIMATIONS

if os.name == "nt":
    for separator, name in (("\\", "backslash"), ("/", "forward")):
        parent = os.path.join(os.environ["GENPULSE_TEST_ROOT"], "test paths", "\u65e5\u672c", name)
        node["savedTo"].setValue(parent.replace("\\", separator))
        assert node["savedTo"].value() == parent.replace("\\", "/")
        node["plateName"].setValue("result")
        node["openSavedFolder"].execute()
        expected = os.path.join(parent, "GenPulse_Results", "result")
        assert os.path.isdir(expected), (separator, expected, node["status"].value())
        assert node["status"].value().startswith("Opened "), node["status"].value()
    node["savedTo"].setValue(r"\\server\share\result")
    assert node["savedTo"].value() == "//server/share/result"
node["savedTo"].setValue("")
node["plateName"].setValue("")

node["sequencePadding"].setValue(7)
nuke.delete(other)
source1 = nuke.nodes.Constant()
source3 = nuke.nodes.Constant()
node.setInput(2, source3)
node["inputMode3"].setValue("Sequence")
node.setInput(0, source1)
node.setInput(2, None)
assert node["inputMode3"].value() == "Sequence"
node.setInput(0, None)
node.setInput(2, source3)
assert node["inputMode3"].value() == "Sequence"
node_name = node.name()
source3_name = source3.name()
project = os.path.join(os.environ["GENPULSE_TEST_ROOT"], "tabs.nk")
node["savedTo"].setValue(os.path.join(os.environ["GENPULSE_TEST_ROOT"], "saved path"))
nuke.scriptSaveAs(project, overwrite=1)
nuke.scriptClear()
QCoreApplication.processEvents()
nuke.scriptOpen(project)
node = nuke.toNode(node_name)
assert node["sequencePadding"].value() == 7
assert node["savedTo"].value() == os.path.join(os.environ["GENPULSE_TEST_ROOT"], "saved path").replace("\\", "/")
assert node["inputMode3"].value() == "Sequence"
assert node.input(0) is None and node.input(2) is not None
node.forceValidate()
assert node["pulse"].value() == expected_pulse
node.setInput(2, None)
node.setInput(2, nuke.toNode(source3_name))
assert node["inputMode3"].value() == "Sequence"
second_node = nuke.createNode(os.environ.get("GENPULSE_NUKE_NODE", "GenPulse"), inpanel=False)
assert second_node["pulse"].value() == expected_pulse
second_node["genPulseEcgFrame"].setValue(json.dumps({
    "generation": 1, "frames": ["\n".join(low_rows)] * 5,
}))
assert getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()
nuke.delete(second_node)
assert not genpulse_nuke._ANIMATIONS
assert not getattr(QCoreApplication.instance(), "_genpulse_ecg_timer").isActive()

try:
    from PySide6.QtGui import QImage
except ImportError:
    from PySide2.QtGui import QImage
image_path = os.path.join(os.environ["GENPULSE_TEST_ROOT"], "saved result.png")
image = QImage(2, 2, QImage.Format_RGB32)
image.fill(0)
assert image.save(image_path)
existing_reads = set(nuke.allNodes("Read"))
node["genPulseNukeReadRequest"].setValue(json.dumps({
    "id": "test-read", "path": image_path, "read_color_space": "",
}))
deadline = time.monotonic() + 5
while time.monotonic() < deadline and set(nuke.allNodes("Read")) == existing_reads:
    QCoreApplication.processEvents()
    time.sleep(0.01)
new_reads = set(nuke.allNodes("Read")) - existing_reads
assert len(new_reads) == 1, new_reads
reader = new_reads.pop()
assert reader["file"].value().replace("\\", "/") == image_path.replace("\\", "/")
assert "could not be identified" in node["status"].value()
"""


@unittest.skipUnless(
    os.environ.get("GENPULSE_NUKE_EXE") and os.environ.get("GENPULSE_OFX_BUILD"),
    "Set GENPULSE_NUKE_EXE and GENPULSE_OFX_BUILD for Nuke integration tests",
)
class NukeTabTests(unittest.TestCase):
    def test_group_tabs_and_saved_parameter(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "nuke_tabs.py"
            script.write_text(_SCRIPT, encoding="utf-8")
            config = root / "config.json"
            config.write_text('{"language": "en"}', encoding="utf-8")
            env = os.environ.copy()
            env.update({
                "HOME": str(root),
                "NUKE_PATH": str(root),
                "GENPULSE_CONFIG": str(config),
                "GENPULSE_TEST_ROOT": str(root),
                "OFX_PLUGIN_PATH": env["GENPULSE_OFX_BUILD"],
                "GENPULSE_COMFY_DIR": str(root / "missing-comfy"),
                "GENPULSE_NUKE_HOOK_DIR": str(Path(env["GENPULSE_OFX_BUILD"]) /
                                               "GenPulseOFX.ofx.bundle" / "Contents" / "Resources"),
            })
            result = subprocess.run(
                [env["GENPULSE_NUKE_EXE"], "-i", "-t", str(script)],
                env=env, capture_output=True, text=True, errors="replace", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
