import Link from "next/link";
import styles from "./DemoCard.module.css";

/** Replaces the upload form in the public demo build. */
export default function DemoCard() {
  return (
    <section className={styles.card} aria-labelledby="demo-title" data-testid="demo-card">
      <h2 id="demo-title" className={styles.title}>
        See a finished dub
      </h2>
      <p className={styles.text}>
        This page is a demo, so uploading is switched off. Watch a 13-second English clip that was dubbed into Arabic
        with the real pipeline: new voice matched to the speaker&apos;s pitch, music kept, timing fitted line by line.
      </p>
      <div className={styles.actions}>
        <Link href="/jobs/demo" className="btn btn--primary" data-testid="open-demo">
          Open the demo result
        </Link>
        <a
          className="btn btn--secondary"
          href="https://github.com/sqif/dubbing-studio"
          target="_blank"
          rel="noopener noreferrer"
        >
          Get the code and run it yourself
        </a>
      </div>
    </section>
  );
}
