import assert from "node:assert/strict";
import test from "node:test";
import { findBookMatches } from "../web/next/app/book-matches.mjs";

const original = { id: "1", title: "Pure Invention", author: "Matt Alt" };
const anotherTitle = { id: "2", title: "Another title", author: "Matt Alt" };
const anotherAuthor = { id: "3", title: "Pure Invention", author: "Jane Smith" };
const unknownAuthor = { id: "4", title: "Pure Invention", author: null };
const records = [original, anotherTitle, anotherAuthor, unknownAuthor];

test("matches the title and author after normalizing case and whitespace", () => {
  assert.deepEqual(findBookMatches(records, "  PURE   Invention ", "matt\tALT"), [original]);
});

test("keeps other titles, authors and missing authors out of an exact match", () => {
  assert.deepEqual(findBookMatches(records, anotherTitle.title, original.author), [anotherTitle]);
  assert.deepEqual(findBookMatches(records, original.title, " "), []);
  assert.deepEqual(findBookMatches(records, original.title, "Unknown Name"), []);
});

test("returns all exact matches so the caller can leave ambiguous choices to the user", () => {
  const duplicate = { ...original, id: "5" };
  assert.deepEqual(findBookMatches([...records, duplicate], original.title, original.author), [
    original,
    duplicate,
  ]);
});
