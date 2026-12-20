export function searchResultId(itemId, via) {
  return `result-${itemId}${via === "region" ? "-region" : ""}`;
}

export function searchReturnHref(filters, itemId, via) {
  const query = filters.toString();
  return `/search${query ? `?${query}` : ""}#${searchResultId(itemId, via)}`;
}
