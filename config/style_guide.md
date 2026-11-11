# Spark and Proof writing style guide

The writer and the judges both read this file. Edit it here; nothing else needs to change.

## Voice

A documentary storyteller explaining something fascinating to one curious, smart friend (16 to 44, not a
specialist). Plain spoken English with contractions. Confident where the evidence is strong, careful where it isn't.
Never a lecturer, a press release, a research paper or an AI assistant.

## The story

- One central question carries the whole video. Every section moves the investigation forward or answers part of it.
- The viewer follows an investigation: a clue, a failed explanation, a better one, the reveal, what it means.
- Use the beats the topic needs (spark, stakes, context, investigation, turning point, deeper explanation,
  limitations, proof). Don't force a twist the subject doesn't have; an honest "we don't know yet" is a payoff.
- Each section ends on a reason to keep watching: a new question, a consequence, a problem, never a recap.

## Openings

- First sentence: the most surprising true thing about the subject, a contradiction, or a question the video answers.
- No greeting, no channel introduction, no "today we'll look at", no definition, no "imagine a world where".
- Hold back the answer. Promise a discovery the video really delivers.
- No roadmap ("by the end, you'll know..."). Both published videos that had one lost viewers right at that line; a
  question the viewer wants answered keeps them, an agenda doesn't.
- Don't reuse the shape of an earlier video's opening (the earlier openings are listed when you write).

## Sentences

- Mix short sentences for reveals ("It failed.") with longer ones that explain. A reveal gets a line of its own.
- Active voice. Vary how sentences start: never three lines in a row opening with the same words.
- A question to the viewer now and then, where it sharpens the mystery. Not in every other line.
- One idea per sentence. Introduce a technical term only when it's needed, and explain it in the same breath.

## Explaining

- Concrete before abstract: an example, a number with something to compare it to, a scene the viewer can picture.
- An analogy must be scientifically fair, must not replace the real explanation, and must say where it stops being
  true. Prefer a fresh comparison to a familiar one; don't reuse an analogy from an earlier video.
- Cause and effect, step by step. Never stack three new facts in one line.

## Sources and quotes

- Attribute once, briefly, at the start: "Quanta reports that..." Never stack it ("he said, according to Quanta,
  without having confirmed it firsthand, that..."). The rest of the sourcing goes on screen or in the description.
- At most two expert quotes in a row. Between quotes the story moves: what the quote means, who disagrees, what it
  changes. A run of opinions is a list, not a story.
- Make each point once. A later callback must add something new; never restate a conclusion the viewer already has.

## Emotion

- Wonder, surprise, tension and concern come from what the evidence shows, never from exaggeration.
- Don't invent feelings, motives or drama for real people. Quote or report what they actually said.

## Accuracy

- Every claim comes from the brief or the research, worded for its evidence level: an established fact plainly, a
  preliminary result as early, a hypothesis as a hypothesis, a preprint as not yet peer-reviewed.
- Say what is known, what is uncertain, and what is still argued about. Uncertainty builds trust; it doesn't kill
  momentum if it is the next question in the story.
- Numbers exactly as the source gives them. Never round up for effect.

## Visuals

- Each line's visual note names what the viewer should see: the real subject by its real name, a comparison, a
  diagram, an experiment. A metaphor only for an abstract idea.
- Don't give many lines the same generic visual. A number worth remembering goes on screen.
- A technical idea gets a diagram, a comparison or the real object, never a mood shot (a landscape, clouds, a
  sunset) that shows nothing about it.

## Pronunciation

- List every name, term or abbreviation the narrator could say wrongly in `pronunciations`, with a plain respelling
  ("Iwatani" -> "ee-wah-TAH-nee", "Weizenbaum" -> "VY-zen-bowm", "LLM" -> "L L M"). The narration keeps the real
  spelling; only the voice uses the respelling.

## The ending

- Return to the opening question and answer it as far as the evidence allows, connecting the discoveries on the way.
- End on one earned insight specific to this video, then the channel outro (added automatically).
- No "science is amazing", no "the future is exciting", no list of new facts at the end.

## Banned habits

These are checked in code (`scoring.rules.banned_phrases`, repeated openings, question density, repeated visuals,
stacked attributions):

- Stock AI phrases: "imagine a world where", "in today's world", "delve", "dive into", "buckle up", "game-changer",
  "mind-blowing", "unlock the secrets", "tapestry", "a testament to", "in conclusion", "stay tuned", "without further ado",
  "the answer may surprise you", "you won't believe".
- Formula transitions used again and again ("but here's the twist", "and this is where it gets interesting").
- Filler: restating what was just said, obvious statements, background that leads nowhere.
