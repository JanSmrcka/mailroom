import { Clipboard, Toast, closeMainWindow, open, showHUD, showToast } from "@raycast/api";
import { runAppleScript } from "@raycast/utils";
import { DraftResult, draftHud, oneLine, replyScript, requestDraft, short } from "./lib";

type Kind = "draft" | "followup";

// One draft at a time: two would fight over the clipboard and over Mail's frontmost window.
let busy = false;

/**
 * Asks the local model for the text, opens a real reply window in Mail (keeps the thread and the
 * quoted original) and pastes the text at the cursor. Nothing is sent.
 * Throws only while nothing is on the clipboard yet; from then on the result says how far it got.
 */
async function draftInMail(kind: Kind, id: number): Promise<DraftResult> {
  const draft = await requestDraft(kind, id);
  if (!draft.text?.trim()) throw new Error("The model returned an empty draft");
  await Clipboard.copy(draft.text);
  const at = (stage: DraftResult["stage"], problem: string | null = null): DraftResult => ({
    stage,
    caution: draft.caution ?? null,
    problem,
  });
  await closeMainWindow().catch(() => undefined); // the draft is copied; a window that stays is no failure
  try {
    await runAppleScript(replyScript(draft), { timeout: 30000 });
  } catch (e) {
    const problem = (e as Error).message;
    if (!draft.link) return at("clipboard", problem);
    // no reply window: at least land on the mail, the draft is one ⌘V away
    return open(draft.link).then(
      () => at("mail", problem),
      () => at("clipboard", problem),
    );
  }
  try {
    await Clipboard.paste(draft.text);
  } catch (e) {
    return at("reply", (e as Error).message);
  }
  return at("pasted");
}

/**
 * Drafts and tells the user how it went. `inWindow`: a Raycast window is open, so progress and an
 * early failure are toasts. Once the window is closed only a HUD can be seen.
 */
export async function draft(kind: Kind, id: number, inWindow: boolean): Promise<void> {
  const say = (title: string, style = Toast.Style.Animated, message?: string) =>
    inWindow
      ? showToast({ style, title, message }).then(() => undefined)
      : showHUD(message ? `${title}: ${short(oneLine(message), 140)}` : title);
  if (busy) return say("Still drafting – one draft at a time");
  busy = true;
  try {
    await say("Drafting with the local model…");
    let result: DraftResult;
    try {
      result = await draftInMail(kind, id);
    } catch (e) {
      // nothing reached the clipboard
      return await say("Drafting failed", Toast.Style.Failure, (e as Error).message);
    }
    await showHUD(draftHud(result));
  } finally {
    busy = false;
  }
}
