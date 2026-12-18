import { performance } from "node:perf_hooks";
import { findBookMatches } from "../web/next/app/book-matches.mjs";

const records = [
  { id: "1", title: "The Quiet Map", author: "Rina Vale" },
  { id: "2", title: "An Open Window", author: "Rina Vale" },
  { id: "3", title: "The Quiet Map", author: "Sam Bell" },
  { id: "4", title: "Paper Cities", author: "Jo Lim" },
  { id: "5", title: "Paper Cities", author: "Jo Lim" },
  { id: "6", title: "Night Ferry", author: null },
];

const cases = [
  { label: "exact", title: "The Quiet Map", author: "Rina Vale", expected: "1" },
  { label: "case and space", title: "  AN   OPEN WINDOW ", author: "rina vale", expected: "2" },
  { label: "same title, other author", title: "The Quiet Map", author: "Sam Bell", expected: "3" },
  { label: "different title", title: "A Closed Window", author: "Rina Vale", expected: null },
  { label: "unknown author", title: "Night Ferry", author: "", expected: null },
  { label: "ambiguous editions", title: "Paper Cities", author: "Jo Lim", expected: null },
  { label: "OCR title error", title: "The Quiet Mep", author: "Rina Vale", expected: "1" },
  { label: "author variant", title: "An Open Window", author: "R. Vale", expected: "2" },
];

const started = performance.now();
const results = cases.map(({ label, title, author, expected }) => {
  const matches = findBookMatches(records, title, author);
  return { label, expected, suggested: matches.length === 1 ? matches[0].id : null };
});
const elapsedMs = Number((performance.now() - started).toFixed(3));
const suggested = results.filter((row) => row.suggested !== null);
const expected = results.filter((row) => row.expected !== null);
const correct = suggested.filter((row) => row.suggested === row.expected).length;

console.log(JSON.stringify({
  cases: results.length,
  correctSuggestions: correct,
  wrongSuggestions: suggested.length - correct,
  expectedMatches: expected.length,
  precision: correct / suggested.length,
  recall: correct / expected.length,
  correctAbstentions: results.filter((row) => row.expected === null && row.suggested === null).length,
  elapsedMs,
  results,
}, null, 2));
