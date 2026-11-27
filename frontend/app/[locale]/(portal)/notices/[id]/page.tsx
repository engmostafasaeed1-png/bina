"use client";

import { use } from "react";

import { DeadlinesView } from "@/components/notices/DeadlinesView";

/** One clock beside the Deadlines list (the list is hidden on narrow screens). */
export default function ClockPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <DeadlinesView selectedId={id} />;
}
