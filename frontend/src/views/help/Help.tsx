// Help: what each repeater state means, the glossary behind every <Term>, and the method. render.py
// puts the method text (web/method.*.html) in <template id="method-text">; the old #method anchor
// lands on it.
import { useEffect, useRef } from "react";
import { glossary, stateHelp } from "@/lib/glossary";
import { tr } from "@/lib/i18n";
import { statusOf, STATUSES } from "@/lib/status";
import { useRoute } from "@/app/route";
import { StatusMark } from "@/design/StatusMark";
import { Section, ViewPage } from "@/design/ViewPage";

// an unrendered page still holds the token; the pattern keeps the literal token out of the bundle, where
// render.py would substitute the whole method text inside a JS string
const methodHtml = () => {
  const html = document.querySelector<HTMLTemplateElement>("template#method-text")?.innerHTML.trim();
  return html && !/^__[A-Z_]+__$/.test(html) ? html : null;
};

const ENTRY = "grid gap-x-6 gap-y-1 border-b border-grid py-3 sm:grid-cols-[11rem_minmax(0,1fr)]";

export function Help() {
  const { anchor } = useRoute();
  const method = useRef<HTMLDetailsElement>(null);
  const html = methodHtml();
  const states = stateHelp(), terms = glossary();

  // a <details> opened by the address: the method is long, and the anchor must land on its text
  useEffect(() => {
    if (anchor !== "method" || !method.current) return;
    method.current.open = true;
    method.current.scrollIntoView({ block: "start" });
  }, [anchor]);

  const go = (hash: string, label: string, why: string) => (
    <li className="border-b border-grid py-2.5"><a href={hash} className="font-semibold underline decoration-ink/30 underline-offset-2 hover:decoration-ink">{label}</a><span className="block text-ink-2">{why}</span></li>
  );
  return (
    <ViewPage title={tr("Help & method")} lede={tr("Read the dashboard in three questions.")}>
      <div className="grid gap-10 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.3fr)_minmax(0,1fr)] lg:gap-8">
        <Section title={tr("1. Is the network well?")}>
          <ul className="border-t border-ink text-sm">
            {go("#overview", tr("Home"), tr("The answer in one line, and what needs attention."))}
            {go("#incidents", tr("Incidents"), tr("What is out of service, since when, and what came back."))}
            {go("#map", tr("Map"), tr("Where it gets stuck, and where a radio reaches the mesh."))}
          </ul>
        </Section>
        <Section title={tr("2. What do the marks mean?")}>
          <dl className="border-t border-ink">
            {STATUSES.map((s) => (
              <div key={s} className="grid gap-x-4 gap-y-0.5 border-b border-grid py-2.5 sm:grid-cols-[9.5rem_minmax(0,1fr)]">
                <dt className="flex items-center gap-2 self-start text-sm font-semibold"><StatusMark status={s} />{statusOf(s).label}</dt>
                <dd className="text-sm text-ink-2">{states[s]}</dd>
              </div>
            ))}
          </dl>
        </Section>
        <Section title={tr("3. What can I do?")}>
          <ul className="border-t border-ink text-sm">
            {go("#join", tr("Join"), tr("Choose a radio, set it up, send a first message."))}
            {go("#heard", tr("Am I heard?"), tr("Send an advert and see who receives it."))}
            {go("#repeaters", tr("Find your repeater"), tr("Its sheet says what is wrong and what to do about it."))}
          </ul>
        </Section>
      </div>
      <Section title={tr("Glossary")}>
        <dl className="grid border-t border-ink lg:grid-cols-2 lg:gap-x-8">
          {Object.entries(terms).map(([key, [name, text]]) => (
            <div key={key} id={`term-${key}`} className={ENTRY}>
              <dt className="font-semibold">{name}</dt>
              <dd className="text-sm text-ink-2">{text}</dd>
            </div>
          ))}
        </dl>
      </Section>
      <details ref={method} id="method" className="scroll-mt-20 border-t border-ink pt-4">
        <summary className="type-title cursor-pointer text-lg max-lg:py-2">{tr("The method, in detail")}</summary>
        <div className="mt-3 max-w-[72ch] text-sm leading-relaxed [&_code]:font-key [&_code]:text-xs [&_h2]:text-lg [&_h2]:font-bold [&_h2]:[font-stretch:112%] [&_h3]:font-bold [&_h3]:[font-stretch:112%] [&_h3]:mt-6 [&_h3]:text-base [&_li]:mt-1 [&_p]:mt-2 [&_ul]:mt-2 [&_ul]:list-disc [&_ul]:pl-5 [&_a]:underline">
          {html ? <div dangerouslySetInnerHTML={{ __html: html }} /> : <p className="text-ink-2">{tr("The method is not included in this copy of the page.")}</p>}
        </div>
      </details>
    </ViewPage>
  );
}
