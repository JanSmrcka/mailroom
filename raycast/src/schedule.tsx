import { Action, ActionPanel, Form, Icon, useNavigation } from "@raycast/api";
import { useState } from "react";
import { Item, Preset, duePresets, localDay, localMinute, snoozePresets } from "./lib";
import { Mail } from "./mail";
import { Entry } from "./panel";
import { setDueDate, snooze } from "./tasks";

type Picker = {
  title: string;
  task: string;
  field: string;
  submit: string;
  /** A time can be picked too; without one the value is the day. */
  timed?: boolean;
  info?: string;
  /** Leaves the view the form was opened from (the ⌘↵ list), so the form ends on the rows. */
  leave?: () => void;
  onPick: (value: string) => unknown;
};

/** "Pick a Date…": a date of one's own for a snooze or a due date. */
function PickDate(props: Picker) {
  const { pop } = useNavigation();
  const [error, setError] = useState<string>();
  const submit = async ({ date }: { date: Date | null }) => {
    if (!date) return setError("Pick a date");
    pop();
    props.leave?.();
    await props.onPick(props.timed && !Form.DatePicker.isFullDay(date) ? localMinute(date) : localDay(date));
  };
  return (
    <Form
      navigationTitle={props.title}
      actions={
        <ActionPanel>
          <Action.SubmitForm title={props.submit} icon={Icon.Calendar} onSubmit={submit} />
        </ActionPanel>
      }
    >
      <Form.Description title="Task" text={props.task} />
      <Form.DatePicker
        id="date"
        title={props.field}
        type={props.timed ? Form.DatePicker.Type.DateTime : Form.DatePicker.Type.Date}
        min={props.timed ? new Date() : undefined}
        info={props.info}
        error={error}
        onChange={() => setError(undefined)}
      />
    </Form>
  );
}

const dated = (preset: Preset, pick: (value: string) => unknown): Entry => ({
  title: preset.title,
  icon: Icon.Clock,
  job: () => pick(preset.value),
});

/** The choices of "Snooze…" on an open action: it leaves the open tasks and comes back by itself. */
export function snoozeChoices(item: Item, mail: Mail, leave?: () => void): Entry[] {
  const pick = (when: string) => snooze(mail.run, item, when);
  return [
    ...snoozePresets(new Date(), Boolean(item.link)).map((p) =>
      p.value === "thread"
        ? { title: p.title, icon: Icon.Bubble, hint: "when a new message arrives in it", job: () => pick(p.value) }
        : dated(p, pick),
    ),
    {
      title: "Pick a Date…",
      icon: Icon.Calendar,
      view: (
        <PickDate
          title="Snooze"
          task={item.text}
          field="Until"
          submit="Snooze"
          timed
          info="Without a time it comes back at 08:00."
          leave={leave}
          onPick={pick}
        />
      ),
    },
  ];
}

/** The choices of "Set Due Date…" on an open action: a day by hand instead of the date found in the mail. */
export function dueChoices(item: Item, mail: Mail, leave?: () => void): Entry[] {
  const pick = (date: string) => setDueDate(mail.run, item, date);
  const timed = (item.due?.trim().length ?? 0) > 10;
  return [
    ...duePresets(new Date()).map((p) => dated(p, pick)),
    {
      title: "Pick a Date…",
      icon: Icon.Calendar,
      view: (
        <PickDate
          title="Due Date"
          task={item.text}
          field="Due"
          submit="Set Due Date"
          info={timed ? `Now ${item.due}. A date set here is a day – the time goes.` : undefined}
          leave={leave}
          onPick={pick}
        />
      ),
    },
    ...(item.due
      ? [{ title: "Remove Due Date", icon: Icon.XMarkCircle, hint: item.due, job: () => pick("none") }]
      : []),
  ];
}
