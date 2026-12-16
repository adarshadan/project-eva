# Eva's hearing: design

Written before tuning on the test set. Every rule is generic: no rule names a clip, an app or a sentence.

## The path
microphone (or a file, in tests) → capture (`voice._ContinuousListener` + `Endpointer`) → phrases → recogniser →
`core/hearing_turns.Ear` → turns that reach her brain (`Runtime.submit`), and overheard lines kept as context.

## 1. Words are not cut
- The run-up before a phrase stays (1 s pre-roll). The quiet after a phrase becomes the next phrase's run-up, since
  it can already hold the soft start of the next word.
- A phrase's loudness is measured on its speech, not its silence, so a one-word command is not dropped as faint.
- A sound must last about 0.13 s to keep a phrase open, so key clicks do not hold one open until the limit.
- The phrase limit no longer cuts mid-word. At the limit, the phrase is split at the quietest point of its last
  2 s, and the next piece is marked as the same turn, so the pieces reach her as one request.
- A phrase that stops mid-sentence ("can you", "remind me to") waits a moment for the rest (as before), and the
  rest joins it only when the same person is speaking.

## 2. Who is speaking
Each phrase is named `owner`, `eva` or `other`, from the sound, not the words (a "phone-band" test was tried
and dropped: calls carry high-band sound from distortion and room noise, and a Bluetooth headset makes the
owner phone-band too):
- **Eva**: she knows what she played. A phrase heard while she was speaking (or just after) is compared with
  her own output over the same time. If her output explains the phrase's loudness, it is her voice coming
  back. Her words in the text are a second check, as before.
- **Owner or other**: the owner's voice is learnt (enrolment, then every phrase she acts on) as a voice print
  from a pretrained speaker model (wespeaker ResNet34, ONNX, run on this PC; checked against a pinned SHA-256
  before it is loaded). A phrase is the owner's when its print is close to the owner's and it is not far
  fainter than the owner's voice. Under 0.8 s of speech the print is not trusted and the phrase counts as the
  owner's. Without the model, a spectral-shape print is used.
- **Two voices in one phrase**: a phrase is cut at its inner pauses, each piece printed, and split where
  neighbouring pieces are different voices; each piece is recognised on its own.
- **Over her voice**: when her output explains a phrase but it holds words she did not say and sound beyond
  her echo, those words are the person speaking over her.

## 3. Meant for Eva or not
- Eva's own voice, a call and other people are not talking to her, unless they say her name.
- The owner is talking to her when they say her name, or answer her within a few seconds of her finishing,
  or, when nobody else has been heard in the last 30 s, ask for something or ask a question.
- The owner thinking aloud ("where did I put my keys", "I'm almost done") or talking to someone else is not.
- A stop is always heard.

Lines not meant for her do not start a task. The last few are kept as context, so when she is next asked
something she knows what was being said around her.

## 4. Recognition
NVIDIA retired `canary-1b` (every call returned NOT_FOUND, so every phrase fell back to Google). Recognition
now uses a chain of NVIDIA models (`parakeet-tdt-0.6b-v2`, then `whisper-large-v3`). A model that is gone is
dropped for the session; the next model is tried at once, so one retired model never sends her to Google.

## 5. The chat window
The conversation reached the chat window only while it was open. A voice turn now opens it beside her
without taking the keyboard from the app in front.

## How changes are judged
`tools/audio_eval/harness.py` on the labelled set (`tools/audio_eval/build_set.py`, ≥ 2000 clips): cut words,
word error rate, speaker, addressed-to-Eva, and whether exactly the right turns reached her brain. A change is
kept only when the score improves and no metric gets worse.
