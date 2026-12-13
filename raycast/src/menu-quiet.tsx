import { Icon, Image, MenuBarExtra, open, showHUD } from "@raycast/api";
import { ReactNode } from "react";
import { draft } from "./draft";
import { Item, addToCalendar, errorText, isPromise, itemIcon, oneLine, setStatus, short, snoozedUntil } from "./lib";
import { Step, itemSteps } from "./plan";

// The quiet sections of the menu bar – what is not counted in the badge: promises, snoozed tasks
// and upcoming dates. The menu only says they exist; promises can be closed from it.
// Also what every submenu of a row is made of: a few of the row's steps from plan.ts.

export type Verb = Parameters<typeof setStatus>[1];
/** A change of state made from the menu (see `act` in menu.tsx); with a `label` it can be undone. */
export type Act = (command: Verb, id: number, label?: string) => () => Promise<void>;

// No window here, so everything is reported with a HUD.
export const hud = (title: string, message?: string | null) =>
  showHUD(message ? `${title}: ${short(oneLine(message), 140)}` : title);

export const failed = (what: string, e: unknown) => hud(what, errorText(e));

export const go = (url: string) => () =>
  url ? open(url).catch((e) => failed("Could not open it", e)) : Promise.resolve(); // no link, nothing to open

/** The steps of plan.ts a menu can offer; the rest (forms, model summaries, people) need a window. */
export type MenuAct = "wake" | "close" | "mail" | "draft" | "calendar" | "keep" | "dismiss";

const MENU_ICON: Record<MenuAct, Icon> = {
  wake: Icon.Sunrise,
  close: Icon.CheckCircle,
  mail: Icon.Envelope,
  draft: Icon.Pencil,
  calendar: Icon.Plus,
  keep: Icon.Circle,
  dismiss: Icon.XMarkCircle,
};

/** `acts` of a row's steps as menu items – in the plan's order and with its titles. */
export function menuSteps<A extends MenuAct>(steps: Step[], acts: readonly A[], job: (act: A) => () => unknown) {
  return steps
    .filter((s): s is Step<A> => (acts as readonly string[]).includes(s.act))
    .map((s) => <MenuBarExtra.Item key={s.act} title={s.title} icon={MENU_ICON[s.act]} onAction={job(s.act)} />);
}

/** What the menu's Undo says after closing or dismissing an item: "Done · Send the offer". */
function undoLabel(item: Item, act: "close" | "dismiss"): string {
  const invite = item.kind === "invite";
  const what =
    act === "close"
      ? invite
        ? "Responded"
        : "Done"
      : invite
        ? "Ignored"
        : isPromise(item)
          ? "Not a promise"
          : "Not a task";
  return `${what} · ${short(item.text, 40)}`;
}

/** An item's submenu: `acts` of what its rows offer (plan.ts), then `children` (what is known about it). */
export function ItemSubmenu(props: {
  item: Item;
  title: string;
  acts: readonly MenuAct[];
  act: Act;
  icon?: Image.ImageLike;
  children?: ReactNode;
}) {
  const { item, act } = props;
  const job = (step: MenuAct) => {
    switch (step) {
      case "wake":
        return act("wake", item.id);
      case "close":
        return act("done", item.id, undoLabel(item, step));
      case "mail":
        return go(item.link ?? ""); // the plan offers it only with a link
      case "draft":
        return () => draft("draft", item.id, false);
      case "calendar":
        return () => addToCalendar(item).catch((e) => failed("Could not add to Calendar", e));
      case "keep":
        return act("keep", item.id);
      case "dismiss":
        return act("dismiss", item.id, undoLabel(item, step));
    }
  };
  return (
    <MenuBarExtra.Submenu title={props.title} icon={props.icon ?? itemIcon(item)}>
      {menuSteps(itemSteps(item), props.acts, job)}
      {props.children}
    </MenuBarExtra.Submenu>
  );
}

/** What the reader promised in sent mail. */
export const promised = (items: Item[] | undefined, act: Act) =>
  !!items?.length && (
    <MenuBarExtra.Section title="I promised">
      {items.map((p) => (
        <ItemSubmenu
          key={p.id}
          item={p}
          title={`${short(p.text, 45)}${p.due ? ` · ${p.due.slice(5)}` : ""}`}
          acts={["close", "mail", "dismiss"]}
          act={act}
        >
          {p.sender && (
            <MenuBarExtra.Section>
              <MenuBarExtra.Item title={short(p.sender, 50)} icon={Icon.Person} />
            </MenuBarExtra.Section>
          )}
        </ItemSubmenu>
      ))}
    </MenuBarExtra.Section>
  );

/** Tasks put aside, with when they come back. */
export const snoozed = (items: Item[] | undefined, act: Act) =>
  !!items?.length && (
    <MenuBarExtra.Section title="Snoozed">
      {items.map((s) => (
        <ItemSubmenu
          key={s.id}
          item={s}
          title={`${short(s.text, 45)} · ${snoozedUntil(s.snoozed_until ?? "")}`}
          acts={["wake", "mail"]}
          act={act}
        />
      ))}
    </MenuBarExtra.Section>
  );

export const upcoming = (items: Item[] | undefined, act: Act) =>
  !!items?.length && (
    <MenuBarExtra.Section title="Upcoming">
      {items.slice(0, 8).map((d) => (
        <ItemSubmenu
          key={d.id}
          item={d}
          title={`${d.due?.slice(5)}  ${short(d.text, 55)}`}
          icon={Icon.Calendar}
          acts={["calendar", "mail"]}
          act={act}
        />
      ))}
    </MenuBarExtra.Section>
  );
