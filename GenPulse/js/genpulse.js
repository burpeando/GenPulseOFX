// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";

const LEGACY_ROLE = "genflow_input";
const SAVE_ROLE = "genpulse_save";
const SAVE_SEQ_ROLE = "genpulse_save_seq";
const DEFAULT_SESSION = "default";

const PACK_NODES = {
    aces: { loader: "ACESIOEXRLoader", saver: "ACESIOEXRSaver" },
    hq: { loader: "LoadEXRFrames", saver: "SaveEXRFrames" },
};

let bridgeSession = DEFAULT_SESSION;
let bridgeLabel = "GenPulse";
let applyingReplace = false;
let applyingArm = false;
let loadingWorkflow = false;
let previousBeforeUnload = null;
let originalPreventDefault = null;
let closePromptPreventDefault = null;
let closePromptTimeout = null;
const sessionWorkflows = new Map();
const handedOff = new Set();
const pendingReplacements = new Map();
const handledUpdates = new Set();
const completedArms = new Map();
const snapshotSignatures = new Map();
const snapshotBlocked = new Map();
const snapshotOwners = new Map();
let snapshotQueue = Promise.resolve();
let syncedWorkflowSessions = null;
let hasObservedOpenWorkflow = false;
let startupWorkflows = null;
let startupCleanupDone = false;
const pageParams = new URLSearchParams(window.location.search);
const pageSessionId = pageParams.get("genpulse_session") || DEFAULT_SESSION;
const pageWindowId = pageParams.get("genpulse_window") || "";
const fallbackPage = pageParams.get("genpulse_fallback") === "1";
let suppressClosePrompt = false;

function restoreClosePrompt() {
    suppressClosePrompt = false;
    if (closePromptTimeout !== null) {
        window.clearTimeout(closePromptTimeout);
        closePromptTimeout = null;
    }
    if (window.onbeforeunload === null) window.onbeforeunload = previousBeforeUnload;
    previousBeforeUnload = null;
    if (closePromptPreventDefault && Event.prototype.preventDefault === closePromptPreventDefault) {
        Event.prototype.preventDefault = originalPreventDefault;
    }
    originalPreventDefault = null;
    closePromptPreventDefault = null;
}

function suppressBeforeUnloadPreventDefault() {
    if (closePromptPreventDefault) return;
    originalPreventDefault = Event.prototype.preventDefault;
    closePromptPreventDefault = function () {
        if (suppressClosePrompt && this.type === "beforeunload") return;
        return originalPreventDefault.call(this);
    };
    Event.prototype.preventDefault = closePromptPreventDefault;
}

window.addEventListener("beforeunload", (event) => {
    if (suppressClosePrompt) event.stopImmediatePropagation();
}, true);

function roleFor(slot) {
    return `genpulse_input_${slot}`;
}

async function nameWorkflowTab(label) {
    const name = String(label || "GenPulse");
    document.title = name;
    const workflow = activeWorkflow();
    if (!workflow) return;
    try {
        if (typeof workflow.filename === "string") workflow.filename = name;
        else if (typeof workflow.name === "string") workflow.name = name;
        else console.warn("GenPulse could not set the workflow tab title", name);
    } catch (err) {
        console.warn("GenPulse could not set the workflow tab title", err);
    }
}

function applyWindowIcon() {
    const href = new URL("./studio.burp.genpulse.GenPulseNode.png", import.meta.url).href;
    let link = document.querySelector("link[rel='icon']");
    if (!link) {
        link = document.createElement("link");
        link.rel = "icon";
        document.head.appendChild(link);
    }
    link.type = "image/png";
    link.href = href;
}

function readSessionFromUrl() {
    const params = new URLSearchParams(window.location.search);
    bridgeSession = params.get("genpulse_session") || DEFAULT_SESSION;
    bridgeLabel = params.get("genpulse_label") || "GenPulse";
    document.title = bridgeLabel;
    applyWindowIcon();
}

function sessionIdOf(detail) {
    return detail?.session_id || DEFAULT_SESSION;
}

function labelOf(detail) {
    return String(detail?.instance_label || bridgeLabel || "GenPulse");
}

function handlesSession(detail) {
    const sid = sessionIdOf(detail);
    return Boolean(
        pageWindowId &&
        !handedOff.has(sid) &&
        detail?.window_id === pageWindowId
    );
}

function workflowManager() {
    return app.workflowManager || app.extensionManager?.workflowManager || app.extensionManager?.workflow || null;
}

function activeWorkflow() {
    const wm = workflowManager();
    return wm?.activeWorkflow || wm?.active || null;
}

function openWorkflows() {
    const wm = workflowManager();
    const service = app.extensionManager?.workflow;
    if (Array.isArray(service?.openWorkflows)) return service.openWorkflows;
    if (Array.isArray(wm?.openWorkflows)) return wm.openWorkflows;
    return null;
}

function sameWorkflow(left, right) {
    return left === right || Boolean(left?.instanceId && left.instanceId === right?.instanceId);
}

function ownedWorkflow(sid, workflows) {
    const known = sessionWorkflows.get(sid);
    const liveKnown = known && workflows.find((workflow) => sameWorkflow(workflow, known));
    if (liveKnown && liveKnown.genpulseSession !== sid) {
        throw new Error("GenPulse workflow ownership does not match the requested node");
    }
    const matches = workflows.filter((workflow) => workflow?.genpulseSession === sid);
    if (matches.length > 1) throw new Error("More than one open workflow belongs to this GenPulse node");
    return matches[0] || null;
}

function rememberWorkflow(sid, workflow = activeWorkflow()) {
    if (workflow) {
        workflow.genpulseSession = sid;
        sessionWorkflows.set(sid, workflow);
    }
    if (app.graph) {
        app.graph.extra = { ...app.graph.extra, genpulse_session_id: sid };
    }
}

