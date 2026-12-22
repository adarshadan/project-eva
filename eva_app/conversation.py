"""She is there while you talk: the moments of a conversation (voice.on_person) wired to her voice and body.

She looks up when you begin, nods at a breath in a longer sentence, stops the instant you talk over her, thinks
while your words are being recognised, and picks up her own line if it was only a cough or a "mm-hm"."""
import logger

log = logger.get_logger("__main__")


def install(ctx):
    import config
    import voice
    avatar, bridge, speaker, agent = ctx.avatar, ctx.bridge, ctx.speaker, ctx.agent
    speaker.person_speaking = voice.person_speaking       # a paused line waits while you are still talking
    state = {"attending": False}

    def body(kind):
        """Only when she has nothing else in her hands: a task's own pose is not taken away."""
        if not config.PRESENCE or agent.busy:
            return
        if kind == "start":
            state["attending"] = True
            bridge.fire(lambda: (avatar.set_avatar_state("listening"), avatar.set_activity("listening")))
        elif kind == "pause":
            bridge.fire(avatar.acknowledge)
        elif kind == "end" and state["attending"]:
            bridge.fire(lambda: avatar.set_activity("thinking"))
        elif kind == "nothing" and state["attending"]:
            state["attending"] = False
            bridge.fire(lambda: (avatar.set_avatar_state("idle"), avatar.set_activity("idle")))

    def on_moment(kind):
        if kind == "over":
            if speaker.yield_floor():
                log.info("Somebody is talking over her -- she stops and listens.")
                bridge.fire(lambda: (avatar.set_avatar_state("listening"), avatar.set_activity("listening")))
            return
        if kind == "nothing" and speaker.holding():
            log.info("No words for her in that -- she carries on where she was.")
            voice.false_alarm()
            speaker.resume_floor()
            bridge.fire(lambda: avatar.set_activity("idle"))
            return
        body(kind)

    voice.on_person(on_moment)
