import { Action, ActionPanel, Color, Icon, List, Toast, open, showToast } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { basename } from "path";
import { SHARED_KEYS } from "./keys";
import {
  DEFAULT_PATHS,
  ago,
  control,
  load,
  noteUrl,
  qualityLine,
  refreshMenu,
  removeRule,
  ruleText,
  setAccount,
  writeReview,
} from "./lib";
import { checkMail, reportFailure } from "./mail";

const dot = (ok: boolean) => ({ source: Icon.CircleFilled, tintColor: ok ? Color.Green : Color.Red });
const WARNING = { source: Icon.Warning, tintColor: Color.Orange };

/** What the toast of a change made here says: while it runs, when it is done, when it failed. */
type Say = { doing: string; done: string; failed: string };
const SAY = {
  stopOllama: { doing: "Stopping Ollama…", done: "Ollama stopped", failed: "Could not stop Ollama" },
  startOllama: { doing: "Starting Ollama…", done: "Ollama started", failed: "Could not start Ollama" },
  unload: { doing: "Unloading model…", done: "Model unloaded", failed: "Could not unload the model" },
  pause: { doing: "Pausing agent…", done: "Agent paused", failed: "Could not pause the agent" },
  resume: { doing: "Starting agent…", done: "Agent resumed", failed: "Could not resume the agent" },
  removeRule: { doing: "Removing rule…", done: "Rule removed", failed: "Could not remove the rule" },
} satisfies Record<string, Say>;
const accountSay = (name: string, on: boolean): Say =>
  on
    ? { doing: `Turning on ${name}…`, done: `${name} is read`, failed: `Could not turn on ${name}` }
    : { doing: `Turning off ${name}…`, done: `${name} is off`, failed: `Could not turn off ${name}` };

/** Writes the weekly review note now (the agent writes it by itself once a week) and offers to open it. */
async function review(): Promise<void> {
  const toast = await showToast({ style: Toast.Style.Animated, title: "Writing the weekly review…" });
  try {
    const path = await writeReview();
    toast.style = Toast.Style.Success;
    toast.title = "Weekly review written";
    toast.message = path ? basename(path) : undefined;
    toast.primaryAction = path ? { title: "Open in Obsidian", onAction: () => open(noteUrl(path)) } : undefined;
  } catch (e) {
    await reportFailure("Could not write the weekly review", e, toast);
  }
}

