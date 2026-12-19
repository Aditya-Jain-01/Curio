import assert from "node:assert/strict";
import test from "node:test";
import { findItemEvidence } from "../web/next/app/item-evidence.mjs";

test("cites exact saved note text without using generated metadata", () => {
  const item = { note: "Keep the coastal birds checklist.\nReview it on Friday.",
    description: "Unverified detail about mountaineering." };
  assert.deepEqual(findItemEvidence("What does it say about coastal birds?", item, []), [
    { text: "Keep the coastal birds checklist.", source: "note" },
  ]);
  assert.deepEqual(findItemEvidence("mountaineering", item, []), []);
});

test("a match cites the OCR region and abstains when key terms are missing", () => {
  const ocr = [
    { id: "label", position: 1, raw_text: "VIOLET KESTREL 83917", bounding_box: [1, 2, 5, 8] },
    { id: "near", position: 0, raw_text: "Violet ocean", bounding_box: null },
  ];
  assert.deepEqual(findItemEvidence("Violet kestrel?", {}, ocr), [
    { text: "VIOLET KESTREL 83917", source: "ocr", regionId: "label", position: 1 },
  ]);
  assert.deepEqual(findItemEvidence("Violet penguin?", {}, ocr), []);
});
