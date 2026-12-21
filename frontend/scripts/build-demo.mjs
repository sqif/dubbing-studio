// Builds the static demo into frontend/.next-demo (served at /dubbing-studio on GitHub Pages).
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const env = { ...process.env, NEXT_PUBLIC_DEMO: "1", NEXT_PUBLIC_API_URL: "/dubbing-studio", NEXT_TELEMETRY_DISABLED: "1" };
const result = spawnSync("npx", ["next", "build"], { stdio: "inherit", env, shell: true });
if (result.status !== 0) process.exit(result.status ?? 1);
writeFileSync(".next-demo/.nojekyll", "");
