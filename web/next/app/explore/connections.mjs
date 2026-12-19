function normalize(value = "") {
  return (value ?? "").trim().toLowerCase();
}

function tagsByKey(tags = []) {
  const values = new Map();
  for (const tag of tags) {
    const key = normalize(tag);
    if (key && !values.has(key)) values.set(key, tag.trim());
  }
  return values;
}

export function relationBetween(from, to) {
  if (from.saved_item_id === to.saved_item_id) return null;

  const evidence = [];
  const otherTags = tagsByKey(to.tags);
  for (const [key, tag] of tagsByKey(from.tags)) {
    if (otherTags.has(key)) evidence.push({ field: "Tag", from: tag, to: otherTags.get(key) });
  }
  if (normalize(from.category) && normalize(from.category) === normalize(to.category)) {
    evidence.push({ field: "Category", from: from.category.trim(), to: to.category.trim() });
  }

  return evidence.length ? { from, to, evidence } : null;
}

export function matchingItems(items, search, category) {
  const query = normalize(search);
  return items.filter((item) => {
    if (category && normalize(item.category) !== normalize(category)) return false;
    if (!query) return true;
    const fields = [item.title, item.description, item.note, item.category, item.url, item.original_filename, ...(item.tags ?? [])];
    return fields.some((value) => normalize(value).includes(query));
  });
}

export function exploreCategories(items) {
  const categories = new Map();
  for (const item of items) {
    const key = normalize(item.category);
    if (key && !categories.has(key)) categories.set(key, item.category.trim());
  }
  return [...categories].sort((left, right) => left[1].localeCompare(right[1]));
}

export function graphConnections(items) {
  return items.flatMap((from, index) => items.slice(index + 1).map((to) => relationBetween(from, to)).filter(Boolean));
}
