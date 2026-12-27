# Copyright (c) 2026 Mildred
# SPDX-License-Identifier: MIT
"""Translations for bridge job status messages."""

from __future__ import annotations

from typing import NamedTuple

from core import status_messages as core_status


class JobMessage(NamedTuple):
    code: str
    english: str
    spanish: str
    spanish_with_phase: str | None = None


class DynamicMessage(NamedTuple):
    code: str
    english: str
    spanish: str


class DynamicStatus(NamedTuple):
    code: str
    values: dict[str, str | int]


class DynamicErrorMessage(NamedTuple):
    code: str
    english: str
    spanish: str
    spanish_with_phase: str | None = None


class DynamicErrorStatus(NamedTuple):
    code: str
    values: dict[str, object]
    phase: str


class JobErrorStatus(NamedTuple):
    code: str
    phase: str


class StatusText(str):
    code: str
    values: dict[str, str | int]

    def __new__(cls, message: JobMessage, **values: str | int) -> StatusText:
        text = super().__new__(cls, message.english.format(**values))
        text.code = message.code
        text.values = values
        return text


# Keep codes unchanged; customize the display values.
CHECK_RUNNING = JobMessage(
    core_status.CHECK_RUNNING.code,
    core_status.CHECK_RUNNING.english, core_status.CHECK_RUNNING.spanish)
CHECK_PULSE = JobMessage("job.check_pulse", "Checking for pulse...", "Checando el pulso...")
PULSE_READY = JobMessage("job.pulse_ready", "Connection alive and beeping.",
                         "Tenemos pulso, conexión viva y latiendo.")
PULSE_READY_NO_INPUTS = JobMessage(
    "job.pulse_ready_no_inputs",
    "Connection alive and beeping.",
    "Tenemos pulso, conexión viva y latiendo.")
OPENING = JobMessage("job.opening", "Opening ComfyUI...", "Abriendo ComfyUI...")
REPLACING = JobMessage(
    "job.replacing", "Replacing ComfyUI workflow...",
    "Reemplazando flujo de ComfyUI...")
CLEANING = JobMessage(
    "job.cleaning", "Cleaning old GenPulse inputs...",
    "Limpiando entradas antiguas de GenPulse...")
CHECK_SESSION = JobMessage(
    "job.check_session", "Checking ComfyUI session...",
    "Comprobando sesión de ComfyUI...")
READ_WORKFLOW = JobMessage(
    "job.read_workflow", "Reading ComfyUI workflow...",
    "Leyendo flujo de ComfyUI...")
FIND_COMPLETED_RUN = JobMessage(
    "job.find_completed_run", "Finding matching ComfyUI run...",
    "Buscando ejecución de ComfyUI...")
CONNECT_IMAGE = JobMessage(
    "job.connect_image", "Connect an image to update inputs",
    "Conecta una imagen para actualizar entradas")
WINDOW_NOT_OPEN = JobMessage(
    "job.window_not_open", "ComfyUI is closed. Press Open in Comfy.",
    "ComfyUI está cerrado. Pulsa Abrir en Comfy.")
CANCELLED = JobMessage("job.cancelled", "Stopped.", "Detenido.")
RECORDED = JobMessage("job.recorded", "Completed run recorded", "Ejecución completada registrada")
RESULT_EXISTS = JobMessage(
    core_status.RESULT_EXISTS.code,
    core_status.RESULT_EXISTS.english, core_status.RESULT_EXISTS.spanish)
SAVED_IMAGE = JobMessage("job.saved_image", "Saved image to {folder}", "Imagen guardada en {folder}")
SAVED_SEQUENCE = JobMessage("job.saved_sequence", "Saved sequence to {folder}", "Secuencia guardada en {folder}")
STOPPED_JOBS = JobMessage("job.stopped_jobs", "Jobs stopped; ComfyUI stays open.",
                          "Trabajos detenidos; ComfyUI sigue abierto.")
WORKFLOW_RESTORED = JobMessage("job.workflow_restored", "Workflow restored.", "Flujo restaurado.")
WORKFLOW_OPENED = JobMessage("job.workflow_opened", "Workflow opened with inputs and result.",
                             "Flujo abierto con entradas y resultado.")
WORKFLOW_OPENED_NO_INPUTS = JobMessage(
    "job.workflow_opened_no_inputs", "Workflow opened. Connect an image and press Open in Comfy.",
    "Flujo abierto. Conecta una imagen y pulsa Abrir en Comfy.")