export default function Command() {
  const { data, isLoading, error, revalidate } = useCachedPromise(load);
  const h = data?.health;
  // a broken config stops the engine before it can say where its files are
  const paths = h?.paths ?? DEFAULT_PATHS;
  const quality = qualityLine(data?.quality);

  const run = async (say: Say, job: () => Promise<void>, wait = 1500) => {
    const toast = await showToast({ style: Toast.Style.Animated, title: say.doing });
    try {
      await job();
      await new Promise((r) => setTimeout(r, wait));
      revalidate();
      void refreshMenu();
      toast.style = Toast.Style.Success;
      toast.title = say.done;
    } catch (e) {
      await reportFailure(say.failed, e, toast);
    }
  };

  const editConfig = <Action.Open title="Edit Config" icon={Icon.Gear} target={paths.config} />;
  const openLog = <Action.Open title="Open Log" icon={Icon.Terminal} target={paths.log} />;
  const refresh = (
    <Action
      title="Refresh"
      icon={Icon.ArrowClockwise}
      shortcut={SHARED_KEYS.check}
      onAction={revalidate}
    />
  );
  const files = (
    <ActionPanel.Section title="Files">
      {h && <Action.Open title="Edit Context (Who I Am, Priorities)" icon={Icon.Person} target={h.paths.context} />}
      {editConfig}
      {openLog}
      {h && <Action.Open title="Show Database Backups" icon={Icon.HardDrive} target={h.paths.backups} />}
      {refresh}
    </ActionPanel.Section>
  );

  return (
    <List isLoading={isLoading}>
      {error && (
        <List.Section
          title="The engine could not report its state"
          subtitle={h ? "below is the last known state" : "↵ to edit the config"}
        >
          {error.message
            .split("\n")
            .filter((line) => line.trim())
            .map((line, i) => (
              <List.Item
                key={i}
                icon={i ? undefined : WARNING}
                title={{ value: line.trim(), tooltip: error.message }}
                actions={
                  <ActionPanel>
                    {editConfig}
                    {openLog}
                    <Action.CopyToClipboard title="Copy Error" content={error.message} />
                    {refresh}
                  </ActionPanel>
                }
              />
            ))}
        </List.Section>
      )}
      {h && (
        <>
          {!!h.problems.length && (
            <List.Section title="Problems">
              {h.problems.map((p) => (
                <List.Item
                  key={p}
                  icon={WARNING}
                  title={{ value: p, tooltip: p }}
                  actions={
                    <ActionPanel>
                      {openLog}
                      {editConfig}
                      <Action.CopyToClipboard title="Copy Message" content={p} />
                      {refresh}
                    </ActionPanel>
                  }
                />
              ))}
            </List.Section>
          )}
          <List.Section title="Services">
            <List.Item
              icon={dot(h.ollama_running)}
              title="Ollama"
              subtitle={h.ollama_running ? "running" : "stopped"}
              accessories={[{ text: "↵ to start / stop" }]}
              actions={
                <ActionPanel>
                  {h.ollama_running ? (
                    <Action
                      title="Stop Ollama"
                      icon={Icon.Stop}
                      onAction={() => run(SAY.stopOllama, () => control("ollama", "stop"))}
                    />
                  ) : (
                    <Action
                      title="Start Ollama"
                      icon={Icon.Play}
                      onAction={() => run(SAY.startOllama, () => control("ollama", "start"), 3000)}
                    />
                  )}
                  {files}
                </ActionPanel>
              }
            />
            <List.Item
              icon={dot(h.model_installed)}
              title={`Model ${h.model}`}
              subtitle={!h.model_installed ? "not installed" : h.model_loaded ? "loaded in memory" : "installed, idle"}
              accessories={h.model_loaded ? [{ text: "↵ to free memory" }] : []}
              actions={
                <ActionPanel>
                  {h.model_loaded && (
                    <Action
                      title="Unload Model from Memory"
                      icon={Icon.MemoryChip}
                      onAction={() => run(SAY.unload, () => control("ollama", "unload"))}
                    />
                  )}
                  {files}
                </ActionPanel>
              }
            />
            <List.Item
              icon={dot(h.agent_running)}
              title="Background agent"
              subtitle={h.agent_running ? "scheduled" : h.agent_installed ? "paused" : "not installed"}
              accessories={[{ text: `last check ${ago(h.last_run)}` }]}
              actions={
                <ActionPanel>
                  <Action
                    title="Check Mail Now"
                    icon={Icon.ArrowClockwise}
                    onAction={() => checkMail(revalidate)}
                  />
                  {h.agent_running ? (
                    <Action
                      title="Pause Agent"
                      icon={Icon.Pause}
                      onAction={() => run(SAY.pause, () => control("agent", "stop"))}
                    />
                  ) : (
                    <Action
                      title="Resume Agent"
                      icon={Icon.Play}
                      onAction={() => run(SAY.resume, () => control("agent", "start"))}
                    />
                  )}
                  {files}
                </ActionPanel>
              }
            />
          </List.Section>
          <List.Section title="Mail Accounts" subtitle="↵ turns reading on or off">
            {!data?.accounts?.length && (
              <List.Item
                icon={Icon.Envelope}
                title="No accounts yet"
                subtitle="they show up after the next mail check"
                actions={<ActionPanel>{files}</ActionPanel>}
              />
            )}
            {data?.accounts?.map((a) => (
              <List.Item
                key={a.name}
                icon={{ source: Icon.Envelope, tintColor: a.on ? Color.Green : Color.SecondaryText }}
                title={a.name}
                subtitle={a.on ? "read" : "off – not read, nothing goes to the model, its items are hidden"}
                actions={
                  <ActionPanel>
                    <Action
                      title={a.on ? "Turn Off" : "Turn On"}
                      icon={a.on ? Icon.XMarkCircle : Icon.CheckCircle}
                      onAction={() => run(accountSay(a.name, !a.on), () => setAccount(a.name, !a.on), 200)}
                    />
                    {files}
                  </ActionPanel>
                }
              />
            ))}
          </List.Section>
          <List.Section title="Rules" subtitle="created with ⌘↵ on an item">
            {data?.rules.map((r) => (
              <List.Item
                key={r.id}
                icon={r.effect === "high" ? Icon.ArrowUp : r.kind === "thread" ? Icon.SpeakerOff : Icon.ArrowDown}
                title={r.label}
                subtitle={ruleText(r)}
                actions={
                  <ActionPanel>
                    <Action
                      title="Remove Rule"
                      icon={Icon.Trash}
                      style={Action.Style.Destructive}
                      onAction={() => run(SAY.removeRule, () => removeRule(r.id), 200)}
                    />
                    {files}
                  </ActionPanel>
                }
              />
            ))}
          </List.Section>
          {quality && (
            <List.Section title="Quality" subtitle="by what you did with the tasks">
              <List.Item
                icon={Icon.BarChart}
                title="Tasks the model got right"
                subtitle={quality}
                accessories={[
                  {
                    icon: Icon.Info,
                    tooltip: "Right = marked done, wrong = Not a Task, missed = notes you made into tasks",
                  },
                ]}
                actions={<ActionPanel>{files}</ActionPanel>}
              />
            </List.Section>
          )}
          <List.Section title="Settings">
            <List.Item
              icon={Icon.Person}
              title="Context"
              subtitle="who I am, what is a priority, what to ignore"
              actions={<ActionPanel>{files}</ActionPanel>}
            />
            <List.Item
              icon={Icon.Document}
              title="Weekly review"
              subtitle="a note: what was closed, what is still open, who you wait for"
              accessories={[{ text: "↵ to write it now" }]}
              actions={
                <ActionPanel>
                  <Action title="Write Weekly Review Now" icon={Icon.Pencil} onAction={review} />
                  {files}
                </ActionPanel>
              }
            />
            <List.Item
              icon={dot(!!h.last_backup)}
              title="Database backup"
              subtitle={h.last_backup ? `last ${h.last_backup}, one per day` : "none yet"}
              actions={<ActionPanel>{files}</ActionPanel>}
            />
          </List.Section>
        </>
      )}
    </List>
  );
}
