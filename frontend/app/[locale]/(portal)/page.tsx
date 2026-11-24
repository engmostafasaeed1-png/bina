import { setRequestLocale } from "next-intl/server";

import DeadlinesPage from "./notices/page";

/** The home screen is Deadlines: the notices due, counted down in days. */
export default async function HomePage({ params }: { params: Promise<{ locale: string }> }) {
  setRequestLocale((await params).locale);
  return <DeadlinesPage />;
}
