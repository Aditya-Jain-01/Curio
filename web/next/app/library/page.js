import Browse from "../browse";

export default async function LibraryPage({ searchParams }) {
  return <Browse filters={await searchParams} />;
}
