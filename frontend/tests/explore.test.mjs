import assert from "node:assert/strict";
import test from "node:test";
import { graphConnections, matchingItems } from "../app/explore/connections.mjs";
import { exploreSourceHref, exploreState } from "../app/explore/location.mjs";

test("graph edges explain shared tags and categories without connecting unrelated sources", () => {
  const first = { saved_item_id: "a", title: "Coast", tags: ["Research"], category: "Field Notes" };
  const second = { saved_item_id: "b", title: "Birds", tags: [" research "], category: "field notes" };
  const third = { saved_item_id: "c", title: "Coast", tags: ["Reference"] };
  assert.deepEqual(matchingItems([first, second, third], "", "Field Notes"), [first, second]);
  assert.deepEqual(graphConnections([first, second, third]), [{
    from: first, to: second, evidence: [
      { field: "Tag", from: "Research", to: "research" },
      { field: "Category", from: "Field Notes", to: "field notes" },
    ],
  }]);
});

test("source links preserve selection and the current Explorer view", () => {
  const state = { category: "Field Notes", search: "north & south", view: "list", zoom: 115, selection: { edge: "a:b" }, after: "cursor-two" };
  const url = new URL(exploreSourceHref("a", state), "http://localhost");
  assert.equal(url.pathname, "/items/a");
  assert.equal(url.searchParams.get("from"), "explore");
  assert.deepEqual(exploreState(Object.fromEntries(url.searchParams)), state);
  assert.equal(exploreState({ zoom: "999" }).zoom, 100);
});
