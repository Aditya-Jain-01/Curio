const single = (value) => typeof value === "string" ? value : "";

export function exploreState(params) {
  const zoom = Number(single(params.zoom));
  const edge = single(params.edge);
  const selected = single(params.selected);
  return {
    category: single(params.category),
    search: single(params.q),
    view: params.view === "list" ? "list" : "graph",
    zoom: [70, 85, 100, 115, 130, 145, 160].includes(zoom) ? zoom : 100,
    selection: edge ? { edge } : selected ? { item: selected } : null,
    ...(single(params.after) ? { after: single(params.after) } : {}),
  };
}

export function exploreSourceHref(id, { category, search, view, zoom, selection, after }) {
  const params = new URLSearchParams({ from: "explore" });
  for (const [key, value] of Object.entries({
    q: search, category, view, zoom, selected: selection?.item, edge: selection?.edge, after,
  })) {
    if (value) params.set(key, value);
  }
  return `/items/${encodeURIComponent(id)}?${params}`;
}
