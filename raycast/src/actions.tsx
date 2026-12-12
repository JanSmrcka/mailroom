import { Icon, LaunchProps, List, useNavigation } from "@raycast/api";
import { useCachedState } from "@raycast/utils";
import { useEffect, useRef, useState } from "react";
import {
  Grouping,
  Launch,
  State,
  ago,
  byThread,
  groupingChoice,
  hasRow,
  hasStarted,
  loadMeeting,
  meetingTarget,
  problemsOf,
  selectTarget,
  splitReplied,
  threads,
  withStale,
} from "./lib";
import { useMail } from "./mail";
import { MeetingRow, PrepView } from "./meetings";
import { Details } from "./panel";
import { ItemRow, ProblemRow, SuggestionRow, WaitingRow } from "./rows";

/**
 * The row a notification asked for. It is a row of the list by type, so this launch shows that
 * list (the stored choice stays). The row is handed to the list once, when it is there, and dropped
 * as soon as the list selected it (or after a moment), so the selection stays the user's. A row
 * that is not in the loaded state is no target: the list opens as usual.
 */
function useSelect(launch: Launch | undefined, state: State | undefined, isLoading: boolean) {
  const [target, setTarget] = useState(() => selectTarget(launch));
  const [byType, setByType] = useState(!!target);
  const found = !!target && hasRow(state, target);
  const missing = !!target && !found && !!state && !isLoading;
  useEffect(() => {
    if (missing) {
      setTarget(undefined);
      setByType(false);
    }
    if (!found) return;
    const timer = setTimeout(() => setTarget(undefined), 2000);
    return () => clearTimeout(timer);
  }, [found, missing]);
  return {
    byType,
    /** The user chose a grouping: theirs counts from now on. */
    release: () => setByType(false),
    list: {
      selectedItemId: found ? target : undefined,
      onSelectionChange: (id: string | null) => {
        if (found && id === target) setTarget(undefined);
      },
    },
  };
}

/**
 * A notification about a meeting: its preparation goes on top of the list – unless the meeting
 * has started (or is unknown) by now; then the list itself is the answer. The engine refuses a
 * started meeting too; `start` is checked for an answer that is older than that.
 */
function usePrep(launch: Launch | undefined, onChange: () => void) {
  const { push } = useNavigation();
  const latest = useRef(onChange);
  latest.current = onChange;
  const asked = useRef(false);
  useEffect(() => {
    const key = meetingTarget(launch);
    if (!key || asked.current) return;
    asked.current = true;
    loadMeeting(key).then(
      (prep) => {
        if (hasStarted(prep)) return;
        push(<PrepView meetingKey={key} initial={prep} onChange={() => latest.current()} />);
      },
      () => undefined,
    );
  }, []);
}

export default function Command(props: LaunchProps<{ launchContext: Launch }>) {
  const mail = useMail();
  const { data } = mail;
  const [stored, setStored] = useCachedState<Grouping>("grouping", "type");
  const [shown, setShown] = useCachedState("details", false);
  const select = useSelect(props.launchContext, data, mail.isLoading);
  usePrep(props.launchContext, mail.revalidate);
  const grouping = select.byType ? "type" : stored;
  const shownAt = useRef(Date.now());
  const group = (value: string) => {
    const choice = groupingChoice(value, grouping, select.byType, Date.now() - shownAt.current);
    if (!choice) return;
    select.release();
    setStored(choice);
  };

  const problems = problemsOf(data?.health, mail.error);
  const { todo, replied } = splitReplied(data?.actions ?? []);
  const meetings = (data?.meetings ?? []).filter((m) => m.actions.length || m.waiting.length);
  const items = (list: typeof todo | undefined, showThread = true) =>
    list?.map((i) => <ItemRow key={i.id} item={i} mail={mail} showThread={showThread} />);
  // the tasks of one thread next to each other, the thread named once
  const clustered = (list: typeof todo | undefined) =>
    byThread(list ?? []).map(({ item, first }) => <ItemRow key={item.id} item={item} mail={mail} showThread={first} />);

  return (
    <Details.Provider value={{ shown, toggle: () => setShown(!shown) }}>
      <List
        isLoading={mail.isLoading}
        isShowingDetail={shown}
        searchBarPlaceholder={`Mailroom · checked ${ago(data?.health.last_run ?? null)}`}
        searchBarAccessory={
          <List.Dropdown tooltip="Group by" value={grouping} onChange={group}>
            <List.Dropdown.Item title="By Type" value="type" icon={Icon.List} />
            <List.Dropdown.Item title="By Conversation" value="conversation" icon={Icon.Bubble} />
          </List.Dropdown>
        }
        {...select.list}
      >
        <List.Section title="Problems">
          {problems.map((p) => (
            <ProblemRow key={p} problem={p} mail={mail} />
          ))}
        </List.Section>
        <List.Section title="Suggestions" subtitle="rules offered because you keep saying Not a Task">
          {data?.suggestions?.map((s) => (
            <SuggestionRow key={s.key} suggestion={s} mail={mail} />
          ))}
        </List.Section>
        {grouping === "conversation" ? (
          // only the open actions of the main state say which of them are stale
          threads(withStale(data?.recent ?? [], data?.actions)).map((t) => (
            <List.Section key={t.key} title={t.title} subtitle={t.state ?? undefined}>
              {items(t.items, false)}
            </List.Section>
          ))
        ) : (
          <>
            <List.Section title="Action required">{clustered(todo)}</List.Section>
            <List.Section title="Replied – done?" subtitle="you answered in the thread; still open until you say so">
              {clustered(replied)}
            </List.Section>
            <List.Section title="I promised" subtitle="in mail you sent; open until you say so">
              {clustered(data?.promises)}
            </List.Section>
            <List.Section title="Invitations awaiting your response">{items(data?.invites)}</List.Section>
            <List.Section title="Waiting for reply">
              {data?.waiting.map((w) => (
                <WaitingRow key={`w${w.id}`} waiting={w} mail={mail} />
              ))}
            </List.Section>
            <List.Section title="Before your meetings">
              {meetings.map((m) => (
                <MeetingRow key={m.key} meeting={m} mail={mail} />
              ))}
            </List.Section>
            <List.Section title="Upcoming">{items(data?.upcoming)}</List.Section>
            <List.Section title="Important · last 2 days">{items(data?.important)}</List.Section>
            <List.Section title="Snoozed" subtitle="they come back by themselves; ↵ wakes one now">
              {items(data?.snoozed)}
            </List.Section>
            <List.Section title="Recently closed">{items(data?.done)}</List.Section>
          </>
        )}
      </List>
    </Details.Provider>
  );
}
