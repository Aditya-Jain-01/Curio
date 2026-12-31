import { notFound } from "next/navigation";
import Library from "../../library";
import { searchReturnHref } from "../../search-location.mjs";

export default async function Item({ params, searchParams }) {
  const { itemId } = await params;
  if (!/^(?:[0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})$/i.test(itemId)) notFound();
  const { from, q, category, kind, tag, folder, view, sort, match, region, batch, via, zoom, selected, edge, review, after } = await searchParams;
  const origin = from === "explore" ? { q, category, view, zoom, selected, edge, after } : { q, category, kind, tag, folder, view, sort, batch, review, after };
  const filters = new URLSearchParams(Object.entries(origin).filter(([, value]) => typeof value === "string" && value));
  const root = from === "search" ? "/search" : from === "explore" ? "/explore" : from === "ask" ? "/ask" : from === "collections" ? "/collections" : from === "home" ? "/" : "/library";
  return <Library
    key={itemId}
    initialItemId={itemId}
    returnHref={from === "search" ? searchReturnHref(filters, itemId, via) : filters.size ? `${root}?${filters}` : root}
    matchedQuery={(match === "text" || match === "ocr") && typeof q === "string" ? q : ""}
    matchedRegion={match === "ocr" && typeof region === "string" ? region : ""}
    reviewTags={from === "library" && review === "tags"}
  />;
}
