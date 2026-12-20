"use client";

import { useRef } from "react";
import styles from "./LanguagePicker.module.css";
import type { Language, LanguageCode } from "../lib/api";

interface LanguagePickerProps {
  languages: readonly Language[];
  value: LanguageCode | null;
  onChange: (code: LanguageCode) => void;
  /** id of the visible heading that names the group */
  labelledBy: string;
  disabled?: boolean;
}

/**
 * Radio group of language cards (WAI-ARIA radio pattern: one tab stop, arrow keys move and select).
 * Each card is `data-testid="language-option-{code}"` with `aria-checked`.
 */
export default function LanguagePicker({ languages, value, onChange, labelledBy, disabled = false }: LanguagePickerProps) {
  const buttons = useRef<Array<HTMLButtonElement | null>>([]);
  const selectedIndex = languages.findIndex((language) => language.code === value);
  const tabStop = selectedIndex >= 0 ? selectedIndex : 0;

  const select = (index: number) => {
    const count = languages.length;
    if (count === 0) return;
    const next = ((index % count) + count) % count;
    const language = languages[next];
    if (!language) return;
    onChange(language.code);
    buttons.current[next]?.focus();
  };

  /** Returns true when the key was handled. */
  const handleKey = (key: string, index: number): boolean => {
    switch (key) {
      case "ArrowRight":
      case "ArrowDown":
        select(index + 1);
        return true;
      case "ArrowLeft":
      case "ArrowUp":
        select(index - 1);
        return true;
      case "Home":
        select(0);
        return true;
      case "End":
        select(languages.length - 1);
        return true;
      default:
        return false;
    }
  };

  return (
    <div className={styles.group} role="radiogroup" aria-labelledby={labelledBy}>
      {languages.map((language, index) => {
        const checked = language.code === value;
        const dir = language.rtl ? "rtl" : "ltr";
        return (
          <button
            key={language.code}
            ref={(element) => {
              buttons.current[index] = element;
            }}
            type="button"
            role="radio"
            aria-checked={checked}
            tabIndex={index === tabStop ? 0 : -1}
            className={styles.option}
            data-testid={`language-option-${language.code}`}
            disabled={disabled}
            onClick={() => onChange(language.code)}
            onKeyDown={(event) => {
              if (handleKey(event.key, index)) event.preventDefault();
            }}
          >
            <span className={styles.native} lang={language.code} dir={dir}>
              {language.native}
            </span>
            <span className={styles.english}>
              {language.name !== language.native ? language.name : "\u00a0"}
            </span>
            <span className={styles.code} aria-hidden="true">
              {language.code.toUpperCase()}
            </span>
            <span className={styles.check} aria-hidden="true">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round">
                <path d="M5 12.5l4.5 4.5L19 7.5" />
              </svg>
            </span>
          </button>
        );
      })}
    </div>
  );
}
