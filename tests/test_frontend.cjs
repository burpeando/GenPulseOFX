// Copyright (c) 2026 Mildred
// SPDX-License-Identifier: MIT
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

function harness(search = "?genpulse_window=window-a") {
    let nodeId = 0;
    let linkId = 0;
    const graph = {
        _nodes: [],
        links: {},
        add(node) { node.id = ++nodeId; node.graph = this; this._nodes.push(node); },
        getNodeById(id) { return this._nodes.find((node) => node.id === id); },
        remove(node) {
            for (const link of Object.values(this.links)) {
                if (link.origin_id === node.id || link.target_id === node.id) this.disconnect(link.id);
            }
            this._nodes = this._nodes.filter((item) => item !== node);
            node.graph = null;
        },
        disconnect(id) {
            const link = this.links[id];
            if (!link) return;
            const origin = this.getNodeById(link.origin_id);
            const target = this.getNodeById(link.target_id);
            if (origin) origin.outputs[link.origin_slot].links = origin.outputs[link.origin_slot].links.filter((item) => item !== id);
            if (target) target.inputs[link.target_slot].link = null;
            delete this.links[id];
        },
        setDirtyCanvas() {},
        clear() { for (const node of [...this._nodes]) this.remove(node); },
        serialize() {
            return {
                nodes: this._nodes.map((node) => ({
                    id: node.id, type: node.type, title: node.title, properties: node.properties, size: node.size,
                    widgets_values: node.widgets.map((widget) => widget.value),
                })),
                links: Object.values(this.links).map((link) =>
                    [link.id, link.origin_id, link.origin_slot, link.target_id, link.target_slot, link.type || "IMAGE"]),
                extra: this.extra || {},
            };
        },
    };
    const types = {
        LoadImage: { outputs: [["IMAGE", "IMAGE"], ["MASK", "MASK"]], widgets: ["image"] },
        ACESIOEXRLoader: { outputs: [["image", "IMAGE"], ["frame_count", "INT"], ["first_frame", "INT"], ["last_frame", "INT"]], widgets: ["file_path", "frame_mode", "first_frame", "last_frame", "colorspace", "output_transform", "preview_fps"] },
        LoadEXRFrames: { outputs: [["RGB", "IMAGE"], ["alpha", "MASK"]], widgets: ["filepath", "start_frame", "end_frame"] },
        SaveImage: { outputs: [], inputs: [["images", "IMAGE"]], widgets: ["filename_prefix"] },
        ACESIOEXRSaver: { outputs: [], inputs: [["image", "IMAGE"], ["start_frame", "INT"]], widgets: ["output_dir", "filename", "start_frame", "colorspace", "input_transform"] },
        SaveEXRFrames: { outputs: [], widgets: [] },
    };
    function makeNode(type) {
        const spec = types[type];
        if (!spec) return null;
        return {
            type, properties: {}, pos: [12, 34], title: type,
            inputs: (spec.inputs || []).map(([name, inputType]) => ({ name, type: inputType, link: null })),
            outputs: spec.outputs.map(([name, outputType]) => ({ name, type: outputType, links: [] })),
            widgets: spec.widgets.map((name) => ({ name, value: "" })),
            connect(index, target, targetSlot) {
                if (target.rejectConnections || target.rejectType === this.type) return null;
                const input = target.inputs[targetSlot];
                if (input.link != null) graph.disconnect(input.link);
                const id = ++linkId;
                const link = { id, origin_id: this.id, origin_slot: index, target_id: target.id, target_slot: targetSlot };
                graph.links[id] = link;
                this.outputs[index].links.push(id);
                input.link = id;
                return link;
            },
        };
    }
    const workflow = { filename: "workflow" };
    graph.constructor = class {
        configure(data) {
            this.data = JSON.parse(JSON.stringify(data));
            return data.nodes.some((node) => !types[node.type]);
        }
        serialize() { return this.data; }
        clear() {}
    };
    const messages = [];
    const app = {
        graph, canvas: {}, workflowManager: { activeWorkflow: workflow },
        registerExtension(extension) { this.extension = extension; },
        ui: { dialog: { show(message) { messages.push(message); } } },
    };
    const results = [];
    const listeners = new Map();
    const api = {
        addEventListener(name, callback) { listeners.set(name, callback); },
        async fetchApi(url, options = {}) {
            if (options.method === "POST") {
                results.push({ url, body: JSON.parse(options.body) });
                return { ok: true, status: 200 };
            }
            return { ok: true, status: 200, json: async () => ({ status: "waiting" }) };
        },
    };
    const window = {
        location: { search }, addEventListener() {},
        setTimeout(callback, delay) { return delay <= 100 ? setTimeout(callback, delay) : 0; },
        clearTimeout, setInterval() {},
    };
    const icon = { rel: "icon", href: "http://localhost/favicon.ico", type: "image/x-icon" };
    const document = {
        title: "ComfyUI",
        querySelector(selector) { return selector === "link[rel='icon']" ? icon : null; },
        createElement() { return {}; },
        head: { appendChild() {} },
    };
    const LiteGraph = {
        createNode: makeNode,
        isValidConnection: (source, target) => source === target || target === "*",
    };
    const context = vm.createContext({ app, api, window, LiteGraph, document, Event: class {}, URL, URLSearchParams, console });
    const source = fs.readFileSync(path.join(__dirname, "..", "GenPulse", "js", "genpulse.js"), "utf8")
        .replace(/^import .*;\s*$/gm, "")
        .replaceAll("import.meta.url", '"http://localhost/extensions/GenPulse/genpulse.js"');
    vm.runInContext(source + "\nglobalThis.subject = { ensureOne, isBridgeWorkflow, replaceBridgeWorkflow, applyBridgeArm, sessionWorkflows, pendingReplacements, saveWorkflowEdits, watchWorkflowEdits, closeSessionTab, syncWorkflowRegistry, activateWorkflow };", context);
    return { app, api, document, icon, graph, makeNode, subject: context.subject, workflow, results, messages, listeners };
}