INPUTS_UPDATED = JobMessage("job.inputs_updated", "Inputs updated in ComfyUI.",
                            "Entradas actualizadas en ComfyUI.")
CLOSING = JobMessage("job.closing", "Closing ComfyUI...", "Closing ComfyUI...")
FIND_RESULT = JobMessage(
    "job.find_result",
    "Finding ComfyUI result...", "Finding ComfyUI result...")
RECORDING = JobMessage(
    "job.recording",
    "Recording ComfyUI run...", "Recording ComfyUI run...")
RESTORING = JobMessage(
    "job.restoring",
    "Restoring ComfyUI session...", "Restoring ComfyUI session...")
OPEN_SEPARATE = JobMessage(
    "job.open_separate",
    "Opening a separate ComfyUI window...",
    "Opening a separate ComfyUI window...")

ERROR_THE_SAVED_RESULT_IS_MISSING_ONE_OR = JobMessage(
    "job.error_the_saved_result_is_missing_one_or",
    "The saved result is missing one or more files", "The saved result is missing one or more files")
ERROR_GENPULSE_OPENED_BUT_THE_GENPULSE_EXTENSION_DID = JobMessage(
    "job.error_genpulse_opened_but_the_genpulse_extension_did",
    "Workflow not applied after 45s. Check GenPulse in ComfyUI/custom_nodes and the ComfyUI page for errors.",
    "Workflow not applied after 45s. Check GenPulse in ComfyUI/custom_nodes and the ComfyUI page for errors.")
ERROR_INCOMPLETE_NATRON_PROJECT_OR_NODE_IDENTITY = JobMessage(
    "job.error_incomplete_natron_project_or_node_identity",
    "Incomplete Natron project or node identity", "Incomplete Natron project or node identity")
ERROR_COMPLETED_RUN_ID_IS_MISSING = JobMessage(
    "job.error_completed_run_id_is_missing",
    "Completed run ID is missing", "Completed run ID is missing")
ERROR_COMFYUI_DID_NOT_PROVIDE_THE_COMPLETED_RUN = JobMessage(
    "job.error_comfyui_did_not_provide_the_completed_run",
    "ComfyUI did not provide the completed run history", "ComfyUI did not provide the completed run history")
ERROR_COULD_NOT_IDENTIFY_THIS_NODE_S_COMFYUI = JobMessage(
    "job.error_could_not_identify_this_node_s_comfyui",
    "ComfyUI window not found. Press Open in Comfy.", "ComfyUI window not found. Press Open in Comfy.")
ERROR_COMPLETED_RUN_RECORD_IS_MISSING_ITS_PROJECT = JobMessage(
    "job.error_completed_run_record_is_missing_its_project",
    "Completed-run record is missing its project, node, run, or history", "Completed-run record is missing its project, node, run, or history")
ERROR_COMPLETED_RUN_SESSION_DOES_NOT_MATCH_THE = JobMessage(
    "job.error_completed_run_session_does_not_match_the",
    "Completed-run session does not match the originating node", "Completed-run session does not match the originating node")
ERROR_COMFYUI_HAS_NOT_RECORDED_A_SUCCESSFUL_COMPLETED = JobMessage(
    "job.error_comfyui_has_not_recorded_a_successful_completed",
    "ComfyUI has not recorded a successful completed run", "ComfyUI has not recorded a successful completed run")
ERROR_THE_COMPLETED_RUN_HAS_NO_EDITABLE_WORKFLOW = JobMessage(
    "job.error_the_completed_run_has_no_editable_workflow",
    "The completed run has no editable workflow or API prompt", "The completed run has no editable workflow or API prompt")
ERROR_NO_COMPLETED_RESULT_WAS_RECORDED_FOR_THIS = JobMessage(
    "job.error_no_completed_result_was_recorded_for_this",
    "No completed result was recorded for this node", "No completed result was recorded for this node")
ERROR_THE_LATEST_COMPLETED_COMFYUI_OUTPUT_FILES_ARE = JobMessage(
    "job.error_the_latest_completed_comfyui_output_files_are",
    "The latest completed ComfyUI output files are unavailable", "The latest completed ComfyUI output files are unavailable")
