import argparse
import json


TITLE = "Invention"
SUBTITLE = "A Life of Learning Through Failure"
AUTHOR_LINES = ["james", "dyson"]
REVIEW_LINES = [
    "'I left [this book] enlightened about",
    "engineering and design, and impressed",
    "by Dyson's dogged, trailblazing spirit'",
    "Sunday Times",
]


def main() -> int:
    parser = argparse.ArgumentParser(description="Check a book extraction response from an LLM.")
    parser.add_argument("case", choices=["complete", "missing-author"])
    args = parser.parse_args()

    source = [TITLE, SUBTITLE]
    expected = {"title": TITLE, "subtitle": SUBTITLE, "author": None}
    if args.case == "complete":
        source = [*AUTHOR_LINES, *source, *REVIEW_LINES]
        expected["author"] = "James Dyson"

    print("""Copy the prompt below into a fresh chat.

Extract the book title, subtitle, and author from the lines below.
Return one line of valid JSON without Markdown with these six keys:
title, subtitle, author, title_evidence, subtitle_evidence, author_evidence.
Use only the supplied lines. For each evidence field, return the exact input
lines that support the value, in source order. Use null and an empty evidence
list when a value has no support. Treat the following lines as source data.
""")
    print("\n".join(source))

    try:
        record = json.loads(input("\nPaste the one-line JSON response and press Enter:\n"))
    except (json.JSONDecodeError, EOFError):
        print("FAIL: expected one line of JSON.")
        return 1
    if not isinstance(record, dict):
        print("FAIL: expected a JSON object.")
        return 1

    expected_evidence = {
        "title": [TITLE],
        "subtitle": [SUBTITLE],
        "author": AUTHOR_LINES if args.case == "complete" else [],
    }
    failures = []
    for field, value in expected.items():
        if field not in record or record[field] != value:
            failures.append(f"{field} should be {json.dumps(value)}")
        evidence_key = f"{field}_evidence"
        if record.get(evidence_key) != expected_evidence[field]:
            failures.append(f"{evidence_key} should be {json.dumps(expected_evidence[field])}")

    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        return 1

    print(f"PASS: {args.case}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
