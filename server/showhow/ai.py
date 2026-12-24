"""On-device AI: Ollama for vision and writing, whisper.cpp for narration."""
import base64
import difflib
import itertools
import json
import time
from pathlib import Path

import httpx

from .config import config

# Loaded only while a guide is being made; other services share this GPU.
KEEP_ALIVE = "90s"


class AIError(Exception):
    pass


class BadAnswer(AIError):
    """The model is up, but can't answer this one."""


RELEASE_EVERY = 10
_asked = itertools.count(1)


def _chat(model: str, messages: list[dict], schema: dict, ctx: int, predict: int, tries: int = 4) -> dict:
    # Ollama's engine keeps a copy of every past prompt in system memory, over 200 MB for each picture, until a small
    # machine runs out and kills it. Letting the model go now and then frees that, for a few seconds of loading.
    release = next(_asked) % RELEASE_EVERY == 0
    body = {"model": model, "messages": messages, "stream": False, "format": schema, "keep_alive": 0 if release else KEEP_ALIVE,
            "options": {"temperature": 0.1, "num_ctx": ctx, "num_predict": predict}}
    if model.startswith("qwen3:"):
        body["think"] = False
    last, attempt, bad, began = "no reply", 0, 0, time.time()
    # A bad answer won't get better forever. A server that is away comes back, and hours of work may depend on it.
    while bad < tries and time.time() - began < config.ai_patience:
        attempt += 1
        try:
            r = httpx.post(f"{config.ollama_url}/api/chat", json=body, timeout=httpx.Timeout(600, connect=10))
            if r.status_code == 404:
                raise AIError(f"The model {model} isn't installed on the AI server.")
            if r.status_code == 200:
                bad += 1
                return json.loads(r.json()["message"]["content"])
            last = r.text[:300]
            bad += "prediction aborted" in last  # the model went round in circles, the server is fine
        except (httpx.HTTPError, json.JSONDecodeError, KeyError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        # Usually the GPU is briefly full because another service is using it.
        print(f"ai: attempt {attempt} on {model} failed: {last}", flush=True)
        body["options"]["temperature"] = 0.3
        if bad < tries:
            time.sleep(min(60, 5 * attempt))
    if bad >= tries:
        raise BadAnswer(f"The AI model {model} kept giving answers that couldn't be used.")
    raise AIError(f"The AI server didn't answer properly ({last[:160]}).")


def unload(*models: str) -> None:
    for m in models:
        try:
            httpx.post(f"{config.ollama_url}/api/generate", json={"model": m, "keep_alive": 0}, timeout=20)
        except httpx.HTTPError:
            pass


def transcribe(wav: Path) -> list[dict]:
    """Narration as [{start, end, text}]."""
    # The narration model often shares a small GPU with the others and fails to load beside them.
    for attempt in range(4):
        unload(config.vision_model, config.text_model)
        time.sleep(2 + 10 * attempt)
        try:
            with open(wav, "rb") as f:
                r = httpx.post(f"{config.whisper_url}/inference", files={"file": ("audio.wav", f, "audio/wav")},
                               data={"response_format": "verbose_json", "language": "auto"},
                               timeout=httpx.Timeout(3600, connect=10))
            r.raise_for_status()
            break
        except httpx.HTTPError as exc:
            print(f"ai: narration attempt {attempt + 1} failed: {type(exc).__name__}", flush=True)
            if attempt == 3:
                raise
    out = []
    for s in r.json().get("segments", []):
        text = str(s.get("text", "")).strip()
        # Whisper marks non-speech as [MUSIC], (silence) and so on, and loops on noise.
        if text and text[0] not in "[(*♪" and not (out and out[-1]["text"] == text):
            out.append({"start": float(s["start"]), "end": float(s["end"]), "text": text})
    return out


def _s(n: int, least: int = 0) -> dict:
    return {"type": "string", "maxLength": n, **({"minLength": least} if least else {})}


# Without a minimum length the small vision model sometimes answers with nothing at all.
LOOK = {"type": "object", "required": ["app", "control", "what_changed", "new_text", "title", "instruction", "useful"],
        "properties": {
    "app": _s(60), "control": _s(120), "what_changed": _s(300, 8), "new_text": _s(300),
    "title": _s(80, 5), "instruction": _s(320, 15),
    "useful": {"type": "boolean"}}}

LOOK_SYSTEM = """You watch a screen recording and document one action the user took, for a step-by-step guide.
You get one picture with three panels: a close-up just before the action, a close-up of what changed just after it
(what changed is outlined in blue), and the whole screen after it.
- app: the name of the application or website in use, as shown on screen. Not a page or a button.
- control: the exact label of the button, menu, field, tab or icon the user used, copied from the screen.
  When nothing is right under the red circle, it is the control on that row that changed, such as a box now ticked.
- what_changed: what is visibly different afterwards, comparing the close-ups. Read real text from the screen.
  Say "opened the ... menu" when a menu or list of choices opened. A dialog that is gone was closed.
- new_text: only when the user typed: the exact text that is there after the action and was not there before.
  Otherwise an empty string.
- title: a short instruction of 3 to 8 words that starts with a verb, for example "Open the Insert tab".
- instruction: one or two sentences telling the reader exactly what to do and what they will see. Quote the label.
- useful: false only if nothing meaningful happened (loading, stray pointer movement, a notification).
Do not mention the panels, close-ups, the blue outline or the red circle. Only describe what you can see.
Never guess names, values or reasons.
Never write out passwords or secret keys."""


def _image(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode()


def look(sheet: Path, hint: str, previous: str, narration: str) -> dict:
    text = f"What the recorder knows: {hint}\n"
    if previous:
        text += f"Previous step: {previous}\n"
    if narration:
        text += f'The user said around this moment: "{narration[:600]}"\n'
    text += "Describe this one action as JSON."
    return _chat(config.vision_model, [
        {"role": "system", "content": LOOK_SYSTEM},
        {"role": "user", "content": text, "images": [_image(sheet)]}], LOOK, 4096, 500)


READ = {"type": "object", "required": ["text"], "properties": {"text": _s(500)}}


def read(picture: Path) -> str | None:
    try:
        return _chat(config.vision_model, [{"role": "user", "images": [_image(picture)], "content":
            "Copy all text visible in this picture, exactly as written. Answer as JSON."}], READ, 4096, 400, 1)["text"]
    except BadAnswer:
        return None


def new_text(before: Path, after: Path) -> str:
    """What was typed, found by reading the screen before and after. The model reads well but compares badly."""
    now = read(after)
    then = read(before) if now else None
    if not now or then is None:
        return ""
    now, old = now.split(), then.split()
    fresh = []
    for word in now:
        match = difflib.get_close_matches(word, old, 1, 0.75)
        if match:
            old.remove(match[0])  # still there, perhaps read slightly differently
        else:
            fresh.append(word)
    # Headings and rulers are not typing.
    return "" if sum(len(f) < 3 for f in fresh) > max(2, len(fresh) / 2) else " ".join(fresh)


OVERVIEW = {"type": "object", "required": ["title", "summary", "purpose", "prerequisites", "outcome"], "properties": {
    "title": _s(90), "summary": _s(500), "purpose": _s(300), "outcome": _s(260),
    "prerequisites": {"type": "array", "maxItems": 5, "items": _s(140)}}}

OVERVIEW_SYSTEM = """You write standard operating procedures from notes taken while watching a screen recording.
Write plain, direct English. Use only facts in the notes.
- title: what the reader will achieve, 3 to 9 words in sentence case,
  for example "Create a quarterly report in Excel". No "How to", no "SOP".
- summary: 2 sentences on what the guide covers, from start to finish.
- purpose: 1 sentence on when or why someone would follow it.
- prerequisites: only things the notes show are needed, such as an app, an account or a file. Leave empty if unsure.
- outcome: 1 sentence on what is true once every step is done."""

REFINE = {"type": "object", "required": ["steps"], "properties": {"steps": {"type": "array", "minItems": 1, "items": {
    "type": "object", "required": ["from", "title", "instruction", "result", "tip", "caption"], "properties": {
        "from": {"type": "array", "minItems": 1, "items": {"type": "integer"}},
        "title": _s(80), "instruction": _s(420), "result": _s(220), "tip": _s(220), "caption": _s(110)}}}}}

REFINE_SYSTEM = """You turn raw notes from a screen recording into the final steps of a standard operating procedure.
Go through the notes in order and write the steps.
- from: the note numbers a step covers. Combine neighbouring notes only when they are the same action, for example
  clicking into a field and typing in it, or two notes about one typing session. Opening a menu and choosing from it is
  also one step, for example "In the **File** menu, click **Export**." Name every submenu on the way.
  Every note number appears exactly once.
  People explain while they point, so neighbouring notes can repeat one action. Write it once, and give that step all
  of their numbers.
- title: starts with a verb, 3 to 8 words, in sentence case like "Open the invoices page", no full stop.
  Say what is achieved ("Add a new slide"), and never give two steps the same title.
- instruction: 1 to 3 clear sentences in the second person. Put the exact names of buttons, menus and fields in **bold**.
- result: one sentence on what the notes say changed. Empty string if it adds nothing. Never predict what might happen.
- tip: a genuinely helpful warning or shortcut that the notes or narration support. Usually an empty string.
- caption: at most 14 words describing what is happening on screen now, for example "Opening the Insert tab to add a chart".
Use only facts in the notes. Never invent labels, values or steps. Do not mention notes, images or the recording."""


def _notes(items: list[dict]) -> str:
    out = []
    for n in items:
        line = f"{n['n']}. [{n['app']}] {n['instruction']} (used: {n['control']}; {n['how']}; changed: {n['what_changed']})"
        if n.get("new_text") and ("typed" in n["how"] or n["how"] == "keyboard"):
            line += f' (typed: "{n["new_text"][:200]}")'
        if n.get("said"):
            line += f' (user said: "{n["said"][:240]}")'
        out.append(line)
    return "\n".join(out)


def _spread(items: list, most: int) -> list:
    """Evenly spaced items, so the end of a long recording counts as much as its start."""
    return items if len(items) <= most else [items[i * (len(items) - 1) // (most - 1)] for i in range(most)]


INTRO = {"type": "object", "required": ["first_line"], "properties": {"first_line": {"type": "integer"}}}


def intro(speech: list[dict]) -> float:
    """When the introduction of a narrated recording is over, in seconds. Zero when it starts right away."""
    text = "\n".join(f"{i}. {s['text']}" for i, s in enumerate(speech, 1))
    try:
        n = _chat(config.text_model, [
            {"role": "system", "content": "These are the first lines of a spoken tutorial. Some begin with an introduction that "
             "greets, or says what you will learn and why. Answer with the number of the first line that tells how to do "
             "something, or 1 when there is no introduction."},
            {"role": "user", "content": text}], INTRO, 4096, 100)["first_line"]
    except BadAnswer:
        return 0.0
    return speech[n - 1]["start"] if 1 < n <= len(speech) else 0.0


SECTIONS = {"type": "object", "required": ["sections"], "properties": {"sections": {
    "type": "array", "minItems": 1, "maxItems": 6, "items": {"type": "object",
    "required": ["first_step", "title"],
    "properties": {"first_step": {"type": "integer"}, "title": _s(70)}}}}}

SECTIONS_SYSTEM = """You divide the steps of a long guide into sections, so readers can find their way.
- A section covers one goal, usually 8 to 20 steps in a row. Start a new one where the goal, the page or the tool changes.
- first_step: the number of the step it starts with.
- title: 2 to 7 words in sentence case that name what all its steps achieve together, for example "Set up the February
  budget". Never the name of a single step, such as "Select cell C10". No numbers, no "Section".
If the first steps still belong to the section before, start with the next one that doesn't."""


def sections(steps: list[tuple[int, str]], goal: str, previous: str) -> list[dict]:
    text = f"The guide is called: {goal}\n"
    if previous:
        text += f"The section before these steps is: {previous}\n"
    text += "\nSteps:\n" + "\n".join(f"{n}. {title}" for n, title in steps)
    return _chat(config.text_model, [{"role": "system", "content": SECTIONS_SYSTEM},
                                     {"role": "user", "content": text}], SECTIONS, 8192, 600)["sections"]


def overview(items: list[dict], narration: str) -> dict:
    # Everything must fit the model's memory, or the start of a long recording is silently forgotten.
    items = _spread(items, 150)
    room = max(0, min(160, 14000 // len(items) - 70))
    text = "Notes:\n" + "\n".join(f"{n['n']}. [{n['app']}] {n['title']}" + (f": {n['instruction'][:room]}" if room > 30 else "")
                                  for n in items)
    if narration:
        size = 500
        told = " ... ".join(_spread([narration[i:i + size] for i in range(0, len(narration), size)], 6))
        text += f"\n\nWhat the user said while recording:\n{told}"
    return _chat(config.text_model, [{"role": "system", "content": OVERVIEW_SYSTEM},
                                     {"role": "user", "content": text}], OVERVIEW, 8192, 700)


def refine(items: list[dict], goal: str, previous: str, quick: bool = False) -> list[dict]:
    """`quick` uses the vision model, which is smaller and already loaded, so long guides don't take all day."""
    text = f"The guide is called: {goal}\n"
    if previous:
        text += f"The step before these was: {previous}\n"
    text += f"\nNotes:\n{_notes(items)}\n\nWrite the final steps for these notes as JSON."
    return _chat(config.vision_model if quick else config.text_model,
                 [{"role": "system", "content": REFINE_SYSTEM}, {"role": "user", "content": text}], REFINE, 6144, 3000)["steps"]


def health() -> dict:
    out = {"ollama": False, "vision": False, "text": False, "whisper": None,
           "vision_model": config.vision_model, "text_model": config.text_model}
    try:
        names = {m["name"] for m in httpx.get(f"{config.ollama_url}/api/tags", timeout=4).json()["models"]}
        names |= {n.removesuffix(":latest") for n in names}
        out.update(ollama=True, vision=config.vision_model in names, text=config.text_model in names)
    except (httpx.HTTPError, KeyError, ValueError):
        pass
    if config.whisper_url:
        try:
            out["whisper"] = httpx.get(f"{config.whisper_url}/health", timeout=4).status_code == 200
        except httpx.HTTPError:
            out["whisper"] = False
    return out
