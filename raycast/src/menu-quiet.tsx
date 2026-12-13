import { Icon, MenuBarExtra, open, showHUD } from "@raycast/api";
import { Item, addToCalendar, itemIcon, oneLine, setStatus, short, snoozedUntil } from "./lib";

// The quiet sections of the menu bar – what is not counted in the badge: promises, snoozed tasks
// and upcoming dates. The menu only says they exist; promises can be closed from it.

export type Verb = Parameters<typeof setStatus>[1];
/** A change of state made from the menu (see `act` in menu.tsx); with a `label` it can be undone. */
type Act = (command: Verb, id: number, label?: string) => () => Promise<void>;

// No window here, so everything is reported with a HUD.
export const hud = (title: string, message?: string | null) =>
  showHUD(message ? `${title}: ${short(oneLine(message), 140)}` : title);

export const failed = (what: string, e: unknown) => hud(what, (e as Error).message);

export const go = (url: string) => () => open(url).catch((e) => failed("Could not open it", e));

const mail = (item: Item) =>
  item.link && <MenuBarExtra.Item title="Open in Mail" icon={Icon.Envelope} onAction={go(item.link)} />;

/** What the reader promised in sent mail. */
export const promised = (items: Item[] | undefined, act: Act) =>
  !!items?.length && (
    <MenuBarExtra.Section title="I promised">
      {items.map((p) => (
        <MenuBarExtra.Submenu
          key={p.id}
          title={`${short(p.text, 45)}${p.due ? ` · ${p.due.slice(5)}` : ""}`}
          icon={itemIcon(p)}
        >
          <MenuBarExtra.Item
            title="Mark Done"
            icon={Icon.CheckCircle}
            onAction={act("done", p.id, `Done · ${short(p.text, 40)}`)}
          />
          {mail(p)}
          <MenuBarExtra.Item
            title="Not a Promise"
            icon={Icon.XMarkCircle}
            onAction={act("dismiss", p.id, `Not a promise · ${short(p.text, 40)}`)}
          />
          {p.sender && (
            <MenuBarExtra.Section>
              <MenuBarExtra.Item title={short(p.sender, 50)} icon={Icon.Person} />
            </MenuBarExtra.Section>
          )}
        </MenuBarExtra.Submenu>
      ))}
    </MenuBarExtra.Section>
  );

/** Tasks put aside, with when they come back. */
export const snoozed = (items: Item[] | undefined, act: Act) =>
  !!items?.length && (
    <MenuBarExtra.Section title="Snoozed">
      {items.map((s) => (
        <MenuBarExtra.Submenu
          key={s.id}
          title={`${short(s.text, 45)} · ${snoozedUntil(s.snoozed_until ?? "")}`}
          icon={itemIcon(s)}
        >
          <MenuBarExtra.Item title="Wake Now" icon={Icon.Sunrise} onAction={act("wake", s.id)} />
          {mail(s)}
        </MenuBarExtra.Submenu>
      ))}
    </MenuBarExtra.Section>
  );

export const upcoming = (items: Item[] | undefined) =>
  !!items?.length && (
    <MenuBarExtra.Section title="Upcoming">
      {items.slice(0, 8).map((d) => (
        <MenuBarExtra.Submenu key={d.id} title={`${d.due?.slice(5)}  ${short(d.text, 55)}`} icon={Icon.Calendar}>
          <MenuBarExtra.Item
            title="Add to Calendar"
            icon={Icon.Plus}
            onAction={() => addToCalendar(d).catch((e) => failed("Could not add to Calendar", e))}
          />
          {mail(d)}
        </MenuBarExtra.Submenu>
      ))}
    </MenuBarExtra.Section>
  );
