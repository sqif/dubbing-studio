import JobPageClient from "../../../components/JobPageClient";

/** Only used by the static demo build: it has exactly one job, "demo". */
export function generateStaticParams() {
  return [{ id: "demo" }];
}

export default function JobPage() {
  return <JobPageClient />;
}
