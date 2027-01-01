"""Collect references for a report from the session's frozen records."""

import json

from ..knowledge.catalog import load_catalog


def design_references(repo, session, records):
    revisions = {entry["payload"]["project_revision"] for entry in records if entry["kind"] == "plan"}
    if session.project:
        revisions.add(session.project.project_revision)
    references = []
    for row in repo.db.execute("SELECT snapshot_id,project_revision FROM project_snapshots WHERE session_id=? ORDER BY rowid",
                               (session.session_id,)):
        if row["project_revision"] not in revisions:
            continue
        snapshot = repo.circuit(session.session_id, row["snapshot_id"])
        references.append({
            "snapshot_id": snapshot.snapshot_id, "project_revision": snapshot.project_revision,
            "source": snapshot.source, "completeness": snapshot.completeness,
            "board_revision": snapshot.metadata.board_revision, "captured_at": snapshot.metadata.captured_at,
            "provenance": [source.model_dump(mode="json") for source in snapshot.provenance], "warnings": snapshot.warnings,
        })
    return references


def knowledge_references(data_mode, records):
    rule_ids = set()
    source_ids = set()
    for record in records:
        if record["kind"] == "plan":
            plan = record["payload"]
            rule_ids.update(key for candidate in plan["candidates"] for key in candidate["rule_ids"])
            source_ids.update(key for task in plan["tasks"] for key in task["expected"]["source_ids"])
    rules, sources = [], []
    try:
        catalog = load_catalog()
    except (ValueError, OSError, ModuleNotFoundError):
        catalog = None
    if catalog:
        for key in sorted(rule_ids):
            entry = catalog.entries.get(key)
            if entry and entry.rule.data_mode == data_mode:
                rule = entry.rule
                rules.append({"rule_id": key, "version": rule.version, "review_state": rule.review_state,
                              "source_ids": rule.source_ids})
                source_ids.update(rule.source_ids)
        sources = [catalog.sources[key].citation for key in sorted(source_ids & catalog.sources.keys())]
    return {
        "rules": rules, "sources": [source.model_dump(mode="json") for source in sources],
        "unresolved_rule_ids": sorted(rule_ids - {item["rule_id"] for item in rules}),
        "unresolved_source_ids": sorted(source_ids - {item.source_id for item in sources}),
    }


def history_at(repo, sid, revision):
    rows = repo.db.execute(
        "SELECT sequence,revision,kind,payload FROM history_entries WHERE session_id=? AND revision<=? ORDER BY sequence",
        (sid, revision),
    )
    return [{"sequence": row["sequence"], "session_revision": row["revision"], "kind": row["kind"],
             "payload": json.loads(row["payload"])} for row in rows]