test("only GenPulse windows change the ComfyUI title and icon", async () => {
    for (const search of ["", "?genpulse_session=node-a"]) {
        const h = harness(search);
        await h.app.extension.setup();
        assert.equal(h.document.title, "ComfyUI");
        assert.equal(h.icon.href, "http://localhost/favicon.ico");
        assert.equal(h.icon.type, "image/x-icon");
    }

    const h = harness("?genpulse_window=window-a&genpulse_session=node-a&genpulse_label=Node+A");
    await h.app.extension.setup();
    assert.equal(h.document.title, "Node A");
    assert.equal(h.icon.href, "http://localhost/extensions/GenPulse/studio.burp.genpulse.GenPulseNode.png");
    assert.equal(h.icon.type, "image/png");
});

function tabHarness() {
    const h = harness();
    const state = (sid) => ({
        nodes: [{ id: 1, type: "LoadImage", title: sid, widgets_values: [sid] },
                { id: 2, type: "SaveImage", widgets_values: ["output"] }],
        links: [[1, 1, 0, 2, 0, "IMAGE"]], extra: { genpulse_session_id: sid },
    });
    const first = { genpulseSession: "first", instanceId: "tab-first", activeState: state("first") };
    const second = { genpulseSession: "second", instanceId: "tab-second", activeState: state("second") };
    const store = h.app.workflowManager;
    store.openWorkflows = [first, second];
    store.activeWorkflow = second;
    let displayed = second.activeState;
    h.graph.extra = displayed.extra;
    h.graph.serialize = () => JSON.parse(JSON.stringify(displayed));
    store.openWorkflow = async (workflow) => { store.activeWorkflow = workflow; };
    store.closeWorkflow = async (workflow) => {
        store.openWorkflows = store.openWorkflows.filter((item) => item !== workflow);
    };
    h.app.loadGraphData = async (data, _clean, _restore, workflow) => {
        displayed = JSON.parse(JSON.stringify(data));
        h.graph.extra = displayed.extra;
        store.activeWorkflow = workflow;
    };
    h.app.extensionManager = {
        command: {
            commands: [{ id: "Workspace.CloseWorkflow" }],
            async execute(id) {
                assert.equal(id, "Workspace.CloseWorkflow");
                if (h.cancelClose) return;
                const closing = store.activeWorkflow;
                const replacement = store.openWorkflows.find((item) => item !== closing);
                await h.app.loadGraphData(replacement.activeState, true, true, replacement);
                await store.closeWorkflow(closing);
            },
        },
    };
    h.subject.sessionWorkflows.set("first", first);
    h.subject.sessionWorkflows.set("second", second);
    return { ...h, first, second, store, control: h };
}

