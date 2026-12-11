import { Clipboard, Color, Icon, List, useNavigation } from "@raycast/api";
import { useContext } from "react";
import { itemEntries, ruleEntries, suggestionEntries, threadEntries, waitingEntries } from "./entries";
import {
  Item,
  PersonThread,
  Suggestion,
  Waiting,
  ago,
  days,
  hasMessage,
  isPromise,
  isReplied,
  isSnoozed,
  isStale,
  itemIcon,
  itemMarkdown,
  mdText,
  itemRowId,
  keywords,
  noAnswer,
  noteUrl,
  oneLine,
  overdue,
  snoozedUntil,
  suggestionNote,
  suggestionTitle,
  waitingRowId,
} from "./lib";
import { Mail } from "./mail";
import { ActionList, Details, RowActions, showStatus } from "./panel";

/** A detail pane of plain text (every part made inert with mdText), for rows that are not items. */
export function textDetail(...lines: (string | null | undefined)[]) {
  return <List.Item.Detail markdown={lines.flatMap((l) => (l ? [mdText(l)] : [])).join("\n\n")} />;
}

/** A problem reported by health or a failed load; ↵ opens Status, where it can be fixed. */
export function ProblemRow({ problem, mail }: { problem: string; mail: Mail }) {
  return (
    <List.Item
      icon={{ source: Icon.Warning, tintColor: Color.Orange }}
      title={{ value: oneLine(problem), tooltip: problem }}
      detail={textDetail(problem)}
      actions={
        <RowActions
          title={oneLine(problem)}
          entries={[
            { title: "Open Status", icon: Icon.Gear, job: showStatus },
            { title: "Copy Message", icon: Icon.Clipboard, job: () => Clipboard.copy(problem) },
          ]}
          mail={mail}
        />
      }
    />
  );
}

function SuggestionActions({ suggestion: s, mail }: { suggestion: Suggestion; mail: Mail }) {
  const { pop } = useNavigation();
  const title = suggestionTitle(s);
  return (
    <ActionList
      title={title}
      sections={[{ title, subtitle: suggestionNote(s), entries: suggestionEntries(s, mail, pop) }]}
    />
  );
}

/** A rule the engine proposes after repeated "Not a Task"; ↵ makes it, ⌘D declines it for good. */
export function SuggestionRow({ suggestion: s, mail }: { suggestion: Suggestion; mail: Mail }) {
  const title = suggestionTitle(s);
  return (
    <List.Item
      icon={{ source: s.rule === "fyi" ? Icon.ArrowDown : Icon.SpeakerOff, tintColor: Color.Blue }}
      title={{ value: title, tooltip: s.address ?? s.label }}
      subtitle={suggestionNote(s)}
      detail={textDetail(title, s.address, suggestionNote(s))}
      keywords={keywords(s.label, s.address)}
      actions={
        <RowActions
          title={title}
          entries={suggestionEntries(s, mail)}
          list={<SuggestionActions suggestion={s} mail={mail} />}
          mail={mail}
        />
      }
    />
  );
}

function ItemActions({ item, mail }: { item: Item; mail: Mail }) {
  const { pop } = useNavigation();
  const note = mail.data?.note;
  return (
    <ActionList
      title={item.text}
      note={item.thread_state}
      sections={[
        {
          title: item.text,
          subtitle: item.thread,
          entries: [
            ...itemEntries(item, mail, pop),
            ...(note ? [{ title: "Open Note in Obsidian", icon: Icon.Document, url: noteUrl(note) }] : []),
          ],
        },
        { title: "From now on", entries: ruleEntries(item, mail, pop) },
      ]}
    />
  );
}

const CLOSED_BY = { reply: "replied", unflag: "unflagged", expired: "past", cancelled: "cancelled" };

function accessories(item: Item): List.Item.Accessory[] {
  return [
    ...(isSnoozed(item)
      ? [
          {
            tag: { value: snoozedUntil(item.snoozed_until!), color: Color.Purple },
            tooltip: "Snoozed – ↵ wakes it now",
          },
        ]
      : []),
    ...(isReplied(item)
      ? [{ tag: { value: "replied", color: Color.Blue }, tooltip: `You replied ${ago(item.replied_at)} – is it done?` }]
      : []),
    ...(isStale(item)
      ? [
          {
            tag: { value: "still relevant?", color: Color.Yellow },
            tooltip: "Open for a long time without change – ⌘S keeps it, ↵ or ⌘D closes it",
          },
        ]
      : []),
    ...(isPromise(item)
      ? [{ tag: { value: "promised", color: Color.Magenta }, tooltip: "You promised it in a mail you sent" }]
      : []),
    ...(item.closed_by && item.closed_by !== "user"
      ? [{ tag: { value: CLOSED_BY[item.closed_by], color: Color.Green } }]
      : []),
    ...(item.priority === "high" ? [{ tag: { value: "high", color: Color.Red } }] : []),
    ...(item.due
      ? [
          {
            tag: { value: item.due, color: overdue(item) ? Color.Red : Color.Orange },
            tooltip: "Has a date – ⇧⌘C adds it to Calendar",
          },
        ]
      : []),
    ...(item.sender ? [{ text: item.sender, tooltip: item.address }] : []),
  ];
}