ERROR_THE_LATEST_COMPLETED_WORKFLOW_IS_UNAVAILABLE = JobMessage(
    "job.error_the_latest_completed_workflow_is_unavailable",
    "The latest completed workflow is unavailable", "The latest completed workflow is unavailable")
ERROR_THE_LATEST_COMPLETED_OUTPUT_SPECIFICATION_IS_UNAVAILABLE = JobMessage(
    "job.error_the_latest_completed_output_specification_is_unavailable",
    "The latest completed output specification is unavailable", "The latest completed output specification is unavailable")
ERROR_THIS_NODE_S_COMFYUI_SESSION_IS_NOT = JobMessage(
    "job.error_this_node_s_comfyui_session_is_not",
    "This node's ComfyUI session is not open. Use Open in Comfy.", "This node's ComfyUI session is not open. Use Open in Comfy.")
ERROR_COMFYUI_RETURNED_AN_EMPTY_WORKFLOW = JobMessage(
    "job.error_comfyui_returned_an_empty_workflow",
    "ComfyUI returned an empty workflow", "ComfyUI returned an empty workflow")
ERROR_GENPULSE_DID_NOT_RETURN_THE_EDITABLE_WORKFLOW = JobMessage(
    "job.error_genpulse_did_not_return_the_editable_workflow",
    "Editable workflow missing. Update the GenPulse extension and restart GenPulse.",
    "Editable workflow missing. Update the GenPulse extension and restart GenPulse.")
ERROR_NO_COMPLETED_RUN_MATCHES_THE_CURRENT_COMFYUI = JobMessage(
    "job.error_no_completed_run_matches_the_current_comfyui",
    "No completed run matches this workflow. Run it in ComfyUI, then save.",
    "No completed run matches this workflow. Run it in ComfyUI, then save.")
ERROR_THIS_NODE_SESSION_WAS_SUPERSEDED_BY_ANOTHER = JobMessage(
    "job.error_this_node_session_was_superseded_by_another",
    "This node session was superseded by another Natron instance; reopen it", "This node session was superseded by another Natron instance; reopen it")
ERROR_COMPLETED_RUN_ID_DOES_NOT_MATCH_THE = JobMessage(
    "job.error_completed_run_id_does_not_match_the",
    "Completed-run ID does not match the ComfyUI history", "Completed-run ID does not match the ComfyUI history")
ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS = JobMessage(
    "job.error_the_completed_aces_exr_image_file_is",
    "The completed ACES EXR image file is unavailable", "The completed ACES EXR image file is unavailable")
ERROR_THE_LATEST_SAVED_RESULT_IS_MISSING_ONE = JobMessage(
    "job.error_the_latest_saved_result_is_missing_one",
    "The latest saved result is missing one or more files", "The latest saved result is missing one or more files")
ERROR_THE_LATEST_SAVED_RESULT_OR_WORKFLOW_IS = JobMessage(
    "job.error_the_latest_saved_result_or_workflow_is",
    "The latest saved result or workflow is unavailable", "The latest saved result or workflow is unavailable")
ERROR_A_NEWER_RESULT_WAS_RECORDED_WHILE_SAVING = JobMessage(
    "job.error_a_newer_result_was_recorded_while_saving",
    "A newer result was recorded while saving; click Save result again", "A newer result was recorded while saving; click Save result again")
ERROR_NO_SAVED_SESSION_IS_AVAILABLE_FOR_THIS = JobMessage(
    "job.error_no_saved_session_is_available_for_this",
    "No saved session is available for this node and ComfyUI is closed", "No saved session is available for this node and ComfyUI is closed")
ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS_2 = JobMessage(
    "job.error_the_completed_aces_exr_image_file_is_2",
    "The completed ACES EXR image file is unavailable.", "The completed ACES EXR image file is unavailable.")
ERROR_HOST_PROJECT_FPS_MUST_BE_POSITIVE_FOR = JobMessage(
    "job.error_host_project_fps_must_be_positive_for",
    "Host project FPS must be positive for the ACES EXR loader", "Host project FPS must be positive for the ACES EXR loader")
ERROR_SEQUENCE_FRAME_NUMBERS_MUST_BE_WHOLE_NUMBERS = JobMessage(
    "job.error_sequence_frame_numbers_must_be_whole_numbers",
    "Sequence frame numbers must be whole numbers", "Sequence frame numbers must be whole numbers")