async function syncWorkflowRegistry() {
    const workflows = openWorkflows();
    if (!workflows) return;
    if (workflows.length) hasObservedOpenWorkflow = true;
    else if (!hasObservedOpenWorkflow) return;

    const sessionIds = [];
    const closedSessionIds = [];
    for (const sid of sessionWorkflows.keys()) {
        const workflow = ownedWorkflow(sid, workflows);
        if (workflow) {
            sessionWorkflows.set(sid, workflow);
            sessionIds.push(sid);
        } else {
            closedSessionIds.push(sid);
        }
    }
    sessionIds.sort();
    if (
        !closedSessionIds.length &&
        syncedWorkflowSessions &&
        syncedWorkflowSessions.length === sessionIds.length &&
        syncedWorkflowSessions.every((sid, index) => sid === sessionIds[index])
    ) {
        return;
    }

    const response = await api.fetchApi("/genpulse/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            window_id: pageWindowId,
            session_ids: sessionIds,
            tracked_session_ids: [...sessionWorkflows.keys()],
        }),
    });
    if (!response.ok) throw new Error(`workflow registry sync failed (${response.status})`);
    for (const sid of closedSessionIds) sessionWorkflows.delete(sid);
    syncedWorkflowSessions = sessionIds;
}

function notifyBridge(message) {
    console.warn(message);
}

async function waitForGraph() {
    const deadline = Date.now() + 10000;
    while (!app.graph || !app.canvas) {
        if (Date.now() >= deadline) throw new Error("ComfyUI graph/canvas did not become ready");
        await new Promise((resolve) => window.setTimeout(resolve, 50));
    }
}

async function captureStartupWorkflows() {
    if (startupWorkflows) return;
    const service = app.extensionManager?.workflow;
    const manager = workflowManager();
    const store = [service, manager].find((item) => typeof item?.tabsRestored === "boolean");
    if (!store) throw new Error("This ComfyUI frontend cannot verify startup workflow restoration.");
    const deadline = Date.now() + 30000;
    while (!store.tabsRestored) {
        if (Date.now() >= deadline) throw new Error("ComfyUI did not finish restoring its workflow tabs.");
        await new Promise((resolve) => window.setTimeout(resolve, 50));
    }
    const workflows = openWorkflows();
    if (!workflows) throw new Error("ComfyUI cannot verify the startup workflow tabs.");
    startupWorkflows = [...workflows];
}

async function closeStartupWorkflows(sid) {
    if (startupCleanupDone) return;
    const current = activeWorkflow();
    if (!current || current.genpulseSession !== sid) {
        throw new Error("Cannot close startup workflows without the active GenPulse workflow.");
    }
    for (const startup of startupWorkflows) {
        const workflows = openWorkflows();
        if (!workflows) throw new Error("ComfyUI cannot verify the startup workflow tabs.");
        const workflow = workflows.find((item) => sameWorkflow(item, startup));
        if (!workflow || sameWorkflow(workflow, current)) continue;
        if ([...sessionWorkflows.values()].some((owned) => sameWorkflow(owned, workflow))) continue;
        if (sameWorkflow(workflow, activeWorkflow())) {
            throw new Error("Cannot close a startup workflow while it is active.");
        }
        const store = [app.extensionManager?.workflow, workflowManager()]
            .find((item) => typeof item?.closeWorkflow === "function");
        if (!store) throw new Error("This ComfyUI frontend cannot close startup workflow tabs.");
        await store.closeWorkflow(workflow);
        const remaining = openWorkflows();
        if (!remaining || remaining.some((item) => sameWorkflow(item, workflow))) {
            throw new Error("ComfyUI could not close an unrelated startup workflow tab.");
        }
    }
    startupCleanupDone = true;
}

async function loadRecoveredWorkflow(workflow) {
    const deadline = Date.now() + 10000;
    while (true) {
        await waitForGraph();
        try {
            await app.loadGraphData(workflow, true, true, activeWorkflow());
            return;
        } catch (err) {
            if (!String(err?.message || err).includes("getCanvas: canvas is null") || Date.now() >= deadline) throw err;
            await new Promise((resolve) => window.setTimeout(resolve, 100));
        }
    }
}

function validatedSnapshot(sid, data = app.graph.serialize()) {
    const workflow = JSON.parse(JSON.stringify(data));
    if (workflow.extra?.genpulse_session_id && workflow.extra.genpulse_session_id !== sid) {
        throw new Error("The displayed workflow belongs to another GenPulse node");
    }
    workflow.extra = { ...workflow.extra, genpulse_session_id: sid };
    if (!Array.isArray(workflow.nodes) || !workflow.nodes.length) throw new Error("Workflow has no nodes");
    const ids = new Set(workflow.nodes.map((node) => String(node.id)));
    if (ids.size !== workflow.nodes.length) throw new Error("Workflow has duplicate node IDs");
    for (const link of workflow.links || []) {
        if (!Array.isArray(link) || link.length !== 6 || !ids.has(String(link[1])) || !ids.has(String(link[3]))) {
            throw new Error("Workflow has invalid links");
        }
    }
    const isolated = new app.graph.constructor();
    try {
        if (isolated.configure(JSON.parse(JSON.stringify(workflow))) === true) throw new Error("Workflow contains unavailable node types");
        const loaded = isolated.serialize();
        if (loaded.nodes?.length !== workflow.nodes.length ||
            JSON.stringify(loaded.links || []) !== JSON.stringify(workflow.links || []) ||
            loaded.nodes.some((node, index) =>
                String(node.id) !== String(workflow.nodes[index].id) ||
                node.type !== workflow.nodes[index].type ||
                JSON.stringify(node.widgets_values) !== JSON.stringify(workflow.nodes[index].widgets_values))) {
            throw new Error("Workflow did not survive a save/reload verification");
        }
    } finally {
        isolated.clear();
    }
    return workflow;
}

function graphSignature(workflow) {
    return JSON.stringify({
        // Loading an image preview resizes its node without editing the workflow.
        nodes: workflow.nodes.map((node) => {
            const stable = { ...node };
            delete stable.size;
            return stable;
        }),
        links: workflow.links, groups: workflow.groups,
        definitions: workflow.definitions, config: workflow.config,
    });
}

function reportSnapshotError(sid, err) {
    const message = `Could not save workflow edits; the previous saved workflow was kept. ${String(err?.message || err)}`;
    notifyBridge(message);
    return api.fetchApi("/genpulse/snapshot", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ session_id: sid, window_id: pageWindowId, error: message }),
    }).then((response) => {
        if (!response.ok) throw new Error(`Could not report workflow warning (${response.status})`);
    }).catch((failure) => console.error("GenPulse could not report its workflow warning", failure));
}

