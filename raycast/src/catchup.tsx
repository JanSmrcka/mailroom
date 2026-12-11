import { Action, ActionPanel, Detail, Icon, Toast, showToast } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { useState } from "react";
import { KEYS } from "./keys";
import { ago, catchUp, mdPlain, mdText } from "./lib";
import { shownInView } from "./mail";

/** The whole thread summarised on demand; `id` is an item, or a waiting row when `waiting` is set. */
export function CatchUp(props: { id: number; thread: string; link?: string | null; waiting?: boolean }) {
  const waiting = Boolean(props.waiting);
  const { data, isLoading, error, mutate } = useCachedPromise(
    (id: number, w: boolean) => catchUp(id, false, w),
    [props.id, waiting],
    { onError: shownInView },
  );
  const [refreshing, setRefreshing] = useState(false);

  // The agent writes a new summary (about 15 s); the reload that follows the mutation shows it.
  const refresh = async () => {
    if (refreshing) return;
    setRefreshing(true);
    const toast = await showToast({ style: Toast.Style.Animated, title: "Reading the whole thread again…" });
    try {
      await mutate(catchUp(props.id, true, waiting));
      toast.style = Toast.Style.Success;
      toast.title = "Summary refreshed";
    } catch (e) {
      toast.style = Toast.Style.Failure;
      toast.title = "Could not refresh the summary";
      toast.message = (e as Error).message;
    } finally {
      setRefreshing(false);
    }
  };

  // a failure does not hide the summary we already have
  const failed = error ? `**Could not summarise the thread**\n\n${mdText(error.message)}\n\n` : "";
  const body = data?.brief ?? (error ? "" : "Reading the whole thread… this takes about 15 seconds.");
  const footer = data ? `\n\n---\n*${refreshing ? "Refreshing… " : ""}Summarised ${ago(data.at)}.*` : "";
  return (
    <Detail
      isLoading={isLoading || refreshing}
      navigationTitle={props.thread}
      markdown={`# ${mdText(data?.title ?? props.thread)}\n\n${failed}${body}${footer}`}
      actions={
        <ActionPanel>
          <Action title="Refresh Summary" icon={Icon.ArrowClockwise} onAction={refresh} />
          {data && <Action.CopyToClipboard title="Copy Summary" content={mdPlain(data.brief)} />}
          {props.link && (
            <Action.OpenInBrowser
              title="Open in Mail"
              icon={Icon.Envelope}
              shortcut={KEYS.mail}
              url={props.link}
            />
          )}
        </ActionPanel>
      }
    />
  );
}
