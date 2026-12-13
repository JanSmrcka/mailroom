import { Toast, showToast } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { SHARED_KEYS } from "./keys";
import { Person, State, checkMailAndWait, checkOutcome, errorText, load, refreshMenu } from "./lib";

/**
 * A failure in a view, as a toast: `title` and what went wrong. `toast` = the one that showed the
 * progress; it turns into the failure instead of a second toast. (The menu bar reports with a HUD.)
 */
export async function reportFailure(title: string, e: unknown, toast?: Toast): Promise<void> {
  if (!toast) {
    await showToast({ style: Toast.Style.Failure, title, message: errorText(e) });
    return;
  }
  toast.style = Toast.Style.Failure;
  toast.title = title;
  toast.message = errorText(e);
}

export type Undo = { title: string; job: () => Promise<unknown> };
/**
 * Runs a change of state, reloads, and reports: `title` on success (with Undo when given),
 * the engine's message on failure.
 */
export type Run = (title: string, job: () => Promise<unknown>, undo?: Undo) => Promise<void>;

export type Mail = {
  data: State | undefined;
  isLoading: boolean;
  error: Error | undefined;
  run: Run;
  checkNow: () => Promise<void>;
  /** Reloads this view and, through `onChange`, the views underneath. */
  revalidate: () => void;
  /** Set in a person's view: its rows do not offer to show that person again. */
  person?: Person;
};

/**
 * `onError` for what a view loads besides the main state. The view shows the failure itself (a
 * Problem row, the text of a summary); the library's own "Failed to fetch latest data" toast would
 * take the place of the toast that offers Undo.
 */
export const shownInView = () => undefined;

let checking = false;

/**
 * "Check mail now" for a view: the toast spins until the agent finishes its run (or about
 * 5 minutes pass), then `refresh` reloads the caller's data.
 */
export async function checkMail(refresh: () => void): Promise<void> {
  if (checking) return;
  checking = true;
  const toast = await showToast({ style: Toast.Style.Animated, title: "Checking mail…" });
  try {
    const outcome = checkOutcome(await checkMailAndWait());
    if (outcome.ok) {
      toast.style = Toast.Style.Success;
      toast.title = outcome.title;
    } else {
      toast.style = Toast.Style.Failure;
      toast.title = outcome.title;
      toast.message = outcome.message ?? undefined;
    }
  } catch (e) {
    await reportFailure("Could not check mail", e, toast);
  } finally {
    checking = false;
    refresh();
    void refreshMenu();
  }
}

/**
 * The engine state for a list view. Every view loads its own copy, so a pushed view stays
 * current after its actions; `onChange` tells the view underneath to reload too.
 */
export function useMail(onChange?: () => void): Mail {
  const { data, isLoading, error, mutate, revalidate } = useCachedPromise(load);

  const run: Run = async (title, job, undo) => {
    try {
      await mutate(job());
    } catch (e) {
      await reportFailure("Failed", e);
      return;
    }
    onChange?.();
    void refreshMenu();
    await showToast({
      style: Toast.Style.Success,
      title,
      primaryAction: undo && {
        title: "Undo",
        shortcut: SHARED_KEYS.undo,
        onAction: () => run(undo.title, undo.job),
      },
    });
  };

  const reload = () => {
    revalidate();
    onChange?.();
  };

  return { data, isLoading, error, run, checkNow: () => checkMail(reload), revalidate: reload };
}
