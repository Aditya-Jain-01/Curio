from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, StringConstraints, field_validator

from backend.business_logic.tag_automation import rule_suggestion
from backend.data_access import automation_repository, database


router = APIRouter(prefix="/automation")


class Rule(BaseModel):
    phrase: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
    tag: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    enabled: bool = False

    @field_validator("phrase", "tag")
    @classmethod
    def normalize_text(cls, value, info):
        if "\0" in value or (info.field_name == "tag" and "," in value):
            raise ValueError("Enter a phrase and one tag without commas in the tag")
        return " ".join(value.split())


def require_database():
    if not database.is_configured():
        raise HTTPException(503, "Database required for automation rules")


@router.get("/rule")
def get_rule():
    require_database()
    return {"rule": automation_repository.get_rule()}


@router.put("/rule", response_model=Rule)
def save_rule(rule: Rule):
    require_database()
    return automation_repository.save_rule(rule.phrase, rule.tag, rule.enabled)


@router.post("/preview")
def preview_rule(rule: Rule):
    require_database()
    results = []
    config = rule.model_dump()
    with automation_repository.sources_for_preview() as sources:
        for item in sources:
            suggestion = rule_suggestion(item["text"] or "", item["tags"], config)
            if suggestion:
                results.append({"item_id": item["id"], "title": item["title"], **suggestion})
            if len(results) == 10:
                break
    return results