function startupHarness(search = "?genpulse_window=window-a&genpulse_session=node-a") {
    const h = harness(search);
    const store = h.app.workflowManager;
    const old = h.workflow;
    const saved = { filename: "saved", isModified: false };
    const unsaved = { filename: "unsaved", isModified: true };
    const created = { filename: "new", activeState: { nodes: [], links: [] } };
    store.tabsRestored = true;
    store.openWorkflows = [old, saved, unsaved];
    store.createNewTemporary = () => created;
    store.closeWorkflow = async (workflow) => {
        store.openWorkflows = store.openWorkflows.filter((item) => item !== workflow);
    };
    h.app.extensionManager = { workflow: store };
    h.app.loadGraphData = async (_data, _clean, _restore, workflow) => {
        store.activeWorkflow = workflow;
        if (!store.openWorkflows.includes(workflow)) store.openWorkflows.push(workflow);
    };
    return { ...h, store, old, saved, unsaved, created };
}

test("startup discards restored tabs only after the sent workflow is ready", async () => {
    const h = startupHarness();
    h.store.tabsRestored = false;
    const operation = h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    await new Promise((resolve) => setTimeout(resolve, 10));
    assert.equal(h.store.activeWorkflow, h.old);
    assert.equal(h.store.openWorkflows.length, 3);
    h.store.tabsRestored = true;
    await operation;
    assert.deepEqual(h.store.openWorkflows, [h.created]);
    assert.equal(h.store.activeWorkflow, h.created);
    assert.ok(h.subject.isBridgeWorkflow([image], "aces"));
    assert.ok(h.results.some((item) => item.url === "/genpulse/ready" && !item.body.error));
    const later = { filename: "opened later" };
    h.store.openWorkflows.push(later);
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    assert.ok(h.store.openWorkflows.includes(later));
});

test("startup preserves another live GenPulse tab, including in fallback windows", async () => {
    for (const suffix of ["", "&genpulse_fallback=1"]) {
        const h = startupHarness("?genpulse_window=window-a&genpulse_session=node-a" + suffix);
        h.saved.genpulseSession = "node-b";
        h.subject.sessionWorkflows.set("node-b", h.saved);
        await h.subject.applyBridgeArm({
            session_id: "node-a", window_id: "window-a", replace_workflow: true,
            files: [image], io_pack: "aces",
        });
        assert.deepEqual(h.store.openWorkflows, [h.saved, h.created]);
    }
});

test("startup reports a tab close failure rather than reporting readiness", async () => {
    const h = startupHarness();
    h.store.closeWorkflow = async () => { throw new Error("close failed"); };
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    const reply = h.results.find((item) => item.url === "/genpulse/ready");
    assert.match(reply.body.error, /close failed/);
    assert.ok(h.store.openWorkflows.includes(h.old));
});

test("retrying a partial startup cleanup leaves later tabs alone", async () => {
    const h = startupHarness();
    const close = h.store.closeWorkflow;
    let failed = false;
    h.store.closeWorkflow = async (workflow) => {
        if (workflow === h.saved && !failed) {
            failed = true;
            throw new Error("close failed");
        }
        await close(workflow);
    };
    const arm = {
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    };
    await h.subject.applyBridgeArm(arm);
    const later = { filename: "opened later" };
    h.store.openWorkflows.push(later);
    await h.subject.applyBridgeArm(arm);
    assert.deepEqual(h.store.openWorkflows, [h.created, later]);
    const replies = h.results.filter((item) => item.url === "/genpulse/ready");
    assert.match(replies[0].body.error, /close failed/);
    assert.equal(replies[1].body.error, undefined);
});

test("startup reports frontends that cannot verify tab restoration", async () => {
    const h = startupHarness();
    delete h.store.tabsRestored;
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    const reply = h.results.find((item) => item.url === "/genpulse/ready");
    assert.match(reply.body.error, /cannot verify startup workflow restoration/);
    assert.deepEqual(h.store.openWorkflows, [h.old, h.saved, h.unsaved]);
});

