import styles from "./Heroes.module.css";

const BARS = [18, 34, 52, 30, 64, 82, 46, 70, 38, 90, 58, 26, 74, 48, 86, 40, 62, 30, 78, 54, 36, 68, 44, 22];

/** Voice wave: a live waveform that turns from the original voice (violet) into the dub (mint). */
export function HeroWave() {
  return (
    <section className={styles.wave} aria-labelledby="title-wave">
      <h1 id="title-wave" className={styles.waveTitle}>
        Same voice.
        <br />
        New language.
      </h1>
      <p className={styles.waveLead}>
        Drop in a clip, pick a language, and hear it come back dubbed, timed to the original and matched to the
        speaker&apos;s pitch.
      </p>
      <div className={styles.waveform} aria-hidden="true">
        {BARS.map((h, i) => (
          <span
            key={i}
            className={i < BARS.length / 2 ? styles.barA : styles.barB}
            style={{ height: `${h}%`, animationDelay: `${(i % 8) * -0.18}s` }}
          />
        ))}
      </div>
      <div className={styles.waveLabels} aria-hidden="true">
        <span className={styles.chipA}>English</span>
        <span className={styles.waveArrow} />
        <span className={styles.chipB} lang="ar">
          العربية
        </span>
      </div>
    </section>
  );
}
