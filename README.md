<p align="center">
  <img src="resources/studio.burp.genpulse.GenPulseNode.png" alt="Icono de GenPulseOFX" width="128">
  <h1 align="center">GenPulse</h1>
</p>



# GenPulse

[English](README.md) | [Español](README.es.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue)](LICENSE)
![Platform](https://img.shields.io/badge/Platform-Windows%2064--bit-0078D6)
[![OpenFX](https://img.shields.io/badge/OpenFX-plugin-orange)](https://openeffects.org)
[![ComfyUI](https://img.shields.io/badge/ComfyUI-integration-8A2BE2)](https://github.com/Comfy-Org/ComfyUI)
[![Nuke](https://img.shields.io/badge/Nuke-17-yellow)](https://www.foundry.com/products/nuke-family/nuke)
[![Natron](https://img.shields.io/badge/Natron-2.5%20%7C%202.6-lightgrey)](https://natrongithub.github.io)
[![DaVinci Resolve](https://img.shields.io/badge/DaVinci%20Resolve%20Free-21.0.4-red)](https://www.blackmagicdesign.com/products/davinciresolve)

[![Release](https://img.shields.io/github/v/release/burpeando/GenPulseOFX)](https://github.com/burpeando/GenPulseOFX/releases)
[![Downloads](https://img.shields.io/github/downloads/burpeando/GenPulseOFX/total)](https://github.com/burpeando/GenPulseOFX/releases)


[![Invítame una cerveza](https://img.shields.io/badge/Buy%20me%20a-beer-yellow?logo=buymeacoffee&logoColor=white)](https://buymeacoffee.com/burp)

GenPulse is an OpenFX plugin that connects your compositing workflow to
ComfyUI. Send images or sequences to a ComfyUI workflow and bring the
generated results back into your project.

## Supported hosts

The Windows plugin and installer target 64-bit systems and support:

- Nuke
- Natron
- DaVinci Resolve (FREE version)

The latest DaVinci Resolve working is 21.0.4. After that versión Blackmagic removed the support for python scripts. Future GenPulse version will support DavinciResolve Studio leaving DaVinci Resolve Free version unsupported.


## Tested hosts and OS
### OS:
- Windows 11
### Hosts:
- Natron 2.5, 2.6
- Nuke 17
- DaVinci Reoslve 21.0.4


## Requirements

- Windows, a supported host, and an existing ComfyUI installation.
- The Python packages listed in [requirements.txt](requirements.txt).
- [ComfyUI-ACES-IO](https://github.com/BISAM20/ComfyUI-ACES-IO) for new image
  and sequence workflows.

The installer can install the Python packages and ComfyUI-ACES-IO; it does not
install ComfyUI itself.

## Installation

Once an installer is published, download it from
[GitHub Releases](https://github.com/burpeando/GenPulseOFX/releases) and run
it. The installer asks for administrator permission to install the OFX plugin,
lets you select your hosts, and asks for your ComfyUI folder.

Restart Nuke, Natron, and ComfyUI if they were open. In DaVinci Resolve, open
the Fusion page and run **Workspace > Scripts > GenPulse > genpulse_fusion**
once per Resolve session.

To build the installer from source or install host hooks manually, see the
[technical documentation](TECHNICAL.md).

## Using GenPulse

Add a GenPulse node in your host and use **Open in Comfy** to open its ComfyUI
workflow. The node's **Controls** page contains the workflow controls;
**Settings** opens the configuration dialog.

When GenPulse opens a new ComfyUI window, it closes unrelated restored
workflow tabs. Unsaved edits in those restored tabs are discarded; saved
workflow files and other active GenPulse node tabs are kept.

## Support

If you enjoy GenPulse, you can [buy me a beer](https://buymeacoffee.com/burp).

## License

GenPulse was created by Mildred and is licensed under the [MIT license](LICENSE).
The included OpenFX SDK has its own BSD 3-Clause licenses; see the
[technical documentation](TECHNICAL.md#openfx-sdk-modifications).