test("extension setup returns before ComfyUI restores its tabs", async () => {
    const h = startupHarness();
    h.store.tabsRestored = false;
    const fetch = h.api.fetchApi;
    h.api.fetchApi = async (url, options) => {
        if (url.startsWith("/genpulse/arm?")) {
            return { ok: true, json: async () => ({
                session_id: "node-a", window_id: "window-a", replace_workflow: true,
                files: [image], io_pack: "aces",
            }) };
        }
        return fetch(url, options);
    };
    await h.app.extension.setup();
    assert.equal(h.store.activeWorkflow, h.old);
    h.store.tabsRestored = true;
    const deadline = Date.now() + 1000;
    while (!h.results.some((item) => item.url === "/genpulse/ready")) {
        if (Date.now() > deadline) throw new Error("GenPulse did not finish opening");
        await new Promise((resolve) => setTimeout(resolve, 10));
    }
    assert.deepEqual(h.store.openWorkflows, [h.created]);
    assert.ok(!h.results.find((item) => item.url === "/genpulse/ready").body.error);
});

test("restoring a GenPulse workflow also removes unrelated startup tabs", async () => {
    const h = startupHarness();
    h.subject.replaceBridgeWorkflow([image], "aces");
    const recovered = h.graph.serialize();
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        restore_workflow: recovered, files: [image], io_pack: "aces",
    });
    assert.deepEqual(h.store.openWorkflows, [h.created]);
    assert.ok(h.results.some((item) => item.url === "/genpulse/ready" && !item.body.error));
});

test("ordinary ComfyUI pages do not alter restored tabs", async () => {
    const h = startupHarness("?genpulse_session=node-a");
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    assert.deepEqual(h.store.openWorkflows, [h.old, h.saved, h.unsaved]);
});

test("host closing the active bridge tab loads the surviving node graph through the native command", async () => {
    const h = tabHarness();
    await h.subject.closeSessionTab("second");
    assert.equal(h.store.activeWorkflow, h.first);
    assert.equal(h.graph.serialize().extra.genpulse_session_id, "first");
    assert.equal(h.graph.serialize().nodes[0].title, "first");
    assert.equal(h.graph.serialize().links.length, 1);
    assert.deepEqual(h.store.openWorkflows, [h.first]);
    assert.ok(!h.subject.sessionWorkflows.has("second"));
});

test("host closing a background bridge tab snapshots only that node without changing the active graph", async () => {
    const h = tabHarness();
    await h.subject.closeSessionTab("first");
    assert.equal(h.store.activeWorkflow, h.second);
    assert.equal(h.graph.serialize().nodes[0].title, "second");
    const saved = h.results.find((item) => item.url === "/genpulse/snapshot");
    assert.equal(saved.body.session_id, "first");
    assert.equal(saved.body.workflow.nodes[0].title, "first");
});

test("cancelled or failed closure leaves the live session registered", async () => {
    const h = tabHarness();
    h.control.cancelClose = true;
    await assert.rejects(h.subject.closeSessionTab("second"), /cancelled or failed/);
    assert.ok(h.subject.sessionWorkflows.has("second"));
    assert.equal(h.store.openWorkflows.length, 2);
    assert.ok(!h.results.some((item) => item.url === "/genpulse/sync"));
    h.store.closeWorkflow = async () => { throw new Error("close failed"); };
    await assert.rejects(h.subject.closeSessionTab("first"), /close failed/);
    assert.ok(h.subject.sessionWorkflows.has("first"));
});

test("conflicting ownership cannot close another node and stale references resolve to the live owned tab", async () => {
    const h = tabHarness();
    h.subject.sessionWorkflows.set("first", h.second);
    await assert.rejects(h.subject.closeSessionTab("first"), /ownership/);
    assert.equal(h.store.openWorkflows.length, 2);
    h.subject.sessionWorkflows.set("first", { ...h.first, instanceId: "stale-instance" });
    await h.subject.closeSessionTab("first");
    await h.subject.closeSessionTab("first");
    assert.deepEqual(h.store.openWorkflows, [h.second]);
});

