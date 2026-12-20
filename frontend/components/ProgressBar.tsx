import styles from "./ProgressBar.module.css";
import { clamp, cx } from "../lib/format";

interface ProgressBarProps {
  /** 0–100 */
  value: number;
  /** Accessible name, e.g. "Overall progress". */
  label: string;
  testId?: string;
  tone?: "accent" | "success" | "danger";
  size?: "md" | "sm";
  /** Moving stripes while work is going on. */
  animated?: boolean;
}

export default function ProgressBar({
  value,
  label,
  testId,
  tone = "accent",
  size = "md",
  animated = false,
}: ProgressBarProps) {
  const percent = Math.round(clamp(value, 0, 100));
  return (
    <div
      className={cx(
        styles.track,
        size === "sm" && styles.small,
        tone === "success" && styles.success,
        tone === "danger" && styles.danger,
        animated && styles.animated,
      )}
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
      aria-valuetext={`${percent}%`}
      data-testid={testId}
    >
      <div className={styles.fill} style={{ width: `${percent}%` }} />
    </div>
  );
}
