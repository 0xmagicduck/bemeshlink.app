#!/usr/bin/env python3
"""The sentences each view of the dashboard shows, for Merle's index: meshinsight/assistant/views.json.

{view: [its title, sentence, ...]}, in English, the keys of fr.json and nl.json. Run it after changing a view's texts;
tests/test_assistant.py fails when the file is out of date.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC, OUT = ROOT / "frontend" / "src", ROOT / "meshinsight" / "assistant" / "views.json"
# the folders of frontend/src/views and the view their texts are read in; the chat, the forms and the glossary are elsewhere
FOLDERS = {"home": "overview", "overview": "overview", "incidents": "incidents", "replay": "incidents", "regions": "regions", "map": "map",
           "repeaters": "repeaters", "node": "repeaters", "join": "join", "prefixes": "join", "heard": "heard", "wardrive": "wardrive",
           "packets": "packets", "traffic": "traffic", "observers": "observers", "radio": "radio", "validation": "validation",
           "planner": "planner", "quality": "quality"}
SENTENCE = 60       # characters: shorter ones are labels and buttons


def build():
    titles = dict(re.findall(r'^\s+(\w+): \{ label: \(\) => tr\("([^"]+)"\)', (SRC / "app" / "views.tsx").read_text(encoding="utf-8"), re.M))
    out = {view: [titles[view]] for view in dict.fromkeys(FOLDERS.values())}
    for folder, view in FOLDERS.items():
        for path in sorted((SRC / "views" / folder).glob("*.ts*")):
            if ".test." not in path.name:
                for text in re.findall(r'\btr\(("(?:[^"\\]|\\.)*")\)', path.read_text(encoding="utf-8")):
                    text = json.loads(text)
                    if len(text) >= SENTENCE and text not in out[view]:
                        out[view].append(text)
    return out


if __name__ == "__main__":
    OUT.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
