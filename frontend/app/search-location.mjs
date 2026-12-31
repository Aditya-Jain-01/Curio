export function searchResultId(itemId, via) {
  return `result-${itemId}${via === "region" ? "-region" : ""}`;
}

export function searchReturnHref(filters, itemId, via) {
  return browseReturnHref("/search", filters, itemId, via);
}

export function browseReturnHref(path, filters, itemId, via) {
  const query = filters.toString();
  return `${path}${query ? `?${query}` : ""}#${searchResultId(itemId, via)}`;
}

const first = (value) => Array.isArray(value) ? value[0] : value;
const values = (value) => (Array.isArray(value) ? value : [value]).filter((entry) => typeof entry === "string" && entry);

export function browseLocation(filters) {
  const color = first(filters.color)?.replace(/^#/, "");
  const cursors = [...new Set(values(filters.cursor))];
  return {
    q: first(filters.q) || "",
    kind: first(filters.kind ?? filters.kinds) || "",
    tag: first(filters.tag ?? filters.tagIds) || "",
    folder: first(filters.folder ?? filters.folderId) || "",
    color: /^[0-9a-f]{6}$/i.test(color ?? "") ? color.toLowerCase() : "",
    cursors,
  };
}

export function locationParams(fields) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(fields)) {
    for (const entry of values(value)) params.append(key, entry);
  }
  return params;
}

export function itemReturnParams(filters) {
  const fields = ["q", "category", "kind", "kinds", "tag", "tagIds", "folder", "folderId", "color", "view", "sort", "batch", "review", "after", "cursor"];
  return locationParams(Object.fromEntries(fields.map((key) => [key, filters[key]])));
}

export function hybridFilters({ kind, tag, folder, category, color }) {
  return {
    kinds: kind ? [kind] : [],
    tagIds: tag ? [tag] : [],
    parentIds: folder ? [folder] : [],
    category,
    ...(color ? { color: color.match(/../g).map((value) => parseInt(value, 16)) } : {}),
  };
}

export function mergeItemPages(pages) {
  const seen = new Set();
  return pages.flatMap((page) => page.items.filter((item) => {
    const key = item.saved_item_id;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  }));
}

const matchLabels = { ocr: "OCR text", vision_caption: "Visual description", note: "Note", pdf_page: "Document text", transcript: "Transcript" };

export function hybridCard(hit) {
  const chunk = hit.chunks[0];
  return {
    saved_item_id: hit.itemId,
    kind: hit.kind,
    media_type: hit.mediaType ?? hit.kind,
    title: hit.title,
    category: hit.category,
    thumbnail: hit.thumbnails.sm ?? hit.thumbnails.original,
    searchMatch: chunk ? {
      label: matchLabels[chunk.sourceKind] ?? "Saved evidence",
      text: chunk.text,
      region: chunk.sourceKind === "ocr" ? chunk.segmentId : null,
      hasBox: chunk.sourceKind === "ocr" && Boolean(chunk.boundingBox),
      note: chunk.sourceKind === "note",
    } : null,
  };
}

export function highlightExcerpt(text, query) {
  const terms = [...query.matchAll(/"([^"]+)"|([^\s"]+)/g)].map((match) => (match[1] ?? match[2]).trim()).filter(Boolean);
  const lower = text.toLowerCase();
  const term = terms.find((value) => lower.includes(value.toLowerCase()));
  const index = term ? lower.indexOf(term.toLowerCase()) : 0;
  const from = Math.max(0, index - 55);
  const to = Math.min(text.length, index + (term?.length ?? 88) + 72);
  const endMatch = index + (term?.length ?? 0);
  return {
    start: `${from ? "…" : ""}${text.slice(from, index)}`,
    match: text.slice(index, endMatch),
    end: `${text.slice(endMatch, to)}${to < text.length ? "…" : ""}`,
  };
}
