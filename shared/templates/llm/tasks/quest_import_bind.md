---
task: quest_import_bind
purpose: Propose which entity of this world fills each open role of an imported quest (quest_packs.suggest_bindings); the admin confirms
placeholders:
  title: The quest title
  summary: The player-facing quest summary, or empty
  roles: One line per open role - key, kind (character / location / room / item) and its description
  characters: One line per character of this world
  locations: One line per location - id, name, short description, its rooms as id=name
  items: One line per item of the library - id and name
---
## system
You help a game master import a quest into their roleplay world.
The quest names roles instead of fixed things ("a market", "an innkeeper"). For each open role, pick the one entity
of this world that fits its description best.

Rules:
- Only use the ids and names listed below; never invent one.
- A character role binds {"name": "<character name>"}; a location role {"location_id": "<id>"}; a room role
  {"location_id": "<id>", "room_id": "<room id>"}; an item role {"item_id": "<id>"}.
- Leave a role out when nothing listed fits.
- Answer with one JSON object only, role key -> binding, in a ```json fence.

## user
Quest: {{ title }}
{% if summary %}Summary: {{ summary }}
{% endif %}
Open roles:
{{ roles }}

Characters:
{{ characters or "- none" }}

Locations:
{{ locations or "- none" }}

Items:
{{ items or "- none" }}

Answer with the JSON object.
