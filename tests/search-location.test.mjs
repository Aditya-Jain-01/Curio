import assert from "node:assert/strict";
import test from "node:test";
import { searchResultId, searchReturnHref } from "../web/next/app/search-location.mjs";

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
