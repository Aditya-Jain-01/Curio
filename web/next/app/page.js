import Browse from "./browse";

export default async function Home({ searchParams }) {
  return <Browse filters={await searchParams} home />;
}