ERROR_SEQUENCE_LAST_FRAME_MUST_NOT_PRECEDE_FIRST = JobMessage(
    "job.error_sequence_last_frame_must_not_precede_first",
    "Sequence last frame must not precede first frame", "Sequence last frame must not precede first frame")
ERROR_COMFY_DIR_IS_NOT_SET_CANNOT_PREPARE = JobMessage(
    "job.error_comfy_dir_is_not_set_cannot_prepare",
    "comfy_dir is not set - cannot prepare ComfyUI inputs", "comfy_dir is not set - cannot prepare ComfyUI inputs")
ERROR_THIS_PROJECT_AND_NODE_ARE_ALREADY_ACTIVE = JobMessage(
    "job.error_this_project_and_node_are_already_active",
    "Project and node active in another Natron instance; close that session first",
    "Project and node active in another Natron instance; close that session first")
ERROR_THE_SAVED_SESSION_HAS_EXPIRED_OR_IS = JobMessage(
    "job.error_the_saved_session_has_expired_or_is",
    "The saved session has expired or is unavailable", "The saved session has expired or is unavailable")
ERROR_THE_SAVED_SESSION_HAS_NO_EDITABLE_WORKFLOW = JobMessage(
    "job.error_the_saved_session_has_no_editable_workflow",
    "The saved session has no editable workflow", "The saved session has no editable workflow")
ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE = JobMessage(
    "job.error_the_completed_comfyui_image_file_is_unavailable",
    "The completed ComfyUI image file is unavailable", "The completed ComfyUI image file is unavailable")
ERROR_THE_COMPLETED_WORKFLOW_HAS_NO_SUPPORTED_EXR = JobMessage(
    "job.error_the_completed_workflow_has_no_supported_exr",
    "The completed workflow has no supported EXR sequence saver", "The completed workflow has no supported EXR sequence saver")
ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES = JobMessage(
    "job.error_the_completed_workflow_s_exr_sequence_files",
    "The completed workflow's EXR sequence files are missing or incomplete", "The completed workflow's EXR sequence files are missing or incomplete")
ERROR_THE_CURRENT_WORKFLOW_HAS_NO_SUPPORTED_EXR = JobMessage(
    "job.error_the_current_workflow_has_no_supported_exr",
    "The current workflow has no supported EXR sequence saver.", "The current workflow has no supported EXR sequence saver.")
ERROR_THE_COMPLETED_RUN_HAS_NO_SUPPORTED_EXR = JobMessage(
    "job.error_the_completed_run_has_no_supported_exr",
    "The completed run has no supported EXR sequence saver.", "The completed run has no supported EXR sequence saver.")
ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES_2 = JobMessage(
    "job.error_the_completed_workflow_s_exr_sequence_files_2",
    "The completed workflow's EXR sequence files are missing or incomplete.", "The completed workflow's EXR sequence files are missing or incomplete.")