/** The pane beside the list: the whole item in words, what is known about it as labels. */
function ItemDetail({ item }: { item: Item }) {
  const tags = accessories(item).flatMap((a) =>
    "tag" in a && a.tag && typeof a.tag === "object" && !(a.tag instanceof Date) ? [a.tag] : [],
  );
  const Label = List.Item.Detail.Metadata.Label;
  return (
    <List.Item.Detail
      markdown={itemMarkdown(item)}
      metadata={
        <List.Item.Detail.Metadata>
          {item.sender && <Label title="From" text={item.sender} />}
          {item.address && !item.sent && <Label title="Address" text={item.address} />}
          {hasMessage(item) && <Label title="Thread" text={item.thread} />}
          {item.received && <Label title="Received" text={ago(item.received)} />}
          {!!tags.length && (
            <List.Item.Detail.Metadata.TagList title="Status">
              {tags.map((t) => (
                <List.Item.Detail.Metadata.TagList.Item key={String(t.value)} text={String(t.value)} color={t.color} />
              ))}
            </List.Item.Detail.Metadata.TagList>
          )}
        </List.Item.Detail.Metadata>
      }
    />
  );
}

/** `showThread` = name the thread under the task (the first row of a thread, not the rest). */
export function ItemRow({ item, mail, showThread }: { item: Item; mail: Mail; showThread: boolean }) {
  const invite = item.kind === "invite";
  const details = useContext(Details).shown;
  return (
    <List.Item
      id={itemRowId(item.id)}
      icon={itemIcon(item)}
      title={{ value: invite ? `Respond: ${item.text}` : item.text, tooltip: item.text }}
      subtitle={!details && showThread && !invite && hasMessage(item) ? item.thread : undefined}
      keywords={keywords(item.sender, item.address, item.thread, item.quote)}
      accessories={details ? undefined : accessories(item)}
      detail={details ? <ItemDetail item={item} /> : undefined}
      actions={
        <RowActions
          title={item.text}
          entries={itemEntries(item, mail)}
          list={<ItemActions item={item} mail={mail} />}
          mail={mail}
        />
      }
    />
  );
}

export function WaitingRow({ waiting: w, mail }: { waiting: Waiting; mail: Mail }) {
  const age = `${days(w.sent_at)} d`;
  const details = useContext(Details).shown;
  return (
    <List.Item
      id={waitingRowId(w.id)}
      icon={{ source: Icon.Hourglass, tintColor: w.late ? Color.Orange : Color.SecondaryText }}
      title={{ value: w.question, tooltip: w.question }}
      subtitle={details ? undefined : (w.subject ?? undefined)}
      detail={textDetail(
        w.question,
        `Asked ${w.recipient} ${age} ago${w.late ? " – late" : ""}`,
        w.subject,
        noAnswer(w) ? `They wrote back ${ago(w.replied_at ?? null)} without answering` : null,
      )}
      keywords={keywords(w.recipient, w.subject)}
      accessories={
        details
          ? undefined
          : [
              w.late
                ? {
                    tag: { value: `late · ${age}`, color: Color.Orange },
                    tooltip: "No reply for longer than your limit",
                  }
                : { tag: age },
              ...(noAnswer(w)
                ? [
                    {
                      tag: { value: "replied · no answer?", color: Color.Blue },
                      tooltip: `${w.recipient} wrote back ${ago(w.replied_at ?? null)} without answering – you still wait`,
                    },
                  ]
                : []),
              { text: w.recipient },
            ]
      }
      actions={
        <RowActions
          title={w.question}
          entries={waitingEntries(w, mail)}
          list={
            <ActionList
              title={w.question}
              sections={[{ title: w.question, subtitle: w.recipient, entries: waitingEntries(w, mail) }]}
            />
          }
          mail={mail}
        />
      }
    />
  );
}

/** A thread shared with a person or with the attendees of a meeting. */
export function ThreadRow({ thread: t, mail }: { thread: PersonThread; mail: Mail }) {
  return (
    <List.Item
      icon={Icon.Bubble}
      title={{ value: t.title, tooltip: t.state ?? t.title }}
      subtitle={t.state ? { value: t.state, tooltip: t.state } : undefined}
      keywords={keywords(t.title)}
      accessories={[{ text: `${t.messages} message${t.messages === 1 ? "" : "s"} · last ${ago(t.last)}` }]}
      actions={<RowActions title={t.title} entries={threadEntries(t)} mail={mail} />}
    />
  );
}