test("native background-tab closure snapshots and unregisters only its owner", async () => {
    const h = tabHarness();
    h.subject.watchWorkflowEdits();
    await h.store.closeWorkflow(h.first);
    await h.subject.syncWorkflowRegistry();
    assert.equal(h.store.activeWorkflow, h.second);
    assert.equal(h.graph.serialize().nodes[0].title, "second");
    const saved = h.results.find((item) => item.body.workflow);
    assert.equal(saved.body.session_id, "first");
    const synced = h.results.find((item) => item.url === "/genpulse/sync");
    assert.deepEqual(synced.body.session_ids, ["second"]);
});

test("recording warnings leave native dialogs available but never open a GenPulse popup", () => {
    const h = harness();
    h.listeners.get("genpulse.record_error")({ detail: {
        window_id: "window-a", message: "Output exists; recording failed",
    } });
    assert.equal(h.messages.length, 0);
    h.app.ui.dialog.show("native warning");
    assert.deepEqual(h.messages, ["native warning"]);
});

test("switching an existing bridge workflow loads its graph, not just its active record", async () => {
    const h = tabHarness();
    await h.subject.activateWorkflow(h.first);
    assert.equal(h.store.activeWorkflow, h.first);
    assert.equal(h.graph.serialize().nodes[0].title, "first");
});

test("graph-load lifecycle never snapshots intermediate graphs or misattributes a failed load", async () => {
    const h = tabHarness();
    await h.app.extension.beforeLoadGraph();
    const original = h.graph.serialize;
    h.graph.serialize = () => ({ nodes: [{ id: 8, type: "LoadImage" }], links: [] });
    await h.subject.saveWorkflowEdits();
    assert.equal(h.results.filter((item) => item.body.workflow).length, 1);
    h.app.extension.onGraphLoadError();
    h.graph.serialize = original;
    h.graph.extra = { genpulse_session_id: "first" };
    h.graph.serialize = () => ({ ...original(), extra: h.graph.extra });
    await h.subject.saveWorkflowEdits();
    assert.equal(h.results.filter((item) => item.body.workflow).length, 1);
    assert.ok(h.results.some((item) => item.body.error?.includes("another GenPulse node")));
});

test("new bridge tabs configure their own graph before committing editable state", async () => {
    const h = harness();
    h.subject.replaceBridgeWorkflow([image], "aces");
    h.graph._nodes[0].title = "outgoing node";
    h.graph.extra = { genpulse_session_id: "outgoing" };
    h.workflow.genpulseSession = "outgoing";
    const store = h.app.workflowManager;
    let loaded = null;
    const created = {
        instanceId: "created", activeState: { nodes: [], links: [] },
        changeTracker: { captureCanvasState() {
            if (loaded === created) created.activeState = h.graph.serialize();
        } },
    };
    Object.defineProperty(created, "filename", {
        get: () => "new",
        set: () => { h.subject.saveWorkflowEdits(); },
    });
    store.createNewTemporary = () => created;
    store.openWorkflow = async (workflow) => { store.activeWorkflow = workflow; };
    h.app.extensionManager = { workflow: store };
    h.app.loadGraphData = async (_data, _clean, _restore, workflow) => {
        await h.app.extension.beforeLoadGraph();
        loaded = workflow;
        store.activeWorkflow = workflow;
        await h.app.extension.afterConfigureGraph();
        await h.app.extension.afterLoadGraph();
    };
    await h.subject.applyBridgeArm({
        session_id: "created", window_id: "window-a", replace_workflow: true,
        files: [image], io_pack: "aces",
    });
    assert.equal(created.activeState.extra.genpulse_session_id, "created");
    assert.ok(created.activeState.nodes.some((node) => node.type === "LoadImage"));
    assert.equal(created.activeState.links.length, 1);
    assert.ok(!h.results.some((item) => item.body.workflow?.extra.genpulse_session_id === "created"));
});

function existing(h, type = "LoadImage") {
    const node = h.makeNode(type);
    node.properties.genpulse_role = "genpulse_input_Source1";
    node.title = "My input";
    h.graph.add(node);
    return node;
}

function target(h, type, output, source) {
    const node = h.makeNode("SaveImage");
    node.inputs = [{ name: "input", type, link: null }];
    h.graph.add(node);
    source.connect(output, node, 0);
    return node;
}