_JOB_MESSAGES = (
    CHECK_RUNNING, CHECK_PULSE, PULSE_READY, PULSE_READY_NO_INPUTS,
    OPENING, REPLACING, CLEANING, CHECK_SESSION, READ_WORKFLOW,
    FIND_COMPLETED_RUN, CONNECT_IMAGE, WINDOW_NOT_OPEN, CANCELLED, RECORDED,
    RESULT_EXISTS, SAVED_IMAGE, SAVED_SEQUENCE, STOPPED_JOBS, WORKFLOW_RESTORED,
    WORKFLOW_OPENED, WORKFLOW_OPENED_NO_INPUTS, INPUTS_UPDATED,
    CLOSING, FIND_RESULT, RECORDING, RESTORING, OPEN_SEPARATE,
)
_JOB_MESSAGES += (
    ERROR_THE_SAVED_RESULT_IS_MISSING_ONE_OR,
    ERROR_GENPULSE_OPENED_BUT_THE_GENPULSE_EXTENSION_DID,
    ERROR_INCOMPLETE_NATRON_PROJECT_OR_NODE_IDENTITY,
    ERROR_COMPLETED_RUN_ID_IS_MISSING,
    ERROR_COMFYUI_DID_NOT_PROVIDE_THE_COMPLETED_RUN,
    ERROR_COULD_NOT_IDENTIFY_THIS_NODE_S_COMFYUI,
    ERROR_COMPLETED_RUN_RECORD_IS_MISSING_ITS_PROJECT,
    ERROR_COMPLETED_RUN_SESSION_DOES_NOT_MATCH_THE,
    ERROR_COMFYUI_HAS_NOT_RECORDED_A_SUCCESSFUL_COMPLETED,
    ERROR_THE_COMPLETED_RUN_HAS_NO_EDITABLE_WORKFLOW,
    ERROR_NO_COMPLETED_RESULT_WAS_RECORDED_FOR_THIS,
    ERROR_THE_LATEST_COMPLETED_COMFYUI_OUTPUT_FILES_ARE,
    ERROR_THE_LATEST_COMPLETED_WORKFLOW_IS_UNAVAILABLE,
    ERROR_THE_LATEST_COMPLETED_OUTPUT_SPECIFICATION_IS_UNAVAILABLE,
    ERROR_THIS_NODE_S_COMFYUI_SESSION_IS_NOT,
    ERROR_COMFYUI_RETURNED_AN_EMPTY_WORKFLOW,
    ERROR_GENPULSE_DID_NOT_RETURN_THE_EDITABLE_WORKFLOW,
    ERROR_NO_COMPLETED_RUN_MATCHES_THE_CURRENT_COMFYUI,
    ERROR_THIS_NODE_SESSION_WAS_SUPERSEDED_BY_ANOTHER,
    ERROR_COMPLETED_RUN_ID_DOES_NOT_MATCH_THE,
    ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS,
    ERROR_THE_LATEST_SAVED_RESULT_IS_MISSING_ONE,
    ERROR_THE_LATEST_SAVED_RESULT_OR_WORKFLOW_IS,
    ERROR_A_NEWER_RESULT_WAS_RECORDED_WHILE_SAVING,
    ERROR_NO_SAVED_SESSION_IS_AVAILABLE_FOR_THIS,
    ERROR_THE_COMPLETED_ACES_EXR_IMAGE_FILE_IS_2,
    ERROR_HOST_PROJECT_FPS_MUST_BE_POSITIVE_FOR,
    ERROR_SEQUENCE_FRAME_NUMBERS_MUST_BE_WHOLE_NUMBERS,
    ERROR_SEQUENCE_LAST_FRAME_MUST_NOT_PRECEDE_FIRST,
    ERROR_COMFY_DIR_IS_NOT_SET_CANNOT_PREPARE,
    ERROR_THIS_PROJECT_AND_NODE_ARE_ALREADY_ACTIVE,
    ERROR_THE_SAVED_SESSION_HAS_EXPIRED_OR_IS,
    ERROR_THE_SAVED_SESSION_HAS_NO_EDITABLE_WORKFLOW,
    ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE,
    ERROR_THE_COMPLETED_WORKFLOW_HAS_NO_SUPPORTED_EXR,
    ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES,
    ERROR_THE_CURRENT_WORKFLOW_HAS_NO_SUPPORTED_EXR,
    ERROR_THE_COMPLETED_RUN_HAS_NO_SUPPORTED_EXR,
    ERROR_THE_COMPLETED_WORKFLOW_S_EXR_SEQUENCE_FILES_2,
)
_BY_CODE = {entry.code: entry for entry in _JOB_MESSAGES}

# Preserve the named placeholders when editing these dynamic messages.
PREPARING_SEQUENCE_ES = "Preparando secuencia {sequence}..."
READING_NATRON_ES = "Leyendo {source} desde Natron..."
CONVERTING_ES = "Convirtiendo {source} a {target}..."
SAVING_INPUT_ES = "Guardando entrada {source} en ComfyUI..."
WAITING_FOR_FILE_ES = (
    "Esperando a que Windows libere {filename} (otro programa lo está usando)..."
)

PREPARING_SEQUENCE = DynamicMessage(
    "job.preparing_sequence", "Preparing {sequence} sequence...", PREPARING_SEQUENCE_ES)
READING_NATRON = DynamicMessage(
    "job.reading_natron", "Reading {source} from Natron...", READING_NATRON_ES)
SENDING_SINGLE = DynamicMessage(
    "job.sending_single", "Sending {number} input to ComfyUI...",
    "Enviando {number} entrada a ComfyUI...")
SENDING_MULTIPLE = DynamicMessage(
    "job.sending_multiple", "Sending {number} inputs to ComfyUI...",
    "Enviando {number} entradas a ComfyUI...")
CONVERTING = DynamicMessage("job.converting", "Converting {source} to {target}...", CONVERTING_ES)
SAVING_INPUT = DynamicMessage(
    "job.saving_input", "Saving {source} to ComfyUI inputs...", SAVING_INPUT_ES)
