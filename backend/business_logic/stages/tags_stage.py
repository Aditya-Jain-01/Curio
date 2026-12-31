from backend.business_logic.tag_automation import rule_suggestion, suggest_tags
from backend.data_access import automation_repository, database, enrichment_repository

from . import StageResult


def run(job):
    item_id = job["saved_content_id"]
    item = database.get_item(item_id)
    evidence = enrichment_repository.list_stage_evidence(item_id)
    observed = "\n".join(row["raw_text"] for row in evidence if row["source_kind"] == "ocr")[:6000]
    inferred = "\n".join(
        line for row in evidence if row["source_kind"] == "vision_caption"
        for line in (row["raw_text"], *(row["keywords"] or []))
    )[:6000]
    # Rule preview and execution both use observed text. Vocabulary suggestions may use either source.
    rule = rule_suggestion(observed, item["tags"], automation_repository.get_rule(enabled_only=True))
    vocabulary = enrichment_repository.tag_vocabulary()
    suggestions = [rule] if rule else []
    for kind, text in (("ocr", observed), ("vision_caption", inferred)):
        existing = item["tags"] + [row["tag"] for row in suggestions]
        suggestions.extend({**row, "source_kind": kind} for row in suggest_tags(text, vocabulary, existing))
    if rule:
        rule["source_kind"] = "ocr"
    proposals = suggestions[:3]

    def persist(connection):
        enrichment_repository.store_stage_tag_suggestions(connection, item_id, proposals)

    return StageResult({
        "evidence": [{"id": str(row["id"]), "source_kind": row["source_kind"]} for row in evidence],
    }, persist)