const image = { slot: "Source1", kind: "image", filename: "new.png" };
const sequence = { slot: "Source1", kind: "sequence", path: "plate.1001.exr", pattern: "plate.%04d.exr", first_frame: 1001, last_frame: 1010 };

for (const [pack, type] of [["aces", "ACESIOEXRLoader"], ["hq", "LoadEXRFrames"]]) {
    test(`switches image to ${pack} sequence and back, preserving image links`, () => {
        const h = harness();
        const old = existing(h);
        const sink = target(h, "IMAGE", 0, old);
        const next = h.subject.ensureOne("Source1", sequence, 0, false, pack);
        assert.equal(next.type, type);
        assert.equal(next.title, "My input");
        assert.deepEqual(Array.from(next.pos), [12, 34]);
        assert.equal(h.graph.links[sink.inputs[0].link].origin_id, next.id);
        const restored = h.subject.ensureOne("Source1", image, 0, false, pack);
        assert.equal(restored.type, "LoadImage");
        assert.equal(restored.widgets[0].value, "new.png");
        assert.equal(h.graph.links[sink.inputs[0].link].origin_id, restored.id);
    });
}

test("keeps the original and its links when an output is incompatible", () => {
    const h = harness();
    const old = existing(h);
    const imageSink = target(h, "IMAGE", 0, old);
    const maskSink = target(h, "MASK", 1, old);
    const imageLink = imageSink.inputs[0].link;
    const maskLink = maskSink.inputs[0].link;
    assert.throws(() => h.subject.ensureOne("Source1", sequence, 0, false, "aces"), /original input was kept.*new input/i);
    assert.equal(h.graph.getNodeById(old.id), old);
    assert.equal(imageSink.inputs[0].link, imageLink);
    assert.equal(maskSink.inputs[0].link, maskLink);
});

test("keeps a sequence loader when it has a connected input", () => {
    const h = harness();
    const old = existing(h, "ACESIOEXRLoader");
    old.inputs = [{ type: "OCIO_CONFIG", link: 99 }];
    assert.throws(() => h.subject.ensureOne("Source1", image, 0, false, "aces"), /connected inputs/);
    assert.equal(h.graph.getNodeById(old.id), old);
});

test("same-type updates reuse the loader", () => {
    const h = harness();
    const old = existing(h);
    assert.equal(h.subject.ensureOne("Source1", image, 0, false, "aces"), old);
    assert.equal(old.widgets[0].value, "new.png");
});

test("restores earlier connections when a replacement connection is refused", () => {
    const h = harness();
    const old = existing(h);
    const first = target(h, "IMAGE", 0, old);
    const second = target(h, "IMAGE", 0, old);
    second.rejectType = "ACESIOEXRLoader";
    assert.throws(() => h.subject.ensureOne("Source1", sequence, 0, false, "aces"), /original input was kept/);
    assert.equal(h.graph.getNodeById(old.id), old);
    assert.equal(h.graph.links[first.inputs[0].link].origin_id, old.id);
    assert.equal(h.graph.links[second.inputs[0].link].origin_id, old.id);
    assert.equal(h.graph._nodes.length, 3);
});

test("keeps the original when a link uses a reroute", () => {
    const h = harness();
    const old = existing(h);
    const sink = target(h, "IMAGE", 0, old);
    h.graph.links[sink.inputs[0].link].parentId = 1;
    assert.throws(() => h.subject.ensureOne("Source1", sequence, 0, false, "aces"), /new input/);
    assert.equal(h.graph.links[sink.inputs[0].link].origin_id, old.id);
});

test("recognizes an output-only sequence starter", () => {
    const h = harness();
    const saver = h.makeNode("ACESIOEXRSaver");
    saver.properties.genpulse_role = "genpulse_save_seq";
    saver.title = "GenPulse Sequence";
    h.graph.add(saver);
    assert.equal(h.subject.isBridgeWorkflow([{ slot: "__output__", kind: "sequence_output" }], "aces"), true);
});

