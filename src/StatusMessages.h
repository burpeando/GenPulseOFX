// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
#pragma once

#include <string>

namespace genpulse {

enum class StatusKind { Other, FullResolutionExport, SavedResult };

namespace status_text {

struct Message {
    const char* key;
    const char* english;
    const char* spanish;
};

// Keep codes unchanged; edit the English and Spanish display text.
inline constexpr Message errorPrefix{
    "genpulse.status.errorPrefix:",
    "Error: ",
    "Error: "
};
inline constexpr Message done{
    "genpulse.status.done:",
    "Done",
    "Hecho"
};
inline constexpr Message saved{
    "genpulse.status.saved:",
    "Saved",
    "Guardado"
};
inline constexpr Message bridgeReachDetail{
    "genpulse.status.bridgeReachDetail:",
    "could not reach the bridge",
    "no se pudo conectar con el puente"
};
inline constexpr Message jobFailedDetail{
    "genpulse.status.jobFailedDetail:",
    "the job failed",
    "el trabajo falló"
};
inline constexpr Message stopFailedDetail{
    "genpulse.status.stopFailedDetail:",
    "GenPulse processes could not be stopped",
    "no se pudieron detener los procesos de GenPulse"
};
inline constexpr Message idle{
    "genpulse.status.idle:",
    "Idle",
    "Inactivo"
};
inline constexpr Message zoomPrompt{
    "genpulse.status.zoomPrompt:",
    "Set viewer zoom to 100% to continue",
    "Pon el zoom del visor al 100 % para continuar"
};
inline constexpr Message comfyFolderOpened{
    "genpulse.status.comfyFolderOpened:",
    "Opened the GenPulse folder",
    "Carpeta de GenPulse abierta"
};
inline constexpr Message checkingBridge{
    "genpulse.status.checkingBridge:",
    "Checking the bridge...",
    "Comprobando el puente..."
};
inline constexpr Message sending{
    "genpulse.status.sending:",
    "Sending to GenPulse...",
    "Enviando a GenPulse..."
};
inline constexpr Message startingExport{
    "genpulse.status.startingExport:",
    "Starting export...",
    "Iniciando la exportación..."
};
inline constexpr Message checkingMetadata{
    "genpulse.status.checkingMetadata:",
    "Checking exported inputs...",
    "Comprobando entradas exportadas..."
};
inline constexpr Message waitingCache{
    "genpulse.status.waitingCache:",
    "Checking cached inputs...",
    "Comprobando entradas en caché..."
};
inline constexpr Message verifyInputsFailed{
    "genpulse.status.verifyInputsFailed:",
    "Error: Could not verify exported inputs; retry",
    "Error: no se verificaron las entradas exportadas; reintenta"
};
inline constexpr Message inputsChanged{
    "genpulse.status.inputsChanged:",
    "Error: Inputs changed or could not be verified; retry",
    "Error: las entradas cambiaron o no se verificaron; reintenta"
};
inline constexpr Message workflowUnavailable{
    "genpulse.status.workflowUnavailable:",
    "Workflow status unavailable",
    "Estado del flujo no disponible"
};
inline constexpr Message healthUnavailable{
    "genpulse.status.healthUnavailable:",
    "ComfyUI connection check unavailable: ",
    u8"Comprobación de conexión de ComfyUI no disponible: "
};
inline constexpr Message workflowClosed{
    "genpulse.status.workflowClosed:",
    "Workflow closed",
    "Flujo cerrado"
};
inline constexpr Message workflowOpen{
    "genpulse.status.workflowOpen:",
    "Workflow open",
    "Flujo abierto"
};
inline constexpr Message bridgeStopped{
    "genpulse.status.bridgeStopped:",
    "Bridge not running",
    "Puente detenido"
};
inline constexpr Message unknownReply{
    "genpulse.status.unknownReply:",
    "Unknown reply from daemon",
    "Respuesta desconocida del servicio"
};
inline constexpr Message bridgeCheckFailed{
    "genpulse.status.bridgeCheckFailed:",
    "Error: could not check the bridge",
    "Error: no se pudo comprobar el puente"
};
inline constexpr Message bridgeStartFailed{
    "genpulse.status.bridgeStartFailed:",
    "Error: could not start the bridge",
    "Error: no se pudo iniciar el puente"
};
inline constexpr Message bridgeLostJob{
    "genpulse.status.bridgeLostJob:",
    "Error: the bridge lost this job",
    "Error: se perdió la conexión con este trabajo"
};
inline constexpr Message bridgeTimeout{
    "genpulse.status.bridgeTimeout:",
    "Error: Bridge timed out (30 min); check GenPulse and refresh",
    "Error: puente sin respuesta (30 min); revisa GenPulse y actualiza"
};
inline constexpr Message chooseWorkflowUnsupported{
    "genpulse.status.chooseWorkflowUnsupported:",
    "Error: Choosing a saved workflow is unsupported on this platform",
    "Error: no se puede elegir un flujo guardado en esta plataforma"
};
inline constexpr Message connectImage{
    "genpulse.status.connectImage:",
    "Error: Connect an image first",
    "Error: conecta primero una imagen"
};
inline constexpr Message stoppedExport{
    "genpulse.status.stoppedExport:",
    "Host export stopped. GenPulse is not running.",
    "Exportación detenida. GenPulse no está en ejecución."
};
inline constexpr Message stoppedJobs{
    "genpulse.status.stoppedJobs:",
    "GenPulse jobs stopped; GenPulse remains open.",
    "Trabajos detenidos; GenPulse sigue abierto."
};
inline constexpr Message openSaveFailed{
    "genpulse.status.openSaveFailed:",
    "Error: could not open the save folder",
    "Error: no se pudo abrir la carpeta de resultados"
};
inline constexpr Message settingsSaved{
    "genpulse.status.settingsSaved:",
    "Settings saved",
    "Configuración guardada"
};
inline constexpr Message closing{
    "genpulse.status.closing:",
    "Closing GenPulse...",
    "Cerrando GenPulse..."
};
inline constexpr Message fullResFrame{
    "genpulse.status.fullResFrame:",
    "Exporting full-res frame ",
    "Exportando fotograma a resolución completa "
};
inline constexpr Message viewerRenderSuffix{
    "genpulse.status.viewerRenderSuffix:",
    " from the viewer",
    " desde el visor"
};
inline constexpr Message viewerFallbackReason{
    "genpulse.status.viewerFallbackReason:",
    " (button unavailable: ",
    " (botón no disponible: "
};
inline constexpr Message exportingFrame{
    "genpulse.status.exportingFrame:",
    "Exporting frame ",
    "Exportando fotograma "
};
inline constexpr Message preparingExport{
    "genpulse.status.preparingExport:",
    "Preparing export (view this node to export ",
    "Preparando la exportación (mira este nodo para exportar "
};
inline constexpr Message preparingFramesSuffix{
    "genpulse.status.preparingFramesSuffix:",
    " frames)...",
    " fotogramas)..."
};
inline constexpr Message waitingHost{
    "genpulse.status.waitingHost:",
    "Waiting for host render (view this node)...",
    "Esperando al render del anfitrión (mira este nodo)..."
};
inline constexpr Message stopping{
    "genpulse.status.stopping:",
    "Stopping host export and GenPulse jobs...",
    "Deteniendo exportación y trabajos de GenPulse..."
};
inline constexpr Message savedSessionError{
    "genpulse.status.savedSessionError:",
    "Error checking the saved session: ",
    "Error al comprobar la sesión guardada: "
};
inline constexpr Message inputCacheUnavailable{
    "genpulse.status.inputCacheUnavailable:",
    "Input cache unavailable; exporting inputs. ",
    "Cache de entradas no disponible; exportando entradas. "
};
inline constexpr Message inputIdentityUnavailable{
    "genpulse.status.inputIdentityUnavailable:",
    "Input identity unavailable; exporting inputs. ",
    "Identidad de entrada no disponible; exportando entradas. "
};
inline constexpr Message connectInput{
    "genpulse.status.connectInput:",
    "Error: Connect ",
    "Error: conecta "
};
inline constexpr Message connectBeforeUpdating{
    "genpulse.status.connectBeforeUpdating:",
    " before updating it",
    " antes de actualizarlo"
};
inline constexpr Message opened{
    "genpulse.status.opened:",
    "Opened ",
    "Carpeta abierta: "
};
inline constexpr Message waitingNatronRead{
    "genpulse.status.waitingNatronRead:",
    "Waiting for Natron Read node...",
    "Esperando el nodo Read de Natron..."
};
inline constexpr Message natronReadInserted{
    "genpulse.status.natronReadInserted:",
    "Natron Read inserted",
    "Nodo Read de Natron insertado"
};
inline constexpr Message natronReadTimeout{
    "genpulse.status.natronReadTimeout:",
    "Error: Natron Read timed out; insertion uncertain",
    "Error: Natron no respondió; inserción sin confirmar"
};
inline constexpr Message natronReadUnacknowledged{
    "genpulse.status.natronReadUnacknowledged:",
    "Error: Natron did not acknowledge the Read request",
    "Error: Natron no confirmó la solicitud de Read"
};
inline constexpr Message natronReadError{
    "genpulse.status.natronReadError:",
    "Error inserting Natron Read node: ",
    "Error al insertar el nodo Read de Natron: "
};
inline constexpr Message natronRenderError{
    "genpulse.status.natronRenderError:",
    "Error during Natron full-resolution render: ",
    "Error de render de Natron a resolución completa: "
};
inline constexpr Message unknownHookError{
    "genpulse.status.unknownHookError:",
    "unknown hook error",
    "error desconocido del hook"
};

inline constexpr Message fingerprintFailed{
    "genpulse.status.fingerprintFailed:",
    "Could not fingerprint ",
    "No se pudo calcular la huella de "
};
inline constexpr Message readFailed{
    "genpulse.status.readFailed:",
    "Could not read ",
    "No se pudo leer "
};
inline constexpr Message hostRefusedRegion{
    "genpulse.status.hostRefusedRegion:",
    "Host refused the region for ",
    "El anfitrión rechazó la región de "
};
inline constexpr Message emptyRegion{
    "genpulse.status.emptyRegion:",
    "Empty region for ",
    "La región está vacía para "
};
inline constexpr Message hostNoImage{
    "genpulse.status.hostNoImage:",
    "Host would not provide ",
    "El anfitrión no proporcionó "
};
inline constexpr Message hostRefused{
    "genpulse.status.hostRefused:",
    "Host refused ",
    "El anfitrión rechazó "
};
inline constexpr Message invalidAspect{
    "genpulse.status.invalidAspect:",
    "Invalid pixel aspect ratio for ",
    "La relación de aspecto de píxel no es válida para "
};
inline constexpr Message notFullResolution{
    "genpulse.status.notFullResolution:",
    "Source is not full resolution for ",
    "La fuente no tiene resolución completa para "
};
inline constexpr Message natronFullResFailed{
    "genpulse.status.natronFullResFailed:",
    "Could not ask Natron for a full-resolution render",
    "No se pudo solicitar a Natron un renderizado a resolución completa"
};
inline constexpr Message comfyFolderRequired{
    "genpulse.status.comfyFolderRequired:",
    "Set the GenPulse folder in settings first",
    "Configura primero la carpeta de GenPulse"
};
inline constexpr Message createInputFolderFailed{
    "genpulse.status.createInputFolderFailed:",
    "Could not create GenPulse input folder: ",
    "No se pudo crear la carpeta de entrada de GenPulse: "
};
inline constexpr Message prepareInputFolderFailed{
    "genpulse.status.prepareInputFolderFailed:",
    "Could not prepare GenPulse input folder: ",
    "No se pudo preparar la carpeta de entrada de GenPulse: "
};
inline constexpr Message writeFrameFailed{
    "genpulse.status.writeFrameFailed:",
    "Could not write ",
    "No se pudo escribir el fotograma de "
};
inline constexpr Message writeFrameDestination{
    "genpulse.status.writeFrameDestination:",
    " frame to ",
    " en "
};
inline constexpr Message writeInputFailed{
    "genpulse.status.writeInputFailed:",
    "Could not write ",
    "No se pudo escribir "
};
inline constexpr Message writeInputDestination{
    "genpulse.status.writeInputDestination:",
    " to GenPulse input: ",
    " en la carpeta de entrada de GenPulse: "
};
inline constexpr Message exportInputFailed{
    "genpulse.status.exportInputFailed:",
    "Could not export input ",
    "No se pudo exportar la entrada "
};
inline constexpr Message readPixelsFailed{
    "genpulse.status.readPixelsFailed:",
    "Could not read pixels for ",
    "No se pudieron leer los píxeles de "
};
inline constexpr Message exportFailed{
    "genpulse.status.exportFailed:",
    "Could not export ",
    "No se pudo exportar "
};
inline constexpr Message hostRefusedFrame{
    "genpulse.status.hostRefusedFrame:",
    "Host refused sequence frame for ",
    "El anfitrión rechazó el fotograma de secuencia de "
};
inline constexpr Message invalidSequenceRange{
    "genpulse.status.invalidSequenceRange:",
    "Sequence end frame must be >= start frame",
    "El fotograma final debe ser >= al inicial"
};

inline constexpr Message daemonUnavailable{
    "genpulse.status.daemonUnavailable:",
    "bridge-daemon is not running",
    "bridge-daemon no está en ejecución"
};
inline constexpr Message daemonBusy{
    "genpulse.status.daemonBusy:",
    "bridge-daemon is busy",
    "bridge-daemon está ocupado"
};
inline constexpr Message daemonSendTimeout{
    "genpulse.status.daemonSendTimeout:",
    "could not send request to bridge-daemon (timeout)",
    "no se pudo enviar la solicitud a bridge-daemon (tiempo agotado)"
};
inline constexpr Message daemonReplyTimeout{
    "genpulse.status.daemonReplyTimeout:",
    "no reply from bridge-daemon (timeout)",
    "bridge-daemon no respondió (tiempo agotado)"
};
inline constexpr Message daemonReplyTooLarge{
    "genpulse.status.daemonReplyTooLarge:",
    "bridge-daemon reply too large",
    "respuesta de bridge-daemon demasiado grande"
};
inline constexpr Message daemonReplyIncomplete{
    "genpulse.status.daemonReplyIncomplete:",
    "incomplete reply from bridge-daemon",
    "respuesta incompleta de bridge-daemon"
};
inline constexpr Message daemonTransportUnsupported{
    "genpulse.status.daemonTransportUnsupported:",
    "bridge-daemon transport is only implemented on Windows",
    "bridge-daemon solo admite Windows"
};
inline constexpr Message bridgeFilesMissing{
    "genpulse.status.bridgeFilesMissing:",
    "Bridge files missing. Reinstall the plugin.",
    "Faltan archivos del puente. Reinstala el plugin."
};
inline constexpr Message comfyFolderUnset{
    "genpulse.status.comfyFolderUnset:",
    "Click Settings and choose the ComfyUI folder.",
    "Elige la carpeta de ComfyUI en Ajustes."
};
inline constexpr Message daemonStartLockTimeout{
    "genpulse.status.daemonStartLockTimeout:",
    "timed out waiting to start bridge-daemon",
    "tiempo agotado al iniciar bridge-daemon"
};
inline constexpr Message pythonPackagesMissing{
    "genpulse.status.pythonPackagesMissing:",
    "Could not install requests or pillow in ComfyUI's Python.",
    "No se pudo instalar requests o pillow en el Python de ComfyUI."
};
inline constexpr Message daemonLaunchUnsupported{
    "genpulse.status.daemonLaunchUnsupported:",
    "bridge-daemon launch is only implemented on Windows",
    "bridge-daemon solo se puede iniciar en Windows"
};
inline constexpr Message checkingPythonPackages{
    "genpulse.status.checkingPythonPackages:",
    "Checking requests and pillow...",
    "Comprobando requests y pillow..."
};
inline constexpr Message startingBridge{
    "genpulse.status.startingBridge:",
    "Starting the bridge...",
    "Iniciando el puente..."
};
inline constexpr Message readFileFailed{
    "genpulse.status.readFileFailed:",
    "could not read ",
    "no se pudo leer "
};
inline constexpr Message fileTooLarge{
    "genpulse.status.fileTooLarge:",
    "file too large: ",
    "archivo demasiado grande: "
};
inline constexpr Message openNullFailed{
    "genpulse.status.openNullFailed:",
    "could not open NUL: ",
    "no se pudo abrir NUL: "
};
inline constexpr Message daemonStartLockFailed{
    "genpulse.status.daemonStartLockFailed:",
    "could not lock bridge-daemon launch: ",
    "no se pudo bloquear el inicio de bridge-daemon: "
};
inline constexpr Message openFileFailed{
    "genpulse.status.openFileFailed:",
    "could not open ",
    "no se pudo abrir "
};
inline constexpr Message daemonStartFailed{
    "genpulse.status.daemonStartFailed:",
    "could not start bridge-daemon: ",
    "no se pudo iniciar bridge-daemon: "
};
inline constexpr Message writeFileFailed{
    "genpulse.status.writeFileFailed:",
    "could not write ",
    "no se pudo escribir "
};
inline constexpr Message runPythonFailed{
    "genpulse.status.runPythonFailed:",
    "could not run ",
    "no se pudo ejecutar "
};
inline constexpr Message pythonTimeout{
    "genpulse.status.pythonTimeout:",
    "ComfyUI's Python took too long. See ",
    "El Python de ComfyUI tardó demasiado. Consulta "
};
inline constexpr Message pythonPackagesUnavailable{
    "genpulse.status.pythonPackagesUnavailable:",
    "requests and pillow still cannot be imported from ComfyUI's Python. See ",
    "No se pueden importar requests y pillow en ComfyUI. Consulta "
};
inline constexpr Message daemonCheckFailed{
    "genpulse.status.daemonCheckFailed:",
    "could not check bridge-daemon: ",
    "no se pudo comprobar bridge-daemon: "
};
inline constexpr Message daemonExited{
    "genpulse.status.daemonExited:",
    "bridge-daemon exited (",
    "bridge-daemon terminó ("
};
inline constexpr Message daemonPipeMissing{
    "genpulse.status.daemonPipeMissing:",
    "bridge-daemon did not open its pipe. See ",
    "bridge-daemon no abrió su conexión. Consulta "
};
inline constexpr Message installingPythonPackages{
    "genpulse.status.installingPythonPackages:",
    "Installing requests and pillow into ComfyUI's Python (",
    "Instalando requests y pillow en ComfyUI ("
};
inline constexpr Message waitingBridge{
    "genpulse.status.waitingBridge:",
    "Waiting for the bridge (",
    "Esperando al puente ("
};
inline constexpr Message natronSnippetMissing{
    "genpulse.status.natronSnippetMissing:",
    "GenPulse Natron snippet is missing from the plugin",
    "Falta el script de Natron en el plugin"
};
inline constexpr Message natronHookCopyFailed{
    "genpulse.status.natronHookCopyFailed:",
    "Could not copy the Natron hook",
    "No se pudo copiar el hook de Natron"
};
inline constexpr Message natronUserFolderMissing{
    "genpulse.status.natronUserFolderMissing:",
    "Could not find the user folder for Natron initGui.py",
    "No se encontró la carpeta de initGui.py de Natron"
};
inline constexpr Message natronFolderCreateFailed{
    "genpulse.status.natronFolderCreateFailed:",
    "Could not create the Natron init folder",
    "No se pudo crear la carpeta de inicio de Natron"
};
inline constexpr Message natronInitWriteFailed{
    "genpulse.status.natronInitWriteFailed:",
    "Could not write Natron initGui.py",
    "No se pudo escribir initGui.py de Natron"
};
inline constexpr Message natronReadOwnerInvalid{
    "genpulse.status.natronReadOwnerInvalid:",
    "Invalid Read request owner",
    "Propietario de solicitud Read no válido"
};
inline constexpr Message natronReadPathEmpty{
    "genpulse.status.natronReadPathEmpty:",
    "empty plate path",
    "ruta de imagen vacía"
};
inline constexpr Message natronRestartRequired{
    "genpulse.status.natronRestartRequired:",
    "Restart Natron to enable Read nodes, then click Save result again",
    "Reinicia Natron para activar los nodos Read y vuelve a guardar el resultado"
};
inline constexpr Message natronHookUnresponsive{
    "genpulse.status.natronHookUnresponsive:",
    "Natron hook not responding. Restart Natron and save again",
    "El hook de Natron no responde. Reinicia Natron y vuelve a guardar"
};
inline constexpr Message natronSliceFailed{
    "genpulse.status.natronSliceFailed:",
    "Natron could not continue the export",
    "Natron no pudo continuar la exportación"
};
inline constexpr Message natronReadQueueFailed{
    "genpulse.status.natronReadQueueFailed:",
    "Could not queue the Read node",
    "No se pudo solicitar el nodo Read"
};

} // namespace status_text

std::string localizedStatus(const std::string& text, bool spanish);
StatusKind statusKindFromCode(const std::string& text);

} // namespace genpulse
