import assert from "node:assert/strict";
import test from "node:test";
import {
  ASK_PAGE_LIMIT,
  askSourcesPath,
  MAX_ATTACHED,
  queryPassages,
  resetAskScope,
  toggleAttachment,
} from "../app/ask/sources.mjs";

test("builds bounded metadata-only page requests with optional cursor", () => {
  const first = new URL(askSourcesPath("Field Notes"), "http://localhost");
  assert.equal(first.pathname, "/saved-items/page");
  assert.equal(first.searchParams.get("category"), "Field Notes");
  assert.equal(first.searchParams.get("limit"), String(ASK_PAGE_LIMIT));
  assert.equal(first.searchParams.get("metadata_only"), "true");
  assert.equal(first.searchParams.has("after"), false);

  const second = new URL(askSourcesPath("Field Notes", "cursor-2"), "http://localhost");
  assert.equal(second.searchParams.get("after"), "cursor-2");
});

test("keeps attachments across pages, unchecks cleanly, and enforces the cap", () => {
  const page1 = toggleAttachment([], "item-page-1", true);
  const page2 = toggleAttachment(page1, "item-page-2", true);
  assert.deepEqual(page2, ["item-page-1", "item-page-2"]);
  assert.deepEqual(page1, ["item-page-1"]);
  assert.deepEqual(toggleAttachment(page2, "item-page-1", true), page2);
  assert.deepEqual(toggleAttachment(page2, "item-page-1", false), ["item-page-2"]);

  const full = Array.from({ length: MAX_ATTACHED }, (_, index) => `id-${index}`);
  assert.equal(toggleAttachment(full, "extra", true).length, MAX_ATTACHED);
});

test("resets cursor and attachments when changing scope", () => {
  assert.deepEqual(resetAskScope("Research"), {
    scope: "Research",
    after: "",
    attached: [],
  });
});

test("posts scoped passage query and propagates errors for retry", async () => {
  const calls = [];
  const request = async (path, options) => {
    calls.push([path, options]);
    return [{ saved_item_id: "older-1", title: "Map", text: "Quiet harbor map." }];
  };
  const matches = await queryPassages(request, {
    question: "harbor map",
    scope: "Field",
    attached: ["page-1-id", "page-2-id"],
  });
  assert.equal(matches.length, 1);
  assert.equal(calls[0][0], "/saved-items/passages");
  assert.equal(calls[0][1].method, "POST");
  assert.deepEqual(JSON.parse(calls[0][1].body), {
    question: "harbor map",
    category: "Field",
    attached_ids: ["page-1-id", "page-2-id"],
  });

  await assert.rejects(
    queryPassages(
      async () => {
        throw new Error("Server busy");
      },
      { question: "retry me", scope: "", attached: [] },
    ),
    /Server busy/,
  );
});
