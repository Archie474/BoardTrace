"""Bounded retrieval from curated aliases, context filters and review state."""

import re
import unicodedata

from ..domain.constraints import VERSION
from ..schemas.api import KnowledgeQuery, KnowledgeResult
from ..schemas.common import PowerState, Risk
from ..schemas.eda import TestTemplate
from ..schemas.knowledge import KnowledgeContextQuery, KnowledgeContextResult, KnowledgeMatch, TemplateMatch
from .catalog import Catalog

RISK = {Risk.LOW: 0, Risk.MEDIUM: 1, Risk.HIGH: 2}
REVIEW = {"verified_source": 0, "needs_review": 1}


def normalized(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^a-z0-9\u3400-\u9fff]+", " ", value).strip()


def aliases_in(text: str, labels) -> list[str]:
    hits = set()
    for label in labels:
        alias = normalized(label)
        if alias and (alias in text if re.search(r"[\u3400-\u9fff]", alias) else f" {alias} " in f" {text} "):
            hits.add(label)
    return sorted(hits, key=lambda item: (-len(item), item))[:8]


def template_status(template, query, reviewed) -> TemplateMatch:
    reasons = []
    status = "context_matches"
    if not reviewed:
        status = "review_required"
        reasons.append("Rule requires source review before this template can be used.")
    else:
        available = set(query.available_instruments)
        missing = set(template.instrument) - available
        if missing:
            status = "blocked" if available else "unknown"
            reasons.append("Instrument availability unconfirmed: " + ", ".join(sorted(missing)))
        required_power = template.power_state
        if required_power not in {PowerState.NA, PowerState.UNKNOWN}:
            if query.power_state == PowerState.UNKNOWN:
                if status != "blocked":
                    status = "unknown"
                reasons.append("Required power state has not been confirmed.")
            elif required_power != query.power_state:
                status = "blocked"
                reasons.append(f"Requires {required_power.value}.")
    return TemplateMatch(**template.model_dump(), status=status, reasons=reasons)


def search(query: KnowledgeQuery, catalog: Catalog) -> KnowledgeResult:
    context = isinstance(query, KnowledgeContextQuery)
    cap = query.limit if context else 8
    text = normalized(query.query)
    tags = {normalized(tag) for tag in query.tags}
    available = set(query.available_instruments)
    module = normalized(query.module) if query.module else None
    candidates = []
    warnings = []
    if context and query.net and not any(normalized(query.net) in map(normalized, entry.net_aliases)
                                         for entry in catalog.entries.values() if entry.rule.data_mode == query.data_mode):
        warnings.append("Net name has no curated match. Verify its role in the current circuit.")
    for entry in catalog.entries.values():
        rule = entry.rule
        if rule.data_mode != query.data_mode or rule.review_state == "deprecated":
            continue
        if (module and normalized(rule.module) != module) or not tags <= set(map(normalized, entry.tags)):
            continue
        part, role, net = False, False, False
        topology_hits = []
        missing = set()
        if context:
            model = (query.part_number or "").upper()
            part = bool(model) and (model in entry.part_numbers or any(model.startswith(prefix) for prefix in entry.part_prefixes))
            if (entry.part_numbers or entry.part_prefixes) and not part:
                continue
            if query.operating_mode and entry.operating_modes and query.operating_mode not in entry.operating_modes:
                continue
            if query.power_state != PowerState.UNKNOWN and entry.power_states and query.power_state not in entry.power_states:
                continue
            if query.pin_role not in {None, "unknown"} and entry.pin_roles and query.pin_role not in entry.pin_roles:
                continue
            role = query.pin_role not in {None, "unknown"} and query.pin_role in entry.pin_roles
            net = bool(query.net) and normalized(query.net) in map(normalized, entry.net_aliases)
            if entry.power_states and query.power_state == PowerState.UNKNOWN:
                missing.add("power_state")
            if entry.operating_modes and not query.operating_mode:
                missing.add("operating_mode")
            if entry.topology:
                expected = entry.topology.model_dump()
                provided = query.topology.model_dump(exclude_none=True) if query.topology else {}
                if any(expected[key] != value for key, value in provided.items()):
                    continue
                topology_hits = [f"topology.{key}:{value}" for key, value in provided.items()]
                if len(provided) < len(expected):
                    missing.add("topology")
        hits = aliases_in(text, [rule.module, rule.rule_id, *rule.symptoms, *entry.terms,
                                 *(item.mode for item in rule.failure_modes)])
        if not hits and not (module or tags or part or net or role or topology_hits):
            continue
        if (entry.part_numbers or entry.part_prefixes) and not context:
            continue
        templates = [catalog.templates[key] for key in entry.template_ids]
        if query.max_risk is not None:
            ceiling = RISK.get(query.max_risk, -1)
            templates = [item for item in templates if RISK.get(item.risk_level, 3) <= ceiling]
            if not templates:
                continue
        reviewed = rule.review_state == "verified_source"
        usable = [item for item in templates if reviewed and set(item.instrument) <= available
                  and (not context or item.power_state == PowerState.NA or
                       query.power_state != PowerState.UNKNOWN and item.power_state == query.power_state)]
        if context:
            reasons = [f"query:{item}" for item in hits]
            reasons += [f"tag:{item}" for item in sorted(query.tags)]
            if module:
                reasons.append(f"module:{rule.module}")
            if part:
                reasons.append(f"part_number:{query.part_number}")
            if role:
                reasons.append(f"pin_role:{query.pin_role}")
            if net:
                reasons.append(f"net:{query.net}")
            if query.power_state in entry.power_states:
                reasons.append(f"power_state:{query.power_state.value}")
            if query.operating_mode in entry.operating_modes:
                reasons.append(f"operating_mode:{query.operating_mode}")
            reasons.extend(topology_hits)
            missing.update(rule.requires)
            if part:
                missing.discard("part_number")
            match = KnowledgeMatch(rule_id=rule.rule_id, matched_on=reasons,
                                   applicability="needs_confirmation" if missing or not reviewed else "candidate",
                                   normal_mechanism=entry.normal_mechanism, failure_assessments=entry.fmea,
                                   unresolved=sorted(missing), templates=[template_status(item, query, reviewed) for item in templates])
        else:
            match = None
        published = entry.published([TestTemplate.model_validate(item.model_dump(include=set(TestTemplate.model_fields)))
                                     for item in usable])
        score = (REVIEW[rule.review_state], -int(part), -len(topology_hits), -(int(role) + int(net)),
                 -bool(usable), -len(hits), rule.rule_id)
        candidates.append((score, published, match))
    selected = sorted(candidates, key=lambda item: item[0])[:cap]
    rules = [rule for _, rule, _ in selected]
    sources = [catalog.sources[key].citation for key in sorted({key for rule in rules for key in rule.source_ids})]
    if not context:
        return KnowledgeResult(**VERSION, rules=rules, sources=sources)
    if not rules:
        warnings.append("No applicable rule in the catalog. Keep device limits and cause unknown.")
    return KnowledgeContextResult(**VERSION, rules=rules, sources=sources, matches=[match for _, _, match in selected],
                                  warnings=warnings, truncated=len(candidates) > cap)
