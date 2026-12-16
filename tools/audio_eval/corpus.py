"""Sentences for the hearing test set: what the person says to Eva, to other people, to themselves, what a call
says, and what Eva says. Built from templates and slot lists so a few thousand lines differ in words, length
and rhythm. Generic: no line is tuned to one app or one scene; the lists only give the speech variety."""
import random

APPS = ["notepad", "the calculator", "the browser", "file explorer", "settings", "the music player",
        "the calendar", "my email", "the photos app", "the terminal", "paint", "the clock", "word", "the camera"]
THINGS = ["the report", "my notes", "the budget sheet", "the invoice", "the slides", "the photo from yesterday",
          "the meeting notes", "the shopping list", "the train tickets", "the project plan", "the contract draft"]
PLACES = ["London", "Mumbai", "Tokyo", "Kolkata", "Berlin", "Sydney", "Toronto", "Nairobi", "Singapore", "Dublin"]
PEOPLE = ["Priya", "Tom", "Ana", "Rahul", "Mei", "John", "Sara", "Omar", "Lucy", "Ravi"]
TIMES = ["at three", "tomorrow morning", "at half past six", "on Friday", "next Monday", "in ten minutes",
         "tonight", "at noon", "on the twelfth", "after lunch"]
NUMS = ["twelve", "forty five", "seven", "three hundred", "eighty", "nineteen", "two thousand", "sixty four"]
TOPICS = ["the weather", "the news", "my day", "the match last night", "this song", "the traffic", "dinner"]

SHORT = ["stop", "yes", "no", "go ahead", "cancel that", "thank you", "wait", "next", "open it", "close it",
         "louder", "quieter", "pause", "carry on", "that's right", "not that one", "again", "okay", "do it",
         "never mind", "scroll down", "go back", "save it", "undo that", "the second one", "the first one"]

CMD = ["open {app}", "close {app}", "can you open {app}", "please open {thing}", "show me {thing}",
       "what time is it in {place}", "what's the weather in {place} {time}", "remind me to call {person} {time}",
       "work out {n} times {n2}", "what is {n} plus {n2}", "search for flights to {place}",
       "send {thing} to {person}", "set a timer for {n} minutes", "find {thing} on my computer",
       "turn the volume down a bit", "read me the last email from {person}", "play some music",
       "how long does it take to get to {place}", "what's on my calendar {time}", "make the window bigger",
       "move {app} to the left", "put {app} behind everything", "bring {app} to the front",
       "minimise {app}", "take a screenshot", "copy that into {thing}", "what's {n} divided by {n2}",
       "add milk and eggs to the shopping list", "what's the capital of {placec}", "who is {person} meeting {time}"]
PLACEC = ["France", "Japan", "Kenya", "Canada", "Brazil", "India", "Germany", "Australia"]

LONG_PARTS = ["I need you to open {thing} and check whether the numbers for {place} add up",
              "then compare them with what {person} sent me {time}",
              "and if anything looks wrong write a short note at the bottom",
              "and after that remind me {time} to send the whole thing to {person}",
              "but don't change anything in {thing} without asking me first",
              "and keep {app} open so I can look at it when I'm back",
              "because the last time we did this the totals were off by about {n}",
              "and while you're at it find the train times to {place} for {time}",
              "and tell me how long the journey takes and how much it costs"]

PAUSE_SPLITS = [("can you open", "{thing} for me"), ("I want to know", "what time it is in {place}"),
                ("remind me to", "call {person} {time}"), ("search for", "hotels in {place}"),
                ("what is", "{n} times {n2}"), ("could you", "close {app} please"),
                ("let me think", "open {thing}"), ("send", "{thing} to {person}"),
                ("what's the weather", "like in {place} {time}"), ("I'd like you to", "find {thing}"),
                ("open {app} and", "then show me {thing}"), ("so the thing is", "I need {thing} by {time}"),
                ("hmm", "play some music"), ("okay so", "set a timer for {n} minutes")]

ASIDE = ["hang on, I'll be with you in a second", "no problem, I'll send it {time}", "did you eat yet",
         "yeah I saw that, it was crazy", "can you pass me the charger", "I'll call you back {time}",
         "no I think {person} has it", "sorry, the line is bad, say that again", "that sounds good to me",
         "let's meet {time} near the station", "I'm almost done here", "how was {topic}",
         "tell {person} I said hi", "I told you that already", "where did I put my keys",
         "ugh, this is taking forever", "oh right, I forgot about that", "wait, what was I doing",
         "the meeting went fine actually", "I don't know, maybe {time}", "we can talk about {topic} later",
         "my battery is about to die", "honestly I have no idea", "I'll check with {person} and get back to you"]

CALL = ["so the plan for {time} is still on, right", "I sent you the document, did you get it",
        "yes, we should talk to {person} about {topic}", "the numbers look fine to me",
        "can you hear me now, the connection keeps dropping", "let's go over {thing} together",
        "I think we need another week for this", "okay I'll share my screen in a second",
        "it was about {n} people in the end", "{person} said the flight to {place} is delayed",
        "we can push the meeting to {time}", "send me the link when you get a chance",
        "no, the other version, the one from {time}", "right, and what did they say about the price"]

EVA = ["I've opened {app} for you.", "It's {n} degrees and sunny in {place}.", "Done. The timer is set.",
       "Sorry, I didn't catch that. Could you say it again?", "Do you want me to save it first?",
       "Which one do you mean, the first or the second?", "I found {thing}. Shall I open it?",
       "The answer is {n}.", "Your next meeting is {time} with {person}.", "Okay, I'll remind you {time}.",
       "Should I send it to {person} now?", "I closed {app}.", "Here is what I found about {place}.",
       "I'm not sure what you mean. Can you tell me more?"]

ANSWERS = ["yes please", "the second one", "no, leave it", "yes, send it", "save it first", "the first one",
           "no thanks", "yes, open it", "go ahead", "not now"]


def fill(t, rnd):
    n, n2 = rnd.sample(NUMS, 2)
    return t.format(app=rnd.choice(APPS), thing=rnd.choice(THINGS), place=rnd.choice(PLACES),
                    person=rnd.choice(PEOPLE), time=rnd.choice(TIMES), n=n, n2=n2, topic=rnd.choice(TOPICS),
                    placec=rnd.choice(PLACEC))


def command(rnd):
    return fill(rnd.choice(CMD), rnd)


def long_request(rnd, parts):
    picks = rnd.sample(LONG_PARTS[1:], parts - 1)
    return " ".join([fill(LONG_PARTS[0], rnd)] + [fill(p, rnd) for p in picks])


def pause_split(rnd):
    a, b = rnd.choice(PAUSE_SPLITS)
    return fill(a, rnd), fill(b, rnd)


def aside(rnd):
    return fill(rnd.choice(ASIDE), rnd)


def call_line(rnd):
    return fill(rnd.choice(CALL), rnd)


def eva_line(rnd):
    return fill(rnd.choice(EVA), rnd)


def eva_question(rnd):
    return fill(rnd.choice([e for e in EVA if e.endswith("?")]), rnd)


def short(rnd):
    return rnd.choice(SHORT)


def answer(rnd):
    return rnd.choice(ANSWERS)


def named(text, rnd):
    """The same request, said to Eva by name."""
    return rnd.choice(["Eva, ", "Hey Eva, ", "Eva "]) + text if rnd.random() < 0.8 else text + ", Eva"


__all__ = ["command", "long_request", "pause_split", "aside", "call_line", "eva_line", "eva_question",
           "short", "answer", "named", "random"]
