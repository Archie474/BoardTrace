"""Typed structural graph and separate functional relationships."""

from collections import defaultdict
from itertools import product
import re

import networkx as nx

from ..domain.constraints import VERSION, Problem, digest
from ..schemas.api import GraphQuery
from ..schemas.eda import CircuitSnapshot, FunctionalDependency, FunctionModule, GraphEdge, GraphNode, GraphView

MAX_GRAPH_NODES = 18000
MAX_GRAPH_EDGES = 30000
MAX_MODULES = 2000
MAX_DEPENDENCIES = 5000
GROUND = {"GND", "AGND", "DGND", "PGND", "VSS"}
PARTS = (
    (r"^(LM358|LM324|TL07[124]|MCP60[024]|OPA[0-9]|AD86[0-9])", "amplifier", "Operational-amplifier family"),
    (r"^(AMS1117|LM1117|AP2112|TLV755|LP5907|TPS7A)", "ldo", "LDO family"),
    (r"^(LM2596|MP1584|TPS543|TPS621)", "buck", "Buck converter family"),
    (r"^(MT3608|TPS610|TPS612)", "boost", "Boost converter family"),
    (r"^(STM32|ATMEGA|ATTINY|ESP32|RP2040|GD32|CH32)", "mcu", "MCU family"),
    (r"^(ADS1[01]|MCP300[248]|MCP320[248]|AD760)", "adc", "ADC family"),
)
COMPILED_PARTS = [(re.compile(pattern, re.IGNORECASE), kind, name) for pattern, kind, name in PARTS]
BUSES = {"i2c": ({"SCL", "SCK"}, {"SDA"}), "spi": ({"SCK", "SCLK"}, {"MOSI", "SDI", "DIN"}, {"MISO", "SDO", "DOUT"}),
         "uart": ({"TX", "TXD"}, {"RX", "RXD"})}


def node_id(kind: str, value: str) -> str:
    return kind + "-" + digest(value.encode())[7:39]


def pin_name(pin) -> str:
    return (pin.pin_name or "").upper().strip().replace(" ", "")


def parts_on(nets: set[str], passive: dict[str, set[str]], kind: str, excluded: set[str]) -> set[str]:
    return {refdes for refdes, joined in passive.items() if refdes.startswith(kind) and joined & nets and refdes not in excluded}


