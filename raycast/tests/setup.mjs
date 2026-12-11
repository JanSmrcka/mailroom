// Loaded before every test file (`node --import ./tests/setup.mjs --test …`, see package.json).
import { registerHooks } from "node:module";

// One zone for all tests, whatever the machine's: ahead of UTC in winter and with clock changes, so
// "the local day" differs from the UTC day after midnight and a day can be 23 or 25 hours long.
// A test that needs another zone sets it itself (`inZone` in fixtures.ts).
process.env.TZ = "Europe/Prague";

// The sources import each other without an extension, as the bundler resolves them; Node needs ".ts".
registerHooks({
  resolve(specifier, context, nextResolve) {
    const bare = specifier.startsWith(".") && !/\.[cm]?[jt]sx?$/.test(specifier);
    return nextResolve(bare ? `${specifier}.ts` : specifier, context);
  },
});