function saveWorkflowEdits(target = activeWorkflow()) {
    if (applyingReplace || applyingArm || loadingWorkflow) return snapshotQueue;
    const sid = target?.genpulseSession;
    if (!sid || snapshotOwners.get(sid) === false) return snapshotQueue;
    let workflow;
    try {
        const current = sameWorkflow(target, activeWorkflow());
        const data = current ? app.graph.serialize() : target.activeState;
        if (!data) throw new Error("The closing workflow has no available editable state");
        if (!current && data.extra?.genpulse_session_id !== sid) {
            throw new Error("The closing workflow's stored graph ownership could not be verified");
        }
        workflow = validatedSnapshot(sid, data);
        if (current) target.changeTracker?.captureCanvasState?.();
    } catch (err) {
        snapshotQueue = snapshotQueue.then(() => reportSnapshotError(sid, err));
        return snapshotQueue;
    }
    if (snapshotBlocked.get(sid) === graphSignature(workflow)) return snapshotQueue;
    snapshotBlocked.delete(sid);
    pendingReplacements.delete(sid);
    const signature = JSON.stringify(workflow);
    if (snapshotSignatures.get(sid) === signature) return snapshotQueue;
    snapshotQueue = snapshotQueue.then(async () => {
        if (snapshotSignatures.get(sid) === signature) return;
        const response = await api.fetchApi("/genpulse/snapshot", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ session_id: sid, window_id: pageWindowId, workflow }),
        });
        if (!response.ok) {
            const detail = await response.json();
            throw new Error(detail.message || `Workflow snapshot failed (${response.status})`);
        }
        snapshotSignatures.set(sid, signature);
    }).catch((err) => {
        return reportSnapshotError(sid, err);
    });
    return snapshotQueue;
}

function watchWorkflowEdits() {
    const graph = app.graph;
    if (graph && !graph.genpulseWatching) {
        const previous = graph.onAfterChange;
        graph.onAfterChange = function (...args) {
            const result = previous?.apply(this, args);
            if (!applyingReplace && !app.configuringGraph) {
                saveWorkflowEdits();
            }
            return result;
        };
        graph.genpulseWatching = true;
    }
    for (const service of new Set([workflowManager(), app.extensionManager?.workflow])) {
        if (!service) continue;
        for (const name of ["closeWorkflow", "openWorkflow", "setActiveWorkflow"]) {
            const previous = service[name];
            if (typeof previous !== "function" || previous.genpulseWatching) continue;
            const wrapped = async function (...args) {
                await saveWorkflowEdits(name === "closeWorkflow" ? args[0] : activeWorkflow());
                return previous.apply(this, args);
            };
            wrapped.genpulseWatching = true;
            service[name] = wrapped;
        }
    }
}

async function activateWorkflow(workflow) {
    if (!workflow || workflow === "current") return;
    if (sameWorkflow(activeWorkflow(), workflow)) return;
    const wm = workflowManager();
    if (!workflow.activeState && typeof workflow.load === "function") await workflow.load();
    if (typeof app.loadGraphData === "function" && workflow.activeState) {
        await saveWorkflowEdits();
        const loaded = await app.loadGraphData(
            JSON.parse(JSON.stringify(workflow.activeState)), true, true, workflow,
        );
        if (loaded === false) throw new Error("ComfyUI could not load this node's workflow");
    } else {
        if (typeof wm?.openWorkflow === "function") await wm.openWorkflow(workflow);
        else if (typeof wm?.setActiveWorkflow === "function") await wm.setActiveWorkflow(workflow);
        else if (typeof workflow.open === "function") await workflow.open();
        else throw new Error("ComfyUI cannot activate this node's workflow");
    }
}

async function createWorkflowTab() {
    const wm = workflowManager();
    const service = app.extensionManager?.workflow;
    const previous = activeWorkflow();
    try {
        if (typeof wm?.createNewWorkflow === "function") {
            await wm.createNewWorkflow();
            return Boolean(activeWorkflow() && activeWorkflow() !== previous);
        }
        if (typeof wm?.createWorkflow === "function") {
            await wm.createWorkflow();
            return Boolean(activeWorkflow() && activeWorkflow() !== previous);
        }
        if (typeof service?.createNewTemporary === "function") {
            const workflow = service.createNewTemporary();
            await activateWorkflow(workflow);
            return Boolean(activeWorkflow() && activeWorkflow() !== previous);
        }
    } catch (err) {
        console.warn("GenPulse could not create a workflow tab", err);
    }
    return false;
}

async function focusSession(detail) {
    const sid = sessionIdOf(detail);
    const label = labelOf(detail);
    bridgeLabel = label;
    const createFallbackTab = fallbackPage && sid === pageSessionId && !sessionWorkflows.has(sid);
    if (!createFallbackTab) {
        const workflows = openWorkflows();
        let known = sessionWorkflows.get(sid);
        const staleKnown = known && workflows && !workflows.includes(known);
        if (staleKnown) {
            sessionWorkflows.delete(sid);
            known = null;
        }
        if (known) {
            await activateWorkflow(known);
            rememberWorkflow(sid, known);
            await nameWorkflowTab(label);
            return "ok";
        }
        const active = activeWorkflow();
        if (active?.genpulseSession === sid) {
            rememberWorkflow(sid, active);
            await nameWorkflowTab(label);
            return "ok";
        }
        if (!staleKnown && app.graph?.extra?.genpulse_session_id === sid) {
            rememberWorkflow(sid, active);
            await nameWorkflowTab(label);
            return "ok";
        }
    }
    if (!(await createWorkflowTab())) return "need_window";
    const newActive = activeWorkflow();
    rememberWorkflow(sid, newActive);
    await nameWorkflowTab(label);
    return "ok";
}

function normalizeFiles(detail) {
    if (Array.isArray(detail?.files)) {
        return detail.files.filter((item) => item && item.slot);
    }
    if (detail?.filename) return [{ slot: "Image1", kind: "image", filename: detail.filename }];
    return [];
}

function ioPackFrom(detail, files) {
    const named = String(detail?.io_pack || "").toLowerCase();
    if (named && PACK_NODES[named]) return named;
    for (const file of files) {
        const pack = String(file?.io_pack || "").toLowerCase();
        if (pack && PACK_NODES[pack]) return pack;
    }
    return "aces";
}

function packNodes(pack) {
    return PACK_NODES[pack] || PACK_NODES.aces;
}

function isFirstSlot(slot) {
    return /[^\d]1$/.test(slot);
}

