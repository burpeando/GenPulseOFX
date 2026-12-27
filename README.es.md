<h1 align="center">
  <img src="resources/studio.burp.genpulse.GenPulseNode.png" alt="" width="48" align="center">
  GenPulse
</h1>

<div align="center">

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

</div>

GenPulse es un plugin OpenFX que conecta tu flujo de trabajo de composición con
ComfyUI. Envía imágenes o secuencias a un workflow de ComfyUI y trae los
resultados generados de vuelta a tu proyecto.

## Hosts compatibles

El plugin y el instalador para Windows están dirigidos a sistemas de 64 bits y
son compatibles con:

- Nuke
- Natron
- DaVinci Resolve (versión GRATUITA)

La última versión de DaVinci Resolve en la que funciona es la 21.0.4. A partir de esa versión, Blackmagic eliminó el soporte para scripts de Python. Las versiones futuras de GenPulse serán compatibles con DaVinci Resolve Studio y dejarán de dar soporte a la versión gratuita de DaVinci Resolve.


## Hosts y sistemas operativos probados
### Sistema operativo:
- Windows 11
### Hosts:
- Natron 2.5, 2.6
- Nuke 17
- DaVinci Resolve 21.0.4


## Requisitos

- Windows, un host compatible y una instalación existente de ComfyUI.
- Los paquetes de Python que aparecen en [requirements.txt](requirements.txt).
- [ComfyUI-ACES-IO](https://github.com/BISAM20/ComfyUI-ACES-IO) para los nuevos
  workflows de imágenes y secuencias.

El instalador puede instalar los paquetes de Python y ComfyUI-ACES-IO; no
instala ComfyUI.

## Instalación

Cuando se publique un instalador, descárgalo desde
[GitHub Releases](https://github.com/burpeando/GenPulseOFX/releases) y
ejecútalo. El instalador pide permisos de administrador para instalar el plugin
OFX, te permite seleccionar tus hosts y te pide la carpeta de ComfyUI.

Reinicia Nuke, Natron y ComfyUI si estaban abiertos. En DaVinci Resolve, abre
la página Fusion y ejecuta **Workspace > Scripts > GenPulse > genpulse_fusion**
una vez por cada sesión de Resolve.

Para compilar el instalador desde el código fuente o instalar manualmente los
hooks de los hosts, consulta la [documentación técnica](TECHNICAL.md).

## Uso de GenPulse

Agrega un nodo GenPulse en tu host y usa **Open in Comfy** para abrir su
workflow de ComfyUI. La página **Controls** del nodo contiene los controles del
workflow; **Settings** abre el cuadro de diálogo de configuración.

Cuando GenPulse abre una nueva ventana de ComfyUI, cierra las pestañas de
workflows restauradas que no estén relacionadas. Los cambios sin guardar en
esas pestañas restauradas se descartan; los archivos de workflow guardados y
las pestañas de otros nodos GenPulse activos se conservan.

## Apoyo

Si te gusta GenPulse, puedes [invitarme una cerveza](https://buymeacoffee.com/burp).

## Licencia

GenPulse fue creado por Mildred y se distribuye bajo la [licencia MIT](LICENSE).
El SDK de OpenFX incluido tiene sus propias licencias BSD de 3 cláusulas;
consulta la [documentación técnica](TECHNICAL.md#openfx-sdk-modifications).