test("creates the selected saver without inputs", () => {
    for (const [pack, type] of [["aces", "ACESIOEXRSaver"], ["hq", "SaveEXRFrames"]]) {
        const h = harness();
        h.subject.replaceBridgeWorkflow([{ slot: "__output__", kind: "sequence_output", output_dir: "out" }], pack);
        assert.equal(h.graph._nodes.length, 1);
        assert.equal(h.graph._nodes[0].type, type);
    }
    const h = harness();
    h.subject.replaceBridgeWorkflow([], "aces");
    assert.equal(h.graph._nodes[0].type, "SaveImage");
});

for (const [kind, first, last] of [["image", 1075, 1075], ["sequence", 1010, 1012]]) {
    test(`creates ACES ${kind} workflow with linked frame number`, () => {
        const h = harness();
        h.subject.replaceBridgeWorkflow([
            { slot: "Source1", kind, path: "input.exr", first_frame: first, last_frame: last, preview_fps: 23.976, aces_exr: true },
            { slot: "__output__", kind: `${kind}_output`, output_dir: "out", padding: 4, start_number: first, aces_exr: true },
        ], "aces");
        const loader = h.graph._nodes.find((node) => node.type === "ACESIOEXRLoader");
        const saver = h.graph._nodes.find((node) => node.type === "ACESIOEXRSaver");
        const values = Object.fromEntries(loader.widgets.map((widget) => [widget.name, widget.value]));
        assert.equal(values.frame_mode, kind === "image" ? "single" : "range");
        assert.equal(values.first_frame, first);
        assert.equal(values.last_frame, last);
        assert.equal(values.colorspace, "Output - sRGB");
        assert.equal(values.output_transform, "Output - sRGB");
        if (kind === "sequence") assert.equal(values.preview_fps, 23.976);
        const saverValues = Object.fromEntries(saver.widgets.map((widget) => [widget.name, widget.value]));
        assert.equal(saverValues.colorspace, "Output - sRGB");
        assert.equal(saverValues.input_transform, "Output - sRGB");
        assert.equal(h.graph.links[saver.inputs[1].link].origin_id, loader.id);
        assert.equal(h.graph.links[saver.inputs[1].link].origin_slot, 2);
    });
}

test("reports an incompatible update and does not apply duplicate deliveries", async () => {
    const h = harness();
    const old = existing(h);
    const sink = target(h, "MASK", 1, old);
    h.subject.sessionWorkflows.set("node-a", h.workflow);
    const detail = {
        session_id: "node-a", window_id: "window-a", update_id: "update-1",
        files: [sequence], io_pack: "aces",
    };
    await h.subject.applyBridgeArm(detail);
    await h.subject.applyBridgeArm(detail);
    const replies = h.results.filter((item) => item.url.includes("/genpulse/update/"));
    assert.equal(replies.length, 1);
    assert.equal(replies[0].body.status, "error");
    assert.match(replies[0].body.message, /original input was kept.*new input/i);
    assert.equal(h.graph.links[sink.inputs[0].link].origin_id, old.id);
});

