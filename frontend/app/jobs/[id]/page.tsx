"use client";

import { useParams } from "next/navigation";
import JobView from "../../../components/JobView";

export default function JobPage() {
  const params = useParams<{ id: string }>();
  const raw: unknown = params?.id;
  let id = "";
  if (typeof raw === "string") id = raw;
  else if (Array.isArray(raw) && typeof raw[0] === "string") id = raw[0];

  return (
    <main id="main" className="container page-main">
      {id !== "" ? (
        <JobView key={id} jobId={id} />
      ) : (
        <p role="status" data-testid="job-status">
          Loading the job…
        </p>
      )}
    </main>
  );
}
