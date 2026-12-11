import { Color, Icon, List } from "@raycast/api";
import { useCachedPromise } from "@raycast/utils";
import { personEntry } from "./entries";
import { PersonSummary, ago, keywords, loadPeople, personName, problemsOf } from "./lib";
import { Mail, shownInView, useMail } from "./mail";
import { RowActions } from "./panel";
import { ProblemRow } from "./rows";

function PersonRow({ person: p, mail }: { person: PersonSummary; mail: Mail }) {
  const name = personName(p);
  return (
    <List.Item
      icon={{ source: Icon.Person, tintColor: p.actions || p.waiting ? Color.Blue : Color.SecondaryText }}
      title={name}
      subtitle={name === p.address ? undefined : p.address}
      keywords={keywords(p.name, p.address)}
      accessories={[
        ...(p.actions ? [{ tag: `${p.actions} open` }] : []),
        ...(p.waiting ? [{ tag: `waiting on ${p.waiting}` }] : []),
        ...(p.last ? [{ text: `last ${ago(p.last)}`, tooltip: "The last message with them" }] : []),
      ]}
      actions={<RowActions title={name} entries={[personEntry(p.id, name, mail, p.address)]} mail={mail} />}
    />
  );
}

/** The people the reader corresponds with; ↵ shows everything open and recent with one of them. */
export default function Command() {
  const { data, isLoading, error, revalidate } = useCachedPromise(loadPeople, [], { onError: shownInView });
  // the engine state is here for the shared actions; a change in a person's view reloads the counts
  const mail = useMail(revalidate);
  return (
    <List isLoading={isLoading} searchBarPlaceholder="Search people by name or address…">
      <List.Section title="Problems">
        {problemsOf(undefined, error ?? mail.error).map((p) => (
          <ProblemRow key={p} problem={p} mail={mail} />
        ))}
      </List.Section>
      <List.Section title="People" subtitle="those with something open first">
        {data?.map((p) => (
          <PersonRow key={p.id} person={p} mail={mail} />
        ))}
      </List.Section>
    </List>
  );
}