test("restores a saved graph and updates its existing input without replacing connections", async () => {
    const h = harness();
    const old = existing(h);
    const sink = target(h, "IMAGE", 0, old);
    const saved = { nodes: [{ id: old.id }, { id: sink.id }] };
    let loaded;
    h.app.loadGraphData = async (workflow) => { loaded = workflow; };
    h.subject.sessionWorkflows.set("node-a", h.workflow);
    h.subject.pendingReplacements.set("node-a", { files: [image], until: Date.now() + 60000 });
    await h.subject.applyBridgeArm({
        session_id: "node-a", window_id: "window-a", replace_workflow: true,
        restore_workflow: saved, files: [image], io_pack: "aces",
    });
    assert.deepEqual(JSON.parse(JSON.stringify(loaded.nodes)), saved.nodes);
    assert.equal(loaded.extra.genpulse_session_id, "node-a");
    assert.equal(saved.extra, undefined);
    assert.equal(h.subject.pendingReplacements.has("node-a"), false);
    assert.equal(h.graph.links[sink.inputs[0].link].origin_id, old.id);
    assert.equal(old.widgets.find((widget) => widget.name === "image").value, "new.png");
    assert.equal(h.graph.extra.genpulse_session_id, "node-a");
    assert.ok(h.results.some((item) => item.url.includes("/genpulse/ready") && !item.body.error));
});

    test("failed recovery creates inputs and saver, warns plugin Status only, and keeps the previous snapshot", async () => {
        const h = harness();
        existing(h);
        h.subject.sessionWorkflows.set("node-a", h.workflow);
        h.app.loadGraphData = async () => { h.graph.clear(); throw new Error("saved graph could not load"); };
        const detail = {
            session_id: "node-a", window_id: "window-a", replace_workflow: true, seq: 12,
            restore_workflow: { nodes: [{ id: 1 }] }, files: [image], io_pack: "aces",
            project_path: "validation.ntp", node_id: "node-a",
        };
        await h.subject.applyBridgeArm(detail);
        assert.ok(h.subject.isBridgeWorkflow([image], "aces"));
        assert.equal(h.messages.length, 0);
        const ready = h.results.find((item) => item.url === "/genpulse/ready");
        assert.match(ready.body.warning, /could not recover workflow/);
        assert.equal(ready.body.error, undefined);
        h.graph._nodes[0].size = [297, 314];
        await h.subject.saveWorkflowEdits();
        assert.equal(h.results.filter((item) => item.url === "/genpulse/snapshot").length, 0);
        const nodes = [...h.graph._nodes];
        await h.subject.applyBridgeArm(detail);
        assert.deepEqual(h.graph._nodes, nodes);
        assert.equal(h.messages.length, 0);
        h.graph._nodes[0].title = "Modified fallback";
        await h.subject.saveWorkflowEdits();
        assert.equal(h.results.filter((item) => item.url === "/genpulse/snapshot").length, 1);
    });

    test("recovery waits for a mounted canvas and retries the frontend canvas-store race", async () => {
        const h = harness();
        existing(h);
        h.subject.sessionWorkflows.set("node-a", h.workflow);
        h.app.canvas = null;
        setTimeout(() => { h.app.canvas = {}; }, 10);
        let attempts = 0;
        h.app.loadGraphData = async (_data, _clean, _restore, workflow) => {
            assert.ok(h.app.canvas);
            assert.equal(workflow, h.workflow);
            if (++attempts === 1) throw new Error("getCanvas: canvas is null");
        };
        await h.subject.applyBridgeArm({
            session_id: "node-a", window_id: "window-a", replace_workflow: true,
            restore_workflow: { nodes: [{ id: 1 }] }, files: [image], io_pack: "aces",
        });
        assert.equal(attempts, 2);
        assert.equal(h.messages.length, 0);
        assert.ok(h.results.some((item) => item.url === "/genpulse/ready" && !item.body.error && !item.body.warning));
    });

    test("workflow edits must survive isolated reload before a snapshot is sent", async () => {
        const h = harness();
        existing(h);
        h.workflow.genpulseSession = "node-a";
        await h.subject.saveWorkflowEdits();
        assert.equal(h.results.filter((item) => item.url === "/genpulse/snapshot").length, 1);
        h.graph._nodes[0].widgets[0].value = "new edit";
        const Constructor = h.graph.constructor;
        h.graph.constructor = class extends Constructor {
            serialize() { return { ...this.data, nodes: [] }; }
        };
        await h.subject.saveWorkflowEdits();
        assert.equal(h.results.filter((item) => item.url === "/genpulse/snapshot" && item.body.workflow).length, 1);
        const warning = h.results.find((item) => item.body.error);
        assert.equal(warning.body.session_id, "node-a");
        assert.match(warning.body.error, /previous saved workflow was kept/);
        assert.equal(h.messages.length, 0);
        assert.equal(h.graph._nodes[0].widgets[0].value, "new edit");
    });

    test("closing a workflow waits for its validated unsaved edits to be recorded", async () => {
        const h = harness();
        existing(h);
        h.workflow.genpulseSession = "node-a";
        h.app.workflowManager.closeWorkflow = async () => {
            assert.ok(h.results.some((item) => item.url === "/genpulse/snapshot"));
        };
        h.subject.watchWorkflowEdits();
        await h.app.workflowManager.closeWorkflow(h.workflow);
        assert.equal(h.results.filter((item) => item.url === "/genpulse/snapshot").length, 1);
    });
