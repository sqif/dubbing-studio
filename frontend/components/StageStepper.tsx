import styles from "./StageStepper.module.css";
import { STEPS, type StepState } from "../lib/stages";

const STATE_TEXT: Record<StepState, string> = {
  pending: "Waiting",
  active: "In progress",
  done: "Done",
  failed: "Failed",
};

interface StageStepperProps {
  states: readonly StepState[];
  /** What the active step is doing right now, e.g. "Separating the voice from background sound…". */
  activeDetail?: string | null;
  /** Progress of the backend stage that is running, 0–1. */
  activeProgress?: number | null;
}

/** The four steps: Transcribing → Translating → Generating voice → Syncing lips. */
export default function StageStepper({ states, activeDetail = null, activeProgress = null }: StageStepperProps) {
  return (
    <ol className={styles.steps}>
      {STEPS.map((step, index) => {
        const state: StepState = states[index] ?? "pending";
        let detail = STATE_TEXT[state];
        if (state === "active") {
          const percent = activeProgress !== null ? ` · ${Math.round(activeProgress * 100)}%` : "";
          detail = `${activeDetail ?? STATE_TEXT.active}${percent}`;
        }
        return (
          <li
            key={step.key}
            className={styles.step}
            data-testid={step.testId}
            data-state={state}
            aria-current={state === "active" ? "step" : undefined}
          >
            <span className={styles.marker} aria-hidden="true">
              {state === "done" ? (
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M5 12.5l4.5 4.5L19 7.5" />
                </svg>
              ) : state === "failed" ? (
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M7 7l10 10M17 7L7 17" />
                </svg>
              ) : state === "active" ? (
                <span className={styles.spinner} />
              ) : (
                index + 1
              )}
            </span>
            <span className={styles.text}>
              <span className={styles.label}>{step.label}</span>
              <span className={styles.detail}>{detail}</span>
            </span>
          </li>
        );
      })}
    </ol>
  );
}