def candidates(snapshot, owners, ids, net_ids):
    modules = {}
    classifiers = {}
    passive = {}

    def add(kind, label, refs, nodes=(), *, unknown=False):
        refs = sorted(set(refs))
        members = sorted({ids[ref] for ref in refs} | set(nodes))
        module_id = node_id(kind, ":".join(members))
        if len(modules) >= MAX_MODULES and module_id not in modules:
            raise Problem(413, "PAYLOAD_TOO_LARGE", "Circuit has too many functional candidates. Query a smaller snapshot.")
        modules[module_id] = FunctionModule(module_id=module_id, label=label, members=members,
                                            confidence="unknown" if unknown else "tentative", evidence_refs=members)
        classifiers[module_id] = (kind, refs)

    grounds = {net.id for net in snapshot.nets if (net.name or "").upper() in GROUND}
    for pin in snapshot.pins:
        if pin.role == "ground" and pin.net_id:
            grounds.add(pin.net_id)
    for comp in snapshot.components:
        nets = {pin.net_id for pin in owners[comp.refdes] if pin.net_id}
        if re.fullmatch(r"[RC][0-9]+(?:[.:-][A-Za-z0-9]+)?", comp.refdes) and len(nets) == 2 and len(owners[comp.refdes]) == 2:
            passive[comp.refdes] = nets
    for comp in snapshot.components:
        pins = owners[comp.refdes]
        names = defaultdict(set)
        for pin in pins:
            if pin.net_id:
                names[pin_name(pin)].add(pin.net_id)
        refs = [comp.refdes]
        for regex, kind, title in COMPILED_PARTS:
            if not regex.match(comp.part_number or ""):
                continue
            if kind == "amplifier":
                plus = set().union(*(names[key] for key in ("+", "IN+", "+IN", "NONINV")))
                minus = set().union(*(names[key] for key in ("-", "IN-", "-IN", "INV")))
                output = set().union(*(names[key] for key in ("OUT", "VOUT", "OUTPUT")))
                title = "Operational amplifier; feedback topology unresolved"
                if len(plus) == len(minus) == len(output) == 1 and plus.isdisjoint(minus):
                    if minus == output:
                        title = "Voltage follower candidate: output wired to the inverting input"
                    else:
                        feedback = {ref for ref, nets in passive.items() if ref.startswith("R") and nets == (minus | output)}
                        input_parts = parts_on(minus, passive, "R", feedback)
                        if feedback:
                            refs.extend(sorted(feedback | input_parts))
                            if any(passive[ref] & grounds for ref in input_parts) and plus.isdisjoint(grounds):
                                title = "Non-inverting gain candidate: feedback and ground-return resistors"
                            elif plus & grounds:
                                title = "Inverting feedback; distinguish voltage gain from transimpedance using the source"
                            else:
                                title = "Resistive feedback; amplifier application is ambiguous"
            add(kind, title, refs, (net_ids[net] for net in set().union(*names.values())))
            break
        for bus, groups in BUSES.items():
            hits = [set().union(*(names[signal] for signal in group)) for group in groups]
            if all(len(hit) == 1 for hit in hits) and len(set.union(*hits)) == len(groups):
                add(bus, f"{bus.upper()} candidate: named terminals, verify endpoint and electrical settings", [comp.refdes],
                    (net_ids[net] for net in set.union(*hits)))
        if names["G"] and names["D"] and names["S"] and len(set.union(names["G"], names["D"], names["S"])) == 3:
            add("mos", "MOS gate-drive candidate: G/D/S terminals; verify device and driver", [comp.refdes],
                (net_ids[net] for net in set.union(names["G"], names["D"], names["S"])))

    on_net = defaultdict(list)
    for ref, nets in passive.items():
        for net in sorted(nets - grounds):
            on_net[net].append(ref)
    for net, refs in sorted(on_net.items()):
        if len(refs) != 2:
            continue
        first, second = sorted(refs)
        a, b = passive[first] - {net}, passive[second] - {net}
        if a == b or not (a | b) & grounds:
            continue
        if first.startswith("R") and second.startswith("R"):
            title = "Resistive divider candidate: shared tap and ground return"
            kind = "divider"
        elif first.startswith("C") and second.startswith("R") and a & grounds and b.isdisjoint(grounds):
            title = "RC low-pass candidate: series resistance and shunt capacitance"
            kind = "rc"
        else:
            continue
        add(kind, title, refs, (net_ids[item] for item in a | b | {net}))
    classified = {ref for _, refs in classifiers.values() for ref in refs}
    for comp in snapshot.components:
        if comp.refdes not in classified:
            add("unknown", "Functional role unresolved", [comp.refdes], unknown=True)
    return modules, classifiers


def relations(classifiers, owners):
    flow = nx.DiGraph()
    on_net = defaultdict(lambda: {"output": set(), "input": set(), "power": set()})
    for mid, (kind, refs) in classifiers.items():
        if kind == "unknown":
            continue
        for ref in refs:
            for pin in owners[ref]:
                if pin.net_id and pin.role in {"output", "input", "power"}:
                    on_net[pin.net_id][pin.role].add(mid)
    for terminals in on_net.values():
        if len(terminals["output"]) * (len(terminals["input"]) + len(terminals["power"])) > MAX_DEPENDENCIES:
            raise Problem(413, "PAYLOAD_TOO_LARGE", "Functional links exceed the result limit.")
        for source, target in product(terminals["output"], terminals["input"] | terminals["power"]):
            if source == target or set(classifiers[source][1]) & set(classifiers[target][1]):
                continue
            relation = "signal"
            if target in terminals["power"] and classifiers[source][0] in {"ldo", "buck", "boost"}:
                relation = "supply"
            elif target not in terminals["input"]:
                continue
            flow.add_edge(source, target, relation=relation)
            if flow.number_of_edges() > MAX_DEPENDENCIES:
                raise Problem(413, "PAYLOAD_TOO_LARGE", "Functional links exceed the result limit.")
    loops = {member: index for index, group in enumerate(nx.strongly_connected_components(flow)) if len(group) > 1
             for member in group}
    deps = [FunctionalDependency(source_module=a, target_module=b,
                                 relation="feedback" if a in loops and loops[a] == loops.get(b) and attr["relation"] == "signal"
                                 else attr["relation"])
            for a, b, attr in sorted(flow.edges(data=True))]
    return deps, len(set(loops.values()))


