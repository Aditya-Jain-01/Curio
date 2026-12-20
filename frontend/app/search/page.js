import Browse from "../browse";

export default async function Search({ searchParams }) {
  return <Browse filters={await searchParams} search />;
}
