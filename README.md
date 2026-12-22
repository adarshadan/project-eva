<p align="center">
  <img src="docs/images/banner.webp" alt="Eva, a 3D anime-style character with long violet hair and a varsity jacket, resting her hand on a desktop window that reads: EVA, Everything Virtual Assistant" width="100%">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-4a4685" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Python-3.11%2B-4a4685" alt="Python 3.11 or newer">
  <a href="LICENSE"><img src="https://img.shields.io/badge/licence-Apache%202.0-b0578f" alt="Apache 2.0 licence"></a>
</p>

<p align="center">
  <a href="#get-started">Get started</a> ·
  <a href="#what-to-ask-her">What to ask her</a> ·
  <a href="#what-leaves-your-pc">Privacy</a> ·
  <a href="#how-she-works">How she works</a> ·
  <a href="docs/GUIDE.md">Full guide</a>
</p>

Eva is a 3D character who lives on your Windows desktop. Speak to her and she answers aloud, then
opens the app, finds the file, fills in the page or moves the window herself. She runs on NVIDIA's
free hosted models, so the PC needs no powerful graphics card.

## She uses her hands

When Eva moves a window, she walks over, takes hold of it and pushes. Big windows are heavy. Small
ones she can lift over her head.

<p align="center">
  <img src="docs/images/body-demo.webp" alt="Animation: Eva pushes a window, pulls it back, hangs from one to lower it, lifts it, stretches it wider, presses its close button, pushes one into the taskbar and hauls it back up" width="820">
  <br><sub>Eva's real movement code, filmed on a simulated desktop.</sub>
</p>

Her body also shows what she is doing, so you can tell at a glance.

<p align="center">
  <img src="docs/images/poses.webp" alt="Four poses: greeting you, listening, thinking and showing you something" width="100%">
</p>

## What to ask her

| Say something like | What happens |
|---|---|
| "Open Notepad and write a shopping list" | She works the app itself: buttons, menus and typing |
| "Find the PDF that mentions the lease" | She searches inside your documents, not only their names |
| "Summarise this YouTube video" | She reads the transcript and tells you the main points |
| "Every weekday at nine, give me my briefing" | She sets a repeating schedule |
| "Push that window to the left" | She walks over and does it by hand |
| "Play tic-tac-toe with me" | She reads the board from the screen and plays |
| "What have you been doing today?" | She tells you from her own memory of the day |
| "Undo that" | She puts back a file she changed, created or moved |

You can talk over her at any time and she stops to listen. Say **"stop"**, or press
**Win+Shift+X**, to end whatever she is doing.

She has 148 built-in tools, and a library of 479 skills to look things up in.
[The full guide](docs/GUIDE.md) covers all of it.

## Get started

You need Windows 10 or 11, [Python 3.11+](https://www.python.org/downloads/), a microphone, and a
free API key from [build.nvidia.com](https://build.nvidia.com).

**1. Get the code**

```bat
git clone https://github.com/adarshadan/project-eva
cd project-eva
```

**2. Optional: add her gestures**

Her body comes with the code. For her waves, twirls and poses, download the free
[VRoid motion pack](https://vroid.booth.pm/items/5512385) and put its seven `.vrma` files in
`web\assets\vrma\`. Its terms do not allow the clips to be passed on here. Without them she still
walks, works and uses her hands.

**3. Start her**

```bat
run.bat
```

The first start creates its own Python environment and installs everything, so it takes a few minutes.

**4. Add your key**

Right-click her tray icon, choose **Set API key** and paste it. It is stored encrypted for your
Windows user.

**5. For web tasks, install her browser once**

```bat
venv\Scripts\activate
playwright install chromium
```

To update later, run `update.bat`. If the new version does not start properly, it goes back to the
old one by itself.

## What she asks first

Eva acts on her own, with two exceptions. She asks before anything that could **lose your work**, such
as overwriting or moving a file, and before anything that **spends money**. She never types your
passwords. Every action is listed in the tray under **Activity and memory**.

Please note that everything else runs without asking, and that includes sending a message. You can make
her ask about more with `CONFIRM_EFFECTS` in `config.py`.

## What leaves your PC

| What | Where it goes |
|---|---|
| Your voice, while the microphone is on | Stays on your PC; Google speech recognition only until her hearing is downloaded, or as a backup |
| What you ask, and the screen text needed to answer | NVIDIA's hosted models |
| A screenshot, only when reading the screen as text is not enough | NVIDIA's hosted vision model |
| What she says, to make her voice | Stays on your PC; Microsoft Edge only until her voice is downloaded, or as a backup |
| Memory, chat history, settings and your key | They stay on your PC |

These are the default settings. If a service is unavailable, a backup may be used. You can choose
speech recognition or models that run on your own PC instead; the welcome screen shows where
everything goes with your current settings.

## How she works

```mermaid
flowchart LR
    You([You speak or type]) --> Floor[Hearing<br/>who is speaking, and to whom]
    Floor --> Agent[Agent<br/>plans and picks a tool]
    Agent <--> Model[(Hosted model)]
    Agent --> Gate{Could it lose work<br/>or spend money?}
    Gate -- yes --> Ask[Asks you] --> Do
    Gate -- no --> Do[Does it<br/>apps, web, files]
    Do --> Check[Checks the result]
    Check --> Agent
    Agent --> Voice([Speaks, moves, remembers])
```

Three rules shape the code:

- **She checks before she says "done".** For jobs with several parts, the code looks for the file or
  the window. The model's word is not enough.
- **She does not repeat a failure.** An action that changed nothing is not tried again unchanged.
- **One tool, one declaration.** Each ability is a single `register(...)` call in `core/toolset/`, and
  permissions, time limits, body language and the action log all read from it.

The module map, every setting and the diagnostic tools are in [the full guide](docs/GUIDE.md).

## Development

```bat
pip install -r requirements-dev.txt
python run_checks.py
pytest
```

`run_checks.py` drives whole conversations through the real agent with a scripted model, and runs on
every push. It cannot test a real screen or microphone; for that, use `doctor.bat` and `scorecard.bat`
on Windows.

If something goes wrong, run `doctor.bat` and
[open an issue](https://github.com/adarshadan/project-eva/issues) with the report it writes. Read the
report and any log before posting them, since they can contain what you said or had on screen.

## Licence and credits

Copyright 2026 Adarsha Dan. Released under the [Apache License 2.0](LICENSE).

The character is AvatarSample_B by the VRoid Project. Animation credits to pixiv Inc.'s VRoid Project.
The skills in `skills/library/` keep their own authors' licences, listed in
[NOTICE.md](skills/library/NOTICE.md).
