import { Color, Icon, LaunchType, MenuBarExtra, launchCommand, showHUD } from "@raycast/api";
import { useCachedPromise, useCachedState } from "@raycast/utils";
import { useState } from "react";
import { draft } from "./draft";
import { Verb, failed, go, promised, snoozed, upcoming } from "./menu-quiet";
import {
  Item,
  Launch,
  ago,
  checkMailAndWait,
  days,
  digestLine,
  isReplied,
  isStale,
  itemIcon,
  load,
  menuBadge,
  nextMeeting,
  noteUrl,
  oneLine,
  overdue,
  problemsOf,
  setStatus,
  short,
  splitReplied,
  undoOf,
  until,
} from "./lib";

/** The last change made from the menu; offered as "Undo" for a while (a menu has no toast to put it in). */
type Change = { label: string; undo: Verb; id: number; at: number };
const UNDO_MS = 30 * 60000;

/** Opens a command; `context` tells the list what to show (the preparation for a meeting). */
const show = (name: "actions" | "status", context?: Launch) =>
  launchCommand({ name, type: LaunchType.UserInitiated, context }).catch((e) => failed("Could not open Mailroom", e));

export default function Command() {
  const { data, isLoading, error, mutate } = useCachedPromise(load);
  const [checking, setChecking] = useState(false);
  const [last, setLast] = useCachedState<Change | null>("last-undo", null);
  const undoable = last && Date.now() - last.at < UNDO_MS ? last : null;
  const { todo, replied } = splitReplied(data?.actions ?? []);
  const invites = data?.invites ?? [];
  const badge = menuBadge(data);
  const problems = problemsOf(data?.health, error);
  const lastRun = data?.health.last_run ?? null;
  const lateNote = badge.late ? ` · ${badge.late} late repl${badge.late > 1 ? "ies" : "y"}` : "";
  // the nearest meeting (within 3 hours, not started yet) with something pending with its attendees
  const meeting = nextMeeting(data?.meetings);
  const digest = digestLine(data);

  /**
   * A change of state; the menu reloads after it. Success shows in the menu itself (and can be
   * undone from it when `label` is given: the engine takes back exactly that change), a failure
   * is said aloud.
   */
  const act = (command: Verb, id: number, label?: string) => async () => {
    const undo = undoOf(command);
    const remember = () => setLast(label && undo ? { label, undo, id, at: Date.now() } : null);
    try {
      await mutate(setStatus(id, command).then(remember));
    } catch (e) {
      await failed("Mailroom could not save that", e);
    }
  };

  // isLoading keeps the command alive while the agent runs, then the menu shows the new state
  const check = async () => {
    if (checking) return;
    setChecking(true);
    try {
      await showHUD("Checking mail…");
      const state = await checkMailAndWait();
      const error = state?.health.last_error;
      if (!state) await showHUD("Mail check: no result after 5 minutes – see Status");
      else if (error) await showHUD(`Mail check failed: ${short(oneLine(error), 140)}`);
    } catch (e) {
      await failed("Could not check mail", e);
    } finally {
      await mutate().catch(() => undefined);
      setChecking(false);
    }
  };

  const actionMenu = (a: Item) => (
    <MenuBarExtra.Submenu key={a.id} title={short(a.text)} icon={itemIcon(a)}>
      {a.link && <MenuBarExtra.Item title="Open in Mail" icon={Icon.Envelope} onAction={go(a.link)} />}
      {a.link && (
        <MenuBarExtra.Item title="Draft Reply" icon={Icon.Pencil} onAction={() => draft("draft", a.id, false)} />
      )}
      <MenuBarExtra.Item
        title="Mark Done"
        icon={Icon.CheckCircle}
        onAction={act("done", a.id, `Done · ${short(a.text, 40)}`)}
      />
      {(isReplied(a) || isStale(a)) && (
        <MenuBarExtra.Item title="Still Open" icon={Icon.Circle} onAction={act("keep", a.id)} />
      )}
      <MenuBarExtra.Item
        title="Not a Task"
        icon={Icon.XMarkCircle}
        onAction={act("dismiss", a.id, `Not a task · ${short(a.text, 40)}`)}
      />
      <MenuBarExtra.Section>
        {a.sender && <MenuBarExtra.Item title={short(a.sender, 50)} icon={Icon.Person} />}
        <MenuBarExtra.Item title={short(a.thread, 50)} icon={Icon.Bubble} />
        {a.replied_at && <MenuBarExtra.Item title={`You replied ${ago(a.replied_at)}`} icon={Icon.Reply} />}
        {isStale(a) && <MenuBarExtra.Item title="Open for a long time – still relevant?" icon={Icon.Clock} />}
        {a.due && <MenuBarExtra.Item title={`Due ${a.due}${overdue(a) ? " · overdue" : ""}`} icon={Icon.Calendar} />}
      </MenuBarExtra.Section>
    </MenuBarExtra.Submenu>
  );

  return (
    <MenuBarExtra
      icon={
        problems.length
          ? { source: Icon.Warning, tintColor: Color.Orange }
          : { source: Icon.Envelope, tintColor: badge.urgent ? Color.Red : badge.late ? Color.Orange : undefined }
      }
      title={badge.count ? String(badge.count) : undefined}
      tooltip={
        problems.length
          ? `Mailroom: ${oneLine(problems[0])}`
          : `Mailroom · ${digest ? `${digest} · ` : ""}checked ${ago(lastRun)}${lateNote}`
      }
      isLoading={isLoading || checking}
    >
      {!!problems.length && (
        <MenuBarExtra.Section title="Problems">
          {problems.map((p) => (
            <MenuBarExtra.Item
              key={p}
              title={short(oneLine(p), 60)}
              tooltip={p}
              icon={{ source: Icon.Warning, tintColor: Color.Orange }}
              onAction={() => show("status")}
            />
          ))}
        </MenuBarExtra.Section>
      )}
      {digest && (
        <MenuBarExtra.Section>
          <MenuBarExtra.Item title={digest} icon={Icon.BarChart} onAction={() => show("actions")} />
        </MenuBarExtra.Section>
      )}
      {meeting && (
        <MenuBarExtra.Section title="Next meeting">
          <MenuBarExtra.Item
            title={`${until(meeting.start)} · ${short(meeting.title, 40)}`}
            subtitle={[
              meeting.actions.length ? `${meeting.actions.length} open` : "",
              meeting.waiting.length ? `waiting on ${meeting.waiting.length}` : "",
            ]
              .filter(Boolean)
              .join(" · ")}
            icon={{ source: Icon.TwoPeople, tintColor: Color.Blue }}
            onAction={() => show("actions", { meeting: meeting.key })}
          />
        </MenuBarExtra.Section>
      )}
      {/* with no tasks (or no data), one inactive row stands in their place */}
      <MenuBarExtra.Section title={todo.length ? badge.heading : undefined}>
        {!todo.length && <MenuBarExtra.Item title={badge.heading} />}
        {todo.map(actionMenu)}
      </MenuBarExtra.Section>
      {!!replied.length && (
        <MenuBarExtra.Section title="Replied – done?">{replied.map(actionMenu)}</MenuBarExtra.Section>
      )}
      {!!invites.length && (
        <MenuBarExtra.Section title="Invitations to answer">
          {invites.map((i) => (
            <MenuBarExtra.Submenu
              key={i.id}
              title={`${i.due ? i.due.slice(5) + "  " : ""}${short(i.text, 50)}`}
              icon={itemIcon(i)}
            >
              {i.link && (
                <MenuBarExtra.Item title="Open in Mail to Respond" icon={Icon.Envelope} onAction={go(i.link)} />
              )}
              <MenuBarExtra.Item
                title="Mark Responded"
                icon={Icon.CheckCircle}
                onAction={act("done", i.id, `Responded · ${short(i.text, 40)}`)}
              />
              <MenuBarExtra.Item
                title="Ignore Invitation"
                icon={Icon.XMarkCircle}
                onAction={act("dismiss", i.id, `Ignored · ${short(i.text, 40)}`)}
              />
            </MenuBarExtra.Submenu>
          ))}
        </MenuBarExtra.Section>
      )}
      {!!data?.waiting.length && (
        <MenuBarExtra.Section title={`Waiting for reply${badge.late ? ` · ${badge.late} late` : ""}`}>
          {data.waiting.map((w) => (
            <MenuBarExtra.Submenu
              key={w.id}
              title={`${short(w.recipient, 22)} · ${short(w.question, 45)}`}
              icon={{ source: Icon.Hourglass, tintColor: w.late ? Color.Orange : Color.SecondaryText }}
            >
              {w.link && <MenuBarExtra.Item title="Open in Mail" icon={Icon.Envelope} onAction={go(w.link)} />}
              {w.link && (
                <MenuBarExtra.Item
                  title="Draft Follow-up"
                  icon={Icon.Pencil}
                  onAction={() => draft("followup", w.id, false)}
                />
              )}
              <MenuBarExtra.Item
                title="Stop Waiting"
                icon={Icon.XMarkCircle}
                onAction={act("unwait", w.id, `Stopped waiting · ${short(w.recipient, 30)}`)}
              />
              <MenuBarExtra.Section>
                {w.subject && <MenuBarExtra.Item title={short(w.subject, 55)} icon={Icon.Bubble} />}
                {w.replied_at && (
                  <MenuBarExtra.Item title={`Wrote back ${ago(w.replied_at)} – no answer yet`} icon={Icon.Reply} />
                )}
                <MenuBarExtra.Item
                  title={`Asked ${days(w.sent_at) || "<1"} d ago${w.late ? " · late" : ""}`}
                  icon={{ source: Icon.Clock, tintColor: w.late ? Color.Orange : undefined }}
                />
              </MenuBarExtra.Section>
            </MenuBarExtra.Submenu>
          ))}
        </MenuBarExtra.Section>
      )}
      {promised(data?.promises, act)}
      {snoozed(data?.snoozed, act)}
      {upcoming(data?.upcoming)}
      <MenuBarExtra.Section>
        {undoable && (
          <MenuBarExtra.Item
            title={`Undo: ${undoable.label}`}
            icon={Icon.Undo}
            onAction={act(undoable.undo, undoable.id)}
          />
        )}
        <MenuBarExtra.Item title="Show All…" icon={Icon.List} onAction={() => show("actions")} />
        {data?.note && (
          <MenuBarExtra.Item title="Open Note in Obsidian" icon={Icon.Document} onAction={go(noteUrl(data.note))} />
        )}
        <MenuBarExtra.Item
          title={checking ? "Checking Mail…" : "Check Mail Now"}
          icon={Icon.ArrowClockwise}
          onAction={checking ? undefined : check}
        />
        <MenuBarExtra.Item
          title={`Status · checked ${ago(lastRun)}`}
          icon={Icon.Gear}
          onAction={() => show("status")}
        />
      </MenuBarExtra.Section>
    </MenuBarExtra>
  );
}
