# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops


_SCRIPT = """
import os
root = os.environ["GENPULSE_TEST_ROOT"]
red = app.createNode("net.sf.openfx.ConstantPlugin")
green = app.createNode("net.sf.openfx.ConstantPlugin")
red.getParam("color").setValue(1.0, 0)
red.getParam("color").setValue(1.0, 3)
green.getParam("color").setValue(1.0, 1)
green.getParam("color").setValue(1.0, 3)
reformat = app.createNode("net.sf.openfx.Reformat")
reformat.connectInput(0, red)
reformat.getParam("reformatType").setValue(2)
reformat.getParam("reformatScale").setValue(0.25, 0)
reformat.getParam("reformatScale").setValue(0.25, 1)
bridge = app.createNode("studio.burp.genpulse.GenPulseNode")
bridge.connectInput(0, reformat)
bridge.connectInput(1, green)
assert bridge.getParam("displayInputNames").getValue()
writer = app.createWriter(os.path.join(root, "on.png"))
writer.connectInput(0, bridge)
app.render(writer, 1, 1, 1)
bridge.getParam("displayInputNames").setValue(False)
writer.getParam("filename").setValue(os.path.join(root, "off.png"))
app.render(writer, 1, 1, 1)
"""


@unittest.skipUnless(
    os.environ.get("GENPULSE_NATRON_RENDERER") and os.environ.get("GENPULSE_OFX_BUILD"),
    "Set GENPULSE_NATRON_RENDERER and GENPULSE_OFX_BUILD for Natron integration tests",
)
class NatronContactSheetTests(unittest.TestCase):
    def test_per_input_group_tracks_connections_and_restored_projects(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "visibility.py"
            script.write_text(
                """
import os
root = os.environ["GENPULSE_TEST_ROOT"]
bridge = app.createNode("studio.burp.genpulse.GenPulseNode")
source1 = app.createNode("net.sf.openfx.ConstantPlugin")
source3 = app.createNode("net.sf.openfx.ConstantPlugin")
group = bridge.getParam("inputModesGroup")
assert not group.getIsVisible()
bridge.connectInput(2, source3)
assert group.getIsVisible()
assert bridge.getParam("inputMode3").getIsVisible()
assert not bridge.getParam("inputMode1").getIsVisible()
bridge.getParam("inputMode3").setValue(1)
bridge.connectInput(0, source1)
bridge.disconnectInput(2)
assert group.getIsVisible()
assert bridge.getParam("inputMode1").getIsVisible()
assert not bridge.getParam("inputMode3").getIsVisible()
bridge.disconnectInput(0)
assert not group.getIsVisible()
bridge.connectInput(2, source3)
assert group.getIsVisible()
assert bridge.getParam("inputMode3").getValue() == 1
node_name = bridge.getScriptName()
project = os.path.join(root, "visibility.ntp")
assert app.saveProjectAs(project)
loaded = app.loadProject(project)
assert loaded is not None
bridge = loaded.getNode(node_name)
assert bridge.getParam("inputModesGroup").getIsVisible()
assert bridge.getParam("inputMode3").getIsVisible()
assert bridge.getParam("inputMode3").getValue() == 1
bridge.disconnectInput(2)
assert not bridge.getParam("inputModesGroup").getIsVisible()
writer = loaded.createWriter(os.path.join(root, "visibility.png"))
writer.connectInput(0, bridge)
loaded.render(writer, 1, 1, 1)
""",
                encoding="utf-8",
            )
            env = os.environ.copy()
            env.update({
                "GENPULSE_TEST_ROOT": str(root), "GENPULSE_CONFIG": str(root / "config.json"),
                "OFX_PLUGIN_PATH": env["GENPULSE_OFX_BUILD"],
            })
            result = subprocess.run(
                [env["GENPULSE_NATRON_RENDERER"], "--no-settings", "--no-dialogs",
                 "--cache-dir", str(root / "cache"), "-w", "Write1", str(script), "1-1"],
                env=env, capture_output=True, text=True, errors="replace", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_project_canvas_and_aspect_fit_with_sparse_sources(self) -> None:
        cases = (
            ((3,), 1, (40, 160)),
            ((1, 3), 1, (40, 160)),
            ((1, 3), 2, (40, 160)),
            ((1, 3, 5), 1, (40, 160)),
            ((1,), 1, (1000, 700)),
        )
        for slots, pixel_aspect, first_size in cases:
            with self.subTest(slots=slots, pixel_aspect=pixel_aspect, first_size=first_size), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir)
                sources = [
                    ("red.png", first_size, (255, 0, 0)),
                    ("green.png", (160, 40), (0, 255, 0)),
                    ("blue.png", (80, 80), (0, 0, 255)),
                ][:len(slots)]
                for name, size, color in sources:
                    Image.new("RGB", size, color).save(root / name)
                script = root / "sparse.py"
                lines = [
                    'import os',
                    'root = os.environ["GENPULSE_TEST_ROOT"]',
                    'app.addFormat("CBTest 800x600 ' + str(pixel_aspect) + '")',
                    'app.addFormat("CBTestSmall 674x482 ' + str(pixel_aspect) + '")',
                    'bridge = app.createNode("studio.burp.genpulse.GenPulseNode")',
                    'bridge.getParam("displayInputNames").setValue(False)',
                ]
                for slot, (name, _, _) in zip(slots, sources):
                    lines.extend([
                        'source = app.createReader(os.path.join(root, ' + repr(name) + '))',
                        'bridge.connectInput(' + str(slot - 1) + ', source)',
                    ])
                lines.extend([
                    'app.getProjectParam("outputFormat").setValue('
                    'app.getProjectParam("outputFormat").getOptions().index("CBTest"))',
                    'fmt = bridge.getOutputFormat()',
                    'assert (fmt.x1, fmt.y1, fmt.x2, fmt.y2) == (0, 0, 800, 600), '
                    'str((fmt.x1, fmt.y1, fmt.x2, fmt.y2))',
                    'app.getProjectParam("outputFormat").setValue('
                    'app.getProjectParam("outputFormat").getOptions().index("CBTestSmall"))',
                    'fmt = bridge.getOutputFormat()',
                    'assert (fmt.x1, fmt.y1, fmt.x2, fmt.y2) == (0, 0, 674, 482), '
                    'str((fmt.x1, fmt.y1, fmt.x2, fmt.y2))',
                    'app.getProjectParam("outputFormat").setValue('
                    'app.getProjectParam("outputFormat").getOptions().index("CBTest"))',
                    'writer = app.createWriter(os.path.join(root, "sheet.png"))',
                    'writer.connectInput(0, bridge)',
                    'app.render(writer, 1, 1, 1)',
                ])
                script.write_text("\n".join(lines), encoding="utf-8")
                env = os.environ.copy()
                env.update({
                    "GENPULSE_TEST_ROOT": str(root), "GENPULSE_CONFIG": str(root / "config.json"),
                    "OFX_PLUGIN_PATH": env["GENPULSE_OFX_BUILD"],
                })
                result = subprocess.run(
                    [env["GENPULSE_NATRON_RENDERER"], "--no-settings", "--no-dialogs",
                     "--cache-dir", str(root / "cache"), "-w", "Write1", str(script), "1-1"],
                    env=env, capture_output=True, text=True, errors="replace", timeout=120,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                with Image.open(root / "sheet.png") as rendered:
                    sheet = rendered.convert("RGB")
                width, height = 800, 600
                self.assertEqual(sheet.size, (width, height))
                columns = 1 if len(slots) == 1 else 2
                rows = (len(slots) + columns - 1) // columns
                for index, (_, size, _) in enumerate(sources):
                    channel = sheet.getchannel(index)
                    box = channel.point(lambda value: 255 if value > 240 else 0).getbbox()
                    self.assertIsNotNone(box)
                    x1, y1, x2, y2 = box
                    self.assertAlmostEqual(
                        (x2 - x1) * pixel_aspect / (y2 - y1), size[0] / size[1],
                        delta=0.08,
                    )
                    self.assertGreaterEqual(x1, (index % columns) * width // columns)
                    self.assertLessEqual(x2, (index % columns + 1) * width // columns)
                    # OFX coordinates start at the bottom of the image.
                    row_from_top = rows - 1 - index // columns
                    self.assertGreaterEqual(y1, row_from_top * height // rows)
                    self.assertLessEqual(y2, (row_from_top + 1) * height // rows)
                self.assertEqual(sheet.getpixel((0, 0)), (0, 0, 0))

    def test_spanish_preference_changes_node_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "spanish.py"
            config = root / "config.json"
            env = os.environ.copy()
            env.update({
                "GENPULSE_TEST_ROOT": str(root), "GENPULSE_CONFIG": str(config),
                "OFX_PLUGIN_PATH": env["GENPULSE_OFX_BUILD"],
            })
            for language, label, settings, debug, inputs, first_hint in (
                ("en", "Display source names", "Settings", "Debug", "ComfyUI Inputs", "First host frame"),
                ("es", "Mostrar nombres de fuentes", "Configuración", "Depuración", "Entradas de ComfyUI", "Primer fotograma"),
            ):
                config.write_text('{"language":"' + language + '"}', encoding="utf-8")
                localized_labels = (
                    {"outputMode": "Output type", "sequenceFirst": "First frame",
                     "sequenceLast": "Last frame", "sequencePadding": "EXR digits",
                     "savedTo": "Save path", "plateName": "Result name",
                     "openSavedFolder": "Open results folder", "releasesLink": "Update GenPulse"}
                    if language == "en" else
                    {"outputMode": "Tipo de salida", "sequenceFirst": "Primer fotograma",
                     "sequenceLast": "Último fotograma", "sequencePadding": "Dígitos EXR",
                     "savedTo": "Ruta de guardado", "plateName": "Nombre del resultado",
                     "openSavedFolder": "Abrir carpeta de resultados", "releasesLink": "Actualizar GenPulse"}
                )
                script.write_text(
                    _SCRIPT
                    + '\nassert bridge.getParam("displayInputNames").getLabel() == ' + ascii(label)
                    + '\nassert bridge.getParam("settings").getLabel() == ' + ascii(settings)
                    + '\nassert bridge.getParam("comfyBridgeSettingsPage").getLabel() == ' + ascii(settings)
                    + '\nassert bridge.getParam("comfyBridgeDebugPage").getLabel() == ' + ascii(debug)
                    + '\nassert bridge.getParam("comfyInputsFolder").getLabel() == ' + ascii(inputs)
                    + '\nassert bridge.getParam("comfyOutputsFolder") is not None'
                    + '\nassert bridge.getParam("githubLink") is not None'
                    + '\nassert bridge.getParam("tutorialLink") is not None'
                    + '\nassert bridge.getParam("releasesLink") is not None'
                    + '\nassert bridge.getParam("pluginUpdateNotice") is not None'
                    + '\nfor name, text in ' + ascii(localized_labels) + '.items():'
                    + '\n    assert bridge.getParam(name).getLabel() == text, name'
                    + '\nassert "0.7.0" in bridge.getParam("pluginVersion").getValue()'
                    + '\nassert "Mildred" in bridge.getParam("pluginCredit").getValue()'
                    + '\nassert bridge.getParam("settings").getParent().getScriptName() == "comfyBridgeSettingsPage"'
                    + '\nassert bridge.getParam("releasesLink").getParent().getScriptName() == "comfyBridgeSettingsPage"'
                    + '\nassert bridge.getParam("comfyInputsFolder").getParent().getScriptName() == "comfyBridgeDebugPage"'
                    + '\nassert bridge.getParam("displayInputNames").getParent().getScriptName() == "Controls"'
                    + '\nassert not bridge.getParam("githubLink").getIsVisible()'
                    + '\nassert not bridge.getParam("websiteLink").getIsVisible()'
                    + '\nassert bridge.getParam("inputModesGroup").getIsOpened()'
                    + '\nfor name in ("comfyInputsFolder", "tutorialLink", "sequenceFirst", "send", "updateInputs", "stopProcesses"):'
                    + '\n    assert not bridge.getParam(name).getAddNewLine(), name'
                    + '\nfor name in ("comfyOutputsFolder", "releasesLink", "sequenceLast", "saveResult"):'
                    + '\n    assert bridge.getParam(name).getAddNewLine(), name'
                    + '\nfor name in ("settingsSpaceOne", "settingsSpaceTwo", "settingsSpaceBeforeCredits", "controlsSpaceBeforeNames", "controlsSpaceAfterNames", "controlsSpaceBeforeSequence", "controlsSpaceBeforeActions", "controlsSpaceBeforeClose", "controlsSpaceBeforeStatus"):'
                    + '\n    assert bridge.getParam(name).getValue() == " ", name'
                    + '\nnames = [p.getScriptName() for p in bridge.getParams()]'
                    + '\nfor expected in ' + repr((
                        ("controlsSpaceBeforeNames", "displayInputNames", "controlsSpaceAfterNames",
                         "outputMode", "inputModesGroup", "inputMode1", "updateInput1",
                         "controlsSpaceBeforeSequence", "sequenceCharacteristics", "useProjectSequenceRange",
                         "sequenceFirst", "sequenceLast", "sequencePadding", "controlsSpaceBeforeActions",
                         "send", "updateInputs", "stopProcesses", "saveResult", "savedTo", "plateName",
                         "openSavedFolder", "controlsSpaceBeforeClose", "closeComfy",
                         "controlsSpaceBeforeStatus", "refresh", "status", "pulse"),
                        ("settings", "settingsSpaceOne", "settingsSpaceTwo", "tutorialLink", "releasesLink",
                         "pluginUpdateNotice", "settingsSpaceBeforeCredits", "settingsCreditsSeparator",
                         "pluginCredit", "pluginVersion"),
                        ("comfyInputsFolder", "comfyOutputsFolder"),
                    )) + ':'
                    + '\n    assert [names.index(name) for name in expected] == sorted(names.index(name) for name in expected), expected'
                    + '\nassert not bridge.getParam("pluginUpdateNotice").getIsPersistent()'
                    + '\nassert not bridge.getParam("pulse").getIsPersistent()'
                    + '\nassert "_" * 33 in bridge.getParam("pulse").getValue()'
                    + '\npulse = bridge.getParam("pulse")'
                    + '\ninitial_pulse = pulse.getValue()'
                    + '\npulse.setValue("top\\nmiddle\\nbottom")'
                    + '\nassert pulse.getValue() == "top\\nmiddle\\nbottom"'
                    + '\npulse.setValue(initial_pulse)'
                    + '\nassert ' + ascii(first_hint) + ' in bridge.getParam("sequenceFirst").getHelp()'
                    + '\nfor name in ' + repr((
                        "displayInputNames", "settings", "useProjectSequenceRange", "sequenceFirst",
                        "sequenceLast", "sequencePadding", "outputMode", "send", "updateInputs",
                        "stopProcesses", "saveResult", "savedTo", "plateName", "openSavedFolder",
                        "closeComfy", "refresh", "status", "githubLink", "websiteLink",
                        "tutorialLink", "releasesLink", "comfyInputsFolder", "comfyOutputsFolder",
                    )) + ':'
                    + '\n    assert bridge.getParam(name).getHelp(), name'
                    + '\nfor index in range(1, 65):'
                    + '\n    assert bridge.getParam("inputMode" + str(index)).getHelp()'
                    + '\n    assert bridge.getParam("updateInput" + str(index)).getHelp()'
                    + '\nassert bridge.getParam("inputMode1").getIsVisible()'
                    + '\nassert not bridge.getParam("inputMode3").getIsVisible()'
                    + '\nbridge.getParam("inputMode1").setValue(1)'
                    + '\nbridge.getParam("sequenceFirst").setValue(11)'
                    + '\nbridge.getParam("sequenceLast").setValue(29)'
                    + '\nbridge.getParam("sequencePadding").setValue(5)'
                    + '\nbridge.getParam("plateName").setValue("test-result")'
                    + '\nnode_name = bridge.getScriptName()'
                    + '\nproject = os.path.join(root, "ui-test.ntp")'
                    + '\nassert app.saveProjectAs(project)'
                    + '\nloaded = app.loadProject(project)'
                    + '\nassert loaded is not None'
                    + '\nrestored = loaded.getNode(node_name)'
                    + '\nassert restored is not None'
                    + '\nassert restored.getParam("inputMode1").getValue() == 1'
                    + '\nassert restored.getParam("sequenceFirst").getValue() == 11'
                    + '\nassert restored.getParam("sequenceLast").getValue() == 29'
                    + '\nassert restored.getParam("sequencePadding").getValue() == 5'
                    + '\nassert restored.getParam("plateName").getValue() == "test-result"'
                    + '\n',
                    encoding="utf-8",
                )
                result = subprocess.run(
                    [env["GENPULSE_NATRON_RENDERER"], "--no-settings", "--no-dialogs",
                     "--cache-dir", str(root / "cache"), "-w", "Write1", str(script), "1-1"],
                    env=env, capture_output=True, text=True, errors="replace", timeout=120,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_downsized_source_and_label_toggle(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            script = root / "contactsheet.py"
            script.write_text(_SCRIPT, encoding="utf-8")
            env = os.environ.copy()
            env["GENPULSE_TEST_ROOT"] = str(root)
            env["GENPULSE_CONFIG"] = str(root / "config.json")
            env["OFX_PLUGIN_PATH"] = env["GENPULSE_OFX_BUILD"]
            result = subprocess.run(
                [
                    env["GENPULSE_NATRON_RENDERER"], "--no-settings", "--no-dialogs",
                    "--cache-dir", str(root / "cache"), "-w", "Write1", str(script), "1-1",
                ],
                env=env, capture_output=True, text=True, errors="replace", timeout=120,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            with Image.open(root / "on.png") as on_file, Image.open(root / "off.png") as off_file:
                on = on_file.convert("RGB")
                off = off_file.convert("RGB")
            self.assertEqual(on.size, (1920, 1080))
            self.assertEqual(on.size, off.size)
            red = off.getpixel((50, 400))
            green = off.getpixel((1000, 400))
            self.assertGreater(red[0], 240)
            self.assertLess(max(red[1:]), 10)
            self.assertGreater(green[1], 240)
            self.assertLess(max(green[0], green[2]), 10)
            self.assertEqual(off.getpixel((0, 0)), (0, 0, 0))
            diff = ImageChops.difference(on, off).convert("L").point(
                lambda value: 255 if value > 8 else 0
            )
            self.assertIsNotNone(diff.crop((39, 740, 220, 790)).getbbox())
            self.assertIsNotNone(diff.crop((999, 740, 1180, 790)).getbbox())
            self.assertIsNone(diff.crop((220, 0, 999, 1080)).getbbox())


if __name__ == "__main__":
    unittest.main()