function findInputNode(slot) {
    const nodes = app.graph?._nodes || [];
    const role = roleFor(slot);
    const found = nodes.find((node) => node?.properties?.genpulse_role === role);
    if (found) return found;
    if (!isFirstSlot(slot)) return null;
    const legacy = nodes.find((node) => node?.properties?.genpulse_role === LEGACY_ROLE);
    if (!legacy) return null;
    legacy.properties = legacy.properties || {};
    legacy.properties.genpulse_role = role;
    return legacy;
}

function findSaveNode() {
    const nodes = app.graph?._nodes || [];
    return (
        nodes.find((node) => node?.properties?.genpulse_role === SAVE_SEQ_ROLE) ||
        nodes.find((node) => node?.properties?.genpulse_role === SAVE_ROLE) ||
        null
    );
}

function findSaveImageNode() {
    const nodes = app.graph?._nodes || [];
    return nodes.find((node) => node?.properties?.genpulse_role === SAVE_ROLE) || null;
}

function setImageWidget(node, filename) {
    const widget = (node.widgets || []).find((item) => item.name === "image");
    if (!widget) return false;
    const values = widget.options?.values;
    if (Array.isArray(values) && !values.includes(filename)) values.push(filename);
    widget.value = filename;
    if (typeof widget.callback === "function") widget.callback(filename);
    return true;
}

function setWidgetValue(node, names, value) {
    const list = Array.isArray(names) ? names : [names];
    for (const name of list) {
        const widget = (node.widgets || []).find((item) => item.name === name);
        if (!widget) continue;
        widget.value = value;
        if (typeof widget.callback === "function") widget.callback(value);
        return true;
    }
    return false;
}

function placeInput(node, index) {
    const others = (app.graph?._nodes || []).filter(
        (item) => item !== node && !String(item?.properties?.genpulse_role || "").startsWith("genpulse_input"),
    );
    let x = 80;
    let y = 80;
    if (others.length) {
        x = Math.min(...others.map((item) => item.pos?.[0] ?? 0)) - 480;
        y = Math.min(...others.map((item) => item.pos?.[1] ?? 0));
    }
    y += index * 180;
    if (Array.isArray(node.pos) || ArrayBuffer.isView(node.pos)) {
        node.pos[0] = x;
        node.pos[1] = y;
    } else {
        node.pos = [x, y];
    }
}

function incompatibleInput(slot, detail) {
    return new Error(
        `Could not update ${slot}: ${detail}. The original input was kept. ` +
        "Put the new source on a new input instead of updating an incompatible type.",
    );
}

function sequenceWidgets(node, file, pack) {
    const path = file.path || file.pattern || "";
    if (pack === "hq") {
        return [
            setWidgetValue(node, "filepath", file.pattern || path),
            setWidgetValue(node, "start_frame", Number(file.first_frame || file.start_number || 1001)),
            setWidgetValue(node, "end_frame", Number(file.last_frame || file.first_frame || 1001)),
        ];
    }
    const values = [
        setWidgetValue(node, ["file_path", "filepath"], path),
        setWidgetValue(node, "frame_mode", file.kind === "image" ? "single" : "range"),
        setWidgetValue(node, "first_frame", Number(file.first_frame ?? file.start_number ?? 1001)),
        setWidgetValue(node, "last_frame", Number(file.last_frame ?? file.first_frame ?? 1001)),
    ];
    if (file.aces_exr) {
        values.push(setWidgetValue(node, "colorspace", "Output - sRGB"));
        values.push(setWidgetValue(node, "output_transform", "Output - sRGB"));
        if (file.kind === "sequence") values.push(setWidgetValue(node, "preview_fps", Number(file.preview_fps)));
    }
    return values;
}

function hasSequenceWidgets(node, pack) {
    const names = new Set((node.widgets || []).map((widget) => widget.name));
    if (pack === "hq") return ["filepath", "start_frame", "end_frame"].every((name) => names.has(name));
    return (names.has("file_path") || names.has("filepath")) &&
        ["frame_mode", "first_frame", "last_frame"].every((name) => names.has(name));
}

function replacementLinks(oldNode, newNode, slot) {
    if ((oldNode.inputs || []).some((input) => input.link != null)) {
        throw incompatibleInput(slot, "the current loader has connected inputs");
    }
    const links = [];
    for (const [oldIndex, output] of (oldNode.outputs || []).entries()) {
        if (!output.links?.length) continue;
        const candidates = (newNode.outputs || [])
            .map((item, index) => ({ item, index }))
            .filter(({ item }) => item.type === output.type);
        const named = candidates.filter(({ item }) => item.name === output.name);
        const match = named.length === 1 ? named[0] : candidates.length === 1 ? candidates[0] : null;
        if (!match) throw incompatibleInput(slot, `the ${output.name || output.type} output cannot be transferred`);
        for (const id of output.links) {
            const link = app.graph.links?.[id];
            const target = link && app.graph.getNodeById(link.target_id);
            const input = target?.inputs?.[link?.target_slot];
            if (!link || !target || !input || input.link !== id || link.parentId != null ||
                typeof target.onBeforeConnectInput === "function" ||
                !globalThis.LiteGraph.isValidConnection(match.item.type, input.type)) {
                throw incompatibleInput(slot, "a workflow connection cannot be transferred");
            }
            links.push({ oldIndex, newIndex: match.index, target, targetSlot: link.target_slot });
        }
    }
    return links;
}

function replaceInputNode(oldNode, slot, file, pack, type) {
    if (!["LoadImage", PACK_NODES.aces.loader, PACK_NODES.hq.loader].includes(oldNode.type)) {
        throw incompatibleInput(slot, `the current loader ${oldNode.type} is not supported`);
    }
    let node;
    try {
        node = globalThis.LiteGraph?.createNode(type);
        if (!node) throw new Error(`could not create ${type}`);
        if (type !== "LoadImage") {
            if (!hasSequenceWidgets(node, pack)) throw new Error(`${type} is missing required controls`);
            if (sequenceWidgets(node, file, pack).some((value) => !value))
                throw new Error(`${type} is missing required controls`);
        } else if (!setImageWidget(node, file.filename)) {
            throw new Error(`${type} is missing required controls`);
        }
    } catch (err) {
        throw incompatibleInput(slot, String(err?.message || err));
    }
    const links = replacementLinks(oldNode, node, slot);
    node.properties = node.properties || {};
    node.properties.genpulse_role = roleFor(slot);
    node.title = oldNode.title;
    node.pos = Array.from(oldNode.pos || [80, 80]);
    app.graph.add(node);
    try {
        for (const link of links) {
            const connected = node.connect(link.newIndex, link.target, link.targetSlot);
            if (!connected || connected.origin_id !== node.id || connected.target_id !== link.target.id ||
                connected.target_slot !== link.targetSlot || link.target.inputs?.[link.targetSlot]?.link !== connected.id) {
                throw new Error("ComfyUI refused a replacement connection");
            }
        }
    } catch (err) {
        app.graph.remove(node);
        const failed = links.filter((link) => {
            const input = link.target.inputs?.[link.targetSlot];
            if (!input) return true;
            if (input.link != null) {
                const current = app.graph.links?.[input.link];
                return !current || current.origin_id !== oldNode.id || current.origin_slot !== link.oldIndex;
            }
            return !oldNode.connect(link.oldIndex, link.target, link.targetSlot);
        });
        if (failed.length) {
            throw new Error(`Could not restore ${slot} connections after a failed update: ${String(err?.message || err)}`);
        }
        throw incompatibleInput(slot, String(err?.message || err));
    }
    app.graph.remove(oldNode);
    return node;
}

