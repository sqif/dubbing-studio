"use client";

import { useEffect, useState, type RefObject } from "react";
import styles from "./Dropzone.module.css";
import { cx } from "../lib/format";
import { ACCEPT_ATTRIBUTE } from "../lib/media";

interface DropzoneProps {
  inputRef: RefObject<HTMLInputElement | null>;
  disabled?: boolean;
  hasFile: boolean;
  /** "MP4 or MOV · up to 5 minutes · max 500 MB" */
  hint: string;
  onFile: (file: File) => void;
}

/**
 * Drop area wrapping a visually hidden file input. The input itself takes keyboard focus
 * (one tab stop, native Space/Enter to open the picker); the frame shows the focus ring.
 */
export default function Dropzone({ inputRef, disabled = false, hasFile, hint, onFile }: DropzoneProps) {
  const [dragging, setDragging] = useState(false);

  // Keep the browser from opening a video that is dropped next to the drop area.
  useEffect(() => {
    const prevent = (event: DragEvent) => {
      event.preventDefault();
    };
    window.addEventListener("dragover", prevent);
    window.addEventListener("drop", prevent);
    return () => {
      window.removeEventListener("dragover", prevent);
      window.removeEventListener("drop", prevent);
    };
  }, []);

  return (
    <label
      className={cx(styles.zone, dragging && styles.dragging, disabled && styles.disabled, hasFile && styles.compact)}
      data-testid="dropzone"
      onDragEnter={(event) => {
        event.preventDefault();
        if (!disabled) setDragging(true);
      }}
      onDragOver={(event) => {
        event.preventDefault();
        event.dataTransfer.dropEffect = disabled ? "none" : "copy";
      }}
      onDragLeave={(event) => {
        const next = event.relatedTarget;
        if (next instanceof Node && event.currentTarget.contains(next)) return;
        setDragging(false);
      }}
      onDrop={(event) => {
        event.preventDefault();
        setDragging(false);
        if (disabled) return;
        const file = event.dataTransfer.files.item(0);
        if (file) onFile(file);
      }}
    >
      <input
        ref={inputRef}
        type="file"
        accept={ACCEPT_ATTRIBUTE}
        className="visually-hidden"
        data-testid="file-input"
        disabled={disabled}
        onChange={(event) => {
          const file = event.currentTarget.files?.item(0) ?? null;
          if (file) onFile(file);
        }}
      />
      <span className={styles.icon} aria-hidden="true">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 16V4" />
          <path d="M7 9l5-5 5 5" />
          <path d="M4 16v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" />
        </svg>
      </span>
      <span className={styles.title}>{hasFile ? "Drop another video to replace it" : "Drag and drop your video here"}</span>
      <span className={styles.subtitle}>
        or <span className={styles.browse}>browse your files</span>
      </span>
      <span className={styles.hint}>{hint}</span>
    </label>
  );
}
