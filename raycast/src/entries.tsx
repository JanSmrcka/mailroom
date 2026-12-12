import { Icon } from "@raycast/api";
import { CatchUp } from "./catchup";
import { draft } from "./draft";
import {
  Attendee,
  Item,
  Meeting,
  PersonThread,
  Suggestion,
  Waiting,
  personOf,
  ruleTarget,
  threadSiblings,
} from "./lib";
import { Mail } from "./mail";
import { PrepView } from "./meetings";
import { Entry, copyEntry } from "./panel";
import { PersonView } from "./person";
import {
  ItemAct,
  Step,
  SuggestionAct,
  ThreadAct,
  WaitingAct,
  attendeeSteps,
  itemSteps,
  meetingSteps,
  personStep,
  suggestionSteps,
  threadSteps,
  waitingSteps,
} from "./plan";
import { dueChoices, snoozeChoices } from "./schedule";
import {
  applyRule,
  calendar,
  confirmRule,
  declineRule,
  dismiss,
  makeTask,
  markAllDone,
  markDone,
  reopen,
  stillOpen,
  stopWaiting,
  wake,
} from "./tasks";

// What can be done with a row, as entries for its panel and its ⌘↵ list. Which entries a row has,
// their order, titles and keys says plan.ts; here each gets its icon and what it does.

/** How a step is done: everything of an entry the plan does not say. */
type How = Omit<Entry, "title" | "key" | "hint">;

const entries = <A extends string>(steps: Step<A>[], how: (act: A) => How): Entry[] =>
  steps.map(({ act, ...said }) => ({ ...said, ...how(act) }));

const personView = (who: number | string, name: string, mail: Mail): How => ({
  icon: Icon.Person,
  view: <PersonView who={who} name={name} onChange={mail.revalidate} />,
});

/** Everything the reader has with one person; `who` is a people id or an address. */
export const personEntry = (who: number | string, name: string, mail: Mail, hint?: string): Entry =>
  entries([personStep(name, hint)], () => personView(who, name, mail))[0];

/** `leave` closes the ⌘↵ list when a form opened from it is done. */
export function itemEntries(item: Item, mail: Mail, leave?: () => void): Entry[] {
  const { run } = mail;
  const address = personOf(item) ?? "";
  const siblings = threadSiblings(item, mail.data);
  const how = (act: ItemAct): How => {
    switch (act) {
      case "wake":
        return { icon: Icon.Sunrise, job: () => wake(run, item) };
      case "close":
        return { icon: Icon.CheckCircle, job: () => markDone(run, item) };
      case "closeAll":
        return { icon: Icon.CheckList, job: () => markAllDone(run, [item, ...siblings]) };
      case "reopen":
        return { icon: Icon.Undo, job: () => reopen(run, item) };
      case "mail":
        return { icon: Icon.Envelope, url: item.link ?? undefined };
      case "draft":
        return { icon: Icon.Pencil, job: () => draft("draft", item.id, true) };
      case "thread":
        return { icon: Icon.Book, view: <CatchUp id={item.id} thread={item.thread} link={item.link} /> };
      case "calendar":
        return { icon: Icon.Calendar, job: () => calendar(item) };
      case "keep":
        return { icon: Icon.Circle, job: () => stillOpen(run, item) };
      case "snooze":
        return { icon: Icon.Moon, choices: snoozeChoices(item, mail, leave) };
      case "due":
        return { icon: Icon.Calendar, choices: dueChoices(item, mail, leave) };
      case "task":
        return { icon: Icon.PlusCircle, job: () => makeTask(run, item) };
      case "dismiss":
        return { icon: Icon.XMarkCircle, job: () => dismiss(run, item) };
      case "person":
        return personView(address, item.sender ?? address, mail);
      case "copy":
        return copyEntry(item.text);
    }
  };
  return entries(itemSteps(item, mail.person?.address, siblings.length), how);
}

/** Rules made from an item: they change how its thread or sender is treated from now on. */
export function ruleEntries(item: Item, mail: Mail, done: () => void): Entry[] {
  const rule = (name: "mute" | "fyi" | "high") => async () => {
    if (!(await confirmRule(name, item))) return;
    done();
    await applyRule(mail.run, name, item);
  };
  return [
    ...(item.conversation
      ? [
          {
            title: "Mute This Thread",
            icon: Icon.SpeakerOff,
            hint: "its mail goes to FYI, no notifications",
            asks: true,
            job: rule("mute"),
          },
        ]
      : []),
    ...(item.address && !item.sent
      ? [
          {
            title: `Always FYI: ${item.sender}`,
            icon: Icon.ArrowDown,
            hint: item.address,
            asks: true,
            job: rule("fyi"),
          },
          {
            title: `Always Important: ${item.sender}`,
            icon: Icon.ArrowUp,
            hint: item.address,
            asks: true,
            job: rule("high"),
          },
        ]
      : []),
  ];
}

/** `leave` closes the ⌘↵ list once the rule is confirmed. */
export function suggestionEntries(s: Suggestion, mail: Mail, leave?: () => void): Entry[] {
  const target = ruleTarget(s);
  const accept = async () => {
    if (!(await confirmRule(s.rule, target))) return;
    leave?.();
    await applyRule(mail.run, s.rule, target);
  };
  const how = (act: SuggestionAct): How => {
    switch (act) {
      case "accept":
        return { icon: s.rule === "fyi" ? Icon.ArrowDown : Icon.SpeakerOff, asks: true, job: accept };
      case "decline":
        return { icon: Icon.XMarkCircle, job: () => declineRule(mail.run, s) };
      case "person":
        return personView(s.address ?? "", s.label, mail);
    }
  };
  return entries(suggestionSteps(s), how);
}

export function waitingEntries(w: Waiting, mail: Mail): Entry[] {
  const how = (act: WaitingAct): How => {
    switch (act) {
      case "mail":
        return { icon: Icon.Envelope, url: w.link ?? undefined };
      case "draft":
        return { icon: Icon.Pencil, job: () => draft("followup", w.id, true) };
      case "thread":
        return {
          icon: Icon.Book,
          view: <CatchUp id={w.id} waiting thread={w.subject ?? w.question} link={w.link} />,
        };
      case "dismiss":
        return { icon: Icon.XMarkCircle, job: () => stopWaiting(mail.run, w) };
      case "person":
        return personView(w.person_id ?? "", w.recipient, mail);
      case "copy":
        return copyEntry(w.question);
    }
  };
  return entries(waitingSteps(w, mail.person?.id), how);
}

/** A thread shared with a person or with the attendees of a meeting. */
export function threadEntries(t: PersonThread): Entry[] {
  const how = (act: ThreadAct): How => {
    switch (act) {
      case "mail":
        return { icon: Icon.Envelope, url: t.link ?? undefined };
      case "thread":
        return { icon: Icon.Book, view: <CatchUp id={t.item ?? 0} thread={t.title} link={t.link} /> };
      case "copy":
        return copyEntry(t.title);
    }
  };
  return entries(threadSteps(t), how);
}

export function attendeeEntries(a: Attendee, name: string, mail: Mail): Entry[] {
  return entries(attendeeSteps(a, name), (act) =>
    act === "person" ? personView(a.person ?? "", name, mail) : copyEntry(name),
  );
}

export function meetingEntries(m: Pick<Meeting, "key" | "title" | "start" | "attendees">, mail: Mail): Entry[] {
  return entries(meetingSteps(m), (act) =>
    act === "prepare"
      ? { icon: Icon.TwoPeople, view: <PrepView meetingKey={m.key} title={m.title} onChange={mail.revalidate} /> }
      : copyEntry(m.title),
  );
}