function ensureOne(slot, file, index, focus, pack) {
    if (!file || !app.graph) return null;
    const kind = file.kind || (file.filename ? "image" : "sequence");
    if (file.aces_exr) return ensureSequenceInput(slot, file, index, focus, "aces");
    if (kind === "sequence") return ensureSequenceInput(slot, file, index, focus, pack);
    if (!file.filename) return null;
    let created = false;
    let node = findInputNode(slot);
    if (node && node.type !== "LoadImage") {
        node = replaceInputNode(node, slot, file, pack, "LoadImage");
        if (focus && app.canvas?.centerOnNode) app.canvas.centerOnNode(node);
        return node;
    }
    if (!node) {
        const LiteGraph = globalThis.LiteGraph;
        if (!LiteGraph?.createNode) throw new Error("LiteGraph is not available");
        node = LiteGraph.createNode("LoadImage");
        if (!node) throw new Error("Could not create a LoadImage node");
        node.properties = node.properties || {};
        node.properties.genpulse_role = roleFor(slot);
        node.title = `GenPulse ${slot}`;
        app.graph.add(node);
        placeInput(node, index);
        created = true;
    }
    if (!setImageWidget(node, file.filename)) {
        throw new Error(`Could not update ${slot}: LoadImage is missing its image control.`);
    }
    if ((created || focus) && app.canvas?.centerOnNode) app.canvas.centerOnNode(node);
    return node;
}

function ensureSequenceInput(slot, file, index, focus, pack) {
    const types = packNodes(pack);
    const LiteGraph = globalThis.LiteGraph;
    if (!LiteGraph?.createNode) throw new Error("LiteGraph is not available");
    let node = findInputNode(slot);
    let created = false;
    if (node && node.type !== types.loader) {
        node = replaceInputNode(node, slot, file, pack, types.loader);
        if (focus && app.canvas?.centerOnNode) app.canvas.centerOnNode(node);
        return node;
    }
    if (!node) {
        node = LiteGraph.createNode(types.loader);
        if (!node) throw new Error(`Could not create ${types.loader} — install ComfyUI-ACES-IO or ComfyUI-HQ-Image-Save`);
        node.properties = node.properties || {};
        node.properties.genpulse_role = roleFor(slot);
        node.title = `GenPulse ${slot}`;
        app.graph.add(node);
        placeInput(node, index);
        created = true;
    }
    if (!hasSequenceWidgets(node, pack)) {
        throw new Error(`Could not update ${slot}: ${types.loader} is missing required controls.`);
    }
    if (sequenceWidgets(node, file, pack).some((value) => !value)) {
        throw new Error(`Could not update ${slot}: ${types.loader} is missing required controls.`);
    }
    if ((created || focus) && app.canvas?.centerOnNode) app.canvas.centerOnNode(node);
    return node;
}

function clearGraph() {
    if (typeof app.clear === "function") {
        app.clear();
        return;
    }
    const graph = app.graph;
    if (!graph) return;
    if (typeof graph.clear === "function") {
        graph.clear();
        return;
    }
    const nodes = [...(graph._nodes || [])];
    for (const node of nodes) {
        try {
            graph.remove(node);
        } catch (_) {
            /* ignore */
        }
    }
}

function ensureSaveImage(anchorNode) {
    let save = findSaveImageNode();
    if (save && save.type !== "SaveImageAdvanced" && save.type !== "SaveImage") {
        app.graph.remove(save);
        save = null;
    }
    if (!save) {
        const LiteGraph = globalThis.LiteGraph;
        if (!LiteGraph?.createNode) throw new Error("LiteGraph is not available");
        save = LiteGraph.createNode("SaveImageAdvanced");
        if (save) {
            const configured = [
                setWidgetValue(save, "format", "exr"),
                setWidgetValue(save, "format.bit_depth", "32-bit float"),
                setWidgetValue(save, "format.input_color_space", "sRGB"),
            ];
            if (configured.some((value) => !value)) {
                console.warn("GenPulse SaveImageAdvanced is missing expected widgets; using SaveImage");
                save = null;
            }
        }
        if (!save) {
            save = LiteGraph.createNode("SaveImage");
            if (!save) throw new Error("Could not create SaveImage or SaveImageAdvanced");
            setWidgetValue(save, "filename_prefix", "GenPulse");
            console.warn("GenPulse SaveImageAdvanced is unavailable; using built-in SaveImage");
        }
        save.properties = save.properties || {};
        save.properties.genpulse_role = SAVE_ROLE;
        app.graph.add(save);
        const ax = anchorNode?.pos?.[0] ?? 120;
        const ay = anchorNode?.pos?.[1] ?? 80;
        save.pos = [ax + 420, ay];
    }
    if (anchorNode && typeof anchorNode.connect === "function") {
        try {
            anchorNode.connect(0, save, 0);
        } catch (err) {
            console.warn("GenPulse could not wire result saver", err);
        }
    }
    save.title = "GenPulse Result";
    return save;
}

