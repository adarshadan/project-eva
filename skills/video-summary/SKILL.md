---
name: video-summary
description: Use when the person wants to know what a video says (on any site), a summary of it, or an answer from it, given a link, the video on screen, or a title to find.
---

# Video summary

1. **Get the address.** From the person's message; or, if it is playing on screen, from the
   browser (`get_foreground_app` gives the window; `read_window_text` or `browser_extract` the
   address bar); or search for the title.
2. **Get the words.** `video_transcript(url)`: the captions the page publishes. If it has none,
   play the video and use `listen_internal_audio` to hear what is said, instead.
3. **Summarise.** Spoken: one sentence on what the video is, then the three to five points
   that matter, then any conclusion or recommendation it gives. If the person asked a specific
   question, answer only that, from the transcript.
4. **Longer notes on request.** Write them with the write-a-document skill: title, link, the
   points as short paragraphs, and timestamps if the person wants them.

Pitfalls
- A transcript of auto-generated captions has no punctuation and mishears names; don't quote
  it word for word and check proper nouns against the video title.
- Long videos are truncated in the result; say "from the first part" if `truncated` is true.
