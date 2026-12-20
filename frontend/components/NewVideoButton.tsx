import Link from "next/link";

interface NewVideoButtonProps {
  variant?: "primary" | "secondary";
  label?: string;
}

/** Back to the upload form (`data-testid="new-video-button"`). */
export default function NewVideoButton({ variant = "primary", label = "Translate another video" }: NewVideoButtonProps) {
  return (
    <Link href="/" className={`btn btn--${variant}`} data-testid="new-video-button">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d="M12 5v14M5 12h14" />
      </svg>
      {label}
    </Link>
  );
}
