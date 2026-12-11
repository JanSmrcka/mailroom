import { Icon, List } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { Item, loadPerson, personName, withStale } from "./lib";
import { Mail, shownInView, useMail } from "./mail";
import { MeetingRow } from "./meetings";
import { ItemRow, ProblemRow, ThreadRow, WaitingRow } from "./rows";

/**
 * Everything the reader has with one person (`who` = people id or address). Loads its own state,
 * so what is done here shows at once; `onChange` reloads the view underneath.
 */
export function PersonView(props: { who: number | string; name?: string | null; onChange?: () => void }) {
  const { data, isLoading, error, revalidate } = useCachedPromise(loadPerson, [String(props.who)], {
    onError: shownInView,
  });
  const base = useMail(() => {
    revalidate();
    props.onChange?.();
  });
  const mail: Mail = { ...base, person: data?.person };
  const state = base.data;
  const name = data ? personName(data.person) : props.name?.trim() || String(props.who);
  // the main state knows more about the same rows: which reply is late, which task is stale, what
  // is open before a meeting
  const waiting = (data?.waiting ?? []).map((w) => state?.waiting.find((x) => x.id === w.id) ?? w);
  const meetings = (data?.meetings ?? []).map(
    (m) => state?.meetings.find((x) => x.key === m.key) ?? { ...m, actions: [], waiting: [] },
  );
  const items = (list: Item[] | undefined) =>
    list?.map((i) => <ItemRow key={i.id} item={i} mail={mail} showThread />);

  return (
    <List
      isLoading={isLoading || base.isLoading}
      navigationTitle={name}
      searchBarPlaceholder={`Everything with ${name}`}
    >
      {data && <List.EmptyView icon={Icon.Person} title={`Nothing recent with ${name}`} />}
      {error && (
        <List.Section title="Problems">
          <ProblemRow problem={error.message} mail={mail} />
        </List.Section>
      )}
      <List.Section title="Open tasks">{items(data && withStale(data.actions, state?.actions))}</List.Section>
      <List.Section title="Waiting for reply">
        {waiting.map((w) => (
          <WaitingRow key={`w${w.id}`} waiting={w} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="Meetings">
        {meetings.map((m) => (
          <MeetingRow key={m.key} meeting={m} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="Threads">
        {data?.threads.map((t) => (
          <ThreadRow key={t.conversation ?? t.title} thread={t} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="Recent">{items(data?.recent)}</List.Section>
    </List>
  );
}
