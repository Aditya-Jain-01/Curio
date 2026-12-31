import assert from "node:assert/strict";
import test from "node:test";
import { browseLocation, highlightExcerpt, hybridCard, hybridFilters, itemReturnParams, locationParams, mergeItemPages, searchResultId, searchReturnHref } from "../app/search-location.mjs";

test("closing a matched region restores the originating result and filters", () => {
  const query = new URLSearchParams({
    q: "archival records & notes", kind: "image", category: "Field Notes",
    tag: "research queue", folder: "1e3c395d-998d-4c7a-bc08-87eed622b523",
  });
  const itemId = "7ace0000000050008000000000000001";
  const href = new URL(searchReturnHref(query, itemId, "region"), "http://localhost");
  assert.equal(href.pathname, "/search");
  assert.deepEqual([...href.searchParams], [...query]);
  assert.equal(href.hash, `#${searchResultId(itemId, "region")}`);
  assert.notEqual(href.hash, `#${searchResultId(itemId)}`);
});

test("opening an unfiltered search result still restores its result", () => {
  assert.equal(searchReturnHref(new URLSearchParams(), "source", "other"), "/search#result-source");
});

test("quoted query, color and cursor trail survive the reader round trip", () => {
  const state = { q: 'map "steep valley"', kinds: "image", tagIds: "field notes", folderId: "folder-id",
    color: "306AC5", cursor: ["one==", "two=="] };
  const url = new URL(searchReturnHref(itemReturnParams(state), "item", "region"), "http://localhost");
  assert.deepEqual([...url.searchParams], [...locationParams(state)]);
  const restored = browseLocation(state);
  assert.equal(restored.q, state.q);
  assert.deepEqual(restored.cursors, state.cursor);
  assert.deepEqual(hybridFilters({ ...restored, category: "" }), {
    kinds: ["image"], tagIds: ["field notes"], parentIds: ["folder-id"], category: "", color: [48, 106, 197],
  });
});

test("loading more preserves the original order and removes repeated items", () => {
  const first = { saved_item_id: "one" }, second = { saved_item_id: "two" }, third = { saved_item_id: "three" };
  assert.deepEqual(mergeItemPages([{ items: [first, second] }, { items: [second, third] }]), [first, second, third]);
});

test("a caption never receives an OCR region target", () => {
  const hit = { itemId: "one", kind: "image", thumbnails: { sm: "/saved-items/one/image?tier=sm" },
    chunks: [{ sourceKind: "vision_caption", segmentId: "segment", text: "A steep valley diagram", boundingBox: [1, 2, 3, 4] }] };
  assert.equal(hybridCard(hit).searchMatch.label, "Visual description");
  assert.equal(hybridCard(hit).searchMatch.hasBox, false);
  assert.equal(hybridCard(hit).searchMatch.region, null);
  hit.chunks[0].sourceKind = "ocr";
  assert.equal(hybridCard(hit).searchMatch.region, "segment");
  assert.equal(hybridCard(hit).searchMatch.hasBox, true);
  assert.equal(highlightExcerpt(hit.chunks[0].text, '"Steep valley"').match, "steep valley");
});
