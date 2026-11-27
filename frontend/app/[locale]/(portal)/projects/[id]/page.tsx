import { redirect } from "next/navigation";

/** The project's address opens its overview. */
export default async function ProjectPage({
  params,
}: {
  params: Promise<{ locale: string; id: string }>;
}) {
  const { locale, id } = await params;
  redirect(`/${locale}/projects/${encodeURIComponent(id)}/overview`);
}
