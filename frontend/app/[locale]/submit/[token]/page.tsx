import type { Metadata } from "next";

import { SubmissionScreen } from "@/components/tenders/SubmissionScreen";

// A bidder's sealed submission link. Public on purpose: it sits outside the (portal) group, so
// no AuthGuard and no sign-in; the secret token in the address is the only key. The address
// must never leak through a Referer header or a search index.
export const metadata: Metadata = {
  title: "Sealed bid submission",
  referrer: "no-referrer",
  robots: { index: false, follow: false },
};

export default async function SubmitPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <SubmissionScreen token={token} />;
}