WAITING_FOR_FILE = DynamicMessage(
    "job.waiting_for_file",
    "Waiting for Windows to release {filename} (another program is using it)...",
    WAITING_FOR_FILE_ES)
WAITING_PAGE = DynamicMessage(
    "job.waiting_page", "Waiting for GenPulse page ({elapsed}s/{total}s)...",
    "Esperando página de GenPulse ({elapsed}s/{total}s)...")
WAITING_WORKFLOW = DynamicMessage(
    "job.waiting_workflow", "Waiting for ComfyUI workflow ({elapsed}s/{total}s)...",
    "Esperando flujo de ComfyUI ({elapsed}s/{total}s)...")
_DYNAMIC_MESSAGES = (
    PREPARING_SEQUENCE, READING_NATRON, SENDING_SINGLE, SENDING_MULTIPLE,
    CONVERTING, SAVING_INPUT, WAITING_FOR_FILE, WAITING_PAGE, WAITING_WORKFLOW,
)
_DYNAMIC_BY_CODE = {entry.code: entry for entry in _DYNAMIC_MESSAGES}


DYNAMIC_ERROR_INVALID_INPUT_CACHE_KEY_FOR = DynamicErrorMessage(
    "job.dynamic_error_invalid_input_cache_key_for",
    "Invalid input cache key for {slot}", "Invalid input cache key for {slot}")
DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND = DynamicErrorMessage(
    "job.dynamic_error_unsupported_output_kind",
    "Unsupported output kind: {kind}", "Unsupported output kind: {kind}")
DYNAMIC_ERROR_CACHED_IS_MISSING_OR_CHANGED_REOPEN_TO = DynamicErrorMessage(
    "job.dynamic_error_cached_is_missing_or_changed_reopen_to",
    "Cached {slot} is missing or changed; reopen to export it again", "Cached {slot} is missing or changed; reopen to export it again")
DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_THE_EXPECTED_COMFYUI = DynamicErrorMessage(
    "job.dynamic_error_image_input_is_outside_the_expected_comfyui",
    "image input is outside the expected ComfyUI input path: {raw_path}", "image input is outside the expected ComfyUI input path: {raw_path}")
DYNAMIC_ERROR_COULD_NOT_READ_TEMPORARY_GENPULSE_INPUT = DynamicErrorMessage(
    "job.dynamic_error_could_not_read_temporary_genpulse_input",
    "could not read temporary GenPulse input {raw}", "could not read temporary GenPulse input {raw}")
DYNAMIC_ERROR_TIMELINE_FRAME_MUST_BE_A_WHOLE_NUMBER = DynamicErrorMessage(
    "job.dynamic_error_timeline_frame_must_be_a_whole_number",
    "{slot} timeline frame must be a whole number", "{slot} timeline frame must be a whole number")
DYNAMIC_ERROR_SEQUENCE_FRAME_HAS_NO_FRAME_NUMBER = DynamicErrorMessage(
    "job.dynamic_error_sequence_frame_has_no_frame_number",
    "Sequence frame has no frame number: {source}", "Sequence frame has no frame number: {source}")
DYNAMIC_ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE = DynamicErrorMessage(
    "job.dynamic_error_the_completed_comfyui_image_file_is_unavailable",
    "The completed ComfyUI image file is unavailable.{detail}", "The completed ComfyUI image file is unavailable.{detail}")
DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND_2 = DynamicErrorMessage(
    "job.dynamic_error_unsupported_output_kind_2",
    "unsupported output kind: {output_kind}", "unsupported output kind: {output_kind}")
DYNAMIC_ERROR_CACHED_USES_A_DIFFERENT_IO_PACK_REOPEN = DynamicErrorMessage(
    "job.dynamic_error_cached_uses_a_different_io_pack_reopen",
    "Cached {slot} uses a different IO pack; reopen to export it again", "Cached {slot} uses a different IO pack; reopen to export it again")
DYNAMIC_ERROR_MISSING_INPUT_SPEC_FOR_SEQUENCE_SLOT = DynamicErrorMessage(
    "job.dynamic_error_missing_input_spec_for_sequence_slot",
    "missing input_spec for sequence slot {slot}", "missing input_spec for sequence slot {slot}")
DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_COMFYUI_S_INPUT = DynamicErrorMessage(
    "job.dynamic_error_image_input_is_outside_comfyui_s_input",
    "image input is outside ComfyUI's input folder: {raw_path}", "image input is outside ComfyUI's input folder: {raw_path}")
DYNAMIC_ERROR_INVALID_SAVED_SEQUENCE_PATTERN = DynamicErrorMessage(
    "job.dynamic_error_invalid_saved_sequence_pattern",
    "Invalid saved sequence pattern: {plate}", "Invalid saved sequence pattern: {plate}")
DYNAMIC_ERROR_STOP_JOBS = DynamicErrorMessage(
    "job.dynamic_error_stop_jobs",
    "could not stop all ComfyUI jobs: {details}", "could not stop all ComfyUI jobs: {details}")

_DYNAMIC_ERROR_MESSAGES = (
    DYNAMIC_ERROR_INVALID_INPUT_CACHE_KEY_FOR,
    DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND,
    DYNAMIC_ERROR_CACHED_IS_MISSING_OR_CHANGED_REOPEN_TO,
    DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_THE_EXPECTED_COMFYUI,
    DYNAMIC_ERROR_COULD_NOT_READ_TEMPORARY_GENPULSE_INPUT,
    DYNAMIC_ERROR_TIMELINE_FRAME_MUST_BE_A_WHOLE_NUMBER,
    DYNAMIC_ERROR_SEQUENCE_FRAME_HAS_NO_FRAME_NUMBER,
    DYNAMIC_ERROR_THE_COMPLETED_COMFYUI_IMAGE_FILE_IS_UNAVAILABLE,
    DYNAMIC_ERROR_UNSUPPORTED_OUTPUT_KIND_2,
    DYNAMIC_ERROR_CACHED_USES_A_DIFFERENT_IO_PACK_REOPEN,
    DYNAMIC_ERROR_MISSING_INPUT_SPEC_FOR_SEQUENCE_SLOT,
    DYNAMIC_ERROR_IMAGE_INPUT_IS_OUTSIDE_COMFYUI_S_INPUT,
    DYNAMIC_ERROR_INVALID_SAVED_SEQUENCE_PATTERN,
    DYNAMIC_ERROR_STOP_JOBS,
)
_DYNAMIC_ERROR_BY_CODE = {entry.code: entry for entry in _DYNAMIC_ERROR_MESSAGES}


def dynamic_status(entry: DynamicMessage, **values: str | int) -> DynamicStatus:
    return DynamicStatus(entry.code, values)


def status_code(message: str | DynamicStatus | DynamicErrorStatus | JobErrorStatus) -> str:
    if isinstance(message, (DynamicStatus, DynamicErrorStatus, JobErrorStatus)):
        return message.code
    if isinstance(message, StatusText):
        return message.code
    if isinstance(message, core_status.StatusText):
        return message.code
    entry = _BY_CODE.get(message)
    return entry.code if entry is not None else ""


def localize_job_message(
    message: str | DynamicStatus | DynamicErrorStatus | JobErrorStatus, language: str
) -> str:
    if isinstance(message, core_status.StatusText):
        return core_status.localize(message, language)
    if isinstance(message, StatusText):
        entry = _BY_CODE[message.code]
        template = entry.spanish if language == "es" else entry.english
        return template.format(**message.values)
    if isinstance(message, JobErrorStatus):
        entry = _BY_CODE[message.code]
        if language == "es" and message.phase:
            text = entry.spanish_with_phase if entry.spanish_with_phase is not None else entry.english
        else:
            text = entry.spanish if language == "es" else entry.english
        return text + " (while: " + message.phase + ")" if message.phase else text
    if isinstance(message, DynamicErrorStatus):
        entry = _DYNAMIC_ERROR_BY_CODE[message.code]
        if language == "es" and message.phase:
            template = entry.spanish_with_phase if entry.spanish_with_phase is not None else entry.english
        else:
            template = entry.spanish if language == "es" else entry.english
        text = template.format(**message.values)
        return text + " (while: " + message.phase + ")" if message.phase else text
    if isinstance(message, DynamicStatus):
        entry = _DYNAMIC_BY_CODE[message.code]
        template = entry.spanish if language == "es" else entry.english
        return template.format(**message.values)
    entry = _BY_CODE.get(message)
    if entry is not None:
        return entry.spanish if language == "es" else entry.english
    return message
