import { defineConfig, devices } from "@playwright/test";

/**
 * Fixture pages are prerendered at build time, so each app state (PRD §5.7) needs its own
 * production build. `estimating` builds into the default `.next` and runs every spec; the
 * other two states build into `.next-e2e/<state>` and run only the state-aware hero specs.
 */
const BASE_PORT = Number(process.env.PORT ?? 3100);

const STATES = [
  { state: "estimating", port: BASE_PORT, distDir: "" },
  { state: "collecting", port: BASE_PORT + 1, distDir: ".next-e2e/collecting" },
  { state: "pre_launch", port: BASE_PORT + 2, distDir: ".next-e2e/pre_launch" },
] as const;

const url = (port: number) => `http://127.0.0.1:${port}`;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["github"], ["list"]] : "list",
  use: { trace: "on-first-retry" },
  projects: STATES.map(({ state, port }) => ({
    name: state,
    use: { ...devices["Desktop Chrome"], baseURL: url(port) },
    metadata: { fixtureState: state },
    // Only the hero specs are state-aware; everything else assumes estimating data.
    testMatch: state === "estimating" ? "**/*.spec.ts" : "**/hero*.spec.ts",
  })),
  webServer: STATES.map(({ state, port, distDir }) => ({
    // Production build gives deterministic, console-error-free pages.
    command: `pnpm build && pnpm start -p ${port} -H 127.0.0.1`,
    url: url(port),
    reuseExistingServer: !process.env.CI,
    timeout: 240_000,
    env: { DATA_SOURCE: "fixture", FIXTURE_STATE: state, NEXT_DIST_DIR: distDir },
  })),
});
