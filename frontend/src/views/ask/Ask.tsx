// « Ask »: the conversation with Merle (meshinsight/assistant) on a whole page. It is the bubble's, drawn wider.
import { HAS_ASK, MERLE, SHELL } from "@/lib/page";
import { tr } from "@/lib/i18n";
import { ViewPage } from "@/design/ViewPage";
import { MerleMark } from "@/views/merle/MerleMark";
import { Screen, useMood } from "@/views/merle/Screen";

export function Ask() {
  const mood = useMood();
  if (!HAS_ASK) return null;
  return (
    <ViewPage title={<span className="flex items-center gap-3"><MerleMark mood={mood} size={44} />{MERLE}</span>}
      lede={tr`${MERLE} is the AI of ${SHELL.brand}: ask about the network, a repeater, your area or how to join. The answers come from the figures of this site.`}>
      <Screen />
    </ViewPage>
  );
}
