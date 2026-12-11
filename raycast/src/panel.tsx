import {
  Action,
  ActionPanel,
  Clipboard,
  Icon,
  LaunchType,
  List,
  Toast,
  launchCommand,
  open,
  showToast,
  useNavigation,
} from "@raycast/api";
import { ReactElement, createContext, useContext } from "react";
import { KEYS, KeyName, SHARED_KEYS } from "./keys";
import { noteUrl } from "./lib";
import { Mail } from "./mail";
import { COPY_TITLE, panelOrder } from "./plan";

// One set of actions and shortcuts for every row – the table of keys is in keys.ts, what each kind
// of row offers in plan.ts; here is how a row shows it: ↵ = the first entry, ⌘↵ = Show Actions…

/** One thing that can be done with a row: it runs a job, opens a link, shows a view, or offers choices. */
export type Entry = {
  title: string;
  icon: Icon;
  /** Its shortcut – one of the fixed keys, so it means the same on every row. */
  key?: KeyName;
  hint?: string;
  job?: () => unknown;
  url?: string;
  view?: ReactElement;
  /** Asks "which one?": a submenu in the panel, a section of its own in the ⌘↵ list. */
  choices?: Entry[];
  /** The job asks first and leaves the list itself. */
  asks?: boolean;
};

/** ↵ on a row nothing else can be done with: harmless, and it says what it did. */
export const copyEntry = (title: string): Entry => ({
  title: COPY_TITLE.title,
  icon: Icon.Clipboard,
  job: async () => {
    await Clipboard.copy(title);
    await showToast({ style: Toast.Style.Success, title: "Title copied" });
  },
});

export const showStatus = () =>
  launchCommand({ name: "status", type: LaunchType.UserInitiated }).catch((e) =>
    showToast({ style: Toast.Style.Failure, title: "Could not open Status", message: (e as Error).message }),
  );

/**
 * Is the detail pane shown (the whole task, its sentence of the mail, a piece of the mail)? Only
 * a list that offers the pane sets `toggle`; elsewhere rows stay as they are.
 */
export const Details = createContext<{ shown: boolean; toggle?: () => void }>({ shown: false });

/** Actions every row ends with. */
export function SharedActions({ mail }: { mail: Mail }) {
  const details = useContext(Details);
  return (
    <ActionPanel.Section title="Mailroom">
      {details.toggle && (
        <Action
          title={details.shown ? "Hide Details" : "Show Details"}
          icon={Icon.Sidebar}
          shortcut={SHARED_KEYS.detail}
          onAction={details.toggle}
        />
      )}
      {mail.data?.note && (
        <Action.OpenInBrowser title="Open Note in Obsidian" icon={Icon.Document} url={noteUrl(mail.data.note)} />
      )}
      <Action
        title="Check Mail Now"
        icon={Icon.ArrowClockwise}
        shortcut={SHARED_KEYS.check}
        onAction={mail.checkNow}
      />
      <Action title="Show Status" icon={Icon.Gear} shortcut={SHARED_KEYS.status} onAction={showStatus} />
    </ActionPanel.Section>
  );
}

function EntryAction({ entry }: { entry: Entry }) {
  const common = { title: entry.title, icon: entry.icon, shortcut: entry.key && KEYS[entry.key] };
  if (entry.choices) {
    return (
      <ActionPanel.Submenu {...common}>
        {entry.choices.map((choice) => (
          <EntryAction key={choice.title} entry={choice} />
        ))}
      </ActionPanel.Submenu>
    );
  }
  if (entry.view) return <Action.Push {...common} target={entry.view} />;
  if (entry.url) return <Action.OpenInBrowser {...common} url={entry.url} />;
  return <Action {...common} onAction={() => entry.job?.()} />;
}

export type Section = { title: string; subtitle?: string; entries: Entry[] };

/** For the list: an entry with choices becomes a section of them, right after its own section. */
const unfolded = (sections: Section[]): Section[] =>
  sections.flatMap((s) => [
    { ...s, entries: s.entries.filter((e) => !e.choices) },
    ...s.entries.flatMap((e) =>
      e.choices ? [{ title: e.title.replace(/…$/, ""), subtitle: e.hint, entries: e.choices }] : [],
    ),
  ]);

/** ⌘↵ on a row: everything that can be done with it, as a plain list. */
export function ActionList({ title, sections, note }: { title: string; sections: Section[]; note?: string | null }) {
  const { pop, push } = useNavigation();
  const choose = async (entry: Entry) => {
    if (entry.view) return push(entry.view);
    if (!entry.asks) pop();
    if (entry.url) await open(entry.url);
    await entry.job?.();
  };
  return (
    <List navigationTitle={title} searchBarPlaceholder="Choose an action…">
      {unfolded(sections)
        .filter((s) => s.entries.length)
        .map((s) => (
          <List.Section key={s.title} title={s.title} subtitle={s.subtitle}>
            {s.entries.map((entry) => (
              <List.Item
                key={entry.title}
                icon={entry.icon}
                title={entry.title}
                subtitle={entry.hint}
                actions={
                  <ActionPanel>
                    <Action title={entry.title} icon={entry.icon} onAction={() => choose(entry)} />
                  </ActionPanel>
                }
              />
            ))}
          </List.Section>
        ))}
      {note && (
        <List.Section title="Where the thread stands">
          <List.Item icon={Icon.Bubble} title={{ value: note, tooltip: note }} />
        </List.Section>
      )}
    </List>
  );
}

/**
 * The action panel of every row: ↵ = first entry, ⌘↵ = Show Actions… (the list of all), then the
 * rest with their keys. `list` replaces the plain list built from the entries. A row nothing can be
 * done with (no entries) copies its title, so ↵ and ⌘↵ never reach the shared actions.
 */
export function RowActions(props: { title: string; entries: Entry[]; list?: ReactElement; mail: Mail }) {
  const { first, rest } = panelOrder(props.entries, copyEntry(props.title));
  const list = props.list ?? (
    <ActionList title={props.title} sections={[{ title: props.title, entries: [first, ...rest] }]} />
  );
  return (
    <ActionPanel>
      <ActionPanel.Section>
        <EntryAction entry={first} />
        <Action.Push title="Show Actions…" icon={Icon.List} target={list} />
        {rest.map((entry) => (
          <EntryAction key={entry.title} entry={entry} />
        ))}
      </ActionPanel.Section>
      <SharedActions mail={props.mail} />
    </ActionPanel>
  );
}
