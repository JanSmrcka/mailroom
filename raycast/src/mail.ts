import { Toast, showToast } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { SHARED_KEYS } from "./keys";
import { Person, State, checkMailAndWait, load, refreshMenu } from "./lib";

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
    const state = await checkMailAndWait();
    const error = state?.health.last_error;
    if (!state) {
      const message = "The agent may still be running – see Mailroom Status";
      await showToast({ style: Toast.Style.Failure, title: "No result after 5 minutes", message });
    } else if (error) {
      await showToast({ style: Toast.Style.Failure, title: "Mail check failed", message: error });
    } else {
      toast.style = Toast.Style.Success;
      toast.title = "Mail checked";
    }
  } catch (e) {
    await showToast({ style: Toast.Style.Failure, title: "Could not check mail", message: (e as Error).message });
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
      await showToast({ style: Toast.Style.Failure, title: "Failed", message: (e as Error).message });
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
