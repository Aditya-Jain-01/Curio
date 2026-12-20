import Explore from "./explore";
import { exploreState } from "./location.mjs";

export const metadata = { title: "Explore | Curio" };

export default async function ExplorePage({ searchParams }) {
  const params = await searchParams;
  return <Explore key={JSON.stringify(params)} initial={exploreState(params)} />;
}
