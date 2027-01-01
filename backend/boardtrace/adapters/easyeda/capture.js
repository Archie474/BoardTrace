// Fixed async EasyEDA CLI invocation. There are no editor mutation or filesystem calls.
const { project, action, capabilities = [] } = __CLI__.args;
const identity = async () => (await eda.dmt_Project.getCurrentProjectInfo())?.uuid;
if (await identity() !== project) return { status: "project_changed" };
const version = await eda.sys_Environment.getEditorCurrentVersion();
const board = (await eda.dmt_Board.getCurrentBoardInfo())?.uuid ?? null;
const output = { status: "ok", version, board, warnings: [] };
const base64 = async (file, limit) => {
    if (!file?.size || file.size > limit) return null;
    const bytes = new Uint8Array(await file.arrayBuffer());
    let data = "";
    for (let i = 0; i < bytes.length; i += 8192) data += String.fromCharCode(...bytes.subarray(i, i + 8192));
    return btoa(data);
};
if (action === "schematic") {
    const ready = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 8000 });
    if (!ready?.ok) return { status: "schematic_not_ready" };
    output.netlist = await base64(await eda.sch_ManufactureData.getNetlistFile("boardtrace", "JLCEDA"), 4000000);
    if (!output.netlist) return { status: "netlist_unavailable" };
    if (capabilities.includes("bom")) {
        try {
            output.bom = await base64(await eda.sch_ManufactureData.getBomFile("boardtrace", "csv"), 1500000);
        } catch { output.bom = null; }
        if (!output.bom) output.warnings.push("BOM export unavailable within the capture limit.");
    }
    if (capabilities.includes("schematic")) {
        try {
            output.schematic = await base64(await eda.sch_ManufactureData.getPngFile("boardtrace", { width: 1600 }), 1500000);
        } catch { output.schematic = null; }
        if (!output.schematic) output.warnings.push("Schematic artwork unavailable within the capture limit.");
    }
} else if (action === "pcb") {
    const pcb = await eda.dmt_Pcb.getCurrentPcbInfo();
    if (!board || board !== __CLI__.args.board || !pcb?.uuid || pcb.parentProjectUuid !== project) {
        return { status: "pcb_not_ready" };
    }
    const components = await eda.pcb_PrimitiveComponent.getAll();
    if (!Array.isArray(components) || components.length > 3000) return { status: "pcb_unavailable" };
    output.pads = [];
    for (const component of components) {
        const id = component.getState_PrimitiveId();
        const partPins = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(id);
        if (!Array.isArray(partPins)) continue;
        for (const pad of partPins) {
            if (pad.getState_ParentComponentPrimitiveId() !== id) continue;
            output.pads.push({
                component: component.getState_Designator(),
                angle: component.getState_Rotation?.() ?? null,
                number: pad.getState_PadNumber?.() ?? null,
                id: pad.getState_PrimitiveId(), net: pad.getState_Net?.() ?? null,
                x: pad.getState_X(), y: pad.getState_Y(), layer: pad.getState_Layer?.() ?? null,
                componentLayer: component.getState_Layer?.() ?? null,
            });
            if (output.pads.length > 15000) return { status: "pcb_unavailable" };
        }
    }
    const layers = await eda.pcb_Layer.getAllLayers();
    output.layers = Array.isArray(layers) ? layers.filter(l => l.type === "SIGNAL" && l.layerStatus === 1)
        .map(l => ({ id: l.id, name: l.name })) : [];
    if (capabilities.includes("pcb")) {
        try {
            const lines = await eda.pcb_PrimitiveLine.getAll();
            const vias = await eda.pcb_PrimitiveVia.getAll();
            if (Array.isArray(lines) && Array.isArray(vias) && lines.length + vias.length <= 5000) {
                output.copper = {
                    lines: lines.filter(line => output.layers.some(layer => layer.id === line.getState_Layer())).map(line => ({
                        x1: line.getState_StartX(), y1: line.getState_StartY(),
                        x2: line.getState_EndX(), y2: line.getState_EndY(),
                        layer: line.getState_Layer(), net: line.getState_Net(), width: line.getState_LineWidth(),
                    })),
                    vias: vias.map(via => ({
                        x: via.getState_X(), y: via.getState_Y(), net: via.getState_Net(),
                        diameter: via.getState_Diameter(), hole: via.getState_HoleDiameter(),
                    })),
                };
                if (JSON.stringify(output.copper).length > 750000) output.copper = null;
            }
        } catch { output.copper = null; }
        if (!output.copper) output.warnings.push("PCB trace and via data unavailable within the capture limit.");
        try {
            output.screenshot = await base64(await eda.dmt_EditorControl.getCurrentRenderedAreaImage(), 1500000);
        } catch { output.screenshot = null; }
        if (!output.screenshot) output.warnings.push("PCB screenshot unavailable within the capture limit.");
    }
    try {
        output.ipc = await base64(await eda.pcb_ManufactureData.getIpcD356AFile("boardtrace"), 1200000);
    } catch { output.ipc = null; }
    if ((await eda.dmt_Pcb.getCurrentPcbInfo())?.uuid !== pcb.uuid) return { status: "project_changed" };
} else {
    return { status: "unsupported_action" };
}
if (await identity() !== project || ((await eda.dmt_Board.getCurrentBoardInfo())?.uuid ?? null) !== board) {
    return { status: "project_changed" };
}
return output;
