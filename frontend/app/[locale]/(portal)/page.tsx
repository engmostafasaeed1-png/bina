import { setRequestLocale } from "next-intl/server";

import HomeGate from "./HomeGate";

/** The home screen is Deadlines when notices is readable, else a Core landing page. */
export default async function HomePage({ params }: { params: Promise<{ locale: string }> }) {
  setRequestLocale((await params).locale);
  return <HomeGate />;
}