function ensureSequenceSave(outputFile, anchorNode, pack) {
    const types = packNodes(pack);
    const LiteGraph = globalThis.LiteGraph;
    let save = app.graph?._nodes?.find((node) => node?.properties?.genpulse_role === SAVE_SEQ_ROLE);
    if (!save) {
        save = LiteGraph.createNode(types.saver);
        if (!save) throw new Error(`Could not create ${types.saver}`);
        save.properties = save.properties || {};
        save.properties.genpulse_role = SAVE_SEQ_ROLE;
        app.graph.add(save);
        const ax = anchorNode?.pos?.[0] ?? 120;
        const ay = anchorNode?.pos?.[1] ?? 80;
        save.pos = [ax + 420, ay + 200];
    }
    if (outputFile) {
        const padding = Number(outputFile.padding || 4);
        const pattern = outputFile.pattern || outputFile.output_dir || "";
        if (pack === "hq") {
            setWidgetValue(save, "filepath", pattern);
            setWidgetValue(save, "start_frame", Number(outputFile.start_number || 1001));
        } else {
            if (outputFile.output_dir) setWidgetValue(save, ["output_dir", "output_directory"], outputFile.output_dir);
            setWidgetValue(save, ["filename", "file_name"], `plate.%0${padding}d.exr`);
            setWidgetValue(save, "start_frame", Number(outputFile.start_number || 1001));
        }
    }
    if (anchorNode && typeof anchorNode.connect === "function") {
        try {
            anchorNode.connect(0, save, 0);
        } catch (err) {
            console.warn("GenPulse could not wire sequence saver", err);
        }
    }
    save.title = "GenPulse Sequence";
    return save;
}

function ensureAcesSave(outputFile, anchorNode) {
    const save = globalThis.LiteGraph?.createNode(PACK_NODES.aces.saver);
    if (!save) throw new Error("Could not create ACESIOEXRSaver; install ComfyUI-ACES-IO");
    const configured = [
        setWidgetValue(save, ["output_dir", "output_directory"], outputFile.output_dir),
        setWidgetValue(save, ["filename", "file_name"], `plate.%0${Number(outputFile.padding || 4)}d.exr`),
        setWidgetValue(save, "start_frame", Number(outputFile.start_number ?? 1001)),
        setWidgetValue(save, "colorspace", "Output - sRGB"),
        setWidgetValue(save, "input_transform", "Output - sRGB"),
    ];
    if (configured.some((value) => !value)) throw new Error("ACESIOEXRSaver is missing required controls");
    save.properties = save.properties || {};
    save.properties.genpulse_role = outputFile.kind === "sequence_output" ? SAVE_SEQ_ROLE : SAVE_ROLE;
    save.title = outputFile.kind === "sequence_output" ? "GenPulse Sequence" : "GenPulse Result";
    app.graph.add(save);
    save.pos = [(anchorNode?.pos?.[0] ?? 120) + 420, anchorNode?.pos?.[1] ?? 80];
    if (anchorNode) {
        const imageOutput = (anchorNode.outputs || []).findIndex((item) => item.name === "image");
        const frameOutput = (anchorNode.outputs || []).findIndex((item) => item.name === "first_frame");
        const imageInput = (save.inputs || []).findIndex((item) => item.name === "image");
        let frameInput = (save.inputs || []).findIndex((item) => item.name === "start_frame" || item.widget?.name === "start_frame");
        if (frameInput < 0) {
            const widget = (save.widgets || []).find((item) => item.name === "start_frame");
            if (widget && window.comfyAPI?.widgetInputs?.convertToInput)
                window.comfyAPI.widgetInputs.convertToInput(save, widget);
            frameInput = (save.inputs || []).findIndex((item) => item.name === "start_frame" || item.widget?.name === "start_frame");
        }
        if (imageOutput < 0 || frameOutput < 0 || imageInput < 0 || frameInput < 0 ||
            !anchorNode.connect(imageOutput, save, imageInput) ||
            !anchorNode.connect(frameOutput, save, frameInput)) {
            throw new Error("Could not connect ACES loader image and first_frame to the saver");
        }
    }
    return save;
}

function ensureInputs(files, { focus = false, pack = "aces" } = {}) {
    if (!files.length || !app.graph) return {};
    const ids = {};
    const inputs = files.filter((item) => item.slot && item.slot !== "__output__");
    inputs.forEach((file, index) => {
        const node = ensureOne(file.slot, file, index, focus && index === 0, pack);
        if (node) ids[file.slot] = String(node.id);
    });
    app.graph.setDirtyCanvas(true, true);
    return ids;
}

function outputSpecFromFiles(files) {
    return files.find((item) => item.slot === "__output__" && ["sequence_output", "image_output"].includes(item.kind)) || null;
}

function replaceBridgeWorkflow(files, pack) {
    clearGraph();
    const ids = ensureInputs(files, { focus: true, pack });
    const firstSlot = files.find((f) => f.slot && f.slot !== "__output__" && isFirstSlot(f.slot)) || files.find((f) => f.slot && f.slot !== "__output__");
    const anchor = firstSlot ? findInputNode(firstSlot.slot) : null;
    const outputFile = outputSpecFromFiles(files);
    if (outputFile?.kind === "image_output" || outputFile?.aces_exr) ensureAcesSave(outputFile, anchor);
    else if (outputFile) ensureSequenceSave(outputFile, anchor, pack);
    else ensureSaveImage(anchor);
    app.graph?.setDirtyCanvas(true, true);
    return ids;
}

function isBridgeWorkflow(files, pack) {
    const nodes = app.graph?._nodes || [];
    const expectedRoles = new Set(files.filter((file) => file.slot !== "__output__").map((file) => roleFor(file.slot)));
    const output = outputSpecFromFiles(files);
    const sequence = output?.kind === "sequence_output";
    if (nodes.length !== expectedRoles.size + 1) return false;

    let hasSave = false;
    for (const node of nodes) {
        const role = node?.properties?.genpulse_role;
        if (
            (sequence
                ? role === SAVE_SEQ_ROLE && node.type === packNodes(pack).saver && node.title === "GenPulse Sequence"
                : role === SAVE_ROLE && (node.type === "SaveImageAdvanced" || node.type === "SaveImage" || node.type === PACK_NODES.aces.saver) && node.title === "GenPulse Result") &&
            !hasSave
        ) {
            hasSave = true;
        } else if (!expectedRoles.delete(role)) {
            return false;
        }
    }
    return hasSave && expectedRoles.size === 0;
}

async function postReady(extra = {}) {
    await api.fetchApi("/genpulse/ready", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ window_id: pageWindowId, session_id: bridgeSession, ...extra }),
    });
}

