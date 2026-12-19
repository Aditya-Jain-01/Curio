const filler = new Set(
  "a an about and are can could did do does for from how in is it me of on please say show tell that the this to was what when where which who with you".split(" "),
);

function words(text) {
  return (text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []).map((word) => word.normalize());
}

export function findItemEvidence(question, item, regions) {
  const terms = [...new Set(words(question).filter((word) => !filler.has(word)))];
  if (!terms.length) return [];

  const note = (item.note ?? "").split(/(?<=[.!?])\s+|\r?\n+/u)
    .map((line) => line.trim()).filter(Boolean)
    .map((text) => ({ text, source: "note" }));
  const extracted = regions.map(({ raw_text, id, position }) => ({
    text: raw_text, source: "ocr", regionId: id, position,
  }));
  return [...note, ...extracted].filter(({ text }) => {
    const passage = new Set(words(text));
    return terms.every((term) => passage.has(term));
  }).slice(0, 3);
}
