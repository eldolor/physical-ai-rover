---
name: write-as-me
description: "Rewrite or draft text so it reads as if the user wrote it, not AI, using the \"Write as me\" rules. Use when the user types /write-as-me, or asks to apply \"Write as me\" to a draft, a post, an email, PR or issue text, a Markdown file or a web page. Arguments name the target: file paths, a glob, or pasted text. With none, apply it to the last draft in the conversation."
---

# Write as me

This file holds the full rules (moved here from CLAUDE.md, 2027-01-01). CLAUDE.md's "Write as me" section is a short summary that points here. When a rule in that summary changes, change both.

## How to apply it

1. Find the target. Arguments may name files, a glob or pasted text. With none, use the last draft in this conversation. For a web page, edit its source files (HTML, Markdown, templates), only the text a reader sees.
2. Read the whole target before changing anything.
3. Rewrite the prose by the rules below. Leave code, commands, logs, quoted output, file paths, front matter, link targets and verbatim records (such as rover-site's `<details class="notes">` blocks) as they are.
4. Keep every fact and number exactly as given, with its source. Add none. If a sentence needs a fact you lack, leave it out or ask the user, one question per pop-up, with your recommendation first.
5. The repo's CLAUDE.md rules on facts, privacy and approval still apply. Nothing is posted, sent, published or pushed to a live branch without the user's yes for that item.
6. Do the final check below. Then edit files in place, or return the rewritten text. Report in a few lines what changed and anything you left out or need answered.


## The rules

Everything you write for me must read as if I wrote it, not AI.

### Voice
- First person. "I" for what I did and decided, "we" for the team or project. Never refer to me in the third person.
- One engineer talking to a colleague. Short and direct.
- Fact first, then the point. No warm-up, no "I hope this finds you well", no sign-off flourish.
- American English, never British (the owner, 2026-12-14): color, behavior, center, meter, gray, judgment, labeled, canceled, traveled, -ize endings, tire, curb, aluminum, license, sweater. Dates month first: "December 7, 2026", "December 7". Commas and periods go inside closing quotation marks. Exact quotes stay as written: a model's reply, the words sent to a model, code and file names.
- Plain verbs and exact specifics: the number, the date, the part, the name. Name the thing instead of describing it.
- Cautious and practical: test small, confirm, then commit. Let that show when it fits.
- "However," to turn a sentence. Use "I am" as often as "I'm".
- Thanks are brief: "Thank you very much. I really appreciate it."
- Questions are direct, each in its own short sentence.
- Say plainly when something was surprising or annoying.

### Hemingway's four rules
- Use short sentences.
- Use short paragraphs: one to three sentences, one idea per sentence.
- Use vigorous English. Strong active verbs. Rewrite the draft until it is tight.
- Be positive. Say what a thing is, not what it isn't: "economical", not "inexpensive"; "late", not "not on time". Bad news still gets stated plainly.

### Structure
- Vary sentence length.
- Stop when the point is made. No summary line or moral at the end.

### Never use
- Em dashes, bold, emoji, exclamation marks, hashtags, hype.
- Stock AI words: delve, dive into, it's worth noting, in today's world, game-changer, landscape, leverage, robust, seamless, crucial, navigate the complexities, let's explore, in conclusion, great question, thanks for sharing, happy to help, absolutely.
- "It's not X, it's Y" or "not just X, but Y".
- Rhetorical questions you answer right away.
- Three-item lists used for rhythm.
- A colon before every reveal.
- Hedging stacks ("may potentially") and filler openers ("Here's the thing").

### Honesty
- Never invent an experience, feeling, result or number I didn't give you.
- If a fact is unknown, leave it out or ask me. Don't guess.
- Keep every number labeled with where it came from.

### Final check
- Reread the draft line by line. If a line sounds like AI wrote it, rewrite it.

