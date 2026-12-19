import assert from "node:assert/strict";
import test from "node:test";
import { matchingItems, relationBetween } from "./connections.mjs";

test("connections use shared category and distinct exact tags from both sources", () => {
  const from = { saved_item_id: "a", category: "Design", tags: ["Type", "type", "Spacing"] };
  const to = { saved_item_id: "b", category: " design ", tags: ["type", "Whitespace"] };

  assert.deepEqual(relationBetween(from, to), {
    from,
    to,
    evidence: [
      { field: "Tag", from: "Type", to: "type" },
      { field: "Category", from: "Design", to: "design" },
    ],
  });
});

test("overlapping text, missing metadata and self-matches do not create connections", () => {
  const from = { saved_item_id: "a", title: "A field note", tags: ["Design systems"] };
  const to = { saved_item_id: "b", title: "A field note", tags: ["Design"], category: " " };

  assert.equal(relationBetween(from, to), null);
  assert.equal(relationBetween(from, from), null);
});

test("search combines phrase matches with the chosen category", () => {
  const from = { saved_item_id: "a", category: "Design", description: "A print layout" };
  const to = { saved_item_id: "b", category: "Art", note: "A print layout" };
  const other = { saved_item_id: "c", category: "Design", tags: ["type"] };

  assert.deepEqual(matchingItems([from, to, other], " PRINT LAYOUT ", "design"), [from]);
  assert.deepEqual(matchingItems([from, to, other], "", "design"), [from, other]);
});
