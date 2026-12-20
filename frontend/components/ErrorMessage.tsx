import type { ReactNode } from "react";
import styles from "./ErrorMessage.module.css";

interface ErrorMessageProps {
  /** Optional friendly heading, e.g. "No speech found". */
  title?: string;
  /** The sentence to show (the API's `error.message` when there is one). */
  message: string;
  children?: ReactNode;
}

/** Every error the user sees goes through this box (`data-testid="error-message"`). */
export default function ErrorMessage({ title, message, children }: ErrorMessageProps) {
  return (
    <div className={styles.box} role="alert" data-testid="error-message">
      <svg
        className={styles.icon}
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinecap="round"
        strokeLinejoin="round"
        aria-hidden="true"
      >
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7.5v5.5" />
        <path d="M12 16.5h.01" />
      </svg>
      <div className={styles.body}>
        {title ? <p className={styles.title}>{title}</p> : null}
        <p className={styles.message}>{message}</p>
        {children ? <div className={styles.extra}>{children}</div> : null}
      </div>
    </div>
  );
}
