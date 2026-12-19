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

const ENTRY = "grid gap-x-6 gap-y-1 border-b border-grid py-3 sm:grid-cols-[14rem_1fr]";

export function Help() {
  const { anchor } = useRoute();
  const method = useRef<HTMLElement>(null);
  const html = methodHtml();
  const states = stateHelp(), terms = glossary();

  useEffect(() => {
    if (anchor === "method") method.current?.scrollIntoView({ block: "start" });
  }, [anchor]);

  return (
    <ViewPage title={tr("Help & method")}>
      <div className="grid gap-10 lg:grid-cols-2 expert:gap-7">
        <Section title={tr("Repeater states")}>
          <p className="mb-2 text-sm text-ink-2">{tr("How the dashboard decides whether a repeater works, in plain words.")}</p>
          <dl className="border-t border-ink">
            {STATUSES.map((s) => (
              <div key={s} className={ENTRY}>
                <dt className="flex items-center gap-2 font-semibold"><StatusMark status={s} />{statusOf(s).label}</dt>
                <dd className="text-sm text-ink-2">{states[s]}</dd>
              </div>
            ))}
          </dl>
        </Section>
        <Section title={tr("Glossary")}>
          <dl className="border-t border-ink">
            {Object.entries(terms).map(([key, [name, text]]) => (
              <div key={key} id={`term-${key}`} className={ENTRY}>
                <dt className="font-semibold">{name}</dt>
                <dd className="text-sm text-ink-2">{text}</dd>
              </div>
            ))}
          </dl>
        </Section>
      </div>
      <section ref={method} id="method" aria-label={tr("Method")}
        className="max-w-[72ch] scroll-mt-20 border-t border-ink pt-4 text-sm leading-relaxed [&_code]:[font-family:var(--mono)] [&_code]:text-xs [&_h2]:text-lg [&_h2]:font-bold [&_h2]:[font-stretch:112%] [&_h3]:font-bold [&_h3]:[font-stretch:112%] [&_h3]:mt-6 [&_h3]:text-base [&_li]:mt-1 [&_p]:mt-2 [&_ul]:mt-2 [&_ul]:list-disc [&_ul]:pl-5 [&_a]:underline">
        {html ? <div dangerouslySetInnerHTML={{ __html: html }} /> : <p className="text-ink-2">{tr("The method is not included in this copy of the page.")}</p>}
      </section>
    </ViewPage>
  );
}
