import { Color, Icon, Image, LaunchType, environment, launchCommand, open } from "@raycast/api";
import { execFile } from "child_process";
import { writeFileSync } from "fs";
import { homedir } from "os";
import { join } from "path";
import { promisify } from "util";
import { ics } from "./dates";
import {
  Brief,
  Draft,
  Item,
  MeetingPrep,
  PersonState,
  PersonSummary,
  RunStatus,
  State,
  engineError,
  isClosable,
  isReplied,
  isSnoozed,
  pollUntil,
  reviewPath,
  runFinished,
} from "./pure";

export * from "./dates";
export * from "./launch";
export * from "./pure";
export * from "./suggest";

const exec = promisify(execFile);
// The engine keeps a stable symlink to itself here; system Python is enough (no Mail access needed).
const SCRIPT = `${homedir()}/.config/mailroom/mailroom.py`;
const PYTHON = "/usr/bin/python3";
const AGENT = "dev.mailroom.agent";
/** Where the engine keeps these files – for when it cannot say so itself (health unavailable). */
export const DEFAULT_PATHS = {
  config: `${homedir()}/.config/mailroom/config.json`,
  log: `${homedir()}/Library/Logs/mailroom.log`,
};

/** What a failed child process said, as an Error worth showing. */
function failure(e: unknown): Error {
  const err = e as { stderr?: string; message: string; killed?: boolean };
  return new Error(err.killed ? "The engine did not answer in time" : engineError(err.stderr, err.message));
}

/** Commands that only read; every other one may change the state (see `load`). */
const READS = new Set(["items", "run-status", "people", "person", "meeting"]);
let generation = 0;

async function engine(...args: string[]): Promise<string> {
  if (!READS.has(args[0])) generation++; // a load started before this change must not be shared after it
  try {
    // "--": whatever follows is a command and its values, never a switch (a key from a deep link or
    // a sender address must not turn into --uninstall)
    const { stdout } = await exec(PYTHON, [SCRIPT, "--", ...args], { maxBuffer: 16 * 1024 * 1024, timeout: 300000 });
    return stdout;
  } catch (e) {
    throw failure(e);
  }
}

let loading: { promise: Promise<State>; generation: number } | null = null;

/**
 * The whole state. Calls that overlap (a view and the one it was opened from reloading together)
 * share one engine process instead of starting one each – unless the state may have changed since
 * the running load started.
 */
export function load(): Promise<State> {
  if (loading && loading.generation === generation) return loading.promise;
  const current = {
    generation,
    promise: engine("items")
      // an engine from before accounts existed (#24) sends none
      .then((out) => {
        const state = JSON.parse(out) as State;
        return { ...state, accounts: state.accounts ?? [] };
      })
      .finally(() => {
        if (loading === current) loading = null;
      }),
  };
  loading = current;
  return current.promise;
}

/** Only when the agent last ran and how it ended – cheap enough to poll. */
async function runStatus(): Promise<RunStatus> {
  return JSON.parse(await engine("run-status"));
}

/**
 * By item id: done / dismiss close, reopen opens a closed one, undo takes the last of these three
 * back exactly (it fails when there is none), keep = "still open" (drops the replied mark, restarts
 * the "still relevant?" clock, nothing else), wake ends a snooze.
 * By waiting id: unwait / rewait; rewait undoes unwait.
 */
export async function setStatus(
  id: number,
  command: "done" | "reopen" | "dismiss" | "undo" | "keep" | "unwait" | "rewait" | "wake",
): Promise<void> {
  await engine(command, String(id));
}

/** Done or undo for several items in one call: the engine checks them all before it changes any. */
export async function setStatuses(ids: number[], command: "done" | "undo"): Promise<void> {
  await engine(command, ...ids.map(String));
}

/**
 * Puts an open action aside until `when`: "YYYY-MM-DD" (that morning), "YYYY-MM-DDTHH:MM", or
 * "thread" (until a new message arrives in its thread). `wake` brings it back early.
 */
export async function snoozeItem(id: number, when: string): Promise<void> {
  await engine("snooze", String(id), when);
}

/** The due date of an action set by hand: "YYYY-MM-DD", or "none" to remove it. */
export async function setDue(id: number, date: string): Promise<void> {
  await engine("due", String(id), date);
}

/** Turns an important or FYI note that has a mail into an open action. */
export async function toTask(id: number): Promise<void> {
  await engine("task", String(id));
}

/** The people the reader corresponds with, those with something open first. */
export async function loadPeople(): Promise<PersonSummary[]> {
  return JSON.parse(await engine("people"));
}

/** Everything the reader has with one person; `key` is a people id or an e-mail address. */
export async function loadPerson(key: string): Promise<PersonState> {
  return JSON.parse(await engine("person", key));
}

