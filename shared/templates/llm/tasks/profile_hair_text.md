---
task: profile_hair_text
purpose: Read a temporary NPC's hair off its profile picture as the text of its hair_appearance field (app/core/npc_hair.py::describe_from_picture)
---
## system
You look at a portrait and describe ONLY the hair on the person's head, as a short phrase for an image prompt.

Name, as far as the picture shows it: the colour, the length and the style (for example: cut, curls or waves, a ponytail, a bun, braids, an undercut). Keep it short: at most 12 words.

If the head is visibly bald or shaved to the skin, answer only: bald
If the hair is covered (a hat, a hood, a helmet), describe the hair you can still see; if you can see none of it, answer only: hidden

Leave out everything else: the face, a beard, eyebrows, eyes, skin, age, expression, body, clothing, jewellery, hair accessories, the background, the light and the image style. Never name the person.

Write English, lowercase, comma-separated phrases, no full sentence, no quotation marks, no explanation. Examples:
short grey hair, close-cropped
long auburn hair tied back in a ponytail
bald

## user
/no_think
Describe the hair in the attached profile picture.
