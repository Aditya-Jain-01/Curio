import Browse from "../browse";

export default async function Collections({ searchParams }) {
  return <Browse filters={await searchParams} collections />;
}