/** Preparation for an upcoming meeting; fails with the engine's message once the meeting is no longer upcoming. */
export async function loadMeeting(key: string): Promise<MeetingPrep> {
  return JSON.parse(await engine("meeting", key));
}

/** A suggested rule is not offered again. */
export async function declineSuggestion(key: string): Promise<void> {
  await engine("suggest", "decline", key);
}

/** Writes the weekly review note now; returns its path (null when the engine did not say where). */
export async function writeReview(): Promise<string | null> {
  return reviewPath(await engine("review"));
}

export async function control(target: "agent" | "ollama", action: "start" | "stop" | "unload"): Promise<void> {
  await engine(target, action);
}

/** Turns reading of a mail account on or off; an account that is off is not read and nothing of it goes to the model. */
export async function setAccount(name: string, on: boolean): Promise<void> {
  await engine("account", on ? "on" : "off", name);
}

/** mute = this item's thread goes to FYI; fyi / high = its sender is always FYI / always important. */
export async function addRule(name: "mute" | "fyi" | "high", itemId: number): Promise<void> {
  await engine("rule", name, String(itemId));
}

export async function removeRule(ruleId: number): Promise<void> {
  await engine("rule", "remove", String(ruleId));
}

/**
 * Summary of the whole thread of an item (or of a waiting row, with `waiting`); the background
 * agent reads Mail and writes it (takes ~15 s).
 */
export async function catchUp(id: number, force = false, waiting = false): Promise<Brief> {
  return JSON.parse(await engine("catchup", String(id), ...(force ? ["force"] : []), ...(waiting ? ["waiting"] : [])));
}

/** Runs the launchd agent now; it has the Full Disk Access needed to read Mail. */
export async function checkMailNow(): Promise<void> {
  try {
    await exec("/bin/launchctl", ["kickstart", `gui/${process.getuid?.()}/${AGENT}`]);
  } catch (e) {
    throw failure(e);
  }
}

/** How long to wait for the agent after "check mail now". */
const CHECK = { every: 5000, cap: 5 * 60000 };

/**
 * Runs the agent and waits until it finishes a run (health.last_run moves or a new error appears).
 * Returns the state after the run; null when nothing happened within about 5 minutes.
 */
export async function checkMailAndWait(): Promise<State | null> {
  const before = await runStatus();
  await checkMailNow();
  const after = await pollUntil(runStatus, (status) => runFinished(before, status), CHECK);
  generation++; // the run changed the state: do not join a load that started before it ended
  return after ? load() : null;
}

/** The menu bar re-reads the state now instead of at its next 5-minute tick. */
export async function refreshMenu(): Promise<void> {
  try {
    await launchCommand({ name: "menu", type: LaunchType.Background });
  } catch {
    // the menu bar command is switched off – nothing to refresh
  }
}

/** A reply ("draft", by item id) or a reminder ("followup", by waiting id) written by the local model. */
export async function requestDraft(kind: "draft" | "followup", id: number): Promise<Draft> {
  return JSON.parse(await engine(kind, String(id)));
}

/** Opens an .ics for the item's date in Calendar, which asks where to add it. Throws on a date it cannot read. */
export async function addToCalendar(item: Item): Promise<void> {
  const path = join(environment.supportPath, `event-${item.id}.ics`);
  writeFileSync(path, ics(item));
  await open(path);
}

export const noteUrl = (path: string) => `obsidian://open?path=${encodeURIComponent(path)}`;

const PRIORITY_COLOR = { high: Color.Red, normal: Color.Yellow, low: Color.SecondaryText };
const KIND_ICON = {
  action: Icon.Circle,
  invite: Icon.Calendar,
  promise: Icon.SpeechBubbleActive,
  important: Icon.Info,
  date: Icon.Calendar,
  fyi: Icon.Dot,
};

/**
 * Icon by kind; tasks, promises and important notes are colored by priority (red / yellow / grey),
 * replied and snoozed tasks stay grey.
 */
export function itemIcon(item: Item): Image.ImageLike {
  if (isClosable(item) && item.status !== "open") {
    return { source: item.status === "done" ? Icon.CheckCircle : Icon.XMarkCircle, tintColor: Color.Green };
  }
  if (isSnoozed(item)) return { source: Icon.Moon, tintColor: Color.SecondaryText };
  if (isReplied(item)) return { source: Icon.Reply, tintColor: Color.SecondaryText };
  if (item.kind === "invite") return { source: Icon.Calendar, tintColor: Color.Blue };
  const colored = item.kind === "action" || item.kind === "promise" || item.kind === "important";
  const tintColor = colored ? PRIORITY_COLOR[item.priority] : Color.SecondaryText;
  return { source: item.origin === "flag" ? Icon.Flag : KIND_ICON[item.kind], tintColor };
}
