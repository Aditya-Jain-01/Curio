import re


def rule_suggestion(text, existing, rule):
    if not rule or rule["tag"].casefold() in {tag.casefold() for tag in existing}:
        return None
    phrase = " ".join(rule["phrase"].split())
    pattern = re.compile(r"(?<!\w)" + re.escape(phrase).replace(r"\ ", r"\s+") + r"(?!\w)", re.IGNORECASE)
    for line in text.splitlines():
        match = pattern.search(line)
        if match:
            start = max(0, match.start() - 45)
            return {"tag": rule["tag"], "excerpt": line[start:start + 210].strip()}
    return None


def suggest_tags(text, vocabulary, existing):
    seen = {" ".join(tag.split()).casefold() for tag in existing}
    passages = [line.strip() for line in text.splitlines() if line.strip()]
    suggestions = []
    for label in vocabulary:
        key = " ".join(label.split()).casefold()
        if not key or key in seen or "," in label:
            continue
        seen.add(key)
        pattern = re.compile(r"(?<!\w)" + re.escape(key).replace(r"\ ", r"\s+") + r"(?!\w)", re.IGNORECASE)
        for passage in passages:
            match = pattern.search(passage)
            if match:
                start = max(0, match.start() - 50)
                suggestions.append({"tag": label, "excerpt": passage[start:start + 200]})
                break
        if len(suggestions) == 3:
            break
    return suggestions