async function updateState(detail) {
    const id = encodeURIComponent(detail.update_id);
    const sid = encodeURIComponent(sessionIdOf(detail));
    const wid = encodeURIComponent(pageWindowId);
    const response = await api.fetchApi(`/genpulse/update/${id}?session_id=${sid}&window_id=${wid}`);
    if (response.status === 404) return null;
    if (!response.ok) throw new Error(`input update status failed (${response.status})`);
    return await response.json();
}

async function postUpdateResult(detail, status, message = "") {
    const response = await api.fetchApi(`/genpulse/update/${encodeURIComponent(detail.update_id)}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            session_id: sessionIdOf(detail), window_id: pageWindowId, status, message,
        }),
    });
    if (!response.ok) throw new Error(`input update confirmation failed (${response.status})`);
}

async function applyBridgeArm(detail) {
    if (!handlesSession(detail)) return;
    const sid = sessionIdOf(detail);
    const updateId = String(detail?.update_id || "");
    const armId = detail?.seq;
    const completed = completedArms.get(sid);
    if (!updateId && armId && completed?.id === armId) {
        await postReady({ session_id: sid, warning: completed.warning });
        return;
    }
    if (updateId && handledUpdates.has(updateId)) return;
    if (updateId) {
        handledUpdates.add(updateId);
        window.setTimeout(() => handledUpdates.delete(updateId), 120000);
    }
    try {
        await saveWorkflowEdits();
        applyingArm = true;
        if (updateId) {
            const state = await updateState(detail);
            if (!state || state.status !== "waiting") return;
        }
        await waitForGraph();
        const cleanStartup = !updateId && sid === pageSessionId && !startupCleanupDone;
        if (cleanStartup) await captureStartupWorkflows();
        const focus = await focusSession(detail);
        if (focus === "need_window") {
            if (updateId) throw new Error("Could not activate this node's ComfyUI workflow. Open it and try updating again.");
            handedOff.add(sid);
            await postReady({ session_id: sid, need_window: true });
            return;
        }
        bridgeSession = sid;
        snapshotOwners.set(sid, Boolean(detail.project_path && detail.node_id));
        await waitForGraph();
        const files = normalizeFiles(detail);
        const pack = ioPackFrom(detail, files);
        const replace = Boolean(detail?.replace_workflow);
        const restore = detail?.restore_workflow;
        if (!files.length && !replace) {
            if (updateId) throw new Error("No usable input files were received.");
            return;
        }
        if (updateId) {
            const state = await updateState(detail);
            if (!state || state.status !== "waiting") return;
        }
        let warning = String(detail?.recovery_warning || "");
        if (restore && typeof restore === "object" && Object.keys(restore).length) {
            pendingReplacements.delete(sid);
            applyingReplace = true;
            try {
                if (typeof app.loadGraphData !== "function") {
                    throw new Error("This ComfyUI frontend cannot restore the saved workflow.");
                }
                const candidate = JSON.parse(JSON.stringify(restore));
                candidate.extra = { ...candidate.extra, genpulse_session_id: sid };
                await loadRecoveredWorkflow(candidate);
                await waitForGraph();
                ensureInputs(files, { focus: true, pack });
                if (!app.graph?._nodes?.length) throw new Error("The recovered workflow is empty");
                validatedSnapshot(sid);
            } catch (err) {
                warning = `could not recover workflow: ${String(err?.message || err)}. Opened a fresh bridge workflow.`;
                await waitForGraph();
                replaceBridgeWorkflow(files, pack);
                if (!isBridgeWorkflow(files, pack)) throw new Error("Could not construct the recovery fallback workflow");
            } finally {
                applyingReplace = false;
            }
        } else if (replace) {
            pendingReplacements.set(sid, {
                files,
                pack,
                until: Date.now() + 60000,
            });
            applyingReplace = true;
            try {
                replaceBridgeWorkflow(files, pack);
                if (!isBridgeWorkflow(files, pack)) throw new Error("Could not construct the bridge workflow");
            } finally {
                applyingReplace = false;
            }
        } else {
            applyingReplace = true;
            try {
                ensureInputs(files, { focus: true, pack });
            } finally {
                applyingReplace = false;
            }
        }
        rememberWorkflow(sid);
        activeWorkflow()?.changeTracker?.captureCanvasState?.();
        if (cleanStartup) await closeStartupWorkflows(sid);
        if (warning) {
            snapshotBlocked.set(sid, graphSignature(app.graph.serialize()));
            pendingReplacements.set(sid, { files, pack, until: Date.now() + 60000 });
            notifyBridge(warning);
        }
        watchWorkflowEdits();
        if (!updateId && armId) completedArms.set(sid, { id: armId, warning });
        applyingArm = false;
        if (updateId) await postUpdateResult(detail, "ok");
        else await postReady({ warning });
    } catch (err) {
        console.error("GenPulse arm apply failed", err);
        if (updateId) {
            try {
                await postUpdateResult(detail, "error", String(err?.message || err));
            } catch (reportError) {
                console.error("GenPulse could not report input update error", reportError);
            }
        } else {
            try {
                await postReady({ session_id: sid, error: String(err?.message || err) });
            } catch (reportError) {
                console.error("GenPulse could not report workflow error", reportError);
            }
        }
    } finally {
        applyingArm = false;
    }
}

let bridgeOperationQueue = Promise.resolve();

function enqueueBridgeOperation(operation) {
    const result = bridgeOperationQueue.then(operation);
    bridgeOperationQueue = result.catch((err) => {
        console.error("GenPulse operation failed", err);
    });
    return bridgeOperationQueue;
}

async function postResult(body) {
    await api.fetchApi("/genpulse/capture-result", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...body, window_id: pageWindowId }),
    });
}

api.addEventListener("genpulse.arm", (event) => {
    enqueueBridgeOperation(() => applyBridgeArm(event?.detail || {}));
});

async function closeSessionTab(sid) {
    const workflows = openWorkflows();
    if (!workflows) throw new Error("ComfyUI cannot verify the open workflow tabs");
    const target = ownedWorkflow(sid, workflows);
    if (target) {
        await saveWorkflowEdits(target);
        if (sameWorkflow(activeWorkflow(), target)) {
            const command = app.extensionManager?.command;
            if (!command?.commands?.some((item) => item.id === "Workspace.CloseWorkflow")) {
                throw new Error("This ComfyUI frontend does not expose its native workflow-close command");
            }
            await command.execute("Workspace.CloseWorkflow");
        } else {
            const store = app.extensionManager?.workflow || workflowManager();
            if (typeof store?.closeWorkflow !== "function") throw new Error("ComfyUI cannot close the requested workflow tab");
            await store.closeWorkflow(target);
        }
        if (openWorkflows()?.some((workflow) => sameWorkflow(workflow, target))) {
            throw new Error("Closing this GenPulse workflow was cancelled or failed; the tab remains open");
        }
    }
    handedOff.delete(sid);
    await syncWorkflowRegistry();
}

api.addEventListener("genpulse.close_session", (event) => {
    const detail = event?.detail || {};
    if (!pageWindowId || detail.window_id !== pageWindowId || !detail.session_id) return;
    enqueueBridgeOperation(async () => {
        let result = "closed";
        let message = "";
        try {
            await closeSessionTab(detail.session_id);
        } catch (err) {
            result = "error";
            message = String(err?.message || err);
            console.error("GenPulse could not close this node's workflow", err);
        }
        const response = await api.fetchApi("/genpulse/close-session", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                session_id: detail.session_id, window_id: pageWindowId, result, message,
            }),
        });
        if (!response.ok) throw new Error(`Could not report workflow closure (${response.status})`);
    });
});

api.addEventListener("genpulse.prepare_close", (event) => {
    const detail = event?.detail || {};
    if (detail.window_id !== pageWindowId || !detail.request_id) return;
    if (!suppressClosePrompt) {
        previousBeforeUnload = window.onbeforeunload;
        window.onbeforeunload = null;
    }
    suppressClosePrompt = true;
    suppressBeforeUnloadPreventDefault();
    if (closePromptTimeout !== null) window.clearTimeout(closePromptTimeout);
    closePromptTimeout = window.setTimeout(() => {
        closePromptTimeout = null;
        restoreClosePrompt();
    }, 5000);
    api.fetchApi("/genpulse/close-ready", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
            window_id: pageWindowId,
            request_id: detail.request_id,
        }),
    }).catch((err) => {
        restoreClosePrompt();
        console.warn("GenPulse close preparation failed", err);
    });
});

api.addEventListener("genpulse.capture", (event) => {
    enqueueBridgeOperation(async () => {
        const detail = event?.detail || {};
        if (!handlesSession(detail)) return;
        const focus = await focusSession(detail);
        if (focus !== "ok") return;
        bridgeSession = sessionIdOf(detail);
        const id = detail.id;
        if (!id) return;
        const files = normalizeFiles(detail);
        const pack = ioPackFrom(detail, files);
        try {
            const inputFiles = files.filter((item) => item.slot && item.slot !== "__output__");
            const inputNodes = inputFiles.length ? ensureInputs(inputFiles, { pack }) : {};
            const expected = new Set(inputFiles.map((item) => item.slot));
            if (inputFiles.length && Object.keys(inputNodes).length !== expected.size) {
                throw new Error("Could not prepare every GenPulse input");
            }
            const exported = await app.graphToPrompt();
            const prompt = exported?.output;
            if (!prompt || typeof prompt !== "object") {
                throw new Error("ComfyUI did not export an API prompt");
            }
            const workflowJson = app.graph?.serialize?.();
            if (!workflowJson || typeof workflowJson !== "object") {
                throw new Error("ComfyUI did not serialize the editable workflow");
            }
            const saveNode = findSaveNode();
            await postResult({
                id,
                status: "ok",
                prompt,
                workflow_json: workflowJson,
                input_nodes: inputNodes,
                output_node: saveNode ? String(saveNode.id) : "",
            });
        } catch (err) {
            await postResult({ id, status: "error", message: String(err?.message || err) });
        }
    });
});

api.addEventListener("genpulse.record_error", (event) => {
    const detail = event?.detail || {};
    if (detail.window_id !== pageWindowId) return;
    const message = String(detail.message || "Could not record the completed GenPulse run.");
    console.error(message);
});

app.registerExtension({
    name: "GenPulse",
    async beforeLoadGraph() {
        await saveWorkflowEdits();
        loadingWorkflow = true;
    },
    async afterConfigureGraph() {
        watchWorkflowEdits();
    },
    onGraphLoadError() {
        loadingWorkflow = false;
    },
    async afterLoadGraph() {
        loadingWorkflow = false;
        watchWorkflowEdits();
        if (applyingReplace || applyingArm) return;
        const workflow = activeWorkflow();
        const sid = workflow?.genpulseSession || app.graph?.extra?.genpulse_session_id;
        const pending = sid ? pendingReplacements.get(sid) : null;
        if (!pending) return;
        if (Date.now() > pending.until) {
            pendingReplacements.delete(sid);
            return;
        }
        if (isBridgeWorkflow(pending.files, pending.pack || "aces")) {
            pendingReplacements.delete(sid);
            return;
        }
        pendingReplacements.delete(sid);
        applyingReplace = true;
        try {
            replaceBridgeWorkflow(pending.files, pending.pack || "aces");
            rememberWorkflow(sid, workflow);
        } finally {
            applyingReplace = false;
        }
    },
    async setup() {
        if (!pageWindowId) return;
        readSessionFromUrl();
        watchWorkflowEdits();
        const workflow = activeWorkflow();
        if (
            !fallbackPage &&
            workflow &&
            (workflow.genpulseSession === bridgeSession ||
                app.graph?.extra?.genpulse_session_id === bridgeSession)
        ) {
            rememberWorkflow(bridgeSession, workflow);
        }
        try {
            await api.fetchApi("/genpulse/register", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    session_id: bridgeSession,
                    label: bridgeLabel,
                    window_id: pageWindowId,
                }),
            });
        } catch (err) {
            console.warn("GenPulse register failed", err);
        }
        try {
            await syncWorkflowRegistry();
        } catch (err) {
            console.warn("GenPulse workflow registry sync failed", err);
        }
        window.setInterval(() => {
            syncWorkflowRegistry().catch((err) => {
                console.warn("GenPulse workflow registry sync failed", err);
            });
        }, 500);
        try {
            const response = await api.fetchApi(
                `/genpulse/arm?session_id=${encodeURIComponent(bridgeSession)}` +
                `&window_id=${encodeURIComponent(pageWindowId)}`,
            );
            if (!response.ok) return;
            const data = await response.json();
            if (!data || (!normalizeFiles(data).length && !data.replace_workflow)) return;
            enqueueBridgeOperation(() => applyBridgeArm(data));
        } catch (err) {
            console.error("GenPulse setup failed", err);
        }
    },
});