// The shortcuts: none that Raycast keeps for itself, none twice.
import assert from "node:assert/strict";
import { test } from "node:test";
import { KEYS, SHARED_KEYS } from "../src/keys.ts";
import type { Shortcut } from "../src/keys.ts";

// Keyboard.Shortcut.Reserved of the Raycast runtime (@raycast/api inside Raycast.app, read 2026-12):
// an extension's action with one of these loses its shortcut without a warning.
const RESERVED: Record<string, Shortcut> = {
  CloseWindow: { modifiers: ["cmd"], key: "w" },
  Delete: { modifiers: [], key: "delete" },
  DeleteForward: { modifiers: [], key: "deleteForward" },
  DeleteLineBackward: { modifiers: ["cmd"], key: "delete" },
  DeleteWordBackward: { modifiers: ["opt"], key: "delete" },
  GoBack: { modifiers: [], key: "escape" },
  OpenActionPanel: { modifiers: ["cmd"], key: "k" },
  OpenPreferences: { modifiers: ["cmd"], key: "," },
  OpenSearchBarDropdown: { modifiers: ["cmd"], key: "p" },
  OpenSearchBarLink: { modifiers: ["shift", "cmd"], key: "/" },
  PrimaryAction: { modifiers: [], key: "enter" },
  Quit: { modifiers: ["cmd"], key: "q" },
  ReturnToRoot: { modifiers: ["cmd"], key: "escape" },
  SecondaryAction: { modifiers: ["cmd"], key: "enter" },
  SelectAll: { modifiers: ["cmd"], key: "a" },
};

/** As the runtime compares them: the key without case, the modifiers in any order. */
const same = (s: Shortcut) => `${[...s.modifiers].sort().join("+")}+${s.key.toLowerCase()}`;
const ours = { ...KEYS, ...SHARED_KEYS };

test("no shortcut is one Raycast reserves", () => {
  const reserved = new Map(Object.entries(RESERVED).map(([name, s]) => [same(s), name]));
  for (const [name, s] of Object.entries(ours)) {
    assert.equal(reserved.get(same(s)), undefined, `${name} is Raycast's ${reserved.get(same(s))}`);
  }
  // the two that were: ⌘P opens the search bar dropdown, ⌘, the preferences
  assert.equal(reserved.get(same({ modifiers: ["cmd"], key: "p" })), "OpenSearchBarDropdown");
  assert.equal(reserved.get(same({ modifiers: ["cmd"], key: "," })), "OpenPreferences");
  assert.deepEqual(KEYS.person, { modifiers: ["cmd"], key: "i" });
  assert.deepEqual(SHARED_KEYS.status, { modifiers: ["cmd", "shift"], key: "," });
});

test("no shortcut is used twice", () => {
  const all = Object.values(ours).map(same);
  assert.equal(new Set(all).size, all.length, all.join(" "));
});
