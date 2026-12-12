import { Color, Icon, List } from "@raycast/api";
import { useContext } from "react";
import { useCachedPromise } from "@raycast/utils";
import { attendeeEntries, meetingEntries } from "./entries";
import { Attendee, Meeting, MeetingPrep, keywords, loadMeeting, until, withStale } from "./lib";
import { Mail, shownInView, useMail } from "./mail";
import { Details, RowActions } from "./panel";
import { ItemRow, ProblemRow, ThreadRow, WaitingRow, textDetail } from "./rows";

/** Someone who comes to the meeting; ↵ shows everything with them – or copies the name of someone unknown. */
function AttendeeRow({ attendee: a, mail }: { attendee: Attendee; mail: Mail }) {
  const name = a.name.trim() || a.email;
  return (
    <List.Item
      icon={{ source: Icon.Person, tintColor: a.person != null ? Color.Blue : Color.SecondaryText }}
      title={name}
      subtitle={name === a.email ? undefined : a.email}
      keywords={keywords(a.name, a.email)}
      accessories={
        a.person != null ? [] : [{ text: "no mail with them", tooltip: "Not among the people you write with" }]
      }
      actions={<RowActions title={name} entries={attendeeEntries(a, name, mail)} mail={mail} />}
    />
  );
}

const NOTHING_OPEN = "Nothing open with these people";

/**
 * Preparation for a meeting: who comes, what is open with them, and the threads you share. Loads
 * its own state, so a row leaves as soon as it is closed here; `onChange` reloads the view
 * underneath. `initial` is the preparation when the caller has already loaded it.
 */
export function PrepView(props: { meetingKey: string; title?: string; initial?: MeetingPrep; onChange?: () => void }) {
  const { data, isLoading, error, revalidate } = useCachedPromise(loadMeeting, [props.meetingKey], {
    initialData: props.initial,
    onError: shownInView,
  });
  const mail = useMail(() => {
    revalidate();
    props.onChange?.();
  });
  const state = mail.data;
  const title = data?.title ?? props.title ?? "Meeting";
  // the main state knows more about the same rows: which task is stale, which reply is late
  const actions = withStale(data?.actions ?? [], state?.actions);
  const waiting = (data?.waiting ?? []).map((w) => state?.waiting.find((x) => x.id === w.id) ?? w);
  const nothingOpen = !!data && !actions.length && !waiting.length;

  return (
    <List
      isLoading={isLoading || mail.isLoading}
      navigationTitle={title}
      searchBarPlaceholder={data ? `${title} · ${until(data.start)}` : title}
    >
      {error && (
        <List.Section title="Problems">
          <ProblemRow problem={error.message} mail={mail} />
        </List.Section>
      )}
      <List.Section title="People">
        {data?.attendees.map((a) => (
          <AttendeeRow key={a.email || a.name} attendee={a} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="Open tasks">
        {nothingOpen && (
          <List.Item
            icon={{ source: Icon.CheckCircle, tintColor: Color.Green }}
            title={NOTHING_OPEN}
            actions={<RowActions title={NOTHING_OPEN} entries={[]} mail={mail} />}
          />
        )}
        {actions.map((a) => (
          <ItemRow key={a.id} item={a} mail={mail} showThread />
        ))}
      </List.Section>
      <List.Section title="Waiting for reply">
        {waiting.map((w) => (
          <WaitingRow key={`w${w.id}`} waiting={w} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="Threads">
        {data?.threads.map((t) => (
          <ThreadRow key={t.conversation ?? t.title} thread={t} mail={mail} />
        ))}
      </List.Section>
    </List>
  );
}

/** A meeting with the people in it; ↵ shows the preparation for it – until it starts. */
export function MeetingRow({ meeting: m, mail }: { meeting: Meeting; mail: Mail }) {
  const details = useContext(Details).shown;
  const open = [
    m.actions.length ? `${m.actions.length} open` : "",
    m.waiting.length ? `waiting on ${m.waiting.length}` : "",
  ];
  return (
    <List.Item
      icon={{ source: Icon.TwoPeople, tintColor: Color.Blue }}
      title={{ value: m.title, tooltip: m.attendees.join(", ") }}
      subtitle={details ? undefined : until(m.start)}
      keywords={keywords(m.title, ...m.attendees)}
      detail={textDetail(m.title, until(m.start), m.attendees.join(", "), open.filter(Boolean).join(" · "))}
      accessories={details ? undefined : open.filter(Boolean).map((tag) => ({ tag }))}
      actions={<RowActions title={m.title} entries={meetingEntries(m, mail)} mail={mail} />}
    />
  );
}
