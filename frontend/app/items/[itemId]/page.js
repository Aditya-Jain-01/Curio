import { notFound } from "next/navigation";
import Library from "../../library";
import { browseReturnHref, itemReturnParams } from "../../search-location.mjs";

export default async function Item({ params, searchParams }) {
  const { itemId } = await params;
  if (!/^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i.test(itemId)) notFound();
  const state = await searchParams;
  const { from, q, category, view, match, region, via, zoom, selected, edge, review, after } = state;
  const filters = from === "explore" ? new URLSearchParams(Object.entries({ q, category, view, zoom, selected, edge, after })
    .filter(([, value]) => typeof value === "string" && value)) : itemReturnParams(state);
  const root = from === "search" ? "/search" : from === "explore" ? "/explore" : from === "ask" ? "/ask" : from === "collections" ? "/collections" : from === "home" ? "/" : "/library";
  return <Library
    key={itemId}
    initialItemId={itemId}
    returnHref={["search", "library", "collections", "home"].includes(from)
      ? browseReturnHref(root, filters, itemId, via) : filters.size ? `${root}?${filters}` : root}
    matchedQuery={(match === "text" || match === "ocr") && typeof q === "string" ? q : ""}
    matchedRegion={match === "ocr" && typeof region === "string" && /^[0-9a-f-]{36}$/i.test(region) ? region : ""}
    matchedNote={match === "note"}
    reviewTags={from === "library" && review === "tags"}
  />;
}