def analyze(snapshot: CircuitSnapshot, query: GraphQuery) -> GraphView:
    if len(snapshot.components) + len(snapshot.pins) + len(snapshot.nets) > MAX_GRAPH_NODES:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Circuit exceeds the graph limits. Import an export of the relevant board.")
    nodes = {}
    edges = []
    connectivity = nx.Graph()
    owners = defaultdict(list)
    ids = {part.refdes: node_id("component", part.refdes) for part in snapshot.components}
    net_ids = {net.id: node_id("net", net.id) for net in snapshot.nets}
    pin_ids = {pin.id: node_id("pin", pin.id) for pin in snapshot.pins}
    for original, graph_id in ids.items():
        nodes[graph_id] = GraphNode(id=graph_id, kind="component", label=original)
    for net in snapshot.nets:
        graph_id = net_ids[net.id]
        nodes[graph_id] = GraphNode(id=graph_id, kind="net", label=net.name or net.id)
        connectivity.add_node(graph_id)
    for pin in snapshot.pins:
        owners[pin.refdes].append(pin)
        graph_id = pin_ids[pin.id]
        nodes[graph_id] = GraphNode(id=graph_id, kind="pin", label=f"{pin.refdes}.{pin.pin_number}")
        connectivity.add_node(graph_id)
        edges.append(GraphEdge(kind="belongs_to", source=graph_id, target=ids[pin.refdes]))
        if pin.net_id:
            target = net_ids[pin.net_id]
            connectivity.add_edge(graph_id, target)
            edges.append(GraphEdge(kind="connects", source=graph_id, target=target))
    if len(edges) > MAX_GRAPH_EDGES:
        raise Problem(413, "PAYLOAD_TOO_LARGE", "Circuit exceeds the graph edge limit.")
    modules, classifiers = candidates(snapshot, owners, ids, net_ids)
    dependencies, cycles = relations(classifiers, owners)
    visible = set(nodes)
    if query.focus:
        focus = query.focus
        matching_ids = {item for item in (ids.get(focus), net_ids.get(focus), pin_ids.get(focus), focus) if item in nodes}
        matching_ids.update(net_ids[net.id] for net in snapshot.nets if net.name == focus)
        if focus in modules:
            matching_ids.update(modules[focus].members)
        if not matching_ids:
            raise Problem(404, "NOT_FOUND", "The graph selector was not found in the authorized snapshot.")
        by_id = {value: key for key, value in ids.items()}
        start = set()
        for item in matching_ids:
            if item in by_id:
                start.update(pin_ids[pin.id] for pin in owners[by_id[item]])
            else:
                start.add(item)
        visible = matching_ids | set(nx.multi_source_dijkstra_path_length(connectivity, start, cutoff=query.depth)) if start else matching_ids
        visible.update(edge.target for edge in edges if edge.kind == "belongs_to" and edge.source in visible)
    elif query.query == "neighborhood":
        raise Problem(422, "INVALID_REQUEST", "Neighborhood queries require a component, pin, net or module selector.")
    if query.query == "modules" and not query.focus:
        visible = {member for module in modules.values() for member in module.members}
    chosen = {key: item for key, item in modules.items() if set(item.members) <= visible}
    warnings = list(snapshot.warnings)
    warnings.append("Connectivity uses pin-to-net edges only. Component membership does not imply an internal electrical path.")
    warnings.append("Functional candidates use design labels and declared roles. They require circuit-context validation.")
    if cycles:
        warnings.append(f"Functional graph retains {cycles} strongly connected groups.")
    return GraphView(**VERSION, snapshot_id=snapshot.snapshot_id, project_revision=snapshot.project_revision,
                     data_mode=snapshot.data_mode, nodes=[nodes[key] for key in sorted(visible)],
                     edges=[edge for edge in edges if edge.source in visible and edge.target in visible],
                     modules=list(chosen.values()), dependencies=[item for item in dependencies
                            if item.source_module in chosen and item.target_module in chosen], warnings=warnings)
