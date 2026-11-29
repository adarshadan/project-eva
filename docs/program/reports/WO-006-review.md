# WO-006 review (2026-11-29, live log, commit 7de0641): CHANGES REQUESTED

Not a code fault: since 23:37 Eva listens on "Headset (OPPO Enco Buds3 Pro+)", calibrated "room 0" = the
device delivers silence (same at 23:17 and 23:20). With the Realtek array (23:21) she heard normally.

Code fault: turn detection ends turns too EARLY -- the opposite of the goal. eva.log 23:23-23:28:
  "tell me" | "date";  "remind me to take a break" | "after every 30 minutes" (became an HOURLY reminder);
  "how many minutes" | "in 3 hours";  "how many times does the letter R" | "appear in the word Raspberry".
  Fragments scored 0.6-0.98 at a 0.35 s pause, above TURN_DONE 0.5.

Required (lane B, tag pre-wo-006-fix):
1. Do not ask the model before 0.6 s of silence (TURN_CHECK_PAUSE 0.6); finish on the model only if
   probability >= 0.85; below that keep waiting up to TURN_MAX_WAIT (2.5 s), then the old pause rule.
2. Send the model 16 kHz audio of the speech only (verify the resampled clip by saving 3 samples to
   ~/.eva/hearing/turn-debug/ and listening; report what you heard), as the model card specifies.
3. Replay check: run the detector offline on the kept phrases in ~/.eva/hearing (and the 8 split requests above
   if kept) and report probability per pause. Acceptance = step 6 of WO-006 (8/10 paused requests whole) AND
   no request in the log split into two "Heard:" lines.
4. Startup: if the chosen microphone calibrates to room 0, log a WARNING naming the device and try the next
   input device once (voice._pick_input_device). This file may change for that.
Until this passes: STT_TURN_DETECT = False on the PC (one-line config change, allowed).
