// Run as an async function body via lceda-pro invoke --code-file.
// The selected, authorized project must already have an active schematic tab.
const ready = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 10000 });
if (!ready.ok) {
    return { ok: false, phase: "schematic_readiness", timeout: Boolean(ready.timeout) };
}

const file = await eda.sch_ManufactureData.getNetlistFile("boardtrace-t00", "JLCEDA");
return { ok: Boolean(file?.size), phase: "netlist_read", bytes: file?.size ?? 0 };
