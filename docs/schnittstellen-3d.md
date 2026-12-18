# Schnittstellen 3D — der Vertrag zwischen Server und beiden Renderern

Dieses Dokument ist der **Payload-Vertrag** zwischen dem Server und den ZWEI
Lesern, die seine Szenen zeichnen: der Grundriss-Vorschau im Game-Admin
(`frontend/`, über das Paket `@anima/scene-render`) und dem nativen
Godot-Client (`native/`, eine C#-Portierung derselben Regeln, geprüft über die
handhergeleiteten Vektoren unter `shared/test-vectors`). Leitsatz: **der Server
rechnet, die Clients stellen dar** — und seit der Client-Ausführung (E3) mit
verteilten Rollen: der Server entscheidet, **was** geschieht und **wann**
(Aufträge auf der Bewegungsuhr), der Client spielt, **wie** es aussieht (§ A11b).
Geteilte Geometrie liegt im Paket `@anima/scene-render`, nie zweimal in einer
App; der native Client portiert sie und hält sie über dieselben Vektoren gleich.

**Wie dieses Dokument zu lesen ist**

* **Präambeln v4/v5/v6** — drei nummerierte Beschlusslisten. Sie
  überschreiben ausdrücklich alles Folgende, wo es widerspricht, und zwar
  in der Reihenfolge **v6 vor v5 vor v4 vor Teil A/B/C**. Deshalb stehen sie
  vorn und nicht im Anhang.
* **Teil A** — die Welt: Karte, Reise, Fog, Boden, Terrain, Modelle,
  Animation. **Teil B** — das Szenen-Rezept einer einzelnen Location.
  **Teil C** — Ergänzungen zu A und B, nach Thema sortiert.
* **Die §-Nummern sind stabil.** Code-Kommentare und Smokes verweisen auf
  sie (über zweitausend Stellen). Eine Nummer wird nie neu vergeben; ein
  entfallener Abschnitt behält seine Nummer als Stub (§ A18–A20).
* **Historie steht im Anhang**, nicht in den Abschnitten: der
  Änderungsverlauf am Ende löst jede Verweisung der Form
  „Nachtrag <Datum>“ auf und sammelt die gestrichenen Abschnitte.
* **Verifikation ist Arithmetik, nie ein Screenshot** (§ B5a). Jede Zahl
  eines Smokes wird im Docstring von Hand aus diesem Vertrag hergeleitet.
* Der Vertrag selbst wird von `scripts/smoke_docs_schnittstellen_3d.py`
  geprüft: keine doppelte §-Nummer, kein toter §-Verweis aus dem Code, und
  die Feldlisten von Worldmap- und Szenen-Payload gegen den Server.


JSON-Antworten können gzip-komprimiert mit schwachem ETag (`W/"…"`) kommen. Clients schicken den
ETag beim Revalidieren unverändert in `If-None-Match` zurück; der Server vergleicht schwach
(`http_files.etag_matches`).

## Near loading (P4 A) — client only

Known places (`places`) retain metadata, labels, entry offers and panel data from
worldmap and `/world/locations`, independently of mounted scenes (`residency`).
The client alone chooses `near`, `far` and `gone`; no server payload changes.
`far` retains a low shell without indoor details; `gone` has no client scene.
Walking, offered entry, boot arrival and teleports wait for `near` readiness
(`native/Core/Embody/Readiness.cs`, `native/World/WorldBuilder.Readiness.cs`).
A pending teleport blocks movement and position reports; a fresh server point
replaces it before echo/distance suppression. Pins have independent owners
(boot, current, travel, open, approach, teleport, entry).
Seat markers/surfaces belong to the near detail and are read only in `near`; the
server remains authoritative for seated state.
The optional performance overlay reports the worst raw frame interval since reset.
(The GLB leases of the deleted browser scene are gone — see the appendix
„Ersatzlos gestrichene Abschnitte“.)

## Player sync: `GET /events/sync` (P4 B)

This authenticated, same-origin SSE endpoint is implemented by the pure ASGI
layer `app/core/sync_stream.py`, not a router route. It owns receive/send and
disconnect cancellation, inside gzip and outside the BaseHTTPMiddleware layers.
The stream carries invalidation topics, never game data; clients refetch the
existing fog-filtered endpoints. `/events/state-stream` remains admin-only.

Topics are `presence` (visible character changes), `scene` (perceived scene
changes), `notices` (notifications and badges), `self` (own state and belongings),
and `world` (world structure and map event markers). Recipients follow perceivability: the avatar,
avatars at the old/new location, explicit perceivers, or party members resolved
to avatar names before fan-out. `AtLocation("")` matches nobody. `Everyone` is
reserved for world structure, the public Instagram feed, global world events
(public through `/play/news`), and rules without location or character binding.
Private or internal activity is outside these exceptions. In-game location/room writers use `sync_world=False` and local signals;
admin structure edits use `sync_world=True`. Phone changes notify their owners;
all public feed saves/deletions emit `notices` to everyone. Rule edits compare
old/new bindings, and world events notify affected old/new locations. Hidden
room items do not signal other rooms; mind changes address their owners.
Rules and events also emit `scene` and `world` to the same recipients. Movement
and room changes add `notices` for the moving avatar only. Relationship writes
add `presence` for the pair only; profile images emit `presence` and `self`.

Normal frames have the form `data: {"topics":["presence"],"resync":false}`.
Changes are bundled in 250 ms windows. The first message has `resync: true`
and all topics; queue overflow (limit 64 entries) and binding changes also
produce a resync. Idle heartbeats are `event: ping` with `data: {}` every 15 s. Session validity and
avatar/location binding are checked every 60 s without extending the session;
an invalid session receives `event: bye` with `{}` and the stream closes.
The initial connection may refresh the session cookie before headers are sent.
Consumers lagging more than 30 s are disconnected (watchdog every 5 s).
Headers include `Cache-Control: no-cache` and `X-Accel-Buffering: no`;
the initial retry hint is 5000 ms.

Game-Admin and HUD each have one `syncHub` EventSource and one `pollCore`
(`packages/player-ui`); the native client ports both (`native/Core/Sync/SyncStream.cs`,
`native/Core/Sync/PollScheduler.cs`, whose only entry is `PollSpec.Worldmap3d`
with `RunHidden`). Every resync
signals all subscribers through their endpoint budget; all except the first
resync also advance the binding generation. Old-generation results and errors
are discarded and refetched, and cached data is cleared without blanking the
current UI. Only current-generation worldmap results reach `applyWorldMap`,
which also checks the show-all view revision. Same-name re-login restarts the
hub after `bye`, synchronously advancing the generation before new subscribers mount. In the native
client, a session end or "Back to title" reloads its scene and returns to the login
(`native/App/MainSession.cs`), so a user change starts a fresh hub.

Connected polling starts only after the first resync. After 35 s without a frame,
the hub closes the stream, restores normal polling, and reconnects with 5–60 s backoff.

Intervals and minimum request spacing from `SYNC_ENDPOINTS` (seconds):

| Key | Topics | Without stream | Connected | Minimum spacing |
|---|---|---|---|---|
| `scene` | presence, scene | 5 | 20 | 5 |
| `others` | presence | 5 | 20 | 5 |
| `notices` | notices | 5 | 30 | 5 |
| `badges` | notices | 20 | 30 | 20 |
| `self` | self | 5 | 30 | 5 |
| `belongings` | self | 5 | 30 | 5 |
| `mind` | self | 10 | 30 | 10 |
| `quests` | notices | 15 | 30 | 15 |
| `worldmapPlayer` | presence, world | 10 | 20 | 10 |
| `worldmap3d` | presence, world | 3 | 6 | 3 |

Minimum spacing is never shorter than the pre-P4 interval, including under
sustained signals. Pushes and periodic polls share the budget; concurrent fetches are serialized,
and signals during a fetch schedule one trailing fetch. Explicit refresh is
immediate and loss-free, including in hidden tabs. Hidden tabs defer push and
periodic work until visible, except the native client's `worldmap3d` (`runHidden: true`).
The existing 120 s locations fallback remains;
worldmap signatures trigger locations, terrain, height, exploration and world
prop updates. Wilderness changes and rules whose force changes only with time
remain covered by polling. `NewsPanel`, `PhonePanel` and `ScenesRecap` still
have independent intervals. An actual SSE chunk through Vite is checked during
user acceptance; the proxy smoke checks forwarding configuration only.

## Inhalt

- [Präambel v6 — „Gebiete“ (2026-08-19)](#präambel-v6-gebiete-2026-08-19)
- [Präambel v5 — EIN Rahmen, EIN Maßstab, EIN Anker (2026-07-28)](#präambel-v5-ein-rahmen-ein-maßstab-ein-anker-2026-07-28)
- [Präambel v4 — der Neuschrieb (2026-07-24)](#präambel-v4-der-neuschrieb-2026-07-24)
- [Teil A — Ist-Vertrag (konsolidiert)](#teil-a-ist-vertrag-konsolidiert)
  - [A1. Freie Weltkarte (Meter)](#a1-freie-weltkarte-meter)
  - [A2. Die Platzierungsketten (heute drei — v4 vereinheitlicht sie, § B2)](#a2-die-platzierungsketten-heute-drei-v4-vereinheitlicht-sie-b2)
  - [A3. Standhöhen & Figuren-Maßstab — Klärung der 0,12-Frage](#a3-standhöhen-figuren-maßstab-klärung-der-012-frage)
  - [A3a. Kleidungs-Meshes (Garments) im Charakter-GLB](#a3a-kleidungs-meshes-garments-im-charakter-glb)
  - [A4. Raum-Rezept `GET /play/rooms/{room_id}/recipe`](#a4-raum-rezept-get-playroomsroom_idrecipe)
  - [A5. Outdoor-Räume (`always_visible`)](#a5-outdoor-räume-always_visible)
  - [A6. Gebäude-Grundriss, Etagen, Fahrstuhl (AV3D-12)](#a6-gebäude-grundriss-etagen-fahrstuhl-av3d-12)
  - [A7. Modelle & Meta-Endpunkte](#a7-modelle-meta-endpunkte)
  - [A8. Animation & Aktivität](#a8-animation-aktivität)
  - [A8a. Paar-Interaktionen — zwei Figuren, ein Clip-Paar, ein Anker](#a8a-paar-interaktionen-zwei-figuren-ein-clip-paar-ein-anker)
  - [A9. Terrain & Oberflächen (AV3D-13 v2)](#a9-terrain-oberflächen-av3d-13-v2)
  - [A9a. Welt-Props — einzeln gesetzte Props auf der Weltebene (E2.2)](#a9a-welt-props-einzeln-gesetzte-props-auf-der-weltebene-e22)
  - [A9b. Prop-Boxen — die Streu wächst nicht durch eine Bank](#a9b-prop-boxen-die-streu-wächst-nicht-durch-eine-bank)
  - [A10. Kamera & Steuerung (Referenz, unverändert)](#a10-kamera-steuerung-referenz-unverändert)
  - [A11. Reise-Payload — server-autoritative Bewegung als Meter-Polyline](#a11-reise-payload-server-autoritative-bewegung-als-meter-polyline)
  - [A11a. `model_sig` — die Modell-Signatur reist im Worldmap-Poll](#a11a-model_sig-die-modell-signatur-reist-im-worldmap-poll)
  - [A11b. Auftrag (`order`) — Bewegungsaufträge (E3)](#a11b-auftrag-order-bewegungsaufträge-e3)
  - [A12. Fog of War im Worldmap-Payload](#a12-fog-of-war-im-worldmap-payload)
  - [A13. Die Grundfläche ist ein Raum](#a13-die-grundfläche-ist-ein-raum)
  - [A14. Der Sperr-Zustand kommt vom Server](#a14-der-sperr-zustand-kommt-vom-server)
  - [A15. Plausibilitäts-Meldung — `POST /play/pos` — Melderegel seit 2026-12-08 (Client-Ausführung E4)](#a15-plausibilitäts-meldung-post-playpos-melderegel-seit-2026-12-08-client-ausführung-e4)
  - [A16. Ein Boden — Höhe, Material und Wasser der offenen Welt](#a16-ein-boden-höhe-material-und-wasser-der-offenen-welt)
  - [A17. Die Fernkulisse — `backdrop` im Worldmap-Payload](#a17-die-fernkulisse-backdrop-im-worldmap-payload)
  - [A18–A20. Entfällt seit 2026-08-21 — zusammengezogen in § A16](#a18a20-entfällt-seit-2026-08-21-zusammengezogen-in-a16)
  - [A21. Items in der Welt — `GET /play/locations/{location_id}/items`](#a21-items-in-der-welt-get-playlocationslocation_iditems)
- [Teil B — Ziel-Vertrag v4: das Szenen-Rezept](#teil-b-ziel-vertrag-v4-das-szenen-rezept)
  - [B1. `GET /play/locations/{location_id}/scene`](#b1-get-playlocationslocation_idscene)
  - [B1a. Der Poll: `ETag`/`304` und der Eingabe-Cache](#b1a-der-poll-etag304-und-der-eingabe-cache)
  - [B2. Die EINE Platzierungs-Routine](#b2-die-eine-platzierungs-routine)
  - [B2a. Größenabgleich Diorama ↔ Props ↔ Figuren — EIN Maßstabsgesetz](#b2a-größenabgleich-diorama-props-figuren-ein-maßstabsgesetz)
  - [B3. Draft-Vorschau für den Admin](#b3-draft-vorschau-für-den-admin)
  - [B4. Server-vermessene Meshes (Ausbaustufe)](#b4-server-vermessene-meshes-ausbaustufe)
  - [B5. Rollen ab v4](#b5-rollen-ab-v4)
  - [B5a. Verifikation: Arithmetik statt Screenshots](#b5a-verifikation-arithmetik-statt-screenshots)
  - [B6. Divergenz-Fixliste](#b6-divergenz-fixliste)
- [Teil C — Ergänzungen zum Vertrag, nach Thema](#teil-c-ergänzungen-zum-vertrag-nach-thema)
  - [C1. Wände, Türen und Schwellen](#c1-wände-türen-und-schwellen)
    - [Eine Wand, ein Besitzer (Kontur vs. Raumhülle)](#eine-wand-ein-besitzer-kontur-vs-raumhülle)
    - [Eine Tür ist ein LOCH, kein Schlitz — der Sturz (§ B1)](#eine-tür-ist-ein-loch-kein-schlitz-der-sturz-b1)
    - [Das TÜRBLATT — eine Tür ist von außen SICHTBAR (§ B1)](#das-türblatt-eine-tür-ist-von-außen-sichtbar-b1)
    - [Tür-Props + Slots (v5) (§ B1/B2)](#tür-props-slots-v5-b1b2)
  - [C2. Treppen und Fahrstuhl](#c2-treppen-und-fahrstuhl)
    - [TREPPEN — man geht in den ersten Stock (§ A6/B1)](#treppen-man-geht-in-den-ersten-stock-a6b1)
    - [TREPPEN v2 — der Lauf ist DATEN, der Boden bekommt ein Loch (§ A6/B1)](#treppen-v2-der-lauf-ist-daten-der-boden-bekommt-ein-loch-a6b1)
    - [TEXTUREN für Treppe und Fahrstuhl, die Treppe ist eine TREPPE (v13) (§ A6/B1)](#texturen-für-treppe-und-fahrstuhl-die-treppe-ist-eine-treppe-v13-a6b1)
  - [C3. Props, Varianten und Modelle](#c3-props-varianten-und-modelle)
    - [Ein Prop, mehrere Modell-Varianten (§ B2)](#ein-prop-mehrere-modell-varianten-b2)
    - [Maß, Motiv, Einsinken und Marker gehören der VARIANTE — die Nutzlast bleibt Zeichen für Zeichen gleich (§ B2/§ A9/§ A9a)](#maß-motiv-einsinken-und-marker-gehören-der-variante-die-nutzlast-bleibt-zeichen-für-zeichen-gleich-b2-a9-a9a)
    - [Dach-Modelle (`roof_only`) (§ B1/B2)](#dach-modelle-roof_only-b1b2)
    - [Ein Prop steht überall gleich tief — `ground_offset_m` (§ B2/§ A9/§ A9a)](#ein-prop-steht-überall-gleich-tief-ground_offset_m-b2-a9-a9a)
    - [Ein Prop steht auf einem Prop, und ein Prop darf halb sein (§ B2)](#ein-prop-steht-auf-einem-prop-und-ein-prop-darf-halb-sein-b2)
    - [Bild-Props (v5) — das Bild reitet auf der VARIANTE (§ B2)](#bild-props-v5-das-bild-reitet-auf-der-variante-b2)
    - [Bild-Props v2 — Flächen, Türblatt und Orientierung gehören zur MODELLDATEI (§ B2)](#bild-props-v2-flächen-türblatt-und-orientierung-gehören-zur-modelldatei-b2)
    - [Oberflächen-Raster (v6) (§ B2)](#oberflächen-raster-v6-b2)
  - [C4. Plätze und Marker](#c4-plätze-und-marker)
    - [Marker sprechen PLATZ-TYPEN (v7) (§ B)](#marker-sprechen-platz-typen-v7-b)
    - [Ein Platz-Typ ist eine KÖRPERFORM (v11) (§ A4/§ B)](#ein-platz-typ-ist-eine-körperform-v11-a4-b)
  - [C5. Wasser und Uferrelief](#c5-wasser-und-uferrelief)
    - [Ein Wasser-Gesetz — W1 (Server) (§ A16.3 / § A16.7 / § A16.8 / § B1)](#ein-wasser-gesetz-w1-server-a163-a167-a168-b1)
    - [Ein Wasser-Gesetz — W2 (Client) (§ A16.3 / § A16.7 / § A19 Nr. 5 / § G4)](#ein-wasser-gesetz-w2-client-a163-a167-a19-nr-5-g4)
    - [Kein Relief am Wasserrand, und der Spiegel folgt seiner Achse überall — W5d (§ A16.3 / § G4)](#kein-relief-am-wasserrand-und-der-spiegel-folgt-seiner-achse-überall-w5d-a163-g4)
    - [Das reliefreie Band bekommt sein eigenes Maß — W5e (Server) (§ A16.3 / § G4)](#das-reliefreie-band-bekommt-sein-eigenes-maß-w5e-server-a163-g4)
    - [Das Wasser-Raster — Wasser v2, K-A E1/E2 (§ A16.5 / § G2 / § G4)](#das-wasser-raster-wasser-v2-k-a-e1e2-a165-g2-g4)
    - [Das Wasser-Raster nennt seine ART pro Texel — die zweite Hälfte von F-A (§ A16.5)](#das-wasser-raster-nennt-seine-art-pro-texel-die-zweite-hälfte-von-f-a-a165)
    - [Der Rückbau der Ufer-Wächter — Wasser v2, K-A E6 (Server) (§ A16.3 / § G4)](#der-rückbau-der-ufer-wächter-wasser-v2-k-a-e6-server-a163-g4)
    - [Zwei Sichtbefunde am K-A-Wasser — Schaum-Deckung und Vorhang-Verdeckung (Client) (§ B5a)](#zwei-sichtbefunde-am-k-a-wasser-schaum-deckung-und-vorhang-verdeckung-client-b5a)
    - [Die vier Befunde am K-A-Wasser — der `sd`-Kanal, das gehobene Ringband und der Fließ-Rahmen (§ A16.5 / § B5a)](#die-vier-befunde-am-k-a-wasser-der-sd-kanal-das-gehobene-ringband-und-der-fließ-rahmen-a165-b5a)
- [Anhang — Änderungsverlauf](#anhang-änderungsverlauf)
  - [Ersatzlos gestrichene Abschnitte](#ersatzlos-gestrichene-abschnitte)
    - [Woher das Bild stammt (`origin`) — entfällt seit 2026-08-21](#woher-das-bild-stammt-origin-entfällt-seit-2026-08-21)
    - [EIN Boden, Teile 1–3 (2026-08-20) — ersetzt durch § A16](#ein-boden-teile-13-2026-08-20-ersetzt-durch-a16)
    - [Ein Boden, E1 / E3 / E4 / E5a / E5b (2026-08-21) — zusammengezogen in § A16](#ein-boden-e1-e3-e4-e5a-e5b-2026-08-21-zusammengezogen-in-a16)

---

# Präambel v6 — „Gebiete“ (2026-08-19)

> **v6 — Die Location ist ein gezeichnetes Polygon, alle Inhalte sind Meter.**
> Beschlossen 2026-08-19 (User-Freigabe Option 2, `development_instructions/`
> `analyse-gebiete-und-unterbereiche.md` + `plan-assets-im-szenenkontext.md`,
> Etappe 1). **Kein Migrationscode** — Welten werden neu aufgebaut; ein
> Quadrat ist ab jetzt nur ein Spezialfall des Polygons. Diese Liste
> überschreibt alles Folgende, wo es widerspricht:
>
> 1. **Der Fußabdruck ist ein Polygon, kein Quadrat.** Eine Location trägt
>    `map3d.boundary`: eine geschlossene Punktfolge in **lokalen Metern
>    relativ zum Anker-Pin** (`pos_x`, `pos_z`) und dessen Drehung
>    (`yaw_deg`) — transformiert mit der EINEN Abbildung aus § A1.1
>    (unverändert gültig). ≤ 64 Punkte, auto-geschlossen, im Uhrzeigersinn;
>    Selbstschnitt ist eine Warnung in `problems[]`, kein Fehler. **Konkave
>    Umrisse sind zugelassen** (E1.1). Unplatziert bleibt `pos_x/pos_z null`.
>    Ohne `boundary` hat eine Location KEINE Fläche (nur einen Pin) — das
>    frühere „ohne Anker 10-m-Quadrat" entfällt ersatzlos.
>
>    > **Übergangs-Synthese beendet 2026-08-19.** Bis dahin hat
>    > `world_geometry.effective_boundary` einer Location, die nur noch den
>    > alten `plan_width_m`-Regler trug, ein zentriertes Quadrat
>    > untergeschoben, damit Altwelten spielbar blieben. Diese Synthese ist
>    > gelöscht, zusammen mit allen Quadrat-Helfern des Moduls
>    > (`point_in_footprint`, `footprint_distance`, `footprint_corners`,
>    > `segment_hits_footprint`, `footprint_hits_aabb`, `placed_footprint`).
>    > **Ohne gezeichnete Boundary keine Fläche** — nirgends: nicht im
>    > Server (Nav-Grid, `location_at_point`, Plateau-Pass, Eintritts-Gate),
>    > nicht im Payload (`boundary: null`, `plan_width_m: null`), nicht in
>    > einem der beiden Renderer (bloßer Pin). **Alt-Welten repariert der
>    > Seed-Knopf**: „Seed missing boundaries (N)" im Karten-Editor
>    > (`POST /world/locations/seed-boundaries`) schreibt jeder platzierten
>    > Location ohne Umriss genau dieses Quadrat als ECHTE, editierbare
>    > Boundary. Eine ausdrückliche Nutzer-Aktion, kein Fallback-Leser.
> 2. **Das Bruchteil-System ist gelöscht.** Raum-Rechtecke (`x/y/w/d`),
>    Raum-`outline`, Kurven-Kontrollpunkte, Marker-`at`, Prop-`at`,
>    `model_at`, Fahrstuhl — alles wird in **Metern im lokalen Rahmen**
>    gespeichert und ausgeliefert (Szenengraph Welt → Location(Pin+Yaw) →
>    Raum(Position+Drehung) → Inhalt). `[0,1]²`-Domäne,
>    `plan_width_m`-Regler und der Anker-Zwang (`_require_scale_anchor`)
>    existieren nicht mehr. `plan_width_m`/`extent_m` bleiben AUSSCHLIESSLICH
>    als **abgeleitete Rechengröße** (Breite der Bounding-Box des Boundary-
>    Polygons) in den Payloads, damit Verbraucher-Verträge (Laderadius,
>    Viewport, Backdrop) weiterleben; `k = 1` bleibt dokumentiert konstant.
>    **`plan_width_m` ist seit 2026-08-19 KEINE EINGABE mehr**: der Sanitizer
>    (`world_ops._sanitize_map3d`) verwirft einen gesendeten Wert kommentarlos
>    und schreibt das Feld nur dort, wo eine Boundary gezeichnet ist — ohne
>    Umriss gibt es keine Breite, so wie es keine Fläche gibt. Es gibt daher
>    auch kein Eingabefeld mehr dafür (Grundriss-Editor: reine Anzeige).
>
>    > **Nr. 2 EINGELÖST (Server-Hälfte, 2026-08-19).** Ab hier gilt die
>    > folgende Feld-Semantik wörtlich; wo irgendwo unten noch eine
>    > `[0,1]`-Fraktion für eine dieser Größen steht, ist sie überschrieben.
>    > **Kein Migrationscode** — eine Welt aus der Bruchteil-Ära liefert
>    > schlicht winzige Räume; das ist die vereinbarte Neuaufbau-Semantik und
>    > wird NICHT per Sonderfall repariert.
>    >
>    > * **Raum-Rechteck `layout.x/y/w/d`** — Meter. `x/y` ist die
>    >   **Minimal-Ecke** des Raums im **LOCATION-LOKALEN Rahmen** (Ursprung =
>    >   Anker-Pin, Achsen nach § A1.1 — derselbe Rahmen, in dem
>    >   `map3d.boundary` liegt); negative Werte sind normal. `w/d` sind Meter
>    >   > 0.
>    > * **`layout.outline`** — Punkte in Metern **relativ zur eigenen
>    >   Minimal-Ecke des Raums**, also im Bereich 0…`w` / 0…`d`. Die
>    >   Kontrollpunkte von `layout.outline_curves` liegen im selben Rahmen
>    >   (dürfen die Hülle verlassen; Klemmung ±500 m statt der alten
>    >   `[-1, 2]`-Bbox-Regel). `x/y/w/d` tragen weiterhin IMMER die aus der
>    >   tessellierten Hülle gefaltete Bounding-Box.
>    > * **`layout.markers[].at`, `layout.props[].at`, `layout.model_at`** —
>    >   Meter, ebenfalls relativ zur Minimal-Ecke des Raums. Fehlendes
>    >   `model_at` heißt weiterhin „zentriert", also `[w/2, d/2]`.
>    > * **`layout.level`, `rotation`, `floor_offset_y`, `model_offset_y`,
>    >   `offset_y`, `always_visible`, `no_walls`, `clip_model`,
>    >   `surfaces`** — unverändert. (`relief_flat` ist seit Nr. 12 gelöscht;
>    >   `floor_offset_y` ist seither reine Feinjustage, keine Wasserlinie.)
>    > * **Öffnungen an Raumkanten** (`layout.openings[]`): `at` bleibt eine
>    >   **Fraktion der Kante** — ein kantenrelatives Verhältnis ist keine
>    >   Weltgröße —, `width_m`/`height_m`/`sill_m` bleiben Meter. Genauso
>    >   `map3d.boundary_openings[].at` (§ B1 Nr. 13).
>    > * **`map3d.outline`** (gezeichnete Gebäude-Kontur) und
>    >   **`map3d.elevator`** — lokale Meter wie `boundary`, keine `[0,1]²`-
>    >   Domäne mehr. Andere `[0,1]²`-Felder gibt es in `map3d` nicht.
>    > * **`_require_scale_anchor` ist GELÖSCHT** (Server). Ein Grundriss
>    >   braucht keinen Anker mehr; `plan_width_m` ist nur noch die
>    >   ABGELEITETE Bounding-Box-Breite der Boundary und wird beim Speichern
>    >   aus ihr überschrieben. `location_model3d.has_scale_anchor` ist mit
>    >   entfallen.
>    > * **Speicherauflösung**: alle Meter-Felder auf **Zentimeter** gerundet
>    >   (2 Nachkommastellen) und auf **±500 m** geklemmt — dieselbe Regel wie
>    >   bei `boundary`/`plan_width_m`.
>    > * **Der komponierte Payload ändert Form UND Werte NICHT.** Er war immer
>    >   schon in Weltmetern; entfallen ist nur die Denormalisierung
>    >   `(f − 0,5) · extent_m` auf dem Weg dorthin. `scene.extent_m` bleibt
>    >   als Feld erhalten (Verbraucher-Verträge: Laderadius, Viewport,
>    >   Backdrop) und trägt weiterhin die Bounding-Box-Breite.
>    > * **~~Die Ausnahme des Relief-Stützgitters~~ — GEGENSTANDSLOS seit
>    >   Nr. 12** (2026-08-21). Sie beschrieb, wie das szenen-eigene
>    >   17 × 17-Gitter über die Bounding-Box der Boundary spannt und dafür
>    >   `scene.terrain.origin` mitbekommt. Das ganze Gitter ist gelöscht
>    >   (Nr. 12 / § A16, v5-Präambel Nr. 14): es gibt kein `scene.terrain`
>    >   mehr, keinen `terrain_frame` und keine zweite Höhenquelle neben
>    >   `h_final`.
>
> 3. **EIN Skalengesetz, jetzt wirklich überall: real_size.** `tile_fit`
>    („größte Seite füllt die Kante") ist gelöscht; auch Gebäude- und
>    Flächen-Modelle skalieren über eine **deklarierte reale Breite in
>    Metern** (Sidecar `width_m`, wie Dioramen § B2a). `map3d.size` (der
>    ]0,1]-Füllfaktor) entfällt. § B6 #8 ist damit auf Location-Ebene
>    gegenstandslos.
>
>    > **Nr. 3 EINGELÖST (2026-08-19).** Ab hier gilt wörtlich:
>    >
>    > * **Das Gebäude-/Flächen-Modell trägt `max_m` = seine DEKLARIERTE
>    >   reale Breite in Metern** (Sidecar `width_m`, gesetzt über
>    >   `POST /world/locations/{id}/model3d/width` — derselbe Setter, den
>    >   Raum-Dioramen benutzen). Ein 15-m-Stall auf einem 40-m-Grundstück
>    >   ist ein 15-m-Stall; ein Anteil am Grundstück ist keine Größe.
>    > * **`measure` bleibt `"yawed_xz"`.** „Nach der Drehung ins Grundstück
>    >   passen" ist bei einer Gebäude-Hülle weiter die sinnvolle Messung;
>    >   der Orientierungs-Fix steckt darin auf 90° GERUNDET (v5.1 Nr. 4,
>    >   unverändert) — ein fein eingestellter Fix schrumpft nichts.
>    > * **Ohne deklarierte Breite** ist `max_m` die Bounding-Box-Breite der
>    >   effektiven Boundary (`extent_m` = `plan_width_m`), und die Spec sagt
>    >   es über `width_estimated: true` (wie beim Diorama), damit die UI zur
>    >   Eichung auffordern kann. Das ist **exakt die Zahl, die `tile_fit`
>    >   mit `size = 1` lieferte** (`extent_m × 1`) — Bestandswelten rendern
>    >   also identisch weiter, bis jemand eine Breite deklariert.
>    > * **`map3d.size` IST WEG**: Sanitizer (`_sanitize_map3d`) verwirft ein
>    >   übergebenes Feld, der `Map3D`-Typ kennt es nicht mehr, der
>    >   Anteil-Regler im Gebäude-Panel ist durch den Meter-Regler ersetzt.
>    >   Kein Migrationscode, kein Alias — eine einmal gespeicherte Location
>    >   verliert das Feld.
>    > * **Für `display: "ground"` gilt dasselbe Gesetz.** Vorher war `size`
>    >   dort zwangsweise 1; jetzt füllt eine Flächen-Location ohne erklärte
>    >   Breite ihre Boundary (dieselbe Zahl) und folgt mit erklärter Breite
>    >   der Deklaration. Der ANKER ändert sich nicht (Gehfläche auf Etage 0).
> 4. **Die Level-Platte ist das triangulierte Boundary-Polygon**, nicht mehr
>    ein Quadrat; das Relief-Raster spannt über der Bounding-Box und wird am
>    Polygon geclippt (Rand-Pinning auf 0 bleibt). `_rotate_scene`
>    (90°-Kachel-Drehung des fertigen Payloads) entfällt — gedreht wird
>    ausschließlich über den Pin (§ A1.1-Kette).
> 5. **`boundary_openings` liegen auf Polygon-Kanten**: `edge` ist ein
>    Kanten-INDEX (0-basiert, Kante i = Punkt i → i+1) statt der Buchstaben
>    N/S/E/W, `at ∈ [0,1]` läuft entlang dieser Kante. Die ausgelieferten
>    Felder `at_world` + `inward` (Normale zeigt nach innen) bleiben — der
>    Client rechnet weiterhin nichts selbst.
> 6. **Punkt-in-Location: die kleinste FLÄCHE gewinnt** (E1.2, Nachfolger
>    der Kleinste-Breite-Regel in § A1.1). Überlappung bleibt legal; der
>    Karten-Apply warnt, verbietet nicht.
> 7. **Die Planierung (§ A16.4) wird ein Polygon-Distanzfeld**: innen = im
>    Polygon, Rampenring = Kanten-Distanz ≤ Rampenbreite; die Plateau-Höhe
>    wird an einem **garantiert inneren, deterministischen Punkt** gelesen
>    (nicht am Zentroid — der liegt bei konkaven Formen ggf. außerhalb).
>    `height_sig` hasht die Polygonpunkte.
> 8. **Fog of War war DEAKTIVIERT** (E1.3) und ist seit 2026-08-24 als
>    **Dunst** zurück (`plan-fog-schleier-v2.md`, § A12): halbtransparent
>    über unerkundeten Zellen, zoomabhängig, und der Server filtert die
>    Figuren darunter weg. **Die Wissens-Filterung galt durchgehend**: was
>    der Server wegen `known_locations` nicht ausliefert, existiert für den
>    Client nicht.
> 9. **`problems[]` neu: `room_outside_boundary`** — ein Raum, dessen
>    Grundriss über den Location-Umriss ragt (Warnung, kein Fehler).
>    Der Grundriss-Editor zeichnet im Viewport der Boundary-Bounding-Box
>    (Meter-Raster, Snap an Boundary-Kanten und Nachbar-Wände,
>    1,70-m-Referenzfigur); offene/geschlossene **Unterbereiche** sind die
>    Bedien-Sprache für das Flag-Paar (`always_visible` + `no_walls`) — die
>    Felder selbst bleiben. (`relief_flat` ist mit dem Szenen-Relief gelöscht,
>    Nr. 12.)
>
> 10. **~~`map3d.rotation`~~ ("Rotation on tile") — ERSATZLOS GESTRICHEN**
>     (2026-08-20). Sie drehte das Gebäude-Mesh um genau die Achse, die der
>     Orientierungs-Fix des Modell-Sidecars (`fix_euler` y) schon dreht —
>     ein zweiter Regler auf einer Achse, also nur eine Fehlerquelle. Ein
>     `role: "building"`-Spec trägt `yaw_deg` jetzt konstant `0.0`; gedreht
>     wird das Mesh vom Sidecar-Fix, der Ort von seinem Anker-Pin (§ A1.1).
>     Gelöscht sind der Sanitizer-Zweig (`world_ops._sanitize_map3d`), der
>     Editor-Regler, der Typ in beiden Clients und `scene_recipe._building_yaw`
>     — kein Alias, kein Fallback-Leser, keine Migration. `map_rotation_2d`
>     blieb damals ausschließlich die 90°-Anzeigedrehung des flachen
>     KARTEN-ICONS und war damit auch aus der Szenen-Signatur und dem
>     `POST /play/scene-preview`-Body raus (gelöscht 2026-09,
>     plan-rueckbau-2d-karte.md). Räume, Props, Extras und Marker
>     behalten ihren eigenen Platzierungs-Yaw.
>
> 11. **`layout.rotation` dreht den GANZEN Raum — um seine Rechteck-Mitte**
>     (2026-08-20). Bisher drehte das Feld nur das Raum-MODELL: ein um 30°
>     gedrehter Raum zeigte gedrehte Inhalte in einer geraden Hülle. Das war
>     kein Entwurf, sondern eine Lücke aus der Referenzquadrat-Ära, in der das
>     Feld gespeichert, aber ausschließlich als Modell-Yaw ausgewertet wurde
>     (die 90°-Taste im Grundriss-Editor buk den Dreh stattdessen in jede
>     gespeicherte Koordinate ein — und zwar im entgegengesetzten Drehsinn zum
>     Feld). **Ab jetzt gilt wörtlich:**
>
>     * **Ein Winkel, ein Drehpunkt: die Mitte des Rechtecks**
>       `(x + w/2, y + d/2)` im Location-lokalen Rahmen, gedreht mit der EINEN
>       Abbildung aus § A1.1 (`world_geometry.local_to_world`,
>       `x' = cx + lx·cos θ + lz·sin θ`, `z' = cz − lx·sin θ + lz·cos θ`).
>       Positive Grad drehen also im Weltrahmen genauso herum wie ein
>       Platzierungs-Yaw (`rotation.y = +rad(θ)` in beiden Renderern) — auf dem
>       y-nach-unten-Grundriss ist das gegen den Uhrzeigersinn, weshalb jede
>       CSS/SVG-Darstellung des Winkels `-θ` zeichnet.
>     * **Was mitdreht:** die Bodenplatte und die Hülle (`outline`, inklusive
>       tessellierter Kurven und `outline_curves`), die Schalenwände, die
>       Öffnungen (sie sitzen auf den gedrehten Kanten — **die Kanten-INDIZES
>       und `at` ändern sich nicht**, eine Drehung erhält die Umlaufrichtung),
>       die Schwellen (`doorways`), Marker (Position **und** `facing`),
>       Prop-Placements (Position **und** `yaw`, samt ihrer Prop-Marker), der
>       Diorama-Anker (`model_at`) und die Streu-Kopien. Der Diorama-Spec
>       trägt weiterhin `yaw_deg = layout.rotation`: einen starren Körper um
>       die Rechteck-Mitte zu drehen IST „Anker mitdrehen + Mesh um den Anker
>       drehen", und der Anker dreht jetzt mit.
>     * **Gespeichert wird UNGEDREHT.** `layout.x/y/w/d` bleiben das gerade
>       Rechteck, `outline`/`markers[].at`/`props[].at`/`model_at` bleiben
>       Meter in dessen geradem Rahmen. Der Dreh ist eine Abbildung auf dem
>       Weg nach draußen (`room_recipe.room_transform` — der einzige Ort, an
>       dem ein Raum-Meter zu einem Location-Meter wird; im Editor
>       `planGeometry.roomToLocal`/`localToRoom`). **Gezeichnet wird gerade,
>       gedreht wird danach**: neue Geometrie entsteht immer im geraden Rahmen
>       des Raums, der Editor rechnet den Cursor dafür zurück.
>     * **Die 90°-Taste backt nichts mehr ein.** Sie setzt nur noch den
>       Winkel (+90); es gibt keinen w/d-Tausch, kein Umindizieren von
>       Öffnungen und keine mitgedrehten Marker/Props in der Speicherung mehr.
>       Damit endet auch der alte Vorzeichen-Widerspruch (Bake im
>       Uhrzeigersinn, Feld dagegen). Freie Winkel stehen im Raum-Panel;
>       gespeichert wird weiterhin ganzzahlig 0…359.
>     * **Türen bleiben KOLLINEARITÄTS-Sache.** Eine gemeinsame Wand entsteht
>       nur dort, wo zwei (gedrehte) Hüllenkanten tatsächlich kollinear und
>       antiparallel laufen (`SHARE_TOL_M` 0,15 m, Überlappung ab 0,8 m —
>       `room_recipe._mirrored_openings`, `scene_recipe._doorways`,
>       `planGeometry.sharedEdges`). Ein um 30° gedrehter Raum an einem
>       geraden hat schlicht **keine** gemeinsame Wand und bekommt daher keine
>       gespiegelte Öffnung. Das ist dokumentiert, nicht repariert — es gibt
>       keine „fast kollinear"-Sonderregel.
>     * **Der Dreh kann einen Raum vom Grundstück schieben.** `problems[]
>       room_outside_boundary` (Nr. 9) misst die GEDREHTE Hülle, ebenso der
>       Überlappungs-Check des Karten-Apply (`layout_apply`).
>     * **Kein Migrationscode.** Eine Welt, in der ein Raum bisher nur sein
>       Modell drehte, zeigt jetzt den ganzen Raum gedreht — das ist die
>       Korrektur, keine Regression. Ebenso entfällt der Rotations-Tausch in
>       der modellabgeleiteten Rechteckgröße des Editors (er war die
>       Kompensation genau dieser Lücke).
>
> 12. **EIN Boden — die Höhe ist eine Funktion, das Material ein Schnitt, das
>     Wasser eine Zahl** (2026-08-21, `development_instructions/plan-ein-boden.md`,
>     Etappen E1–E6). Die Welt hatte zwei unabhängige Böden — das Weltgelände
>     und die flachen Platten der Location-Szene —, und der erste war in sich
>     uneins: dieselbe Stelle trug auf Übersicht und Kachel bis zu **1,104 m**
>     Unterschied. Ab jetzt gilt wörtlich, ausgeschrieben in **§ A16**:
>
>     * **Eine Höhen-Wahrheit.** `h_final(x, z)` ist eine reine Funktion,
>       serverseitig aus fünf Stufen gebacken (Höhenflächen → Mikro-Relief →
>       Wasser-Carve → Location-Plateaus → Zonen-Wasser-Carve). Jede Rasterung
>       — Übersicht, Kachel, Mip-Ebene — ist nichts als diese Funktion auf einem
>       Gitter abgetastet, und zwei Gitter tragen an jedem gemeinsamen Punkt
>       dieselbe Zahl. Keine Stufe misst mehr „eine Rasterzelle"; alle Breiten
>       sind Meter.
>     * **Kein Renderer misst Dreiecke, um den Boden zu finden.** Die
>       Mesh-Raycast-Stufen der Figuren-, Spot- und Klick-Ketten sind gelöscht;
>       Render-LOD (CDLOD) ist reine Sampling-Dichte, und die Spiel-Logik
>       sampelt immer die feinste Ebene — ein Höhensprung beim Zoomen ist ein
>       Rendering-Übergang, nie ein Datenwechsel.
>     * **Ein Layer-Schnitt für alles Boden-Material.** Karten-Flächen,
>       Natur-Zonen und **Etage-0-Raumböden** sind Layer EINER Fläche; pro
>       Stelle gewinnt genau einer (der letzte enthaltende Eintrag), und die
>       Übergangsbreite ist `edge_blend_m` — je Terrain-Art (Default 1,5 m), je
>       Raumboden (Default 0, der harte Schnitt). Drape-Stapel,
>       renderOrder-/polygonOffset-Leitern und Alpha-Fransen sind ersatzlos weg.
>     * **Auf Etage 0 gibt es keine Bodenplatte.** `plates[]` trägt nur noch
>       DEKLARIERTE Etagen (`level != 0`); die Etage-0-Räume reisen als
>       `floor_plan`-Polygone mit. `LEVEL_PLATE_TOP` / `ROOM_PLATE_TOP` /
>       `OVERLAY_SURFACE_LIFT` sind ausschließlich die Datums einer deklarierten
>       Etage. Die Kachel-Fußabdruckplatte, ihr Sockel und der Backstop sind
>       gelöscht, ebenso das Payload-Flag `natural_floor`.
>     * **`level_ground` gibt es nicht mehr.** Wer sein Grundstück planiert,
>       entscheidet `models.heightfield.draws_built_floor` — eine gezeichnete
>       Gebäude-Kontur ODER mindestens ein geschlossener Raum. Die Natur stanzt
>       nichts; ihr Boden IST das Relief.
>     * **Wasser ist die einzige ebene Sonderfläche.** Eine gemalte Fläche wie
>       ein Wasser-Raumboden trägt `water_level` / `water_depth_m` /
>       `shore_ramp_m`, die Bake carvt ihr Bett (`h ≤ Spiegel − ε`, in jedem
>       Mip), und der Renderer legt eine ebene Platte auf
>       `water_level_effective`. `layout.floor_offset_y` ist **keine Wasserlinie
>       mehr**, sondern nur noch der Feinjustage-Regler eines einzelnen Raums.
>     * **Das szenen-eigene 17 × 17-Relief ist gelöscht** (`scene.terrain`,
>       `map3d.relief`, `layout.relief_flat`). Lokales Relief autoriert man über
>       Höhenflächen der Karte.
>
>     Wo unten eine Etage-0-Platte, ein Kachel-Sockel, ein `level_ground`-Flag,
>     ein `natural_floor`-Payload-Feld, ein Szenen-Relief oder eine gedrapte
>     Bodenfläche steht, gilt § A16.
>
> Wo der Rest des Dokuments „Quadrat", „Kante `plan_width_m`", eine
> `[0,1]`-Fraktion, `tile_fit`, `map3d.size` oder Kanten-Buchstaben
> N/S/E/W nennt, gilt die Liste oben. Numerische Verifikation weiterhin
> nach § B5a (Handwerte, nie Screenshots).

# Präambel v5 — EIN Rahmen, EIN Maßstab, EIN Anker (2026-07-28)

> **v5 — EIN Rahmen, EIN Maßstabsfaktor, EIN Anker (2026-07-28).**
> Drei Änderungen, die alles Folgende überschreiben, wo es widerspricht:
>
> 1. **Das Bezugsquadrat ist der Fußabdruck der Location** — seit **E4**
>    (2026-08-09) seine Kante `map3d.plan_width_m`, nicht mehr feste 8 m und
>    nicht mehr der Welt-Meter-Regler `map3d.extent_m` (der Kachel-Ära; wird
>    nirgends mehr gelesen und beim nächsten Speichern verworfen). Es ist
>    zugleich die Box, die das Location-Modell füllt:
>    `max_m = extent_m × map3d.size` mit `size ∈ ]0, 1]`, Default 1. Die
>    0,92-Kachelmarge entfällt ersatzlos. Damit gilt **Grundriss-Rand =
>    Modell-Rand**; vorher standen Kachel (10), Modell (10 × 0,92 × size) und
>    Grundriss (8) unverbunden nebeneinander und die äußeren 0,6 m eines
>    size-1-Modells waren von keiner Fraktion erreichbar.
>    **`k = 1`** — ein Welt-Meter IST ein realer Meter, innen wie außen;
>    `extent_m` reist im Payload mit (`scene.extent_m` = `plan_width_m`) und
>    Konsumenten dürfen KEINE Konstante annehmen.
> 2. **Ein Modell wird mit EINEM Faktor auf allen drei Achsen skaliert.**
>    `scale_mode`/`box`/`scale_axes`/`fit_box` sind weg; jede Spec trägt
>    `max_m` + `measure` (`yawed_xz` | `xz` | `xyz`), `place()` rechnet
>    `s = max_m / gemessene Ausdehnung`. Nichts wird mehr in einer Dimension
>    gestaucht — mit `height_m`/`floors` (Sidecar) und `level_height` (map3d)
>    verschwinden auch die Regler, die das taten. Etagenhöhe ist
>    `map3d.storey_height_m` in Metern (seit E4 ohne Faktor). Der Y-Morph
>    des Clients (Kachelsicht uniform ↔ Detailsicht) ist gelöscht: er ließ
>    dieselbe Location bis zu 1,0 m anders hoch stehen als die Vorschau.
> 3. **Zwei Anker-Arten, deklariert statt geraten.** `models[].display`
>    unterscheidet `shell` (Gebäude STEHT auf dem Boden: Unterkante =
>    0,06 + `offset_y`, blendet beim Reinzoomen weg) von `ground`
>    (Flächen-Location, das Modell IST der Boden: seine BEGEHBARE FLÄCHE
>    liegt auf `offset_y`, das Mesh hängt darunter; bleibt sichtbar und
>    bekommt `cutouts`). Der Client hat „Fläche" vorher aus
>    `cutouts.length > 0` geschlossen und lag bei Flächen ohne Grundriss
>    falsch — der See verschwand beim Reinzoomen komplett.
>    **Wo im Mesh die begehbare Fläche liegt, sagt ausschließlich der
>    `walk_y`-Regler** (Meter über der Unterkante; fehlt/0 = die
>    Unterkante selbst). Die frühere Messung („dominante horizontale Lage",
>    `walk_frac`/`bbox_fixed`) ist ersatzlos gelöscht: ein Modell
>    automatisch auszurichten ist genau die Reparatur, die dieser Vertrag
>    nicht macht — und sie lag dort falsch, wo es zählte (Bernstein Academy:
>    Dächer 0,38 projizierte Fläche gegen 0,67 des Bodens ⇒ die Heuristik
>    erklärte die DÄCHER für begehbar und versenkte das Modell 7,7 reale
>    Meter). Der Benutzer setzt den Basiswert, alles andere rechnet daraus.
>    Folge: Platten, Marker, Dioramen und Overlay-Zonen liegen automatisch
>    auf derselben Höhe wie die Modelloberfläche (der See vorher:
>    Overlay 1,12 / Marker −0,02 / Diorama 0,07 / Unterkante 0,06).
>
> Der Rest des Dokuments beschreibt weiterhin korrekt, WAS komponiert wird;
> wo eine 8, eine 0,92, ein `scale_mode`, `height_m`, `floors` oder
> `level_height` auftaucht, gilt die Liste oben. **Wo ein `× k` steht, ist es
> seit E4 eine Multiplikation mit 1** — die Felder `extent_m`/`k`/`storey_m`
> bleiben im Payload (Verbraucher-Verträge), `k` ist dokumentiert konstant 1.
>
> *Stage-Hinweis 2026-08-09 (E4, erledigt): der Kachelbezug des
> Bezugsquadrats („Default 10 = genau eine Kachel") ist weg. Teil B liefert
> `k = 1`, `extent_m = plan_width_m`, und Innen wie Außen rechnen in echten
> Metern (§ A1.8). Ohne Maßstabsanker fällt das Quadrat auf 10 m zurück.*
>
> **Nachtrag v5.1 (2026-07-28, aus der ersten echten Nutzung):**
>
> 4. **Objektgrößen sind drehungsunabhängig.** `measure: "xz"`/`"xyz"`
>    (Dioramen, Props) messen die Ausdehnung mit einem auf 90° GERUNDETEN
>    Orientierungs-Fix: die achsparallele Hülle einer gedrehten Kiste ist
>    größer als die Kiste, und der Maßstab wurde dadurch kleiner, ohne dass
>    sich das Objekt geändert hätte (Nixenstand: Fix 0/110/357 blies die
>    gemessene Seite von 1,000 auf 1,306 und schrumpfte das Modell um 23 %).
>    Nur `yawed_xz` (Gebäude) misst weiter die gedrehte Hülle — dort IST
>    „nach der Drehung ins Grundstück passen" der Zweck. **Der FIX steckt
>    aber auch dort gerundet drin** (Nachtrag 2026-07-28): gemessen wird der
>    YAW mit auf 90° gerundetem Fix, gezeichnet mit dem echten. Vorher
>    schrumpfte auch ein Location-Modell, sobald man seinen Fix fein
>    einstellte. Geprüft in `scripts/smoke_place_rotation.mjs` — und zwar am
>    SKALIERUNGSFAKTOR, nicht an der achsparallelen Hülle: die Hülle eines
>    gekippten 4-m-Würfels ist bis zu 4·√3 groß, und das ist richtig.
> 5. **Eine `ground`-Location bringt ihren Boden mit.** Kein Renderer legt
>    dort seine eigene Kachel-/Bühnenplatte darunter. Der 3D-Client zeichnete
>    eine undurchsichtige 10 × 10-Platte bei y 0,04 in ein Modell hinein, das
>    von −0,80 bis +2,69 reicht — Seebecken und Strand lagen dahinter.
>    *(Seit v6 Nr. 12 gilt das für JEDE Location: die Kachelplatte samt Sockel
>    und Backstop ist ersatzlos gelöscht, der Boden IST das Gelände.)*
> 6. **Marker tragen zwei Neigungsachsen.** `markers[].tilt` (Kopf hoch/tief)
>    und `markers[].roll` (seitlich kippen), Grad ±90, Default 0, angewandt
>    NACH dem Facing im Figuren-System ('YXZ'). Vorher konnte eine Figur nur
>    senkrecht stehen — schräg auf dem Sand liegen war nicht ausdrückbar.
> 8. **Ein Raum hat einen eigenen Höhen-Offset.** `layout.floor_offset_y`
>    (Meter, ±, Default 0) hebt den ganzen Raum gegenüber seiner
>    Etage: Platte, Wände, Props, Marker, Ausgang und das Diorama. Innerhalb
>    eines Gebäudes bleibt er 0. *(Seit v6 Nr. 12 ist das seine EINZIGE Rolle:
>    reine Feinjustage eines einzelnen Raums. Er gleicht keinen zweiten Boden
>    mehr aus — es gibt keinen — und er ist KEINE Wasserlinie mehr, dafür gibt
>    es `layout.water_level`, § A16.3.)* NICHT mitbewegt werden Konturwände
>    und Fahrstuhl — die gehören dem Gebäude. `model_offset_y` bleibt daneben, was es ist: die Lage des
>    MODELLS relativ zum Raumboden.
> 9. **Eine Overlay-Zone mit erklärter Boden-Art bekommt ihre Fläche**
>    (2026-07-29). Outdoor-Räume außerhalb des Grundrisses liegen auf dem
>    Modell und bekommen normalerweise keine Platte — eine Fläche auf
>    ETAGENHÖHE schnitte durch das Gelände. Setzt der Raum aber
>    `surfaces.floor`, wird die Fläche auf der Höhe der ZONE ausgegeben
>    (`overlay.y` + 0,01 gegen Z-Fighting), `thickness` 0, mit der Art als
>    `texture_kind`. *(Seit v6 Nr. 12 gilt das nur noch für DEKLARIERTE Etagen
>    — auf Etage 0 ist eine Zone ein LAYER im Bake, keine Fläche im Payload,
>    § A16.7/§ A16.9. Und ein gezeichneter Bereich wird zum See, indem sein
>    Boden eine Wasser-Art trägt und der Bake sein Bett carvt; der Spiegel ist
>    `layout.water_level`, NICHT mehr `floor_offset_y`.)* Ohne erklärte Art
>    ändert sich nichts, das Modell zeigt weiter seine eingebackene Textur.
> 7a. **Der Diorama-Bodenabstand ist 0,02 über dem Boden, auf dem der Raum
>    steht** — der Raumplatte einer DEKLARIERTEN Etage (0,10 + 0,02 = die
>    vertraute 0,12), sonst dem Boden selbst. Ein Outdoor-Raum hat keine
>    Platte (§ A5); die 0,12 dort zu zitieren hob das Diorama 10 cm über den
>    Boden, während die PROPS desselben Raums schon richtig darauf standen.
>    *(Seit v6 Nr. 12 ist der Boden auf Etage 0 `h_final`, das Diorama liegt
>    dort also auf 0,02 — § A16.9.)*
> 7. **Der Boden einer `ground`-Location liegt auf ihrer Etage 0** — das ist
>    keine Einstellung. `offset_y` gilt dort nicht; die einzige Angabe ist
>    `walk_y` (wo im Mesh der Boden sitzt), daraus folgt, wie tief das Modell
>    hängt. Vorher konnten die beiden auseinanderlaufen: Willowbrook trug
>    `offset_y −0,75` aus der Mess-Ära, also stand sein Dorfplatz (ein
>    Level-0-Raum) auf −0,75, während Etage 0 auf 0 und Etage −1 auf −0,8475
>    liegt — Figuren auf Kellerhöhe an einem Platz ohne Keller.
>
> **Nachtrag v5.2 — Detailszenen für Flächen-Locations (2026-08-02,
> `development_instructions/plan-area-detail-scenes.md`):**
>
> 10. **Drittes Display `shell_area`.** `map3d.area_detail` (nur zusammen mit
>     `area_model`) macht aus dem `ground`-Modell eine AUSBLENDENDE Hülle:
>     `models[].display: "shell_area"` fadet beim Reinzoomen wie `shell`,
>     behält aber das `ground`-ANKER-Gesetz (begehbare Fläche auf Etage 0,
>     `offset_y` gilt nicht — Nr. 7; die Größe kommt seit v6 Nr. 3 aus
>     `width_m` bzw. der Boundary-Breite). Die Rezept-Innenwelt
>     komponiert wie ein Gebäude-Interieur: keine `cutouts`, keine
>     Overlay-Zonen; Outdoor-Räume behalten ihre Textur-Platten (§ A5).
>     *(Der Kachelboden des Renderers, der dort dem Fade folgte und nah als
>     Backstop diente, ist mit v6 Nr. 12 gelöscht — es gibt nur das Gelände.)*
> 11. **Kurven sind Editor-Daten, der Payload bleibt Polygon.**
>     `layout.outline_curves` = `[{edge, c:[u,v]}]` — pro Kante höchstens ein
>     quadratischer Bezier-Kontrollpunkt (bbox-lokal wie die Outline-Punkte,
>     Klemme [−1, 2]). Der SERVER tesselliert beim Komponieren:
>     `B(t) = (1−t)²·P0 + 2t(1−t)·C + t²·P1` an `t = k/8` (7 eingefügte
>     Punkte je Kurvenkante); Opening-Kantenindizes werden über die
>     Einfüge-Map verschoben. Openings AUF einer Kurvenkante sind v1
>     abgelehnt. Die bbox-Invariante (x/y/w/d = echte Bounding-Box) gilt
>     über die TESSELLIERTEN Punkte — ein Bogen, der über das
>     Kontrollpolygon hinausragt, zählt mit. Beide Renderer sehen weiter
>     nur Polygone. Punkte-Kappung dafür angehoben: `clip_outline` und
>     `cutouts` je Polygon ≤ **64** Punkte (vorher 32).
> 12. **Scatter ist eine PLATZIERUNGS-Eigenschaft** (Neufassung 2026-08-02;
>     die separate Raum-Liste `layout.scatter` ist ersatzlos weg). Eine
>     normale Prop-Platzierung trägt optional `scatter_count` (Σ ≤ 120 je
>     Raum), `scatter_seed` (uint32) und `scatter_spacing_m` (0..5): die
>     Platzierung selbst bleibt als manuell gesetzter Anker stehen,
>     `scatter_count` Kopien werden beim KOMPONIEREN über die Raumfläche
>     gestreut, nie gespeichert, und landen als normale
>     `placements`/`models`-Einträge (`scattered: true`, ohne Prop-Marker)
>     im Payload. PRNG ist xorshift32 (`x ^= x<<13; x ^= x>>17; x ^= x<<5`,
>     uint32; Seed 0 → 1), pro Kandidat GENAU drei Züge u, v, yaw
>     (`next()/2³²`; yaw × 360) über der Outline-Bbox. Akzeptiert wird ein
>     Kandidat im Raum-Polygon, außerhalb aller Keep-outs (Nachbar-Hüllen
>     gleicher Etage — tesselliert —, Quadrate um Openings ±(width/2 +
>     0,6 m), Marker ±0,5 m) und mit Mittelpunktsabstand ≥
>     `scatter_spacing_m` zu den Kopien DERSELBEN Platzierung.
>     `scatter_spacing_m` ist die GANZE Dichteregel: 0 = Kopien dürfen
>     überlappen (Baumkronen tun das) — die frühere Footprint-Untergrenze
>     hielt jeden Baum eine Kronenbreite auf Abstand (User-Befund
>     2026-08-02). Versuchsbudget `count × 30`, Unterbelegung erlaubt.
>     Identischer Seed ⇒ identische Szene in Admin-Vorschau und Client;
>     § B5a prüft exakte Positionen gegen die von Hand gerechnete Folge.
>     **Der wirksame Seed IST der gespeicherte:** es gibt keine zweite Zahl
>     mehr, die ihn verbiegt. `variant_seed` und der Mischer `variant_mix`
>     sind mit dem Rückbau 2026-09 (plan-rueckbau-2d-karte.md) gestrichen —
>     sie existierten nur, damit ein auf die Karte gesetzter Klon seiner
>     Vorlage nicht bis zum letzten Grashalm gleicht, und Klone gibt es
>     nicht mehr. Der Seed gilt für den Scatter-Seed dieser Platzierung
>     unverändert, so wie er gespeichert ist; die
>     Handrechnung nach § B5a rechnet mit genau diesem Seed.
> 13. **`scene.boundary_openings`** — Tore in einem ZAUN um das Grundstück
>     (nicht Gebäudeeingänge): `[{edge: <Kanten-Index>, at_world: [x, z],
>     width_m, type: "passage", inward: [nx, nz]}]`, Punkt in LOKALEN Metern um
>     den Pin (kein `room_id` mehr; `boundary_openings[].room` wird beim
>     Speichern ersatzlos verworfen). **Seit v6 (Nr. 5)** ist `edge` der
>     0-basierte INDEX der Boundary-Kante (Kante i = Punkt i → i+1) und
>     `at ∈ [0,1]` läuft entlang dieser Kante; die Buchstaben N/E/S/W sind
>     gestrichen. `inward` = GEMESSENE einwärtige Einheits-Normale (float, keine
>     Achsenrichtung mehr — ein gezeichnetes Polygon hat schräge Kanten).
>     **`at`-Degradierung (eine Regel für beide Verbraucher, seit E4):**
>     fehlendes, nicht-numerisches oder nicht-endliches `at` ist die
>     KANTENMITTE 0,5, Werte außerhalb werden auf [0, 1] geklemmt —
>     `scene_recipe._boundary_openings` und `boundary_entry` liefern damit
>     denselben Punkt.
>     **Zaun- und Tür-Semantik (`app/core/boundary_entry.py`):**
>     - **Grundstücksgrenze (Zaun):** Eine Location mit nicht-leeren
>       `boundary_openings` ist **EINGEZÄUNT** (`fenced(location) == True`):
>       man betritt und verlässt das Grundstück nur über seine Tore
>       (`at_gate`, innerhalb `GATE_TOLERANCE_M = 1.5` m vom Torpunkt). Ohne
>       `boundary_openings` ist die Grundstücksgrenze frei begehbar
>       (`fenced == False`).
>     - **Gebäude (Außentüren auf Etage 0):** Ein Gebäude wird über JEDE seiner
>       Außentüren auf Etage 0 betreten und verlassen — Raum-Öffnungen mit
>       `to: "outside"` sowie Hüllentüren auf dem Gebäudeumriss
>       (`hull_openings`, sie gehören zu `__floor__0`). `outside_door_frames(location, scene)`
>       liefert diese Türen in WELT-Metern; `world_ops.location_entry_geometry(location_id)`
>       liest sie aus dem gecachten Location-Block (nie pro Positionsmeldung
>       neu komponiert) und baut `entry_geometry(location, scene)`. Ein Punkt
>       steht AN EINER TÜR (`at_door`), wenn `|along| <= width_m/2 + DOOR_ALONG_PAD_M`
>       (`0.3` m) entlang der Wand und `|across| <= DOOR_ACROSS_M` (`1.5` m)
>       entlang der Auswärts-Normalen gilt. Gebäudewände kollidieren auch von
>       außen.
>     - **Betreten und Zielraum:** `may_enter(location, geo, x, z) -> (ok, reason, room)`
>       prüft bei eingezäuntem Grundstück `at_gate` (sonst 403 `no_opening`)
>       und beim Betreten eines ummauerten Raums `at_door` an einer seiner
>       Außentüren (sonst 403 `no_door`). Der Zielraum ist der Raum AM PUNKT
>       (`room_at_point(geo, x, z)`: der Etage-0-Raum, der `(x, z)` enthält;
>       innerhalb der Gebäudekontur ohne Raum → `__floor__0`; sonst
>       `__ground__`).
>     - **Verlassen:** `may_leave(location, geo, current_room, x, z) -> (ok, reason)`
>       verlangt beim Verlassen eines ummauerten Raums eine seiner Außentüren
>       (`at_door`) und beim Verlassen eines eingezäunten Grundstücks ein Tor
>       (`at_gate`), sonst 403 `leave_blocked`. **Keine-Falle-Regel:** ein
>       nicht eingezäunter Ort ohne jede Außentür auf Etage 0 lässt aus jedem
>       Raum hinaus.
>     - **`entry_room` ist NUR der Ankunftsraum** für Reise, Teleport und
>       Scheduler (`world.get_arrival_room_id`; `__floor__0` erlaubt über
>       `world.valid_entry_room`, nie ein Kellerflur) — niemals eine
>       Austrittsregel.
>     - **Gestrichene Namen:** `opening_entry_room` und `opening_on_edge`
>       existieren nicht mehr; das Zaun-Flag heißt ausschließlich `fenced`.
>     **Konsum — über die WELTKARTE:** `worldmap.locations[].openings` (§ A1.3)
>     liefert die Tore in WELT-Metern, `worldmap.locations[].fenced` das
>     Zaun-Flag und `worldmap.locations[].doors` die Etage-0-Außentüren in
>     WELT-Metern; `scene.boundary_openings` bleibt die LOKALE Variante für die
>     Detailszene (verriegelte Schwellen-Marken). `GET /world/avatar/neighbors`
>     bleibt gestrichen; `may_leave` / `may_enter` laufen im Übergangs-Gate von
>     `POST /play/pos` (**§ A15**).
>     **`width_m` wird beim Speichern geklemmt, nie verworfen:**
>     [0,5 … `plan_width_m`] Meter (ohne Anker steht 10 ein) — die Kante
>     ist die Obergrenze, und eine gespeicherte Öffnung, die stillschweigend
>     verschwindet, kostet den Autor seine Arbeit. Der Journey-Durchlauf ist
>     weiterhin eine spätere Etappe.
> 14. **~~`scene.terrain` — deterministisches Geländerelief~~ — ERSATZLOS
>     GESTRICHEN** (2026-08-21, v6 Nr. 12 / § A16). Das szenen-eigene
>     17 × 17-Stützgitter ist weg, ohne Ersatzschiene: `scene.terrain` im
>     Payload, `map3d.relief` samt Sanitizer, `layout.relief_flat`,
>     `scene_recipe.compose_terrain` / `terrain_frame` / `_clip_grid_to_boundary`,
>     `relief.scene_ground_lift` / `has_relief` / `ground_lift_at`, die
>     Relief-Zweige von `scatter_curves` und `sampleTerrain` / `drapeGeometry` /
>     `TERRAIN_CELLS` in `@anima/scene-render`. Es gibt EIN Höhenfeld
>     (`world_geometry.ground_y` → § A16), und lokales Relief autoriert man als
>     **Höhenfläche der Karte**. Kein Alias, kein Fallback-Leser, keine
>     Migration. Die frühere Formel steht in der Git-Historie.
>     Raum-Rezept — Regler, Würfel und Checkbox bewegen also die Signatur.
> 15. **~~`map3d.tile_rotation`~~ — MIT v6 (Nr. 4) ERSATZLOS GESTRICHEN.**
>     Gedreht wird ausschließlich über den Anker-Pin (§ A1.1); es gibt keine
>     Payload-Drehung mehr (`_rotate_scene`, `rotate_terrain_grid`,
>     `tile_rotation_steps` und der Sanitizer-Zweig sind gelöscht, ohne
>     Alias-Leser). Der Absatz bleibt nur als Historie stehen:
>
>     Eine
>     Straße, die ost–west durch die Zelle läuft, wurde EINMAL als Vorlage
>     gezeichnet und auf mehrere Kartenzellen geklont; jeder Klon setzt
>     `tile_rotation` ∈ {90, 180, 270} (Grad im Uhrzeigersinn, andere Werte
>     werden im Sanitizer verworfen, fehlend = ungedreht). Gedreht wird
>     **ausschließlich der komponierte Payload**, um die Kachelmitte, ganz am
>     Ende von `compose_scene` — **der Editor zeigt die Vorlage UNROTIERT**,
>     im gespeicherten Plan bewegt sich kein einziger Punkt, und beide
>     Renderer bleiben dumm (§ B5). Zwei Regeln, je 90°-Schritt, in der
>     Draufsicht (x Ost, z Süd, also Bildschirm von oben mit y nach unten):
>     **Welt-Punkt/-Vektor** `(x, z) → (−z, x)` — Ursprung ist die
>     Kachelmitte, dieselbe Matrix gilt also für Punkte UND Richtungen
>     (`outward_normal`, `inward`, keine Translation); **Plan-Fraktion**
>     `(u, v) → (1 − v, u)` (dieselbe Drehung im Einheitsquadrat, dessen
>     Mitte 0,5 ist). Daraus folgt der Rest:
>     - `plates[].outline`, `walls[].from|to`, `models[].anchor` /
>       `clip_outline` / `cutouts`, `markers[].at_world`,
>       `doorways[].at_world` **und `doorways[].along`**,
>       `rooms[].overlay.centre|rect` → Welt-Regel; `rooms[].outline` →
>       Fraktions-Regel. Bei den Türschwellen trägt dieselbe Matrix beides
>       (Punkt UND Richtung, Ursprung ist die Kachelmitte); `width_m`,
>       `base_y`, `rooms` und `outside` sind drehinvariant.
>     - `models[].yaw_deg` = `(yaw + 90·k) % 360`. Ein `extras`-Kasten behält
>       seine Höhe, tauscht bei ungeradem k w/d und dreht sein `side`-Wort
>       N→E→S→W.
>     - **Kompass-Regel:** `markers[].facing` (und die `rotation` eines
>       Raum-Markers) ist der Figuren-Kompass 0 = Süd, 90 = Ost — er wächst
>       gegen den Uhrzeigersinn. Ein Szenen-Schritt im Uhrzeigersinn dreht
>       eine nach Süden schauende Figur nach Westen, also
>       `facing_neu = (facing + 270·k) % 360`.
>     - **Rand-Öffnungen:** Buchstabe N→E→S→W, `at` wie `rotateOpeningCW` im
>       Editor (N→E `at`, E→S `1−at`, S→W `at`, W→N `1−at`); `at_world` wird
>       aus dem gedrehten Paar über den Rahmen des Bezugsquadrats NEU
>       gerechnet, `inward` als Vektor gedreht (beides deckungsgleich).
>     - **Terrain-Gitter:** neu berechnet statt transformiert, denn
>       `h_neu(u,v) = h_alt(rot⁻¹(u,v))` mit `rot⁻¹(u,v) = (v, 1−u)`
>       (Gegenuhrzeiger). Mit `(u,v) = (i/n, j/n)` folgt `i_alt = j`,
>       `j_alt = n − i`, also **`neu[j][i] = alt[n−i][j]`** je Schritt;
>       `step` und `amplitude_m` bleiben.
>     - **Unberührt:** `signature` (`tile_rotation` liegt im gehashten
>       `map3d` und bewegt sie von allein), `extent_m`, `k`, `storey_m`,
>       `levels`, `style`, `figures`, `outdoor_rooms`, `area_detail` sowie
>       jede Höhe (`y`, `base_y`, `top_y`, `bottom_y`, `y_world`) — die
>       Drehachse IST +y.
>
> **Nachtrag v5.3 — Auflösungsstufen (2026-08-03,
> `development_instructions/plan-3d-lod-und-betreten.md`):**
>
> 16. **`models[].url` ist ersetzt durch `models[].variants`** — ein Objekt
>     `{"full": "<url>", "low": "<url>"}` mit einem Eintrag je Stufe, die es
>     WIRKLICH gibt (fehlende Stufe fehlt im Objekt, leeres Objekt = kein
>     Mesh → `placeholder_dims`). Kein Alias-Feld `url` daneben. Gilt für
>     `role` building/room/prop gleichermaßen; die URLs tragen den
>     Stufen-Parameter (`…/model?tier=full&v=<source-sha16>`).
>     **Content versions (2026-10-31):** scene tier maps (§ B1), scatter/world props
>     (§ A9) and building/room model meta append `v` last, e.g.
>     `?variant=2&tier=low&v=<source-sha16>`. Each version is the first sixteen
>     SHA-256 hex digits of the source selected by that URL, including tier
>     fallback. Missing/unreadable sources omit `v`. Only a matching version
>     with final delivery bytes (meshopt copy, delivery disabled, or a skip
>     marker) receives `public, max-age=31536000, immutable`; pending delivery,
>     an unusable runner, and absent/stale versions retain the route's normal
>     cache policy (props/doors one hour; buildings/rooms `no-cache`). ETags and
>     conditional 304 responses retain their existing semantics.
>     **Konsumentenregel:** gewünschte Stufe nehmen, sonst die beste
>     vorhandene (Reihenfolge `full`, `low`, dann alles Weitere) — eine
>     fehlende Low-Variante darf ein Objekt nie verschwinden lassen. Die
>     Regel steht EINMAL als `pickVariant()` in `@anima/scene-render`; beide
>     Renderer rufen sie auf, keiner baut sie nach.
>     **Serving:** `GET /play/locations/{id}/model`, `/play/rooms/{id}/model`
>     und `/assets/props/{id}/model` nehmen `?tier=` (Default `full`, weiter
>     ETag/304); eine unbekannte Stufe bekommt die beste vorhandene, 404 nur
>     ohne jedes Mesh. `…/model/meta` liefert zusätzlich
>     `tiers: {"<stufe>": {signature, url}}`.
>     **Fehlendes `low` stößt den Bau an — beim PAYLOAD-BAU, nicht beim
>     Abruf** (2026-08-15): Da ein Payload nur vorhandene Stufen nennt und
>     `pickVariant()` daraus wählt, fordert nie ein Client ein `low`, das es
>     nicht gibt — ein Trigger an der Serving-Route wäre toter Code. Er sitzt
>     deshalb dort, wo die Stufen-Liste eines Subjekts ENTSTEHT
>     (`props.model_tiers`/Prop-Record für Props, `get_client_meta` für
>     Gebäude und Räume): fehlt `low`, während ein Voll-Modell da ist, startet
>     im HINTERGRUND die CPU-Reduktion (Blender Decimate, Schalter „Build
>     distance meshes on demand“). Kein Payload und kein Abruf wartet je
>     darauf; höchstens zwei Bauten laufen gleichzeitig, ein gescheitertes
>     Subjekt wird bis zum Neustart nicht erneut versucht (der Admin-Knopf
>     darf es trotzdem).
>     **Signaturen decken ALLE Stufen ab:** die Meta-Signatur ist der Hash
>     über Dateiname + `created_at` JEDER selektierten Stufe (vorher nur die
>     aktive Datei — eine neu erzeugte Low-Variante blieb unbemerkt), und
>     `placements[].model_sig` im Raum-Rezept trägt dasselbe für Props in die
>     Szenen-Signatur. `placements[].model_url` ist entfallen, dafür nennt
>     `placements[].model_tiers` die vorhandenen Stufen.
>     **Stufen-WAHL ist Sicht-Zustand des Clients** (Etappe 3, 2026-08-03):
>     welcher Konsument wann `low` fordert, entscheidet jeder Renderer für
>     sich — die (in E3 gelöschte) Browser-Szene nahm Fernsicht-Gebäudemodelle distanzbasiert mit
>     Hysterese und lädt das Innenleben von `area_detail`-Locations `low`,
>     solange deren Detail-Ansicht nicht geöffnet ist; die Admin-Vorschau
>     fordert immer `full`. Der Payload bleibt davon unberührt — `variants`
>     nennt nur, was existiert, und `pickVariant()` bleibt die eine
>     Auflösungsregel.

# Präambel v4 — der Neuschrieb (2026-07-24)

**Vollständiger Neuschrieb.** Dieses Dokument ERSETZT und konsolidiert:
`schnittstellen-3d.md` (Stand 2026-07-13), `backend-note-scale-anchors.md`
(v3 + alle Nachträge), `backend-note-room-recipe.md` (+ Nachträge 2026-07-22
bis -24) und `backend-note-asset-sizing.md`. Die alten Dateien bleiben als
Verweis-Stubs liegen.

Der Vertrag hat zwei Teile:

- **Teil A — Ist-Vertrag (verbindlich heute):** der konsolidierte Stand
  aller bisherigen Notizen, bereinigt um Historie und Widersprüche. Beide
  Renderer (Game-Admin-Vorschau UND 3D-Client) müssen exakt das hier tun.
- **Teil B — Ziel-Vertrag „Szenen-Rezept" (v4, beschlossen 2026-07-24):**
  der Umbau auf „**der Server rechnet, der Client stellt dar**". Neue
  Payloads sind hier spezifiziert; Koexistenzregel wie immer: **die
  Datenlage entscheidet, kein Flag** — liefert der Server das neue Feld,
  rendert der Client dumm; sonst gilt Teil A.

---

# Teil A — Ist-Vertrag (konsolidiert)

## A1. Freie Weltkarte (Meter)

`development_instructions/plan-freie-weltkarte.md`, Etappe **E1**
(Commits `dc85876`…`6e773d2`). **Das Kachelraster ist ersatzlos
gestrichen.** Die Welt ist eine durchgehende Ebene in Metern, Locations
sind Inseln darauf, das Gelände dazwischen wird gemalt. Wo der Rest des
Dokuments noch von einer Kachel, von `grid_x`/`grid_y` oder von
`grid_bounds` spricht, gilt dieser Abschnitt.

### A1.1 Koordinaten und Fußabdruck

- **EIN Maßstab: 1 Welt-Meter = 1 realer Meter.** Keine Zelle, kein
  `CELL`, keine Nachbarschaft aus Ganzzahl-Arithmetik. Entfernung ist
  Strecke, Nachbarschaft ist Nähe.
- **Achsen:** `x` wächst nach **Osten**, `z` nach **Süden** — die
  Bodenebene beider Renderer. `y` ist keine Koordinate der Wahrheit
  (A1.2).
- **Eine Location ist ein gezeichnetes Polygon** (v6 Nr. 1):
  `map3d.boundary` in LOKALEN Metern um den Anker-Pin (`pos_x`, `pos_z`),
  gedreht um `yaw_deg` um die Hochachse. Das Quadrat ist nur noch der
  Spezialfall eines Polygons; `plan_width_m` ist die ABGELEITETE Breite
  seiner Bounding-Box, kein Regler.
  **Unplatziert** = `pos_x`/`pos_z` `null` — sie steht auf keiner Karte
  und verrät nichts (Template-Stellvertreter). **Ohne gezeichnete Boundary**
  hat sie keine Fläche und kann keinen Punkt für sich beanspruchen; sie hat
  dann nur einen Mittelpunkt.
- **Die Transformation ist Server-Code** (`app/core/world_geometry.py`),
  beide Renderer rechnen sie identisch nach:

  ```
  x = cx + lx·cos(yaw) + lz·sin(yaw)
  z = cz − lx·sin(yaw) + lz·cos(yaw)
  ```

  `world_to_local` ist die Umkehrung (Drehung um −yaw). **Verbindlich ist
  diese Abbildung, nicht ein Richtungswort:** bei `yaw_deg` 90 zeigt die
  lokale +x-Achse auf Welt **−z**. In three.js ist das
  `rotation.y = +rad(yaw_deg)` — **derselbe Drehsinn wie überall sonst in
  diesem Vertrag** (§ A1.8: `rotation.y = +rad(yaw)`, angeglichen mit E4).
  Seit v6 Nr. 10 ist der Anker-Pin die EINZIGE Drehung einer Location: die
  zweite, `map3d.rotation`, ist gelöscht.
  **Entschieden 2026-08-07:** Dieser Drehsinn ist ab jetzt DER Standard
  dieses Vertrags — für jede Rotation, Karte wie Szene. `k = 1` ist mit E4
  gelandet (2026-08-09), und mit **E4/Task 3** (2026-08-09) ist auch die
  früher gegenläufige Szenen-Kette angeglichen: **der Server liefert die
  Yaw-Werte unverändert, das Vorzeichen ist in den RENDERERN gekippt**
  (`packages/scene-render/src/place.ts`, Browser-Szene `sceneRecipe.ts` (E3 gelöscht),
  `frontend/src/tabs/characters/Model3DViewer.tsx`,
  `frontend/src/tabs/world/FloorPlanPreview.tsx`). Der eigene Wand-Yaw in
  `primitives.ts` war hergeleitet korrekt und ist bewusst NICHT gekippt
  worden (§ A1.8).
- **Überlappung ist legal** (die Hütte auf dem Dorfplatz). Bei der Frage,
  in welcher Location ein Punkt liegt, gewinnt der **kleinste** treffende
  Fußabdruck — die spezifischste Antwort (`location_at_point`).
- Das lokale Szenen-Koordinatensystem der Innenansicht (Teil B) bleibt
  unverändert; (pos, yaw) setzt es in die Welt.

### A1.2 `ground_y(x, z)` — die Höhen-Reservierung (bindend)

Bodenhöhe ist eine **Funktion**, kein Feld.

- **Keine Position in irgendeinem Payload trägt ein `y`** — weder ein
  Charakterpunkt noch eine Fläche noch eine Reise-Polyline.
- Jeder Konsument leitet `y` **immer** über die Funktion ab und
  persistiert es **nie**.
- Das Höhenrelief (E8) tauscht **ausschließlich** diese Implementierung.
  Wer sich daran hält, sieht die Welt einfach hügelig werden; wer ein y
  gespeichert hat, hängt in der Luft.

> **Eingelöst mit E8 Task 2 (2026-08-13).** `ground_y` liefert nicht mehr
> konstant `0.0`, sondern das **autorierte Weltrelief**: bilinear aus dem
> Höhen-Gitter (**§ A16**), `0.0` überall dort, wo niemand etwas modelliert
> hat. Der Satz oben bleibt Wort für Wort gültig — genau deshalb hat der
> Umbau KEIN einziges Payload-Feld gekostet: die Höhe ist weiterhin
> **ableitbar** und steht in keiner Position. Wer sie ableitet, sieht Hügel;
> wer sie irgendwo gespeichert hat, hängt jetzt tatsächlich in der Luft.
>
> **Seit „Ein Boden" (v6 Nr. 12, § A16) ist es EIN Feld.** Das zweite —
> das szenen-eigene Relief, das `relief.ground_lift_at` obendrauf addierte —
> ist gelöscht. `ground_y(x, z)` IST `h_final(x, z)`: eine Funktion, fünf
> Backstufen, dieselbe Antwort für Serverregeln, Client-Regeln und das Bild.
> Ein Ort auf einem Hügel fährt mit dem Hügel hoch, ein gebauter Ort steht auf
> dem Plateau, das der Bake unter ihm gestanzt hat.

### A1.3 `GET /play/worldmap` — Payload v2

Eine Location-Zeile trägt genau ihre Kartengeometrie plus die
3D-Metadaten, die sie schon immer hatte:

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | `str` | |
| `name` | `str` | |
| `pos_x` | `float \| null` | Welt-Meter; `null` = unplatziert |
| `pos_z` | `float \| null` | Welt-Meter; `null` = unplatziert |
| `yaw_deg` | `float` | IMMER vorhanden, `0.0` wenn ungesetzt |
| `plan_width_m` | `float \| null` | **ABGELEITET**, nie autoriert: die breitere Seite der Bounding-Box von `boundary` (`world_geometry.polygon_plan_width_m` — dieselbe Funktion, mit der der Sanitizer das Feld schreibt, und dieselbe Boundary, aus der `world_bounds` entsteht; Eintrag und Flächen-Regel können also nicht auseinanderlaufen). `null` bedeutet deshalb **zweierlei**: der Ort ist **unplatziert** ODER er hat keine gezeichnete Boundary — beides heißt „keine Fläche“. Ein Client, der die Breite eines unplatzierten Ortes braucht, findet sie bis dahin nur in `map3d` |
| `boundary` | `[[x, z], …] \| null` | **v6:** DER Fußabdruck als gezeichnetes Polygon in LOKALEN Metern um den Pin, aus `map3d` hochgezogen (`world_geometry.effective_boundary`) — der Client hat keinen Quadrat-Pfad mehr, weil es keine Quadrate mehr gibt. **Seit 2026-08-19 wird nichts mehr synthetisiert**: `null` = der Ort hat KEINE Fläche und wird als bloßer Pin gezeichnet (Alt-Welten repariert der Seed-Knopf, siehe v6 Nr. 1) |
| `openings` | `[{edge, at_world, inward}, …]` | **v6:** die autorierten Tore in einem Zaun um das Grundstück, FERTIG GERECHNET (§ B1 Nr. 13): `edge` = Kanten-INDEX des Boundary-Polygons, `at_world` = `[x, z]` in WELT-Metern, `inward` = einwärtige Einheits-Normale in WELT-Achsen (kein `room` mehr). Immer vorhanden; **leere Liste = nicht eingezäunt** (frei begehbare Grundstücksgrenze). Gerechnet aus `boundary_entry.opening_world_frames` — derselben Geometrie, mit der `POST /play/pos` prüft. **Der Client rechnet an einem Tor nichts mehr selbst**: kein Buchstabe, keine Halbkanten-Formel, keine Kachel-Drehung |
| `fenced` | `bool` | `true`, wenn der Ort nicht-leere `boundary_openings` trägt (eingezäuntes Grundstück: Ein- und Austritt an der Grundstücksgrenze nur durch die Tore in `openings`) |
| `doors` | `[{"x","z","out_x","out_z","width_m","room","level"}, …]` | Außentüren des Gebäudes auf Etage 0 in WELT-Metern (`boundary_entry.outside_door_frames`, gelesen aus dem gecachten Location-Block über `world_ops.location_entry_geometry`): Raum-Öffnungen mit `to: "outside"` sowie Hüllentüren (`room: "__floor__0"`). `(x, z)` = Türmitte, `(out_x, out_z)` = Auswärts-Einheitsnormale in Welt-Achsen, `width_m` = lichte Breite, `room` = zugehöriger Raum, `level` = `0` |
| `map3d` | `object` | **optionaler Schlüssel** — nur wenn nicht leer (inkl. der abgeleiteten `floors`-Ersatzangabe aus den Raum-Layouts) |
| `layout_sig` | `str` (10) | **optionaler Schlüssel** — nur wenn mindestens ein Raum ein Layout hat ODER `map3d` nicht leer ist (AV3D-2⁺). Die Signatur deckt **beides** ab: die Raum-Layouts **und** die szenenformenden `map3d`-Metadaten des Ortes (gezeichnete `boundary`, Grenz-Durchgänge, `rotation`, `plan_width_m`, `storey_height_m`, `floors` …). Ändert sich eines von beiden, holt der Client die Szene neu — ein gezeichnetes Tor erreicht so auch einen laufenden Client (E5 B11) |

**Wurzelfelder des Payloads — die vollständige Liste:** `avatar` · `current_location_id` · `locations` ·
`characters` · `events_by_location` · `game_time` · `game_rate` · `world_bounds` ·
`locations_rev` · `terrain_sig` · `height_sig` · `explored_sig` · `world_props` ·
`world_props_sig` · `fogged` · `max_step_height_m` · `max_slope_deg` ·
`door_tolerance` · `gate_tolerance_m` · `client_features` ·
`motion_now` · `order_seq` (both § A11b) ·
`sync` (§ A11, "Required root field `sync`") ·
`backdrop` (**optionaler Schlüssel** — nur wenn die Fernkulisse eingeschaltet
ist, § A17).

Dreiundzwanzig feste Schlüssel plus `backdrop`. Gebaut werden sie in
`world_ops.build_worldmap_payload`; wer die Liste ändert, ändert
`scripts/smoke_docs_schnittstellen_3d.py` mit, das sie gegen ein hier
gebautes Payload hält.

`prop_boxes` (§ A9b) steht **nicht** hier, sondern in `GET /play/terrain`
(§ A1.5) — die Prop-Grundflächen gehören zum Gelände-Payload, das nur bei
`terrain_sig`-Wechsel geholt wird, nicht in den 3-Sekunden-Poll.

| Wurzelfeld | Typ | Bedeutung |
|---|---|---|
| `world_bounds` | `{"min_x","min_z","max_x","max_z"} \| null` | Ausdehnung der Welt in Metern, auf 2 Stellen gerundet; **vor** dem Fog-Filter berechnet (A1.6) |
| `locations_rev` | `str` | Revision der 3D-Ortsdetails: ein undurchsichtiger Hash über Prozess-Epoche, Weltidentität, Schreibgeneration und Oberflächenarten. Bei **Ungleichheit** zur angewendeten Revision holt der Client die Details neu; übernommen wird erst nach erfolgreichem Abruf (200 oder 304), aus dem ETag der tatsächlich erhaltenen Daten. |
| `terrain_sig` | `str` (10) | Signatur über gemalte Flächen + Welt-Typenzeilen. Ändert sie sich, holt der Client `GET /play/terrain` neu — sonst nie |
| `height_sig` | `str` (10) | Signatur über **alles, was die fünf Backstufen von `h_final` lesen** (§ A16.1): die autorierten Höhenflächen, das Mikro-Relief der gemalten **Flächen** (`relief_inputs` — relief-freies Malen zählt nicht mit), die Wasser-Polygone samt ihren effektiven Zahlen (`water_basis`: Spiegel, beide Profil-Enden, Fließrichtung, aufgelöste Tiefe/Rampe — W1; ~~`zone_water_basis`~~ ist gelöscht) und die **Platzierungen der GEBAUTEN Orte** (ein verschobener Ort verschiebt sein Plateau; ein Ort, der einen Raum schließt oder öffnet, tritt in `placed_footprints()` ein oder aus — `level_ground` ist aus der Signatur verschwunden, § A16.4). Ändert sie sich, holt der Client `GET /play/heightfield` neu **und verwirft Kachel-Index samt aller geladenen Kacheln** (§ A16.5) — sonst nie. Wie `terrain_sig` **nie gefoggt**: ein Bergrücken ist von weit außerhalb sichtbar, und ein verstecktes Relief ließe Bild und Laufregel auseinanderlaufen |
| `fogged` | `bool` | `true` = gefilterte Sicht (§ A12) |
| `game_time` | `{…}` | Die **Spieluhr** zu genau diesem Payload — derselbe Zeitpunkt, von dem die `eta_*`-Projektion der Reisen ausgeht (die Reisen selbst laufen seit 2026-11-05 auf der Bewegungsuhr, § A11). Fertig aufgeschlüsselt: `canonical` (`"Y0002-D109T14:00:00"`), `total_seconds`, `year`, `day_of_year`, `season`, `season_name`, `day_of_season`, `hour`, `minute`, `second`, `hour_fraction` (Sonnenstand), `weekday`/`weekday_name` (`null`/`""`, wenn die Welt keine Wochen kennt), `label`, `date_label`, `time` (HH:MM), `label_display`/`time_display` (dasselbe mit der Uhrzeit im **eingestellten Anzeigeformat**, `server.time_format`: `24h` `14:23` · `24h_seconds` · `12h` `2:23 PM` · `12h_seconds` — **Clients zeigen diese beiden**; `label`/`time` bleiben 24h, weil Prompts und Logs sie lesen), `is_night`, `day_bucket`, `atmosphere` (`{season, temperature, weather, note, label}` — Temperatur/Wetter gehören der **Season**, nicht der Welt; `label` z. B. `"freezing, snow — often fog in the morning"`). **Nie gefoggt** — die Tageszeit sieht jeder. Der Client RENDERT daraus, er rechnet nichts: es gibt keine Weltzeitzone und kein reales Datum mehr, aus dem sich eine Spielstunde ableiten ließe |
| `game_rate` | `float` | Effective game seconds per real second, read from the world clock; clients use this factor for motion timing between polls. |
| `motion_now` | `float` | The **motion clock** (`timeutils.motion_time()`, real seconds the unfrozen world has run) this payload was built at, 3 decimals — the clock every order's times are on (§ A11b). Never fogged. |
| `order_seq` | `int` | The highest order `seq` handed out, read **before** the character rows are built (§ A11b, "Rows without `order`"). `0` while no order was ever published. |
| `max_step_height_m` | `float` | Welt-Einstellung `game.max_step_height_m` (Default 0,4; validiert und geklemmt auf [0,05; 5]). Höchste Stufe, die eine Figur nimmt — der Lauf-Spiegel des Clients misst damit pro Schritt; die Hangprobe am Punkt von `POST /play/pos` (§ A15 Nr. 9) misst über den vollen Meter und wendet nur `max_slope_deg` an |
| `max_slope_deg` | `float` | Welt-Einstellung `game.max_slope_deg` (Default 40; geklemmt auf [10; 89]). Steilste Steigung, die eine Figur erklimmt — dasselbe Gate |
| `door_tolerance` | `{"along_pad_m": float, "across_m": float}` | Tür-Toleranzen aus `boundary_entry` (`DOOR_ALONG_PAD_M = 0.3`, `DOOR_ACROSS_M = 1.5`): ein Punkt steht an einer Außentür (`at_door`), wenn `|along| <= width_m/2 + along_pad_m` entlang der Wand und `|across| <= across_m` entlang der Auswärts-Normalen (§ B1 Nr. 13, § A15) |
| `gate_tolerance_m` | `float` | Tor-Toleranz aus `boundary_entry` (`GATE_TOLERANCE_M = 1.5` m): maximaler Abstand zu einem Zaun-Tor (`at_gate`, § B1 Nr. 13, § A15) |
| `client_features` | `[str]` | The client features an add-on package switched on (capability `client.features`, `app/core/client_features.py`): words of a closed core catalogue, sorted and de-duplicated; `[]` without such a package. Known today: `section_view` — the native client builds its section view window and takes key `X` only while this word is listed; it reacts when the list changes from one poll to the next. Computed on every poll (the payload has no ETag), never fogged. |
| `backdrop` | `{"height_m","seed","arcs"} \| fehlt` | Die **Fernkulisse** (§ A17) — reine Optik. Fehlt der Schlüssel, ist sie aus (oder der Server ist älter); beides ist für den Client derselbe Zustand |

**`GET /world/locations?view=3d` — Ortsdetails nach Bedarf:** Die Antwort
`{locations: [...]}` enthält pro Ort genau `id`, `name`, `description`,
`rooms`, `entry_room`, `terrain`, `surface_kind` und `map3d`; jeder Raum
enthält genau `id`, `name`, `layout` und das abgeleitete `is_ground` (true nur
für die Grundfläche des Orts, § A13 — nie gespeichert; daran erkennen Clients
sie statt an der reservierten Id). Fehlende optionale Felder stehen als
`null` im Payload. Position und abgeleitete Geometrie liefert die Weltkarte.
Galeriezähler (`image_count`) und Bedingungen gehören nicht zu dieser Ansicht.
`agent_name` zusammen mit `view=3d` ergibt **400**; die Vollansicht ohne
`view=3d` bleibt unverändert.

Der ETag ist `"<locations_rev>"`, mit `Cache-Control: no-cache`. Ein passendes
`If-None-Match` ergibt **304 ohne Payload-Bau**. gzip kann den ETag als
`W/"<locations_rev>"` ausliefern; für den Vergleich mit der Weltkarte entfernt
der Client `W/` und die Anführungszeichen. Er hält ETag und Payload gemeinsam
im Cache, verwendet bei 304 die gecachten Daten und bündelt gleichzeitige
Abrufe. Synchronisiert wird beim Start, bei ungleicher `locations_rev` in der
Weltkarte sowie vorsorglich alle 120 Sekunden. Bei Fehlern bleibt die bisher
angewendete Revision bestehen; auch nach 304 werden noch nicht angewendete
Cache-Daten übernommen. Sichtbar werdende Orte nutzen dieselbe 3D-Ansicht.

**Jede Signatur hasht eine Server-Code-Version mit.** `height_sig`
(`HEIGHT_BAKE_VERSION` in `app/core/heightfield.py`), die Szenen-`signature`
aus § B1 (`SCENE_RECIPE_VERSION` in `app/core/scene_recipe.py`) sowie
`terrain_sig` samt dem serverinternen `layers_sig` (beide `LAYER_CUT_VERSION`
in `app/core/terrain_layers.py`) nehmen ihre Konstante als `code_version` in
die gehashte Basis auf. Grund: die Payloads sind Funktionen des **Codes** so gut
wie der Daten — eine geänderte Geometrie-, Back- oder Schnittregel ließ die
Signatur früher stehen, und Client wie Prozess-Caches hielten das alte
Ergebnis, bis jemand zufällig eine Fläche oder einen Ort speicherte. Wer die
ableitende Rechnung ändert, erhöht die Konstante um 1; damit bewegt sich die
Signatur für **alle** Welten und jeder Client holt neu. Ein Downgrade des
Servers ist derselbe Fall in der Gegenrichtung — auch dort ist die Signatur
eine andere, also wird neu geholt.

**Warum die beiden Grenzwerte hier reisen (E8 Task 1).** Der Server beurteilt
jeden gemeldeten Punkt mit genau diesen zwei Zahlen, und der Client spiegelt
die Regel, damit die Figur gar nicht erst in eine Absage läuft. Sie brauchen
keinen eigenen Endpunkt: dieser Poll läuft ohnehin, er wird **nie gefoggt**
(ein Grenzwert verrät nichts über die Welt) und er trägt schon das, was der
Läufer sonst braucht — die Karte. Ein Client, der die Felder nicht findet
(älterer Server), nimmt dieselben Defaults, auf die `app/core/relief.py`
zurückfällt.

**`world_bounds` — die Regel samt ihrer Randfälle.** Gerechnet wird über
ALLE Locations mit numerischem `pos_x`/`pos_z` **und über alle gemalten
Terrain-Flächen**, und zwar:

1. Location **mit gezeichneter Boundary** → der achsparallele Kasten über
   die Boundary-Punkte **in WELT-Koordinaten**, also NACH der Pin-Abbildung
   aus § A1.1 (Drehung eingerechnet — `world_geometry.effective_boundary` +
   `local_to_world`). Der Maßstabsanker, der hier früher ein ungedrehtes
   Quadrat aufspannte, existiert seit v6 Nr. 2 nicht mehr.
2. Location **ohne Boundary** (platziert, aber ohne Fläche) → der **blanke
   Mittelpunkt** `(cx, cz)`.
3. **Gemalte Fläche** → der achsparallele Kasten über alle Punkte ihres
   Polygons. Unlesbare oder nicht-endliche Punkte werden übersprungen,
   nie in die Ausdehnung gerechnet.

Daraus folgt die Invariante: **keine Location, die der Payload zeigt, und
keine gemalte Fläche liegt außerhalb von `world_bounds`.** Eine groß
gemalte Karte mit wenigen platzierten Orten wird also nicht mehr auf deren
Kasten beschnitten. `null` ist es genau dann, wenn **weder etwas platziert
NOCH etwas gemalt** ist — eine reine Terrain-Welt ohne jede platzierte
Location hat sehr wohl einen Rahmen. **Der Kasten DARF entartet sein**
(`min == max`, wenn nur ankerlose Locations platziert sind oder nur eine
einzige) — wer die Ausdehnung als Divisor benutzt (Zoom-Anschlag,
Minimap-Maßstab), muss das abfangen.

### A1.4 Charaktere: freier Punkt und Wildnis

Die Feldnamen des Charakter-Eintrags sind unverändert; neu ist **`pos`**
(E1), und **`travel`** hat mit E3 eine andere INNERE Form bekommen (§ A11).
Die Reihenfolge lautet `name`, `location_id`, **`pos`**, `pos_origin`, `pos_report`, `yaw`, `height_cm`,
`room_id`, `activity`, `activity_animation`, `animation_set`,
`animation_sets`, `mood`, `movement_target_id`, `movement_target_name`,
`travel`,
`interaction` (§ A8a), `place` (§ A8a), `avatar_url`,
**`model_sig`** (§ A11a, nur wenn vorhanden), `model_rev`, `order` (§ A11b, nur wenn vorhanden), `motion`, `badges` (nur wenn vorhanden),
`travel_speed_factor`, `locomotion` (nur wenn vorhanden), `follow` (nur auf der Zeile eines Party-Followers).

| Feld | Typ | Bedeutung |
|---|---|---|
| `model_sig` | `str` (optional) | Änderungs-Kennung des 3D-**Meshs**, das der Server für diese Figur ausliefern würde — dieselbe Zeichenkette, die `GET /characters/<name>/model3d` als `model.signature` meldet. **Fehlt**, wenn der Charakter gar keinen Mesh-Speicher hat. Siehe **§ A11a** |
| `model_rev` | `str` | Revision of the served model and its sidecar, or empty when no model exists. A changed revision invalidates the character model even when its outfit signature stays the same, including after re-rigging. |
| `order` | `object` (optional) | The figure's current **motion order** as the avatar may see it (§ A11b): the whole order for a participant, the movement fields for anybody else who sees the row. **Absent** when the figure carries no published order or the avatar may not see it. |
| `motion` | `object` | Resolved per-character secondary-motion configuration: groups, attribute profiles and extension declarations used by the shared renderer. |
| `travel_speed_factor` | `float \| null` | The `travel_speed` rule factor the **avatar** moves with (`travel_engine.travel_pace_factor`: the product of every matching `modify` rule, clamped 0.1–5; a party LEADER gets the minimum over itself and its followers, the quantity's "a party uses its slowest member"). The client multiplies its avatar's own walking AND running pace by it (`WALK_SPEED × factor` = 1.5 m/s × factor walking, `RunSpeed × factor` = 3.5 m/s × factor running), and `POST /play/pos` judges the avatar's reports with the very same number (§ A15 Nr. 5). **Only on the avatar row**; `null` on every other row — a server journey already carries its pace (§ A11), and someone else's speed is fog knowledge (§ A12). Always present. The worldmap is built fresh on every poll (no ETag), and `modifiers.factor` keys its cache on the character's active condition names, so gaining or losing a condition reaches the client with the next poll |
| `locomotion` | `{walk?: str, run?: str}` (optional) | Move clips the character's active **states** replace (`prompt_filters.collect_locomotion`; edited in Game-Admin → States as "Walk/Run animation override"). Each value is a clip KIND of the shared library. A state applies when it is enabled and triggered (its id as an active condition, or its condition expression); per slot the first such state by ascending id that fills it wins, so two states may contribute one slot each. **Absent** when no state overrides anything. The client plays the override instead of the WALK/RUN pose's clip whenever the figure moves on foot — server journeys (`travel.gait`) and the avatar alike — and falls back to the normal clip when the figure's set has no clip of that kind. The **ground keeps precedence**: swimming and crawling are what the terrain says (`walk.moveClip`), an override never replaces them |
| `badges` | `[{icon: str, title: str}]` (optional) | Icons behind the name tag, e.g. the intimacy privacy level. Packages contribute them on the server (capability `character.name_badges`); `title` is already in the avatar's language and is the tooltip. The client draws the icons after the name in their own element and leaves the name line (`tagName`) and the anchor height unchanged. **Absent** when there are none. |
| `pos` | `{"x": float, "z": float} \| null` | Freier Meterpunkt. **Die Wahrheit**; `location_id` wird daraus abgeleitet (Punkt im Fußabdruck). Gilt auch IN einem Raum (s. u.). `null` = der Charakter hat keinen Punkt (nie gesetzt, oder seine Location ist selbst unplatziert) — erst dann fällt ein Client auf den Location-Mittelpunkt zurück |
| `pos_origin` | `{session: str, seq: int} \| null` | Origin of the accepted position report, only on the avatar row; null for every other writer and every other character. Always present. |
| `pos_report` | `{n: int, at_s: float, reason: str} \| null` | The stamp of the accepted `POST /play/pos` report (§ A15) that put `pos` there, on EVERY row whose character is an avatar that reported it: `n` counts that avatar's accepted reports (from 1, per server process), `at_s` is the server's technical send time in seconds (`time.monotonic`, never the motion clock — a frozen world stops that one; only differences mean anything), `reason` the report's reason. Null as soon as another writer moved the point (`pos` compared on 2 places), for every character no avatar reported, after the avatar went back to the server (release `/account/release-character`, logout, a switch to another character, the reaper of sessionless avatars — unless another session still controls it) and after a server restart. Process memory (`app/core/avatar_reports.py`), no query. A client identifies a report by the PAIR (`n`, `at_s`) — `n` alone repeats after a restart — and draws a FOREIGN avatar with it (no `place`, no `interaction`, no order, no journey): it glides to the last reported point at the reported velocity (displacement between two reports over 0 < Δt ≤ 30 s, none for `stop`), clamped to 1.5…3.5 m/s (walk … run), then extrapolates that velocity for at most 2.0 s and stands; a report farther than max(5, 4.5 · Δt) m (the § A15 allowance rate 3 × 1.5 m/s) from the shown point is set at once. Always present. |
| `yaw` | `float \| null` | The avatar's own facing in radians, as its last position report gave it (§ A15, view vector `(sin yaw, 0, cos yaw)` in world x/z, normalised to [−π, π]). Only on the avatar row; null on every other row and whenever none is stored — every server writer that puts the character somewhere (travel, furniture, pool, admin move) clears it. A client applies it when it first places a free-standing avatar. Always present. |
| `travel` | `{…} \| null` | The running journey as **display state** (since plan E6 Task 6): `target_id`, `journey_id`, `eta_game`, `eta_hhmm`, `eta_label`, `starts_in_s`, `gait` — fields in **§ A11**. `null` = no journey. The block carries **no motion**: route, paces and times are the figure's travel order (`order`, § A11b), and a client draws a traveller from that order; without one, `pos` stays the position |
| `follow` | `{leader: str, slot: int} \| null` (optional) | Since plan E6 Task 5, only on the row of a **party follower**: `leader` is its leader, `slot` its index among the leader's followers (`party_engine.follower_slots`). `null` when the leader's row is not in this payload (a client cannot place a figure behind one it does not have); absent on every other row. While the leader plays a live `travel` order (§ A11b), the client draws the follower in formation behind the drawn leader (§ A11b "Travel order", party followers); otherwise its `pos` places it like any row. Since plan E7 Task 7 also behind a **freely walking avatar leader**: the server writes a free follower's `pos` onto its slot behind the leader from the leader's accepted reports (from 0.25 m of walk on, settled at a `stop`; seated, sleeping and ordered followers stay — § A15). |

- **`pos` gilt auch IN einem Raum** (2026-09-13, T4). Der Server hat den Punkt
  gestellt: frei von Wänden, Möbeln, Türzonen und Mitbewohnern. Ein Client
  ZEICHNET die Figur dort und wählt keinen Raumpunkt mehr selbst — kein
  Steh-Raster, kein alphabetischer Index, kein Gedränge um den Raummittelpunkt.
  Die Höhe bleibt Sache des Clients (Raumboden des Stockwerks am Punkt), und
  ein Charakter MIT `place` (§ A8a) steht weiterhin auf seinem Slot: der Marker
  gewinnt vor `pos`.
  Die Regel, mit der der Server wählt (`app/core/room_stand.py`, vier
  Konstanten): Kandidaten liegen auf einem Raster von **0,25 m** über der
  Bounding-Box des Raumpolygons; frei ist ein Kandidat im Polygon mit
  **≥ 0,35 m** Abstand zu jeder Polygonkante, außerhalb jeder gedrehten
  Boden-Prop-Grundfläche, die um den Körperradius **0,30 m** gewachsen ist
  (Auswahl wie `blockers[]`: mount `floor`, kein Tag `walkable`, Höhe > 0,3 m),
  außerhalb der Türzonen der Raumöffnungen und **≥ 0,70 m** von jedem anderen
  Charakter im selben Raum (wer auf einem Marker sitzt, zählt mit seiner
  Slot-Position). Gewählt wird der freie Kandidat mit dem kleinsten Abstand zum
  AUSGANGSPUNKT — bei Gleichstand größerer Wandabstand, dann kleinstes x, dann
  kleinstes z. Ist der Ausgangspunkt selbst frei, bleibt er stehen: niemand
  läuft grundlos. Ein Punkt aus einem Exit-Clip wird gegen Möbel mit
  `ACCESS_BODY_R_M` **0,15 m** statt `BODY_R_M` **0,30 m** geprüft. Ausgangspunkt ist immer die aktuelle Position (der
  Ankunftspunkt beim Betreten, der Sitz nach einer Pose). Geschrieben wird nur
  auf den SCHREIBWEGEN — Raumwechsel, Ortswechsel (auch Teleport: der
  Ankunftsraum wird dort mitgeschrieben) und Aufstehen —, nie beim Bau eines
  Payloads. Eine angekommene REISE behält dabei den Punkt, den sie gelaufen
  ist (die Tür), statt auf den Ortsmittelpunkt gezogen zu werden — sonst
  stellte sich jeder Ankömmling in die Raummitte. Mehrfaches Fragen kostet
  nichts: ein bereits freier Punkt kommt unverändert zurück. Findet die Regel keinen freien Punkt (winziger oder voll
  möblierter Raum), bleibt die Position unverändert, solange sie in der Raumhülle
  liegt; liegt sie außerhalb, setzt der Server den Innenpunkt des Raums
  (Flächenschwerpunkt, beim L-Raum der Rasterpunkt mit dem größten Wandabstand),
  auch wenn der Möbel oder Mitbewohner überlappt (2026-11-02,
  `room_stand._inside_fallback`): eine Figur steht nie im Nachbarraum, während
  `room_id` diesen Raum nennt. Zu den Schreibwegen gehören auch das **Aufwachen
  aus dem Off-Map-Schlaf** und das **Erscheinen bei der Übernahme**
  (`appear_in_world`): Beide setzen erst die Location-Mitte, dann den Stehpunkt
  im Rückkehr- bzw. Ankunftsraum (`character._place_on_return`). Vorher stand dort
  die Location-Mitte, also in dem Raum, den der Grundriss dorthin legt.
  **Der Etagen-Flur
  (§ A13c) hat keine eigene Hülle** und bekommt deshalb keinen Stehpunkt: dort
  zeichnet ein Client die Figur auf den Flur-Anker der Etage (`corridors[].anchor`,
  ebenfalls vom Server gerechnet), nicht auf `pos`. Der Hof (`__ground__`) ist
  kein Raum mit Hülle und bleibt beim bisherigen Verhalten.

- **„Außerhalb jeder Location" ist ein legaler Zustand.** Ein Charakter
  mit `location_id: ""` UND einem `pos` steht in der **Wildnis**. Beim
  Übertritt nach draußen räumt der Server neben der Location auch
  `current_room` — sonst hörte die Figur weiter in den Raum hinein, den
  sie gerade verlassen hat.
- Weder Location noch `pos` ⇒ der Charakter steht gar nicht auf der
  Karte und fehlt im Payload (unverändert).
- **Im gefoggten Payload entscheidet draußen die SICHTWEITE**: ein
  Wildnis-Charakter steht im Payload, wenn er höchstens
  `game.discovery_range_m` Meter vom Avatar entfernt ist (E6, Regel und
  Randfälle in § A12); der Avatar selbst immer, Reisende ebenfalls — aber
  nur, solange überhaupt ein Avatar aktiv ist. Ohne aktiven Avatar steht
  draußen niemand im Payload.

### A1.5 `GET /play/terrain` — gemaltes Gelände

Ein eigener Endpoint, damit die 3-Sekunden-Abfrage der Weltkarte das
Gelände nicht jedes Mal mitschleppt. Auth wie die Weltkarte
(`get_current_user`), **kein** Admin-Gate, **nie gefoggt** — Gelände ist
immer sichtbar, nur Locations verstecken sich.

```
{ default_kind: str,          # Boden der unbemalten Welt
  types:  [ {kind, name, color, passable, speed_factor, surface?, meta}, … ],
  areas:  [ {id, kind, polygon, z_order, meta}, … ],
  stamps: { <area-id>: <updated_at>, … },   # nur für den Karten-Editor
  sig:    str }               # identisch mit worldmap.terrain_sig
```

- `types` ist der **wirksame** Katalog, nach `kind` sortiert.
- `areas` kommen **von unten nach oben**: `z_order` aufsteigend, bei
  Gleichstand die Malreihenfolge. Der LETZTE Eintrag liegt oben.
- `polygon` = `[[x, z], …]` in Welt-Metern, auf 2 Stellen gerundet, 3–2050
  Punkte, automatisch geschlossen. Die Obergrenze setzt das LINIENWERKZEUG:
  eine `wavy`-Linie wird alle 3 m abgetastet, ein Kilometer Fluss sind 335
  Mittellinien-Punkte und das gehrte Band darum ist doppelt so breit.
- `stamps` ist der **Versionsstempel** jeder Fläche (`{id: updated_at}`) und
  geht nur den Karten-Editor an: er schreibt seine Bearbeitungen als lokalen
  Entwurf und speichert sie in EINEM Batch
  (`PUT /world/terrain-areas/bulk`, Plan `plan-map-save-batch.md`), wobei jede
  gepufferte Änderung den Stempel mitführt, mit dem sie geladen wurde — daran
  lehnt der Batch genau die Objekte ab, die inzwischen jemand anders
  gespeichert hat. Renderer ignorieren den Block. Er fährt NEBEN den Flächen
  und geht bewusst NICHT in `sig` ein: sonst würde ein erneutes Speichern ohne
  Formänderung jeden Client neu backen lassen.
- `sig` ist dieselbe Signatur wie `terrain_sig` in der Weltkarte: einmal
  holen, bei Signaturwechsel neu holen. Sie deckt die Flächen **und den
  WIRKSAMEN Katalog** ab (Grundstock + Welt-Zeilen, Runde 2 der
  E8-Sichtabnahme) — auch eine geänderte Saat erreicht damit laufende
  Clients und den Routing-Cache, nicht erst den nächsten Neustart.

**Geländeregeln (für beide Renderer gleich):**

- **Die oberste Fläche gewinnt.** Ein Punkt gehört der letzten Fläche,
  die ihn enthält (`z_order`, dann Malreihenfolge) — genau so, wie der
  Editor malt.
- **Unbemalt = `default_kind`.** Der Wert kommt aus der Welt-Einstellung
  `game.default_terrain_kind`, und zwar über EINE Auflösung
  (`terrain_query.default_kind()`): fehlender ODER leerer Schlüssel
  ergibt `"grass"`. Der Endpoint darf nie eine andere Vorgabe melden, als
  die Laufregeln anwenden.
- **`passable`, `speed_factor` und `meta.movement` kommen
  AUSSCHLIESSLICH aus dem Typen-Katalog** — nie aus der Fläche, nie aus einer
  Client-Tabelle, nie aus dem Namen. Eine Art ohne Katalogeintrag (Typ
  nachträglich gelöscht) gilt als begehbar mit Faktor 1,0 und `walk_run`:
  ein Loch im Katalog darf niemanden stranden lassen.
- **`passable` beurteilt die WILDNIS, nicht das Innere einer platzierten
  Location** (Entscheidung 2026-08-13, „Footprint gewinnt", Gate-Kette in
  § A15). Innerhalb eines Fußabdrucks entfällt das Gelände-Verbot ganz —
  die Platte ERSETZT den Boden fürs Stehen-Dürfen. Wer hinein darf, regeln
  Öffnungen und Regeln. Ein Renderer, der die Figur selbst hält, MUSS es
  genauso machen — sonst weigert sich das Bild zu laufen, wo der Server
  jede Meldung annimmt.
- **`speed_factor` und `meta.movement` gelten SO WEIT, WIE
  DER HIMMEL REICHT** (Befund 3 der E8-Sichtabnahme, 2026-08-13; Reichweite in Runde 2
  entschieden). Drei Orte, von innen nach außen gefragt:

  | Wo die Figur steht | Gilt das Gelände? |
  |---|---|
  | **In einem RAUM** | nur wenn er ein **Outdoor-Raum** ist (`always_visible`, § A5) — ein Innenraum hat einen Fußboden |
  | Sonst **in einem Fußabdruck** | nur wenn es eine **Flächen-Location** ist (`map3d.area_model`) — ein Gebäude bringt seine eigene Platte mit |
  | Sonst: **Wildnis** | immer |

  Ein Dorf auf einem See wird durchwatet, die Halle daneben nicht; die
  Terrasse eines Hauses watet, das Haus selbst nicht. Gemaltes Wasser unter
  einer Flächen-Location ist genau die Ansage dafür. **Zweite neutrale
  Stelle: Faktor `<= 0` in einer Flächen-Location gilt als 1,0** — eine 0 ist
  kein Tempo, sondern ein „dieser Boden war nie zum Begehen gemeint" (Fels),
  und wer dort einen Ort hinsetzt, erklärt ihn für begehbar. **Neutral heißt
  immer: Tempo 1,0 UND keiner der beiden Boden-Clips** — durch eine geflieste
  Halle im See schwimmt niemand, und niemand tritt darin Wasser.

  Die zwei Regeln stehen einmal je Sprache: `terrain_query.ground_scope` +
  `terrain_query.effective_speed_factor` (Server, auch fürs NPC-Routing und
  die Reisezeit — dort ist die Raum-Hälfte immer `None`, eine Route läuft
  zwischen den Orten) und `game/walk.groundScope` + `game/walk.terrainPace`
  + `game/walk.moveClip`/`idleClip` (3D-Client, Klemme 0,25 statt 0,1 — sie schützt
  einen Lauf-SCHRITT vor der Stillstands-Erkennung, nicht eine Kostensumme
  vor der Unendlichkeit). Ob eine Location Fläche ist, beantwortet
  `world_geometry.is_area_location` bzw. `scene/tiles.isAreaLocation` — aus
  den AUTORIERTEN Feldern, nie aus einem Stil- oder Namensraten.
- Der Katalog ist **datengetrieben**: der geteilte Grundstock
  `shared/terrain/types.json` plus Welt-Zeilen, die pro `kind` den ganzen
  Eintrag **ersetzen** (Override-Replace wie die Aktivitäten-Bibliothek).
  Eine Welt-Zeile löschen holt den geteilten Eintrag zurück.
- `kind` ist die ID (klein, ohne Leerzeichen), `name` der Anzeigetext,
  `color` (`#rrggbb`) die Farbe der 2D-Schemakarte.
- **`surface` sagt, welche Oberflächen-Art (§ A9) den Boden bekleidet**
  (2026-08-16) — die ID aus `/assets/surface-textures`, vom Autor gesetzt.
  Bis dahin entschied der NAME: eine Art trug die gleichnamige
  Bibliothek-Art. Dieser Namensabgleich ist **ersatzlos weg**. Ein Typ ohne
  `surface` — und ebenso einer, dessen `surface` die Bibliothek nicht kennt —
  rendert den Standardboden aus `color`, genau wie vorher ein Typ ohne
  gleichnamigen Eintrag. Renderer greifen NIE auf `kind` zurück: zwei Typen
  dürfen dasselbe Material tragen, ein Typ ein anders benanntes, und das
  Umbenennen eines Bibliothek-Eintrags zieht keinem Boden mehr die Textur
  aus. Bestandswelten füllt eine einmalige Boot-Migration
  (`app/core/terrain_surface_migration.py`) mit genau der Zuordnung, die die
  alte Regel ableitete.
- `types[].meta` ist **frei-form mit EINEM vertraglichen Schlüssel für die
  Fortbewegung**: `movement` (§ A9). Was auf einem Boden WÄCHST, hängt seit
  Befund B17 an der Fläche, nicht an der Art; eine alte `meta.scatter` an einem Typ liegt
  tot in der DB.

**`areas[].meta.scatter` — die Streuung (Vertrag für BEIDE Renderer):**

Eine **Liste** je Fläche, höchstens 8 Einträge, jeder Eintrag aus höchstens
elf Feldern (Server-Whitelist `app/models/terrain._sanitize_scatter_list`):

```
scatter: [ {density_per_100m2: float,   # Instanzen je 100 m² der Fläche, 0 = keine
                                        #   (nur bei spread; edge/center rechnen ohne sie)
            model?: str,                # /assets/props/<id>/model; fehlt = eingebautes Büschel
            min_spacing_m?: float,      # Mindestabstand der EIGENEN Instanzen, 0..100 m
                                        #   (bei place=edge: der STATIONSABSTAND am Rand)
            yaw_mode?: "aligned",       # Drehung relativ zur Flächenachse; fehlt = zufällig
            yaw_deg?: float,            # Basiswinkel 0..360, nur MIT yaw_mode gespeichert
            place?: "edge" | "center",  # fehlt = spread (die gestreute Fläche wie bisher)
            offset_m?: float,           # 0..100 m nach INNEN, nur MIT place=edge; fehlt = 0
            spacing_jitter_m?: float,   # Abstands-Streuung ±v m je Station, 0..min_spacing_m,
                                        #   nur MIT place=edge UND min_spacing_m; fehlt = gleichmäßig
            variant?: int,              # Listenposition der Modell-Variante, JEDE Zeile; fehlt = Formel
            sides?: "longest" | "opposite",  # welche Kanten zählen (Achse UND Randreihe), JEDE Zeile;
                                        #   fehlt = alle Kanten; auf einer Strich-Fläche
                                        #   sind es die Straßenseiten des Bandes
            reshuffle_min?: int}, … ]   # Neuwurf alle n SPIEL-Minuten, 1..100000; fehlt = nie
```

- **Fehlende oder leere Liste = es wächst nichts.** Es gibt keine Vorgabe.
- **Multi-Surface-Prop-GLBs im Native-Scatter (2026-12-13):** `native/Scatter/PropMesh.cs`
  sammelt alle Meshes und Surfaces eines Prop-GLB (z. B. Stamm opaque + Laub `AlphaScissor` /
  `DoubleSide` aus `ProcThreeTree`) in ein gemeinsam auf `y = 0` geerdetes `ArrayMesh`;
  `native/Scatter/ScatterField.cs` bindet bei >1 Surface je Surface ein eigenes
  `ScatterShaders.FromGltf(...)`-Material auf das `ArrayMesh` (weiterhin ein einzelnes
  `MultiMeshInstance3D`, geprüft in `native/Check/ScatterCheck.cs`).
- **Prozedurale Pflanzen und Steine (2026-12-18, Varianten-Typ `plant` / `rock`):**
  `frontend/src/tabs/props/plantGenerator.ts` / `rockGenerator.ts` bauen im Browser ein Full- und
  ein Low-GLB (Low zuerst hochgeladen). Pflanze = EIN Material `MASK` + `doubleSided` mit
  prozeduralem 2×2-Atlas (Laub hell/dunkel, Akzent, Rinde), Laub-Normalen zur Außenseite des
  Volumens gebogen; Stein = opakes Material mit Albedo + Normal-Map, ein zweites (Moos) nur bei
  Moos > 0, flache Unterseite auf `y = 0`, größte waagerechte Ausdehnung = eingestellte Breite.
  Ob etwas weht, entscheidet allein `sway_m(Art) × sway_factor(Prop)`: der Stein-Generator setzt
  `sway_factor` des Props auf 0; der Pflanzen-Generator hebt ein neu angelegtes Prop (gespeichert 0) auf den
  Default 1 (gespeichert als Abwesenheit), ein bereits eingestellter Faktor bleibt. Der Typ steht im Varianten-Schlüssel
  `generator`; fehlt er, folgt er aus dem Beschreibungs-Marker `(Procedural Plant)` /
  `(Procedural Rock)` (`props._infer_variant_generator`). Prüfung: `scripts/smoke_prop_generators.mjs`.
- **`min_spacing_m` ist der Mindestabstand der Instanzen EINES Eintrags
  untereinander** (Metern, 0..100, zwei Nachkommastellen; fehlend oder 0 =
  keine Bedingung). Beide Renderer geben ihn unverändert an den einen Sampler
  weiter (`@anima/scene-render` → `minSpacingM`), der Kandidaten so verwirft:

  ```
  verworfen  <=>  hypot(x − a.x, z − a.z) < min_spacing_m
                  für eine in DIESEM Lauf bereits angenommene Instanz a
  ```

  Echt kleiner, genau wie die Freihaltung um einen Grundriss: ein Prop im
  exakt eingestellten Abstand steht. Der Test läuft NACH Ring, Occludern und
  Grundrissen auf einem Kandidaten, der seine drei Zahlen schon gezogen hat —
  eine weitere Ablehnung, die nur SUBTRAHIERT, also bleiben Kandidaten-Ordinal
  (Varianten-Formel unten) und die Präfix-Eigenschaft der Vorschau unberührt.
  Er gilt je **Eintrag** (Farne dürfen unter Bäumen stehen) und je **Zelle**
  (eine Zelle ist ein eigener Lauf, an der Naht kann ein Paar enger stehen).
  **Das Try-Budget bleibt `wanted · triesPerPoint`:** ein Eintrag, dessen
  Abstand seine Dichte nicht zulässt, endet einfach mit weniger Instanzen.
- **`yaw_mode` / `yaw_deg` — die Ausrichtung (Nachtrag 2026-09-09).** Der
  dritte Zufallszug je Kandidat, `r`, wird in allen Modi gezogen (Strom und
  Varianten-Formel bleiben Byte für Byte); nur was aus ihm wird, ändert sich
  (`@anima/scene-render` → `scatterYaw`):

  ```
  fehlt:    yaw = r · 2π                                   (jeder Scatter bisher)
  aligned:  yaw = Achse + yaw_deg · π/180                  (Achse: Scatter-Erweiterung 2026-09-10)
  ```

  Bogenmaß um +y, Blickrichtung `(sin yaw, cos yaw)` — 0° = +z (Süden),
  90° = +x (Osten), dieselbe Peilung wie `flow_dir_deg`. Ein Moduswechsel
  bewegt nie ein Prop, er dreht es an Ort und Stelle. `yaw_deg` wird auf
  [0, 360) normiert, zwei Nachkommastellen, und ohne Modus nicht gespeichert
  (eine Zahl, die auf nichts wirkt); ein unbekannter Modus verliert beide
  Schlüssel. Zahlen von Hand: `native/tests/Derivations/scatter_math.md`
  Abschnitt (Q), Whitelist in `scripts/smoke_terrain_areas.py` [11y].
- **Achse, Randreihe, Mitte, Fremdabstand und Neuwurf (Nachtrag
  2026-09-10).** Eine Streuung kennt seit diesem Tag drei Platzierungen statt
  einer, dreht relativ zum RAND statt nach der Weltpeilung, hält Abstand zu
  dem, was frühere Reihen schon gepflanzt haben, und darf sich mit der
  Spieluhr neu würfeln. Der Server whitelistet nur
  (`_sanitize_scatter_entry`), gerechnet wird ausschließlich im geteilten
  Paket (`@anima/scene-render` → `scatterAxis.ts`, `occupancy.ts`,
  `scatter.ts`, `stroke.ts`); beide Renderer rufen dieselben Funktionen mit
  denselben Argumenten in derselben Reihenfolge auf. **Kein neues
  Payload-Feld.**

  **Die Flächenachse** ist die Bezugsrichtung, gegen die gedreht wird, und
  sie ist so orientiert, dass `Achse + 90°` IN die Fläche schaut. Für eine
  gemalte Fläche ist es die Kante des Rings, die dem Punkt am nächsten liegt
  (`ringEdgeAxis`, kleinste Punkt-Segment-Distanz; Gleichstand geht an die
  zuerst geprüfte Kante — das ist die schließende Kante vom letzten zum
  ersten Punkt, danach die Ringreihenfolge; weniger als drei Punkte → 0).
  Für eine Kante A→B:

  ```
  heading = atan2(dx, dz)                    mit d = (B − A)/|B − A|
  n       = Blickvektor von heading + 90° = (dz, −dx)/|B − A|
  Achse   = heading        wenn M + n·ε im Ring liegt   (M = Kantenmitte)
          = heading + π    sonst
  ```

  `ε` ist `AXIS_INSIDE_EPS_M` = 1e-4 m (0,1 mm — weit unter dem Zentimeter,
  den der Server speichert, weit über dem Float-Rauschen einer
  Kilometer-Welt), der Innen-Test ist der Even-odd-Wurf von `pointInRing`.
  Die Antwort hängt also NICHT daran, in welcher Umlaufrichtung jemand die
  Form gezeichnet hat. Eine Strich-Fläche hat keine Innenseite: ihre Achse
  ist die Laufrichtung des nächsten Segments der DEKORIERTEN Mittellinie
  (`lineAxis` über `strokeCentreLine`, kein Innen-Test, weniger als zwei
  Punkte → 0) — dieselbe Richtung, die die `along`-Reihen längst lesen.

  **Die Seitenwahl `sides` (Scatter-Erweiterung 2026-09-10, Task 10)** macht die Achse
  zur Sache der ZEILE, nicht der Fläche: sie sagt, WELCHE Kanten des
  Polygons zählen — und das für die Achse einer `aligned`-Drehung UND für
  die Kanten, an denen eine `edge`-Reihe entlangläuft (Nutzer-Entscheid).
  Kanten sind indiziert wie der Ring gezeichnet ist: Kante `i` läuft von
  `ring[i]` nach `ring[(i+1) mod n]`, die schließende Kante ist `n−1`
  (`ringSelectedEdges(ring, sides)`, geteiltes Paket):

  ```
  fehlt / "all":  alle Kanten                     (die Zeile wie bisher, byte-gleich)
  "longest":      die längste Kante;               Gleichstand → kleinerer Index
  "opposite":     die zwei längsten, aufsteigend;  Gleichstände → kleinere Indizes
  ```

  Ein 10×4-Rechteck `(0,0) (10,0) (10,4) (0,4)` hat die Kantenlängen 10, 4,
  10, 4 → `longest` = [0] (Kante 2 gleich lang, 0 ist kleiner), `opposite`
  = [0, 2] — die Langseiten. Die L-Form `(0,0) (10,0) (10,4) (4,4) (4,10)
  (0,10)` hat 10, 4, 6, 6, 4, 10 → `longest` = [0] (Gleichstand mit 5),
  `opposite` = [0, 5]. `ringEdgeAxis(ring, x, z, edges)` misst dann NUR die
  gewählten Kanten — dieselbe Schleife, dieselbe Gleichstandsregel, die
  übrigen Kanten werden nie vermessen: am Punkt `(5, 3.5)` des Rechtecks
  antworten alle Kanten mit der Oberkante (π/2, 0,5 m entfernt), `longest`
  mit der Unterkante (3π/2, die einzige gemessene), `opposite` wieder mit
  der Oberkante. `areaAxis(line, ring, sides)` reicht das Wort durch, und
  beide Renderer fragen die Achse seither JE ZEILE ab (`ground.ts
  axisOfRow`, `mapMath.ts` am Kopf jeder Zeile) statt einmal je Fläche;
  eine Zeile ohne das Wort liest die Flächenachse wie bisher. Der Server
  speichert das Feld in JEDER Platzierung (wie `variant`), Junk und `"all"`
  verlieren den Schlüssel. Zahlen von Hand:
  `native/tests/Derivations/scatter_math.md` (R6, R7), Whitelist
  `scripts/smoke_terrain_areas.py` [11p]; die Aufrufreihenfolge beider
  Renderer pinnt `scripts/smoke_scatter_preview.mjs` (K5).

  **Auf einer STRICH-FLÄCHE sind die Seiten die STRASSENSEITEN** (Nachtrag
  2026-09-10, Task 11 — „es ging immer um Straßen"). Der Ring einer
  Strich-Fläche ist keine gemalte Form, sondern das gemiterte BAND, das
  `strokeToPolygon` um die Mittellinie legt: Seite A vorwärts, Seite B
  zurück, `2n` Punkte. Damit liegen die Kanten fest —

  ```
  Seite A       0 … n−2          Straßenende    n−1
  Seite B       n … 2n−2         Straßenanfang  2n−1   (die schließende Kante)
  ```

  — und `ribbonSelectedEdges(ring, sides)` (geteiltes Paket) antwortet:
  `fehlt`/`"all"`/Junk = alle Kanten (die Zeile wie bisher), `"longest"` =
  die LÄNGERE Seite (Summe ihrer Kantenlängen; bei Gleichstand Seite A),
  `"opposite"` = beide Seiten OHNE die zwei Enden. Eine gerade Straße
  `[(0,0),(100,0)]` der Breite 6 ist das Band (0,−3) (100,−3) (100,3)
  (0,3): `longest` = [0] (beide Seiten 100 m, Gleichstand → A),
  `opposite` = [0, 2]. Bei einer Kurve `[(0,0),(50,0),(50,50)]` ist das Band
  (0,−3) (53,−3) (53,50) (47,50) (47,3) (0,3): Seite A misst 53 + 53 = 106,
  Seite B 47 + 47 = 94 → `longest` = [0, 1], die ÄUSSERE Bordkante. **Die
  Achse einer Strich-Fläche bleibt die Mittellinie** (`lineAxis`), das Wort
  wirkt dort also nur auf die Kanten einer `edge`-Reihe. Beide Renderer
  reichen die Auswahl identisch an den Kantenaufruf durch
  (`edges: line ? ribbonSelectedEdges(ring, sides) : undefined`), gepinnt in
  `scripts/smoke_scatter_preview.mjs` (K5); Zahlen von Hand:
  `native/tests/Derivations/scatter_math.md` (R8, U6, X11).

  **`yaw_mode: "aligned"`** ist der einzige Modus: `yaw = Achse +
  yaw_deg · π/180`, auf [0, 2π) normiert. Damit heißt derselbe Winkel an
  jeder Kante und auf jeder Form dasselbe: **0° = parallel zum Rand** (ein
  Auto steht am Bordstein in Fahrtrichtung), **90° = schaut in die Fläche**
  (eine Bank am Platzrand blickt zur Mitte), **270° = schaut nach außen**
  (eine Hausfront wendet sich der Straße zu). Der Yaw-Zug fällt in JEDEM
  Modus (drei Zahlen je Kandidat, wie bisher), ein Moduswechsel bewegt also
  weiterhin kein Prop. Die Achse wird nur unter `aligned` erfragt, nur für
  einen ÜBERLEBENDEN und erst NACH dem Zug — sie ist eine reine Funktion der
  Position, ändert also keine Antwort, und ein verworfener Kandidat bezahlt
  den Lauf über die Ringkanten nicht.

  **Die abgelösten Modi `fixed`/`quarter`** haben nirgends mehr einen Leser;
  eine einmalige Boot-Migration (`migrate_scatter_yaw_mode_once`, idempotent,
  schreibt nur geänderte Flächen) hat sie in gespeicherten Flächen zu
  `aligned` gemacht und `yaw_deg` stehen gelassen. Der WERT blieb, seine
  BEDEUTUNG wechselte: aus einer Weltpeilung wurde ein Winkel relativ zur
  Fläche — eine Reihe mit `fixed 90°` schaut seither nicht mehr nach Osten,
  sondern in die Fläche.

  **`place: "edge"` — die Reihe am Rand** (`ringStations` +
  `scatterEdgeInstances`). Die Bogenlänge läuft über den GESCHLOSSENEN Ring
  (die letzte Kante zurück zum Anfangspunkt eingeschlossen), Station k liegt
  bei

  ```
  s_k   = start + k · spacing,   s_k < L,   start = spacing/2
  spacing = min_spacing_m        (in diesem Modus der STATIONSABSTAND)
  Punkt = P(s_k) + n_in · offset_m,   n_in = Blickvektor von Achse + 90°
  ```

  auf der Kante, deren halboffene Spanne `[cum_i, cum_i+1)` `s_k` enthält;
  `s = L` ist wieder `s = 0` und keine Station, und ein Scatter-Eintrag hat
  kein `start_m`. **Mit `spacing_jitter_m` (Scatter-Erweiterung 2026-09-10, Task 9)
  atmet der Abstand:** jede Station zieht EINEN Wert `r_k` aus einem EIGENEN
  Strom `seededRandom(seed + ':jitter')` — `seed` ist der Zeilen-Seed samt
  Epoche, „New mix" würfelt also auch die Abstände neu; der Yaw-Strom der
  Zeile bleibt unberührt — und

  ```
  j_k = (2 · r_k − 1) · spacing_jitter_m
  s_0 = start + j_0,   s_k = s_{k−1} + spacing + j_k,   s_k < 0 → 0,   Ende bei s_k ≥ L
  ```

  Ein Zug je Kandidat, auch für den abschließenden (sein `j` entscheidet,
  dass Schluss ist) und auch für Stationen, die ein Verdikt später
  subtrahiert. Ohne das Feld (oder 0) wird der Strom nicht geöffnet und die
  Reihe ist byte-gleich die gleichmäßige. Der Server speichert das Feld nur
  MIT `place: "edge"` UND `min_spacing_m`, geklemmt auf `0..min_spacing_m`
  mit zwei Nachkommastellen. Zahlen von Hand:
  `native/tests/Derivations/scatter_math.md` (U4), Whitelist
  `scripts/smoke_terrain_areas.py` [11p]. **`density_per_100m2` wirkt hier nicht** (gespeichert wird
  sie trotzdem, ein Moduswechsel verliert also nichts). Je Station EIN Zug
  aus dem Reihen-Strom `scatterSeed(area_id, index, epoche)`, immer und vor
  jedem Verdikt; danach in dieser Reihenfolge: im Ring → Occluder →
  Grundrisse (`clearM`) → Belegung, und der Überlebende wird in die Belegung
  eingetragen. Der Ring-Test prüft den um `ε` nach innen geschobenen Punkt —
  bei `offset_m` 0 liegt eine Station AUF dem Rand, und der Even-odd-Wurf
  zählt einen Randpunkt an der einen Kante als innen, an der anderen als
  außen; ohne den Schubs verschwände die halbe Reihe ohne sichtbaren Grund
  (Befund 2026-09-10). Stationen, die der Versatz aus der Form hinausschiebt
  (eine spitze Ecke, ein Versatz breiter als ein schmaler Arm), fallen weg —
  eine **Subtraktion**: das Ordinal zählt sie mit, die Variante der übrigen
  Stationen bleibt (`variant` der Zeile, sonst `(FNV-1a(seed) + Ordinal)
  mod n`). Die Reihe wird EINMAL für den ganzen Ring gerechnet, das
  Kamerafenster filtert der Aufrufer, genau wie bei `along`.

  **Mit `sides` (Scatter-Erweiterung 2026-09-10, Task 10) läuft die Reihe nicht mehr
  um den geschlossenen Ring, sondern je gewählter Kante EINEN eigenen
  Lauf** (`ringStations(ring, {…, sides})`), in aufsteigendem Kantenindex:
  jeder Lauf beginnt neu bei `s = start` auf SEINER Kante und endet beim
  ersten `s ≥ Kantenlänge`; die Jitter-Formel startet je Lauf neu, zieht
  aber aus DEMSELBEN Strom weiter (ein Zug je Kandidat, Lauf für Lauf —
  dieselbe Zeile unter `all` und unter `opposite` ist eine andere, aber
  ebenso deterministische Folge), und das `ordinal` zählt über alle Läufe
  durch, die Varianten-Formel also mit. Rechteck, Abstand 7, Einzug 1:
  `longest` → nur Kante 0, `s = 3.5` → `(3.5, 1)`, Ordinal 0 (`10.5 ≥ 10`
  beendet den Lauf); `opposite` → Kante 0: `(3.5, 1)`, dann Kante 2 von
  (10,4) nach (0,4): `s = 3.5` → `(6.5, 4)` → `(6.5, 3)`, Ordinal 1.
  `fehlt`/`"all"` ist der Ringlauf von oben, byte-gleich. Zahlen von Hand:
  `native/tests/Derivations/scatter_math.md` (U5, X10).

  **EIN LAUF JE KETTE, nicht je Kante** (Scatter-Erweiterung 2026-09-10, Task 11). Ein
  Lauf gehört nicht einer Kante, sondern einer KETTE zusammenhängender
  Kanten, und läuft über deren KUMULIERTE Bogenlänge — genau wie der
  geschlossene Ring. Die Option `edges` (eine explizite Kantenliste des
  Aufrufers; sie schlägt `sides`) wird in Ringreihenfolge gelesen und an
  jeder Lücke geschnitten: jede maximale Gruppe AUFEINANDERFOLGENDER
  Indizes ist ein Lauf, über die schließende Kante hinweg wird nie
  zusammengefasst. Genau das braucht eine Straße: eine dekorierte
  Bordkante besteht aus hunderten winziger Bandkanten, die EINE Reihe
  tragen — sonst begänne an jeder Kante eine neue Reihe. Gerade Straße
  (Band oben), Abstand 25, Einzug 1, `opposite`: Seite A trägt `s = 12.5,
  37.5, 62.5, 87.5` → `(12.5, −2)` … `(87.5, −2)` (Achse 3π/2, Einschub nach
  +z), Seite B läuft zurück → `(87.5, 2)`, `(62.5, 2)`, `(37.5, 2)`,
  `(12.5, 2)` (Achse π/2), Ordinale 0..7, auf den beiden Enden steht
  nichts. **Dieselbe Straße mit einem Klick mehr** (`[(0,0),(40,0),(100,0)]`,
  Seite A = Kanten 0 und 1) liest DIESELBEN acht Stationen; ein Lauf je
  Kante läge bei 12.5, 37.5, 52.5, 77.5. Für Polygone bleibt `sides` ein
  Lauf je gewählter Kante: „die längste" und „die zwei längsten" benennen
  einzelne Seiten, und zwei zufällig benachbarte sind zwei Seiten, keine
  längere. Zahlen von Hand:
  `native/tests/Derivations/scatter_math.md` (U6, X11).

  **`place: "center"` — die eine Mitte** (`polylabel` +
  `scatterCenterInstance`). Der Punkt ist der **Pol der Unzugänglichkeit**,
  der Punkt mit dem größten Abstand zum Rand — nicht der Schwerpunkt, der
  bei einem L 12 cm vor der Innenwand und bei einer Sichel ganz außerhalb
  der Form liegt. Mapbox' Polylabel (2016), ausgeschrieben statt abhängig:
  die Bounding-Box wird in Quadratzellen der Kantenlänge
  `min(Breite, Höhe)` gekachelt, jede Zelle trägt die vorzeichenbehaftete
  Distanz `d` ihrer Mitte und die Schranke `max = d + h·√2`, die kein Punkt
  in ihr überschreiten kann; eine Prioritätswarteschlange gibt die
  aussichtsreichste Zelle aus, und geviertelt wird nur, solange
  `cell.max − bestD > precision` gilt — bei `cell.max − bestD ≤ precision`
  ist die Zelle fertig. `precision` ist 0,5 m (ein Prop, kein
  Vermessungspunkt), Startwerte sind Schwerpunkt und Box-Mitte, und
  `POLYLABEL_MAX_CELLS` = 100000 geöffnete Zellen ist ein Wächter, kein
  Budget. Ein Ring mit weniger als drei Punkten und ein Pol ohne Abstand zum
  Rand setzen nichts. Sonst: EIN Zug aus demselben Strom, Achse am Pol
  (`axisAt` des Aufrufers — bei Strich-Flächen `lineAxis` —, sonst
  `ringEdgeAxis`), Verdikte Occluder → Grundrisse → Belegung, dann
  eintragen. Variante wie bei jeder Zeile (`variant` gesetzt → geklemmte
  Listenposition, sonst die Formel — hier mit Ordinal 0).

  **`reshuffle_min` — der Neuwurf mit der SPIELUHR.** Eine Zeile mit dem Feld
  wird alle n Spielminuten neu gewürfelt:

  ```
  epoche = floor(game_time.total_seconds / (reshuffle_min · 60))   (reshuffleEpoch)
  Seed   = <bisheriger Seed>:e<epoche>                             (seedEpochSuffix)
  ```

  also `terrain:scatter:<area_id>:<index>:<cx>,<cz>:e<epoche>` je Zelle,
  `terrain:scatter:<area_id>:<index>:e<epoche>` für `edge`/`center` und
  `terrain:along:<area_id>:<index>:e<epoche>` für eine Reihe an der Linie.
  **Ohne das Feld hängt gar kein Suffix an**, die Seeds sind Byte für Byte
  die alten. `total_seconds` kommt aus dem Wurzelfeld `game_time` des
  Worldmap-Payloads (§ A1.3) — kein neues Feld, kein neuer Server-Code —, und
  weil es die SPIEL-Uhr ist, steht der Neuwurf in einer eingefrorenen Welt
  still und läuft bei größerem Tick-Faktor schneller. Beide Renderer rechnen
  die Epoche aus demselben Wert: der Client baut sein Scatter-Fenster neu,
  sobald für irgendeine Zeile die Epoche wechselt; die Editor-Vorschau ist
  eine Momentaufnahme des Ladezeitpunkts (kein Timer — ein Reload holt die
  nächste Epoche).

  **Der Fremdabstand** (`OccupancyGrid`, `occupancy.ts`) ist der Gedanke des
  `min_spacing_m` über ZEILEN- und Flächengrenzen hinweg: jede überlebende
  Instanz wird mit ihrer halben Ausdehnung abgelegt, und ein späterer
  Kandidat fällt weg, solange sein eigener Kreis einen abgelegten schneidet:

  ```
  geblockt  <=>  hypot(x − ax, z − az) < r + ar   für ein abgelegtes (ax, az, ar)
  ```

  **Echt kleiner**, wie beim Eigenabstand und bei der Grundriss-Freihaltung:
  zwei Props, die sich genau berühren, stehen beide. Die Radien sind die
  halben Ausdehnungen (`occupyR`, sonst `clearM`) — der 3D-Client gibt die
  gemessene halbe Breite, der Editor `h · 0.5` über dieselbe Zielhöhe wie
  der Client (`prop_height_m`, sonst 2 m); ein Autorenfeld
  dafür gibt es nicht, der Abstand ist die Summe der halben Breiten und
  sonst nichts. **Die eigene Zeile zählt nicht** (Fix 2026-09-10): jede
  Instanz wird unter dem Tag ihrer Zeile abgelegt (`occupyTag`, der zell-
  und epochenunabhängige Zeilen-Seed, in beiden Renderern derselbe String),
  und `blocks` übergeht Einträge mit dem eigenen Tag — der Fremdabstand gilt
  gegenüber ANDEREN Zeilen, innerhalb einer Zeile gilt allein
  `min_spacing_m`; eine einzelne Zeile ohne fremde Einträge liefert damit
  byte-gleich das Bild von vor dem Fremdabstand. Die
  **Reihenfolge** ist die des Payloads: Flächen von unten nach oben, je
  Fläche erst `meta.stroke.along[]` nach Index, dann `meta.scatter[]` nach
  Index; innerhalb einer Zelle also erst alle along-Instanzen, dann die
  `edge`/`center`-Zeilen, dann die gestreuten. Die Prüfung ist das LETZTE
  Verdikt, nach Ring, Occludern, Grundrissen und Eigenabstand — wieder eine
  reine **Subtraktion**, Ordinal und Variante der Überlebenden bleiben. Das
  Raster ist **rein additiv** (nichts wird je entfernt, sonst könnte eine
  späte Zeile einen Platz wieder freigeben, gegen den sich eine frühe schon
  entschieden hat), und es gehört **einer Zelle**: der Aufrufer legt es je
  Zelle an und wirft es mit ihr weg — **die Naht-Ausnahme des Eigenabstands
  gilt also unverändert auch für den Fremdabstand**. `scatterCellInstances`
  fragt für jeden Kandidaten der Zelle, trägt aber nur Überlebende INNERHALB
  des gemalten Rings ein: ein Prop, das niemand zeichnet, darf der nächsten
  Fläche nichts wegnehmen.

  Zahlen von Hand: `native/tests/Derivations/scatter_math.md` Abschnitte (Q)
  Drehung, (R) Achse, (T) Pol, (U) Stationen, (V) Belegung, (W) Epoche und
  (X) Rand- und Mitte-Sampler; Whitelist und Migration
  `scripts/smoke_terrain_areas.py` [11y]/[11p]/[11m].
- **`meta.stroke.along[]` — die Strich-Streuung (Nachtrag 2026-09-09).** Eine
  mit dem LINIENWERKZEUG gezeichnete Fläche trägt in ihrem Rezept zusätzlich
  Reihen von Props ENTLANG ihrer Mittellinie — Laternen, Alleebäume, parkende
  Autos, Bänke. Höchstens 8 Reihen; Whitelist
  `app/models/terrain._sanitize_along_entry`:

  ```
  along: [ {model?: str,        # /assets/props/<id>/model; fehlt = die Reihe setzt nichts
            spacing_m: float,   # Abstand der Stationen entlang der Linie, 1..500 (Vorgabe 20)
            offset_m: float,    # seitlicher Abstand von der Mittellinie, 0..100 (Vorgabe 0)
            side?: "left" | "both" | "alternate",   # fehlt = rechts (in Zeichenrichtung)
            yaw_deg?: float,    # Drehung RELATIV zur Laufrichtung, 0..360; fehlt = 0
            yaw_mode?: "random",# fehlt = fest; random = je Instanz ein Zug aus dem Reihen-Seed
            start_m?: float,    # Bogenlänge der ersten Station, 0..spacing; fehlt = spacing/2
            spacing_jitter_m?: float,  # Abstands-Streuung ±v m je Station, 0..spacing; fehlt = gleichmäßig
            variant?: int,      # Listenposition der Modell-Variante; fehlt = Formel
            reshuffle_min?: int}, …]  # Neuwurf alle n SPIEL-Minuten, 1..100000; fehlt = nie
  ```

  Die Auslieferung hängt dieselben Prop-Fakten an wie an einen Scatter-Eintrag
  (`variants`, `model_variants`, `prop_height_m`, `sway_factor`,
  `ground_offset_m` — dieselbe Schleife `terrain.with_scatter_props`).

  **Die Achse ist die DEKORIERTE Mittellinie**, aus der der Editor das
  Polygon gebaut hat: `@anima/scene-render` → `strokeCentreLine(recipe)` =
  `decorateStroke(points, style, spacing_m | 10, amplitude_m | 2)`. Die
  Dekoration zog dafür aus `mapMath` ins Paket; sie ist deterministisch
  (Seed aus den geklickten Punkten), also laufen Laternen auch an einer
  welligen Straße auf dem Asphaltrand.

  **Die Stationen** (`strokeStations`, dieselbe Funktion für Editor-Vorschau
  und 3D-Client): Bogenlänge `s_k = start + k · spacing`, `0 ≤ s_k ≤ L`;
  Tangente `(dx, dz)` des Segments, in dem `s_k` liegt; Normale rechts
  `(−dz, dx)`, links `(dz, −dx)` (auf einer Karte mit z nach Süden: rechts und
  links des Gehenden in Zeichenrichtung); Instanz bei `P(s_k) + n · offset_m`;
  Yaw `atan2(dx, dz) + yaw_deg·π/180`, **auf der linken Seite die Laufrichtung
  vorher umgekehrt (+π)** — so schaut eine Bank mit `yaw_deg 90` von beiden
  Seiten zur Straße, ein Auto mit 0 steht in Fahrtrichtung der jeweiligen
  Seite. `alternate` = Station k rechts (gerade) / links (ungerade); `both`
  = je Station zwei Instanzen (rechts, dann links). `random` zieht den Yaw aus
  `terrain:along:<area_id>:<index>`, ein Zug je Instanz, sonst nichts.
  **`spacing_jitter_m` (Scatter-Erweiterung 2026-09-10, Task 9)** streut die Stationen
  genau wie bei der Rand-Reihe: `j_k = (2·r_k − 1) · spacing_jitter_m`,
  `s_0 = start + j_0`, `s_k = s_{k−1} + spacing + j_k`, `s_k < 0 → 0`, Ende
  hinter `L`; `r_k` aus dem EIGENEN Strom `seededRandom(seed + ':jitter')`
  (Zeilen-Seed samt Epoche), ein Zug je Kandidat, der Yaw-Strom von `random`
  bleibt unberührt; ohne das Feld byte-gleich die gleichmäßige Reihe. Der
  Server klemmt es auf `0..spacing_m`. Zahlen von Hand:
  `scripts/smoke_stroke_styles.mjs` [S14], Whitelist [11z].

  **Subtraktion wie beim Scatter:** Instanz in einer SPÄTEREN Fläche
  (Occluder) oder von einem Grundriss geblockt (`footprintBlocks`, `clearM`)
  fällt weg, ihre laufende Nummer bleibt vergeben — die Variante der
  übrigen Instanzen ändert sich nicht. Die eigene Fläche prüft NICHT (der
  Versatz sagt, ob die Reihe auf dem Asphalt oder daneben steht). Variante:
  `variant` gesetzt → alle diese Listenposition (auf n geklemmt), sonst
  `(FNV-1a(seed) + Nummer) mod n`. Seit 2026-09-10 kommt als LETZTES Verdikt
  die Belegung dazu (`occupied`, geprüft mit `occupyR`; ein Überlebender wird
  dort eingetragen), und mit `reshuffle_min` trägt der Reihen-Seed die
  Epoche — beides in exakt der Form des Nachtrags oben, denn along-Reihen
  laufen in derselben Zelle vor den Scatter-Zeilen.

  **Client:** `ground.ts buildScatter` führt jede Reihe durch denselben
  `ScatterProp`-Bau wie eine Scatter-Zeile (LOD, Impostor, Wind, Bodenprobe,
  Download-Reihenfolge) — nur die Punkte kommen aus `strokeStations`, auf die
  Zellen des Kamerafensters gefiltert. **Editor:** Strich-Chip → „Along the
  line", die Stationen erscheinen in der „Scatter preview" als Punkte in den
  Farben hinter den Scatter-Zeilen. Zahlen von Hand:
  `scripts/smoke_stroke_styles.mjs` [S1]–[S11], Whitelist
  `scripts/smoke_terrain_areas.py` [11z], Auslieferung [12c].
- **Der Server hängt an einen Eintrag mit Prop-`model` zusätzlich
  `variants: {tier: "/assets/props/<id>/model?tier=<tier>&v=<source-sha16>"}`** — nur die
  Stufen, die das Prop WIRKLICH hat, aufgelöst mit derselben einen Regel
  `pickVariant` wie die Szenen-Props (§ B1); fremde/absolute URLs und Props
  ohne Mesh bekommen den Schlüssel nicht, und ohne `variants` lädt ein Client
  weiter `model`. Welche Stufe er wann nimmt, ist **Anzeige-Politik des
  Clients** (Distanz-Hysterese, Sichtweite, Instanz-Budget — in
  `development_instructions/done/plan-scatter-lod.md` festgehalten), kein
  Payload-Vertrag: gespeichert bleiben die drei Felder oben.
- **Hat das Prop mehrere Modell-Varianten, hängt der Server zusätzlich
  `model_variants` an** — eine Stufen-Karte je AKTIVER Variante MIT Mesh, in
  der Reihenfolge des Props, gebaut wie überall sonst (§ B2-Nachtrag): die
  primary omits `variant`, each additional map uses
  `?variant=<i>&tier=<tier>&v=<source-sha16>` (content version/cache rule above).
  **`variants` IST Element 0.** Das Feld kommt NUR bei mehr als einer Variante
  mit, also merkt ein Prop mit einer Variante von der Sache nichts.
  **Welche Instanz welche Variante zeigt, steht NICHT im Payload** — und das
  ist die eine Stelle, an der der gemalte Scatter von jeder anderen
  Platzierung abweicht: seine Instanzen entstehen erst im Kamera-Fenster des
  Clients, es gibt also keine Server-Zeile, an die eine Zahl gehängt werden
  könnte. Stattdessen rechnen **beide Renderer dieselbe eine Formel** über den
  Zellen-Seed, den der Sampler ohnehin hat (`@anima/scene-render`
  → `scatterVariantIndex`, § B2-Nachtrag):

  ```
  variant = ( FNV-1a(scatterCellSeed(area, row, cx, cz)) + Kandidat ) mod n
  ```

  `Kandidat` ist die laufende Nummer im Strom der Zelle, **verworfene
  eingeschlossen** — aus demselben Grund, aus dem der Yaw vor dem Test gezogen
  wird: eine Ablehnung muss SUBTRAHIEREN. Ein über die Überlebenden gezählter
  Index würde jeden Baum hinter einem neu gemalten Gebäude zu einer anderen
  Baumart machen, und zwar auch dann noch, wenn nur die gemessene Prop-Breite
  nachträglich genauer wird. `n <= 1` antwortet immer 0, also ist das Ergebnis
  Zeichen für Zeichen das alte. **Seit 2026-09-10 (Task 8) darf JEDE
  Scatter-Zeile — spread, edge, center — mit `variant` eine Listenposition
  festlegen:** dann tragen alle ihre Instanzen `min(max(⌊variant⌋, 0), n−1)`
  statt der Formel (`@anima/scene-render` → `scatterPinnedVariant`, Option
  `variant` an allen drei Samplern); Strom, Verdikte, Position und Yaw
  bleiben unverändert, nur das Feld `variant` der Rückgabe wechselt, und bei
  `n <= 1` fehlt es weiterhin. Im Editor ist das Select „Variant" jeder
  Zeile mit Prop: „Random" = kein Schlüssel, „Variant 1 … N" = Position
  0 … N−1 (1-basiert angezeigt wie bei Welt-Props); Zahlen von Hand in
  Abschnitt (N6)/(X9) desselben Smokes. Der 3D-Client baut daraus **eine
  `InstancedMesh` je (Zeile, Variante)** statt je Zeile
  (`ground.ts buildScatter`); Zahlen von Hand in
  `native/tests/Derivations/scatter_math.md` Abschnitt (N). Die
  Karten-Editor-Vorschau bleibt Punkte und fragt gar nicht erst nach Varianten.
- **Der Server hängt an denselben Eintrag zusätzlich `prop_height_m`** — die
  ECHTE Höhe des Props in Metern aus seinem Bibliotheks-Datensatz
  (`app/core/props.prop_scatter_facts`, dieselbe Zahl, die der Props-Tab
  zeigt und editiert). Auch das ist reine Auslieferung, nie gespeichert: eine
  im Props-Tab korrigierte Höhe wirkt beim nächsten Refetch. Fremde/absolute
  URLs und Einträge ohne `model` bekommen den Schlüssel nicht; ein Datensatz hat
  IMMER eine Höhe (ohne eigene Maße den 1-m-Platzhalterwürfel), „kein
  Schlüssel" heißt also „kein Prop", nicht „keine Höhe".
- **Zielhöhe = Prop-Höhe (Scatter-Erweiterung 2026-09-10, Task 9):** das geladene Mesh
  wird uniform skaliert, bis seine Bounding-Box so hoch ist wie
  `prop_height_m` des Props — **2,0 m**, wo kein Prop-Datensatz antwortet
  (fremde URL). Ein Höhenfeld am Eintrag (`height_m`) gibt es nicht mehr: die
  Whitelist verwirft es, kein Renderer liest es, eine alt gespeicherte Zahl
  wirkt nicht; die Höhe eines Props steht im Props-Tab und nur dort (bis
  Task 9 konnte eine am Eintrag autorierte Höhe die Bibliothek überstimmen;
  Befund 12 der Sichtabnahme hatte die Bibliothekshöhe als Rangstufe
  eingeführt). Die Autorengröße der Datei gilt nie — „was die
  Datei sagt" ist in einer Meter-Welt keine Größe (Befund 1 der E8-Sichtabnahme:
  ein in Zentimetern exportierter Baum stand 2 cm hoch neben der 1,70-m-Figur;
  Befund 12 war die Gegenrichtung: mit der flachen Vorgabe stand jeder Baum
  avatarhoch). Along-Stationen ohne `prop_height_m` (Prop ohne Datensatz)
  fallen wie der Scatter auf 2 m zurück.
  Das eingebaute Büschel ist **0,8 m** hoch (hüfthoch statt
  kniehoch). **Jedes Prop steht AUF dem Boden**: die Geometrie wird auf
  Unterkante = 0 geschoben, nachdem die Mesh-Transform innerhalb der GLB
  eingebacken ist (Befund B16).
- **Die Platzierung ist deterministisch und für beide Renderer DIESELBE
  FUNKTION** (`@anima/scene-render` → `scatterInstances`; der Karten-Editor
  zeichnet damit seine Draufsicht-Vorschau, der 3D-Client bepflanzt damit).
  Seed: `terrain:scatter:<area_id>:<index>` — flächen- UND eintrags-stabil.
  Verfahren: Rejection-Sampling in der Bounding-Box des bereinigten Rings,
  DREI Zufallszahlen je Kandidat (x, z, Yaw), Yaw bewusst VOR dem Test.
- **Gestreut wird nur, wo die Fläche selbst die oberste ist** (Befund 2 der
  E8-Sichtabnahme). `areas` kommt von unten nach oben (`z_order` ASC,
  `created_at` ASC), also ist die Listenreihenfolge die Stapelreihenfolge: ein
  Kandidat, der im bereinigten Ring IRGENDEINER späteren Fläche liegt, fällt
  weg. Der Wald unter dem darübergemalten Fluss wächst nicht mehr durchs
  Wasser. Getestet mit derselben Even-odd-Regel wie der eigene Ring
  (`pointInRing`, Server-Semantik `point_in_polygon`), und weil der Yaw auch
  hier vorher gezogen wird, ist es wieder eine reine **Subtraktion**. Seit
  2026-09-10 folgt darauf noch die Belegung (Scatter-Erweiterung, oben): was frühere
  Zeilen DERSELBEN Zelle gepflanzt haben, blockt genauso — als letztes
  Verdikt und ebenfalls nur subtrahierend.
- **Grundflächen platzierter Locations werden ausgespart** (Befund B18):
  ein Kandidat im Footprint-Quadrat (Zentrum, `yaw_deg`, `plan_width_m` —
  das GEHOBENE Feld) fällt weg. Weil der Yaw vorher gezogen wird, ist das
  eine **Subtraktion**: ein neu gesetztes Gebäude räumt genau die Props weg,
  auf denen es steht, und verschiebt die übrigen nicht.
- **Der Client sieht dabei nur die ihm BEKANNTEN Locations, und das ist so
  gewollt.** Unter dem Fog steht ein unentdeckter Ort nicht im Payload, sein
  Boden wird also mitbestreut. Andersherum wäre es ein Leak: eine Lichtung
  in Gebäudegröße verriete genau den Ort, den der Schleier verbirgt. Die
  Props korrigieren sich beim Entdecken von selbst (die Zeile kommt, die
  Footprint-Signatur bewegt sich, die Fläche wird neu gesampelt). Niemals
  „reparieren", indem der Client die ungefilterte Liste holt.
- **Ein Location-Umzug ändert `terrain_sig` NICHT.** Ein Client, der
  Footprints aussparen will, braucht die Footprint-Signatur (Zentrum, Yaw
  UND Kantenlänge) als ZWEITEN Rebuild-Auslöser; ohne sie stehen die Bäume
  bis zum Reload im frisch platzierten Gebäude.

### A1.6 Fog: was gefiltert wird und was nicht

Vollständig in § A12. Für die Kartengeometrie zählt:

- **Platzierte** Locations laufen durch `location_visible_to_character`;
  **unplatzierte** passieren immer (sie stehen auf keiner Karte).
- `world_bounds` wird **vor** dem Filter gerechnet: der Kartenrahmen darf
  nicht springen, sobald der Avatar etwas entdeckt.
- **Gelände wird nie gefoggt** — `GET /play/terrain` kennt keinen
  Fog-Modus. Der Dunst (seit 2026-08-24) ändert daran nichts: er liegt als
  Sicht-Effekt ÜBER der Landschaft, die Geometrie kommt vollständig.
- **Figuren dagegen schon**: seit 2026-08-24 filtert der Server jede Figur
  weg, die in einer unerkundeten Zelle steht (§ A12, Zeile `characters[]`).

### A1.7 Editor-CRUD (Game-Admin, E2)

Schreibseite der beiden neuen Datenbestände; alle Antworten `{"status":
"success", …}`, ungültige Eingaben **400**. Angelegt wird ausschließlich
über `POST` (die Id vergibt der Server); ein `PUT` auf eine unbekannte
Id antwortet **404**, legt also nichts an — ein wiederholter alter `PUT`
kann eine gelöschte Fläche nicht zurückholen. Bei den Terrain-Typen ist
der `PUT` dagegen bewusst ein Upsert: dort IST der Pfad-`kind` die
fachliche Id, und „Override setzen“ heißt anlegen-oder-ersetzen.
Dieselbe Auth-Lage wie die übrigen Location-Schreibrouten desselben
Routers.

| Route | Antwort / Wirkung |
|---|---|
| `GET /world/terrain-types` | `{types (nach kind sortiert), sources}` — `sources` sagt pro `kind` `"shared"` oder `"world"` |
| `PUT /world/terrain-types/{kind}` | Legt/ersetzt den **Welt-Override** einer Art → `{status, type}` |
| `DELETE /world/terrain-types/{kind}` | Entfernt nur den Override (der geteilte Eintrag kommt zurück); **404**, wenn es keinen gab |
| `GET /world/terrain-areas` | `{areas (unten→oben), sig}` |
| `POST /world/terrain-areas` | Neue Fläche, **die Id vergibt der Server** → `{status, area}` |
| `PUT /world/terrain-areas/{id}` | Ersetzt `kind`/`polygon`/`z_order`/`meta` einer **bestehenden** Fläche → `{status, area}`; **404**, wenn es die Id nicht gibt |
| `DELETE /world/terrain-areas/{id}` | Löscht eine Fläche; **404**, wenn es sie nicht gab |
| `GET /world/height-areas` | `{areas, sig, step_m, default_step_m, tile_step_m, max_slope_deg, max_step_height_m}` — die autorierten **Höhenflächen** (§ A16) in stabiler Anlege-Reihenfolge, dazu der aktuelle Übersichts-Schritt und der feinste (Befund 14: die Vergröberung ist sonst unsichtbar) sowie der **Kachel-Schritt**, aus dem der Editor die Plateau-Rampe `tan(max_slope_deg) · tile_step_m` rechnet (§ A16.4). Die beiden **Lauf-Grenzen** fahren seit 2026-08-16 mit (dieselben Werte wie in der Weltkarte, aus denselben `core.relief`-Gettern): jeder Editor, der eine Relief-Zahl zeigt, muss auch sagen können, ab wann sie unbegehbar wird — dafür soll niemand die ganze Weltkarte ziehen |
| `POST /world/height-areas` | Neue Höhenfläche, **die Id vergibt der Server** → `{status, area, step_m}`; `step_m` ist der Schritt DANACH (der Schreibvorgang rastert synchron neu), also eine Tatsache und keine Prognose |
| `PUT /world/height-areas/{id}` | Ersetzt `polygon`/`height_m`/`falloff_m`/`meta` einer **bestehenden** Fläche → `{status, area, step_m}`; **404**, wenn es die Id nicht gibt |
| `DELETE /world/height-areas/{id}` | Löscht eine Höhenfläche (der Boden dort fällt auf die flache Welt zurück); **404**, wenn es sie nicht gab |

Geprüft wird **beim Schreiben**, nicht beim Lesen (die Leser scheitern
still): Art muss im Katalog stehen · Polygon 3–2050 endliche
`[x, z]`-Punkte, Betrag ≤ 100 000, auf 2 Stellen gerundet · `z_order`
geklemmt auf ±10 000 · `speed_factor` geklemmt auf 0…2 (nicht-endlich →
1,0) · `color` genau `#rrggbb` · `kind` klein, 1–40 Zeichen aus
`[a-z0-9_-]`.

Für **Höhenflächen** gilt dieselbe Polygon-Regel; die beiden Zahlen werden
dagegen **geklemmt statt abgelehnt** (ein Vertipper soll den Boden auf die
Grenze schieben, nicht die gezeichnete Form kosten): `height_m` auf
±300 m (bis Geländebild Stufe 2, 2026-12-17: ±50 m), unlesbar/fehlend → 0,0 (eine flache Fläche, die nichts ändert),
`falloff_m` auf 0…1 000 m — 0 heißt „kein Übergang“, eine Wand an der
Kontur. Das ist erlaubt (ein Plateau, das man über eine Öffnung betritt);
der Editor warnt nur — und zwar gegen BEIDE Lauf-Grenzwerte, nicht nur gegen
`max_slope_deg`: eine Rampe hat die feste Steigung `|height_m| / falloff_m`,
und begehbar ist sie, solange die unter `min(tan(max_slope_deg),
max_step_height_m / 1 m)` bleibt. Bei den Vorgaben ist die STUFE die härtere
Schranke (0,4 gegen tan 40° = 0,84); wer nur gegen die Steigung warnt, nennt
Rampen begehbar, auf denen der Server jede kurze Meldung ablehnt (Review
2026-08-13).

### A1.8 Was aus dem alten § A1 weitergilt (Innenszene)

Diese Konventionen gehören zur **Szene**, nicht zur Karte, und sind von
E1 unberührt:

- **Referenzquadrat / Anker-Kette: `k = 1` seit E4** (2026-08-09).
  `extent_m` ist kein Regler mehr — das Bezugsquadrat IST der Fußabdruck
  (`plan_width_m`, § A1.1), Innen wie Außen rechnen in echten Metern. Das
  Feld `k` bleibt im Payload und ist konstant 1; wer damit multipliziert,
  rechnet weiterhin richtig.
- **Etagenhöhe** `storey = map3d.storey_height_m` (Meter), sonst 3.
  Etagenboden von Level n = `n × storey`.
- **Yaw-Kette der Szene: MIT v6 (Nr. 10) ERSATZLOS GESTRICHEN.** Ein
  GEBÄUDE-Spec trägt `yaw_deg` konstant `0.0`; gedreht wird das Mesh allein
  vom Orientierungs-Fix seines Sidecars (`fix_euler` y) und der Ort allein
  von seinem Anker-Pin (§ A1.1) — die alte Kette
  `map3d.rotation` → `map_rotation_2d` war ein ZWEITER Regler auf derselben
  Achse und damit nur eine Fehlerquelle. `map3d.rotation` ist gelöscht
  (Sanitizer-Zweig, Editor-Regler, Typ, `_building_yaw`), ohne Migration und
  ohne Alias-Leser; `map_rotation_2d` war ausschließlich die Anzeige-
  Drehung des flachen KARTEN-ICONS (§ A1.9) und erreichte keinen
  3D-Renderer — gelöscht 2026-09 (plan-rueckbau-2d-karte.md). Räume, Props
  und Extras behalten ihren eigenen Platzierungs-Yaw.
  Die Renderformel bleibt three.js **`rotation.y = +rad(yaw)`**.
  **Erledigt mit E4 (2026-08-09, Task 3):** das frühere Minus ist weg,
  verbindlicher Drehsinn ist die Weltkarten-Konvention `yaw_deg` (§ A1.1) —
  für jede Rotation, Karte wie Szene. Der SERVER ändert dafür nichts:
  `models[].yaw_deg` und `markers[].facing` kommen unverändert (§ B1); das
  Vorzeichen ist in ALLEN vier Renderstellen gemeinsam gekippt worden
  (`packages/scene-render/src/place.ts`, Browser-Szene `sceneRecipe.ts` (E3 gelöscht), `frontend/src/tabs/characters/Model3DViewer.tsx`,
  `frontend/src/tabs/world/FloorPlanPreview.tsx`). Der eigene Wand-Yaw in
  `primitives.ts` wurde geprüft und ist **nicht** gekippt worden — er ist
  hergeleitet korrekt (eine achsparallele Wand hätte gleich AUSGESEHEN,
  deshalb war das eine Rechnung, kein Blick). Alte `map3d.rotation`-Werte
  drehten seitdem gespiegelt — bewusst, ohne Migration; mit v6 Nr. 10 ist das
  Feld ganz weg.
- **Rotations-Fixe** (Modell-Meta, Prop-Bibliothek): Euler **'YXZ'**, in
  Grad, VOR jeder Messung anwenden. Yaw (y) außen, Tilt (x) und Roll (z)
  im schon gedrehten Rahmen — „nach vorn kippen" heißt damit unabhängig
  von der Blickrichtung dasselbe, und die Marker-Neigung benutzt dieselbe
  Reihenfolge. Bei nur EINER belegten Achse identisch zum früheren
  'XYZ'.
- **Kompass für Blickrichtungen** (`facing`, Marker-`rotation`): 0 = Süd,
  90 = Ost, 180 = Nord, 270 = West; Figur `rotation.y = +rad(facing)`.
  **Seit E4 wächst er im GLEICHEN Drehsinn wie der Modell-Yaw.** Beide gehen
  durch dieselbe Renderformel `rotation.y = +rad(…)`, also durch dieselbe
  Matrix `R_y(+a)` — mehr steckt nicht dahinter. Der frühere Satz „er wächst
  GEGENSINNIG zum Modell-Yaw, und der Yaw-Umbau ändert daran nichts" stammt
  aus der Zeit VOR dem Umbau (Modelle renderten mit `rotation.y = −rad(yaw)`,
  Figuren schon mit `+rad(facing)`); mit dem Kippen der vier Renderstellen ist
  er falsch geworden und wird hiermit zurückgezogen.
  Konsequenz für jede Stelle, die Facing GEGEN einen Yaw verrechnet:
  * ein Layout-/Platzierungs-Yaw wird auf das Facing **addiert**
    (`facing_neu = (facing + yaw) % 360`), nicht abgezogen;
  * ein zugehöriger Offset-Vektor dreht mit `R_y(+yaw)`, nicht mit `R_y(−yaw)`
    (§ A2, Prop-Kette);
  * eine Szenendrehung (`tile_rotation`; EIN Schritt im Uhrzeigersinn ist
    `(x, z) → (−z, x)`, also `R_y(−90)`) verschiebt beide um denselben
    Betrag: `R_y(−90)·R_y(a) = R_y(a − 90)`, d. h. Modell-Yaw UND Facing
    laufen auf `(a + 270 · steps) % 360`.
- Alle Felder mit Suffix `_m` sind Meter — seit E4 zugleich Welt-Meter
  (k = 1), es ist nichts mehr umzurechnen. `offset_x/y/z` waren schon immer
  WELT-Meter.

### A1.9 Ersatzlos gestrichen (keine Aliase, keine Fallback-Leser)

- **Kachel 10 × 10** als Location-Fläche, `CELL`, `gridToWorld`,
  Zellen-Nachbarschaft.
- `grid_x`, `grid_y` an der Location; `grid_bounds` im Payload (→
  `world_bounds`).
- `template_location_id` **und** `passable` im Weltkarten-Eintrag. Beide
  sind mit dem Rückbau 2026-09 (plan-rueckbau-2d-karte.md) endgültig weg:
  es gibt keine Vorlagen und keine Kopien mehr und keinen Ortstyp
  „Durchgangsort", also auch kein Weltkarten-Feld dafür. (`passable` war
  mit **E3/Task 5** einmal zurückgekommen, damit eine Ziel-Liste
  Durchgangs-Kacheln fallen lassen kann — das ist Historie. Ob eine
  Location Fläche ist, sagt jetzt allein `map3d.area_model`.)
- `terrain` und `surface_kind` **im Weltkarten-Eintrag** (das gemalte
  Gelände kommt aus `GET /play/terrain`; § A9 gilt weiter für die
  Detailszene und `/world/locations`).
- Die Kachelbild-Felder `map_rotation_2d`, `map_image_off`,
  `map_patch_2d`, `map_patch_span` — **im Weltkarten-Eintrag**. Die
  **Kachelbild-Maschinerie ist mit E7 ausgebaut**: 3×3-Patches,
  Nachbar-Blending, Outpainting, der Bildtyp `map_3x3` und ihre Routen
  sind ersatzlos gelöscht (sie waren seit E1 ohne Aufrufer, und
  **gezeichnet** hat die Kachelbilder zuletzt der Spieler-Panel, der seit
  **E5** eine Schemakarte ist, § A11). Mit dem Rückbau 2026-09
  (plan-rueckbau-2d-karte.md) sind auch `map_image_2d`, `map_rotation_2d`,
  der Galerie-Typ `map_2d` und der Use-Case `map` gelöscht; die Karte zeigt
  Orte nur noch als Umriss, Grundriss oder Dachansicht.

Der **Reise-Payload (§ A11) war in E1 unverändert** (Zellen-Felder auf einer
Meter-Karte, praktisch aber `travel: null`, weil ohne Raster keine Reise
startete). **Mit E3 ist er eine Meter-Polyline** — die Zellen-Felder sind
ersatzlos gestrichen, siehe § A11.

## A2. Die Platzierungsketten (heute drei — v4 vereinheitlicht sie, § B2)

*⚠️ Legacy-Ketten — die Gebäude-Kette rechnete in Kachel-Maßen und ist mit
**E7** ersatzlos gestrichen; wie ein Gebäudemodell auf der Meter-Karte sitzt,
sagen § A1 (Fußabdruck), der v5-Kopf und die EINE Routine in § B2. Die Prop-
und Diorama-Ketten unten leben als Legacy neben § B2 weiter; ihr `× k` ist
mit E4 gefallen (k = 1). Der Anker `walk_y` des Gebäudemodells ist geblieben:
optional, Meter über der Modell-Unterkante, Regler in der Modell-Galerie —
das Rezept liefert daraus `walk_y_world` am Building-Spec (die Standhöhe der
Overlay-Zonen einer Flächen-Location; ohne das Feld stehen Figuren auf der
Modell-Unterkante `bottom_y`).*

**Raum-Diorama** (`/play/rooms/{id}/model` + Meta):
1. Normalisieren: rohe BBox messen (NIE dem Pivot trauen), größte XZ-Seite
   = 1, XZ zentriert, Unterkante y = 0.
2. Fit: uniform `min(w/fp_x, d/fp_z) × 0,96`, an der UNROTIERTEN Box.
   ⚠ Diese Rechteck-Einpassung ist ab v4 nur noch der FALLBACK — der
   Größenabgleich mit Props/Figuren läuft über die Real-Size-Regel in
   § B2a (Diorama skaliert wie ein Prop über `width_m`).
3. Meta-Fix (innere Gruppe) → Layout-Yaw (Eltern-Gruppe).
4. Rotierte Box NEU messen und NEU erden: Unterkante =
   `Etagenboden + 0,12 + layout.model_offset_y`; XZ-Anker =
   `layout.model_at` (Fraktionen des Raum-Rechtecks; fehlt = zentriert).
   **Raum-Sidecar-`offset_y` ist stillgelegt** — für Räume nicht mehr aus
   dem Meta lesen (Gebäude unverändert).

**Props — REAL-SIZE-Regel** (`/assets/props`, Rezept-`placements`):
1. GLB laden, Orientierungs-Fix aus der Bibliothek anwenden.
2. BBox des GEFIXTEN Meshes messen → maxExtent = max(x, y, z).
3. `s = max(width_m, depth_m, height_m) / maxExtent` (UNIFORM — eine
   Platzierung skaliert nie).
4. `rotation.y = +rad(yaw)`. (Seit E4 — § B2 Schritt 3.)
5. Ergebnis-BBox messen → Unterkante auf **Raumplatten-Oberkante + 0,01**
   (outdoor: Etagenboden + 0,01) + `offset_y`, XZ-Zentrum auf
   `placements.at`. (Klarstellung v4 — vorher nannten Vorschau/Client/
   Rezept drei verschiedene Werte: 0,05 / 0,11 / 0. Möbel stehen auf dem
   Raumboden; die `prop_markers`-Höhen reiten denselben Hub mit.)
- `missing: true` → Platzhalter rendern, Platzierung nie verwerfen;
  `has_model: false` → Platzhalter in `dims`-Größe.
- **Zahlenbeispiel zum Diffen** — rohe Box [1,0/0,5/2,0], Fix y = 90°, Dims
  W 1,2 / D 0,6 / H 0,3, Marker `at [0,5/1,0/0,25]` mit `facing 90`,
  Platzierungs-`yaw 90`. Die Rechnung steht ausgeschrieben da, weil das
  Ergebnis mit E4 gekippt ist (vorher `offset_m [0, −0,3]`, `facing 0` — das
  war `R_y(−yaw)` und `facing − yaw`, siehe § A1.8):
  1. Fix `R_y(+90)` auf die Ecken der Box [0, size]: `(x, z) → (z, −x)`, also
     `x ∈ [0, 1] → z' ∈ [−1, 0]` und `z ∈ [0, 2] → x' ∈ [0, 2]` →
     gefixte Ausdehnung [2,0/0,5/1,0], `lo = [0/0/−1]`, `hi = [2/0,5/0]`.
  2. `s = max(dims) / max(extents) = 1,2 / 2,0 = 0,6` (× k, und k = 1).
  3. Markerpunkt roh `[0,5·1,0 / 1,0·0,5 / 0,25·2,0] = [0,5/0,5/0,5]` →
     gefixt `[0,5/0,5/−0,5]`. Anker ist die Mitte der Unterkante
     `[(lo+hi)_x/2 / lo_y / (lo+hi)_z/2] = [1,0/0/−0,5]`, also
     `pre = 0,6 · [−0,5/0,5/0,0] = [−0,3/0,3/0,0]`.
  4. Der Platzierungs-Yaw dreht diesen Offset mit **derselben** Matrix, die
     das Mesh dreht (`rotation.y = +rad(yaw)`, § B2 Schritt 3):
     `dx = pre_x·cos 90 + pre_z·sin 90 = 0`,
     `dz = −pre_x·sin 90 + pre_z·cos 90 = +0,3`
     → `offset_m [0, +0,3]`, `height_m 0,3`.
  5. Facing im gleichen Drehsinn (§ A1.8):
     `facing = (90 + 90) % 360 = 180`.

**Verankerung IMMER:** BBox-Unterkante des fertig transformierten Modells,
gemessen NACH Fix → Yaw → Skalierung; Offsets als letzter Schritt.

## A3. Standhöhen & Figuren-Maßstab — Klärung der 0,12-Frage

- **Verbindlich: 0,12 ist eine KONSTANTE in Welt-Metern, ohne ×k.** Die
  Admin-Vorschau rechnet `Etagenboden + 0,12 + offset` (FloorPlanPreview,
  Grounding-Zeile) — die §2e-Formulierung „0,12 × k" der Rezept-Note war
  falsch und ist hiermit zurückgezogen. Euer Client rechnet bereits
  richtig.
- Figuren stehen auf dem Boden, den die DATEN nennen — die Deklaration eines
  Dioramas, sonst eine DEKLARIERTE Etagen-Platte, sonst `h_final`; die
  Konstante verankert nur Modelle. **Auf Etage 0 gibt es keine Platte mehr**
  (v6 Nr. 12, § A16.9), drinnen so wenig wie draußen: dort ist der Boden das
  Gelände, und der Diorama-Abstand misst von ihm.
- **Figuren-Basishöhe: 1,70 m** — überall, in **Welt-Metern**, Karte wie
  Innenszene. **Seit E4 ohne jede Umrechnung**: `figures.base_height_m_world`
  ist konstant 1,70 (kein `× k`, kein Legacy `1,7 × storey/3` mehr). Der
  frühere Client-Default 1,75 m ist mit E4 angeglichen (§ B6 Nr. 1).
  `height_cm` der Charaktere skaliert relativ dazu.
- Es gibt **keinen Kachelbezug mehr**: „Figur relativ zur 10-m-Kachel"
  war die Doppelmaßstab-Quelle, die die Seamless-World-Umstellung
  beseitigt.

## A3a. Kleidungs-Meshes (Garments) im Charakter-GLB

Seit Phase 4 des Basiskörper-Programms (Plan
`docs/superpowers/plans/2026-11-09-base-body-phase4-hair.md`, R11/R12) kann das
AUSGELIEFERTE Charakter-GLB (`url` und `low_url` aus § A7) neben dem Körper
weitere Meshes tragen — heute Kleidungsstücke mit eigenem Mesh, Schuhe und die
Haare eines Charakters auf der Basiskörper-Pipeline, dessen getragene Frisur
den Modus HairDeck hat (seit Task 13 von Plan `2026-11-12-unified-worn-pieces`
ist eine Frisur ein Item mit eigenem Modus `garment.mesh_mode`; mehrere
besessen, eine getragen in `equipped_mesh_pieces.hair`). Im Modus `body` (Spec
`docs/superpowers/specs/2026-11-11-hair-from-body-design.md`) sind die Haare
Teil des Körper-Meshes selbst — kein Garment, kein `garment_hair_*`-Knoten;
eine andere `body`-Frisur als die des Grundkörpers ist eine eigene Körperform.

- **Form:** jedes Garment ist ein zusätzliches **Skinned Mesh auf Skin 0**
  (dieselben Knochen wie der Körper, Gewichte auf `Head` → `Spine2`). Knoten-
  und Mesh-Name `garment_<kind>_<item_id>` (überlebt Blender und three.js'
  `sanitizeNodeName`), Knoten-`extras.garment = {kind, item_id, fsig}` —
  three.js' GLTFLoader legt das als `userData.garment` ab. **Posenformen**
  (Rulings A141, A142): ein drapiertes Schnittmuster-Garment (Modus `template`) trägt
  zusätzlich `extras.garment.pose_shapes = {version: 2, targets, groups: [{name,
  frame, segments, sigma, targets, samples}]}` und am Primitiv je Ziel ein
  Morph-Target (`POSITION`-Deltas in der Bindpose, `mesh.extras.targetNames` =
  `targets`, Gewichte 0). Jeder Renderer mischt sie pro Bild und Gruppe nach
  deren Gliedrichtungen (`segments`: Gelenkpaare — Beine: Oberschenkel, dann
  Unterschenkel, Rahmen `Hips`; je Arm eine Gruppe: Ober-, dann Unterarm,
  Rahmen `Spine2`, Ziele `<pose>_l` / `<pose>_r`; Richtung im Modellraum ohne die
  Drehung des Rahmengelenks seit der Bindpose; Gauß über die summierten
  Quadratwinkel zu `samples[].dirs`, normiert innerhalb der Gruppe; ein Sample
  ohne `target` ist ein Anker) — die eine Regel ist `poseShapes.ts` in
  `@anima/scene-render`, gerufen in `FigureRuntime.poseStep`. Material: **Haare**
  (`kind` `hair`) sind Alpha-Karten — `alphaMode: MASK` mit `alphaCutoff` =
  Welt-Einstellung `base_body.hair_alpha_cutoff` (Default 0,15), `doubleSided`,
  Basisfarb-Textur = der Strähnen-Atlas (`app/core/hair_cards.py`, RGBA, fast
  weiß) × `COLOR_0`; die Kopfhaut-Kappe liest den deckenden Fleck des Atlas
  (Spec `docs/superpowers/specs/2026-11-13-strand-hair-design.md` § 6.1). Das
  **Alpha von `COLOR_0`** zählt mit (Fit-Version hair 18, Ruling A89b): es wird
  vor dem Cutoff mit dem Alpha des Atlas multipliziert und blendet so das
  Wurzelende jeder Karte (und Spitze wie Wurzel der Kopfhaut-Füllkarten) aus —
  three.js tut das von selbst (`COLOR_0` VEC4 → `vertexAlphas`); ein Renderer
  darf die Vertexfarben nicht auf RGB kürzen. Jedes
  andere Garment bleibt deckend (`alphaMode: OPAQUE`). Kein Renderer setzt
  einen eigenen Cutoff: der Client liest das glTF-Material (GLTFLoader →
  `alphaTest`); nur die Frisuren-Vorschau legt den aktuellen Wert aus dem
  Hair-GET (`alpha_cutoff`) darüber. Die Fernstufe (`low_url`) trägt die
  reduzierte Fassung desselben Garments — hat die Dezimierung das Bild
  verloren, nimmt die Montage das des vollen Fits.
- **Gewichte von Kleidung (`kind` `clothing`):** die Körperknochen unter dem
  Stück — und über Gewebe mit Zusatz-Bones (Extension-Bones einer Paket-Kette,
  z. B. das Brustpaar) auch diese Zusatz-Bones, mit demselben Anteil wie die Haut
  darunter bis 2,5 cm Abstand, linear auslaufend bis 5 cm
  (`garment_fit.EXTENSION_FULL_M` / `EXTENSION_ZERO_M`, Fit-Version clothing 4).
  Die Sekundärbewegung beider Renderer treibt diese Knochen — das Stück bewegt
  sich mit dem Gewebe, statt dass es durch das Stück schwingt; kein Renderer
  braucht dafür eine eigene Regel. Fehlt dem Ziel-Modell ein gewichteter
  Zusatz-Bone (die bedeckte Variante lässt `exposed_only`-Gruppen wie die
  Spitzen weg, ein abgeschalteter Gruppen-Schalter), übernimmt beim Pfropfen
  sein nächster vorhandener Vorfahr das Gewicht (`glb_mesh.graft`, Hierarchie
  der Fit-Datei). Beweis: `scripts/smoke_garment_clothing_fit.py` [3],
  `scripts/smoke_glb_graft.py` (Fold), Messung
  `node scripts/check_garment_collision.mjs MODEL.glb --motion MOTION.json`
  (Durchscheinen, unten).
- **Footwear (`kind` `footwear`):** a fitted shoe is grafted as TWO nodes
  `garment_footwear_<item_id>_<side>` (extras add `side` and `part` `foot`), rigid
  on Foot/ToeBase only; a BOOT adds per side the shaft node
  `garment_footwear_<item_id>_<side>_shaft` (`part` `shaft`, skinned to the Leg, extras
  `collar_bind_m` = the collar's bind height) — four nodes. The served body is cut under the foot part, and the assembled
  sidecar carries the `foot_pose` record both renderers apply — see "Footwear
  (`foot_pose`, garment kind `footwear`)" after the collision capsules, Boots.
- **Accessory (`kind` `accessory`, Ruling A118, A216):** a piece in mode `accessory` (a necklace chain today) is
  grafted as ONE node `garment_accessory_<item_id>_c` (`c` = centred; `l` / `r` reserved for paired pieces): a closed
  tube of 8 sides around the neck curve measured on the plain body (1.7 mm + the tube radius off the skin), skinned
  with the blended weights of the nearest body vertices; material metallic 1.0, the item's metal as
  `baseColorFactor` (linear), no texture. Built on the CPU (`accessory_build`, 0 hub jobs), stored per character
  under `jewellery/<item>_<asig>.npz`; a metal change re-assembles only. It hides nothing (no cut of the body) and gets NO collision capsules (`garmentCapsules` returns `[]` for `kind` `accessory`) — it rides
  on the skin through its skin weights. Beweis: `scripts/smoke_accessory_mesh.py`, `scripts/smoke_accessory_build.py`.
- **Lieferung:** der Server baut die Auslieferung als abgeleitete Datei
  (`model3d/assembled/{sig}.glb` = nacktes Outfit-Modell + gepfropfte
  Garments); das gespeicherte `{sig}.glb` bleibt immer nackt. Ändert sich die
  Zusammenstellung (neue Haare, neu angepasst, abgelegt), ändert sich
  `model_rev` (§ A11a `model_sig`) — der Client lädt wie bei jedem Modelltausch
  neu. Ohne Garment ist die Auslieferung byte-gleich das nackte Modell.
- **Figurenhöhe ohne Garments (bindend für beide Renderer):** Höhe, Boden-
  und XZ-Anker einer Figur werden über den Körper OHNE Garment-Teilbäume
  gemessen — `figureBox` / `isGarmentNode` in `@anima/scene-render`
  (`packages/scene-render/src/figure.ts`; Kennung: `userData.garment`,
  Rückfall Namenspräfix `garment_`). Haare über dem Scheitel ändern also
  weder `model.height` noch, darüber, `clipHeightOffsetM`, die
  Gang-Amplitude oder den Maßstab einer Marker-Figur (`anchorFigureBind`).
  Die Kamera-Rahmung einer Vorschau darf das ganze Modell nehmen — sie leitet
  keine Höhe ab.
- **Ich-Perspektive:** das Schrumpfen des Kopfknochens nimmt die Haare nur so
  weit mit, wie sie an `Head` hängen; Spitzen mit `Spine2`-Gewicht unter dem
  Kinn bleiben sichtbar (gewollt).
- **Strähnen (`hair_strands`):** die Haare der vollen Stufe tragen zusätzlich die
  Strähnen-Bindung `_STRAND_CARD` / `_STRAND_U` je Vertex, und zum Modell gehört ein
  Strähnen-Datensatz (`model.hair_strands`) — Vertrag im Abschnitt „Hair strands
  (`hair_strands`)" nach „Collision capsules". Die Fernstufe trägt keine Bindung.
- **Keine Kollision:** Garments haben in dieser Phase keine Kollisionskapseln
  (eigener Plan `2026-11-08-collision-capsules-design.md`) — Haare können bei
  Bewegung durch Arme und Schultern gehen.
- **Beweis (§ B5a):** `node scripts/smoke_figure_height_garment.mjs` — ein
  1,70-m-Körper plus ein bis 1,78 m reichendes Garment misst 1,70 (der alte
  Ganzmodell-Kasten 1,78), auch als Skinned Mesh und als Gruppe mit mehreren
  Primitiven.

## A4. Raum-Rezept `GET /play/rooms/{room_id}/recipe`

*Stage-Hinweis: der Abschnitt gilt unverändert; das `× k` an allen
`_m`-Feldern ist mit **E4** weggefallen (Teil B liefert `k = 1`, § A1.8),
und „Fraktionen des 8×8-Quadrats" heißt Fraktionen des Fußabdruck-Quadrats
(`plan_width_m`).*

404 = Raum ohne Layout (Auto-Grid-Fallback). Sonst:

```
{ room_id, level, rotation?,          # rotation nur für Diorama-Fallback —
                                      # im Rezept-Pfad ist alles eingebacken
  outline: [[x, y], …],               # Hüllen-Polygon, ABSOLUTE Fraktionen
                                      # des 8×8-Quadrats, auto-geschlossen,
                                      # IM UHRZEIGERSINN; nur EIN Codepfad
  surfaces?: { floor?, wall? },       # Surface-Texture-Kinds
  openings: [{ edge, at, width_m, height_m, sill_m, type, to?,
               mirrored?, prop_id? }],
  markers?,                           # = layout.markers (Platz-Typen, s. u.)
  placements: [{ prop_id, id, label, prop_name, at: [x, y], yaw, offset_y,
                 dims: {width_m, depth_m, height_m}, has_model, missing? }],
                                      # id = stabile Platzierungs-ID,
                                      # label = optionale Beschriftung,
                                      # prop_name = Name aus der Bibliothek
  prop_markers: [{ placement, id, group, capacity, spacing_m, slot_axis?,
                   offset_m: [dx, dz], height_m, facing }],
                                      # id = Marker-ID am Objekt, group =
                                      # Platz-Typ des Posen-Katalogs
  always_visible?,                    # Outdoor-Flag (§ A5)
  clip_model?,                        # Diorama-Clip-Opt-in (§ B1)
  no_walls?,                          # Raum emittiert KEINE walls-Einträge
                                      # (offene Zone, Pavillon, Bereich in
                                      # einem Area-Modell): keine Segmente,
                                      # keine Fenster-Brüstung/-Sturz, kein
                                      # Glas. Öffnungen bleiben Editor-Daten,
                                      # Platte/Marker unberührt; die
                                      # Konturwände des Gebäudes ebenfalls
                                      # (der Raum gibt auch keine
                                      # Kontur-Strecke mehr frei).
  model_at?, model_offset_y?,         # Diorama-Anker/-Höhe (reisen im
                                      # Payload mit, damit die Signatur
                                      # sich bei Regler-Änderung bewegt —
                                      # 2026-07-26)
  signature }                         # md5, deckt Layout + Prop-Sidecars
                                      # + Nachbarraum-Öffnungen ab
```

- **Koexistenz (geändert 2026-07-25, User-Entscheid):** Die Hülle kommt
  IMMER aus dem Rezept (sobald ein Layout existiert), und das Diorama
  KOEXISTIERT immer — es wird wie ein weiteres Prop behandelt (Anker
  `model_at`, Maßstab `width_m` § B2a, Standhöhe `walk_y`), egal ob
  der Raum `placements` trägt. Ein Raum ohne Diorama hat schlicht kein
  Modell. Die alte Weiche „placements verdrängen das Diorama" ist
  aufgehoben; `/scene` emittiert die Diorama-Spec entsprechend immer.
- **Hülle:** Bodenplatte = `outline`-Fläche; Wände = Kanten × Etagenhöhe,
  in Segmente um die Öffnungen geteilt (kein CSG). Öffnungen referenzieren
  die Kante per INDEX (Kante i = Punkt i → i+1); `at` = MITTE der Öffnung,
  0..1 entlang der gerichteten Kante; Spanne `at ± width_m / 2`, an
  den Kantenenden geklemmt. Fenster = Brüstung (0..`sill_m`) + Glas
  (`sill_m`..`sill_m+height_m`) + Sturz; Tür/Passage = Lücke.
  (Bis E3 stand hier überall ein `× k`; seit E4 ist k = 1.)
- **Gespiegelte Öffnungen:** eine physische Öffnung, im Besitzer-Raum
  definiert, erscheint in BEIDEN Wänden — der Nachbar bekommt sie mit
  eigenem Kanten-Index und gespiegeltem `at` fertig geliefert; exakt wie
  eigene behandeln, nichts umrechnen. `mirrored: true` ist rein
  informativ. Gilt für Türen, Passagen und Fenster.
- **Kein Exit-Punkt mehr (2026-08-06, `plan-betreten-und-tueren.md` § 4/§ 6):**
  `layout.exit` und `exit_derived` sind ersatzlos weg — aus Rezept, Payload,
  Editor und Speicher. **Die Tür IST der Weg hinein und hinaus**; wo ein Raum
  betreten wird, sagt allein seine begehbare Öffnung (`door`/`passage`), und
  fertig komponiert steht sie als `doorways[]` im Szenen-Rezept (§ B1).
  Kein Fallback-Reader liest das alte Feld: eine **Einmal-Migration beim
  Boot** (`world.migrate_room_exits_once`, `world_kv`-Marker
  `migration.room_exit_doors_v1`) projiziert jeden gespeicherten Exit-Punkt
  auf die nächste Hüllenkante und legt dort eine Tür in der Editor-Vorgabe an
  (1,0 m breit, 2,1 m hoch, `sill_m` 0 — dieselbe `OPENING_DEFAULT` wie beim
  Zeichnen). Nichts wird erfunden: übersprungen wird, wo diese Kante schon
  eine begehbare Öffnung trägt, gekrümmt ist oder schmaler als die Tür.
  Danach ist `exit` aus dem Layout entfernt — das ist die Idempotenz —, und
  der Boot-Log nennt die Zahlen (Räume mit Exit, erzeugte Türen,
  übersprungen, ohne brauchbare Hülle).
- **Marker:** `prop_markers` sind FERTIG komponiert (Fix → Real-Size →
  Yaw durchgerechnet) — eine Zeile beim Konsumenten:
  `marker = platzierungspunkt + [dx,dz]`, Höhe = Etagenboden +
  `height_m`, `facing` = Welt-Kompass. Objektlokale Fraktionen dürfen
  −0,5..1,5 (Y: −1..1,5) — nur die Wertebereiche werden größer.
  **Die Kette ist Schritt für Schritt die von § B2** (`compose_prop_marker`),
  denn ihr Ergebnis wird auf genau den Anker addiert, auf dem das Mesh sitzt:
  Fix in 'YXZ' · Maßstab am **90°-GERUNDETEN** Fix (§ B2 Schritt 2, v5.1
  Nr. 4) · Sitzpunkt = Boden-Mitte der Box mit dem ECHTEN Fix, VOR dem Yaw
  (§ B2 Schritt 3) · Yaw. Alle drei Punkte waren bis 2026-08-20 anders
  gerechnet als im Renderer — Maßstab am exakten Fix (bis 21 % zu klein),
  Euler-Ordnung 'XYZ' statt 'YXZ' und der Sitz an der ungedrehten Box gegen
  die gedrehte Hülle des Renderers (bis 0,50 m). Rest-Ungenauigkeit, offen
  benannt: bei einem Fix, der KEIN 90°-Schritt ist, ist die gedrehte Box nicht
  das gedrehte Mesh (Kiste um Kiste überschätzt) — gemessen 5 cm am einzigen
  solchen Prop im Feld (Hocker, Fix x 350). Ein 90°-Schritt ist exakt.
  **Facing-Default (2026-07-25):** `prop_markers` tragen IMMER ein
  `facing` — fehlt es am Objekt-Marker, gilt Prop-Front = Süd im
  Objektraum und der Sitzende erbt die Platzierungs-Drehung
  (`facing = (0 + yaw) mod 360`, seit E4); zeigt die Front eines Props nicht nach
  Süden, einmal am Objekt-Marker korrigieren. (Befund Café-Terrasse:
  gedrehte Stühle, alle Sitzenden schauten in dieselbe Richtung.)
  Raum-Marker (`markers`) = unverändert `layout.markers` (raumlokal:
  `id`/`group`/`at`/`capacity?`/`spacing_m?`/`slot_axis?`/`rotation`/`offset_y`
  additiv zur abgetasteten Auflagehöhe/`tilt`/`roll`). **Ein Marker nennt seit
  v7 keinen Clip mehr, sondern einen PLATZ-TYP** (`group` = Gruppe des
  Posen-Katalogs: seat/lie/ground/stand …, Nachträge 2026-08-28 und
  2026-09-08);
  die fertigen Sitzplätze (`slots`) rechnet allein das Szenen-Rezept.
- **`slot_axis` — in welche Richtung die Reihe der Plätze läuft** (Grad zur
  Blickrichtung, 0..180, Standard 90 = quer; Nachtrag 2026-08-29). Quer ist
  richtig für jeden, der SITZT oder STEHT: die Schultern sind die schmale
  Seite. Eine LIEGENDE Pose legt den Körper dagegen quer zur Blickrichtung
  (am Bibliotheks-Clip `laying` gemessen), eine 90°-Reihe liefe also den
  Körper entlang und stapelte zwei Schlafende Kopf an Fuß — dafür ist 0
  gedacht. 180 ist 0 mit vertauschter Reihenfolge; eine Reihe ist eine Achse,
  keine Richtung. Objekt-lokal wie das `facing`, gegen das sie gemessen wird,
  damit die Platzierungs-Drehung beide zugleich mitnimmt.
- `placements[].model_url` ist deprecated — immer über
  `/assets/props/{id}/model` laden.
- **Signatur-Polling** genügt; eine Änderung im NACHBARRAUM bewegt die
  Signatur mit (geteilte Wand).

### Eltern-Verweis `on` (Furnish v2, 2026-09)

„Die Kerze auf dem Tisch" ist eine **Beziehung**, keine Höhe
(`plan-furnish-v2.md` § 4, Entscheid E1). Eine **gespeicherte** Platzierung
(`layout.props[]`) darf mit `on` die Platzierung nennen, auf der sie steht —
eine ID aus DERSELBEN Liste. Dann lesen sich ihre drei Pose-Felder im
Träger-Rahmen:

```
on: "<Platzierungs-ID>"   # Träger; fehlt = das Stück steht auf dem Boden
at: [dx, dz]              # Meter vom PUNKT des Trägers, in dessen
                          # UNGEDREHTEM Rahmen (+x = seine Breitenachse,
                          # +z = seine Tiefenachse)
yaw: <Grad>               # RELATIV zur Ausrichtung des Trägers (fehlt = 0)
offset_y: <m>             # Trimm ÜBER der Oberkante des Trägers
                          # (fehlt = 0 = genau darauf)
```

Komposition — **dieselbe Drehung wie `compose_prop_marker`** (`R_y(+yaw)`,
§ B2 Schritt 4, seit E4). Sie muss es sein: das Kind steht auf dem MESH des
Trägers, und das Mesh dreht sich mit `rotation.y = +rad(yaw)`.

```
r  = radians(yaw_Träger)
x  = x_Träger + dx·cos r + dz·sin r
z  = z_Träger − dx·sin r + dz·cos r
yaw      = (yaw_Träger + yaw_Kind) mod 360
offset_y = props.stack_on_support(Träger, Kind) + offset_y_Kind
```

Die Umkehrung (ein Stück wird an einem Raumpunkt abgelegt und im
Träger-Rahmen ausgedrückt) ist die Transponierte — genau der gedrehte
Fußabdruck-Test aus `props._footprint_contains`. Der Yaw wird ADDIERT, aus
demselben Grund wie das Marker-`facing`: beides rendert als
`rotation.y = +rad(…)`.

`stack_on_support` ist die Stapelregel ohne Fußtest — dieselbe Formel, die
`props.stack_offset_y` benutzt, nachdem sie ihren Träger gesucht hat:
`Oberkante(Träger) = ground_offset_m + offset_y + height_m`, Ergebnis minus
`ground_offset_m(Kind)`. Beide Höhen sind die der VARIANTE, die die
Platzierung zeigt.

- **Ketten erlaubt** (Krug auf Tablett auf Tisch), Tiefe ≤ 3
  (`room_recipe.ON_MAX_DEPTH`); Träger werden vor ihren Kindern komponiert.
- **Ein Verweis, der nicht trägt, kostet nie das Stück.** Unbekannte ID,
  Selbstbezug, Zyklus: nur das `on` fällt, `at`/`yaw` gelten als Raum-Meter
  und das Teil bleibt, wo es gezeichnet war. Zu tiefe Kette: der Träger ist
  gültig, also wird durch ihn hindurch in Raum-Meter komponiert und nur der
  Verweis fällt. Der Sanitizer
  (`world_ops._sanitize_props`) schreibt das so zurück und meldet es mit
  Grund; die Rezept-Komposition macht dasselbe, falls doch eines durchkommt.
- **Aufgelöst wird an genau EINER Stelle:** `room_recipe.compose_on_chain`,
  benutzt von `_join_placements` (Raum wie Hof). Das Rezept trägt die
  **fertigen, flachen** `at`/`yaw`/`offset_y` und daneben ein rein
  informatives `on: "<ID>"`; kein Leser muss dem Verweis folgen.
- **Das Szenen-Payload (Teil B) ändert sich nicht.** Es kennt nur die flachen
  Werte, die es immer kannte — Client und `packages/scene-render` bleiben
  ohne Diff. Zahlen von Hand: `scripts/smoke_scene_recipe.py` [7j].

## A5. Outdoor-Räume (`always_visible`)

- Kennzeichnet Terrassen/Gärten, die nicht im Gebäudemodell stecken; der
  Raum ist in jeder Zoomstufe sichtbar.
- **Keine Hüllen-Wände, keine eigene Boden-GEOMETRIE** — sichtbar ist nur
  die Boden-TEXTUR flach auf dem Untergrund (`surfaces.floor`-Kachelung,
  sonst Level-/Terrain-Boden). Öffnungen wirken nur über die Spiegelung
  in den Nachbarraum-Wänden. Gilt für Rezept- UND Diorama-Pfad
  (`layout.always_visible`).
- Admin-Vorschau rendert Outdoor-Räume als reine Umriss-Linien ohne
  Körper (Referenz; Commits f72e25a/d22a51b).

## A6. Gebäude-Grundriss, Etagen, Fahrstuhl (AV3D-12)

- `map3d.outline`: Polygon (Fraktionen, auto-geschlossen) → pro genutzter
  Etage Bodenplatte in Konturform + Wände entlang der Kontur.
  „Genutzte Etagen" = `level`-Werte der Layout-Räume.
- Rezeptwerte (heute Client-seitig, v4 → Server, § B3): Etagen-Platte nach
  unten extrudiert, Oberkante `level × storey + 0,08`, Dicke 0,14;
  Kontur-Wände Basis 0,08; Wand-Höhe `max(0,6; storey − 0,15)`, Dicke
  0,07; Reststücke < 0,06 entfallen;
  Obergeschosse halbtransparent. **Die Hülle nimmt ihr Loch von der Tür**
  (2026-08-05, `plan-betreten-und-tueren.md` § 4.2): jede Außen-Türschwelle
  (`doorways[].outside`) wird entlang ihrer EIGENEN Normale nach vorn auf die
  Kontur projiziert und öffnet sie dort in ihrer LICHTEN Breite, auf ihrer
  eigenen Etage. „Nach vorn" ist die Türrichtung, nicht der kürzeste Abstand
  zum Polygon — ein zurückgesetzter Raum öffnet die Hülle vor sich, nicht an
  der zufällig nächsten Wand. Eine schräg auftreffende Tür behält ihre
  Breite, eine in die Ecke geklemmte verliert den überstehenden Teil, statt
  auf die Nachbarkante zu wandern. Quelle ist ausschließlich der gelieferte
  `doorways`-Block, nie ein zweites Mal die Öffnungen.
  **Seit § A13b:** eine Tür ohne `to` auf einer Etage mit Flur ist keine
  Außentür und öffnet die Hülle nicht; nur `to: "outside"` oder eine
  Hüllentür (§ A13c) tut das — die auf dem Umriss gezeichnete Tür bringt
  ihren Konturtreffer selbst mit und wird nicht projiziert.
  **Die frühere Fallback-Tür** (0,8 m mittig im südlichsten Wandstück, wenn
  keine Tür nah genug lag) **ist ersatzlos weg** — ein Gebäude ohne Außentür
  bleibt zu und wird als `problems[]`-Befund gemeldet (§ B1).
  **Klarstellung 2026-07-26:**
  opak (`opacity_role: "ground"`) ist die UNTERSTE genutzte Etage, alles
  darüber ist `"upper"` — bei einem Keller (`level -1`) ghostet also auch
  die Terrain-Etage 0, sonst läge der Keller unsichtbar unter opakem
  Boden. Enum unverändert, Clients unverändert. **Nicht mehr gültig seit
  2026-08-05:** „Türen sind eine Level-0-Sache" — das Loch folgt der Etage
  SEINER Tür (Schnitt je `(Tür-Etage, Kante)`). Nur der Befund
  `no_building_entrance` fragt weiterhin nach Etage 0: eine Tür im ersten
  Stock öffnet die Hülle dort und lässt von außen trotzdem niemanden
  hinein.
- **Raum-Ebene (Klarstellung v4; seit v6 Nr. 12 nur noch für DEKLARIERTE
  Etagen, `level != 0` — § A16.9):** Raum-Bodenplatte Oberkante
  `level × storey + 0,10` (liegt damit AUF der Etagen-Platte; Dicke
  0,02), Raumhüllen-Wände Basis 0,10; Props auf Platte + 0,01 (§ A2);
  Diorama-Unterkante bleibt bei + 0,12 (§ A3). **Auf Etage 0 sind alle vier
  Zahlen 0,00 / 0,00 / 0,01 / 0,02** — gemessen von `h_final`. Der Legacy-Fahrstuhl (ohne
  Anker: reale Meter × `storey / 3`) ist mit **E4** ersatzlos weg — der
  Schacht misst seine Vertragsmaße, immer.
- `map3d.level_floors?: {"<level>": "<kind>"}`: Etagenplatte mit der
  aktiven Textur des Kinds kacheln (`size_m`); Raum-Böden liegen
  darüber. Ohne Eintrag: auf **Etage 0** das aus `terrain` aufgelöste
  Kind (§ A9 — die Etage 0 IST die Terrain-Etage, der Boden draußen), auf
  jeder anderen Etage das globale `floor`-Kind; trifft `terrain` nichts,
  gilt `floor` auch auf Etage 0. Ein `level_floors`-Eintrag schlägt beides,
  auf jeder Etage — ein Dielenboden im ersten Stock ist kein Terrain.
  Die Reihenfolge steht in `scene_recipe.level_plate_kind`.
- `map3d.level_walls?: {"<level>": "<kind>"}` (seit 2026-09-06): das
  Gegenstück zu `level_floors` für die HÜLLE — jedes Konturwandstück der
  Etage trägt das Kind als `texture_kind`. Ohne Eintrag gilt das
  gebäudeweite `map3d.wall_kind`, ohne beides bleibt das Stück
  texturlos und die Renderer nehmen `style.wall_color`. **Keine Kaskade**
  wie beim Grundriss: eine Etage ohne Eintrag schaut nicht nach unten,
  sie nimmt das globale Kind (`scene_recipe.level_wall_kind`).
- `map3d.level_outlines?: {"<level>": [[x,z], …]}` (seit 2026-09-06): der
  Grundriss EINER Etage, in denselben lokalen Metern wie `map3d.outline`,
  offen gespeichert, max. 64 Punkte. So wird ein Gebäude nach oben
  schmaler. **Kaskade nach unten:** eine Etage ohne eigenen Eintrag nimmt
  die nächstniedrigere MIT Eintrag, sonst `map3d.outline` — ein Turm wird
  einmal dort gezeichnet, wo er sich verjüngt. Die Kaskade **endet am
  Erdgeschoss**: eine Etage ≥ 0 erbt nur von Etagen ≥ 0, sonst würde ein
  kleiner gezeichneter Keller das Haus über sich schrumpfen lassen
  (`scene_recipe.outline_source_level`). Etagenplatte und Konturwände
  einer Etage folgen ihrem aufgelösten Grundriss; der Payload ändert
  seine Form nicht — `plates[].outline` und `walls[].from/to` tragen die
  Etagenform wie bisher, die Renderer brauchen keine Änderung.
  Drei zusätzliche `problems[]`-Befunde greifen NUR auf Etagen mit eigenem
  Grundriss, damit Welten ohne das Feature stumm bleiben:
  `room_outside_level_outline` (`level`, `room_ids`),
  `stair_outside_level_outline` (`level`) und
  `elevator_outside_level_outline` (`levels`).
- `map3d.elevator`: `[x, y]`-Fraktion, gilt für alle Etagen. Rezept:
  Schacht 1,8 m², Ecksäulen 0,14, Glas 3 Seiten (offene Seite Richtung
  Gebäudemitte), Pads 1,6 m², Kabine 1,4 m² × 0,6 storey — alles echte
  Meter. Figuren-Routing: Türschwelle → Treppe (wo eine steht) oder
  Fahrstuhl → vertikal → weiter.
- `map3d.stairs`: eine Liste von Treppenläufen, je Eintrag
  `{at:[x,z], from_level, dir_deg}` in lokalen Metern — EIN Lauf je
  Etagensprung, max. 8 je Location. Rezept: Stufen 1,20 breit × 0,26 tief,
  Steigung teilt den Etagenabstand gleichmäßig, Pad 0,9 m² an jedem Ende
  (Oberkante = Etagenboden + `PROP_CLEARANCE`).
  Wo ein Lauf steht, gewinnt er gegen den Fahrstuhl; der bleibt Fallback.
  Der Payload trägt den Lauf ZUSÄTZLICH als Daten (`stairs[]`) und schneidet
  sein Loch in die Platten der Etage darüber (`plates[].holes`, je Platte auf
  deren Kontur geclippt).
  Zahlen und Handrechnung: die Nachträge „Treppen" und „Treppen v2" am
  Dateiende.
- Legacy: prozedurale Innen-Wände + Auto-Grid NUR, wenn kein Raum der
  Location ein Layout hat.

## A7. Modelle & Meta-Endpunkte

```
GET /play/locations/{id}/model/meta → { format, rig:"none", rotation{x,y,z},
      offset_y, offset_x, offset_z, floors, height_m, signature } | 404
GET /play/locations/{id}/model      → GLB (ETag)
GET /play/rooms/{id}/model/meta     → { format, rotation, offset_y*,
      width_m, walk_y?, signature } | 404
      (*für Räume stillgelegt, § A2 — entfällt mit v4 ganz aus dem
       Raum-Meta; Höhen-Offset für Räume ist AUSSCHLIESSLICH
       layout.model_offset_y)
GET /play/rooms/{id}/model          → GLB (ETag)
GET /characters/{name}/model3d      → { model: {url, format, rig,
      low_url?, texture_url?, model_rev}, signature } | 404
GET /play/test-figure/meta|/model   → Referenz-Figur der Admin-Vorschau
GET /assets/props                   → Bare Array (§ A2 Props)
GET /assets/props/{id}/model        → GLB (ETag; 404 = kein Mesh)
GET /assets/animation-clips         → {revision: str, clips: [{kind, set?, url, loop, height_offsets_cm, …}], …}
GET /characters/{name}/model/meta   → {url, low_url?, texture_url?, …}
GET /assets/animation-clips/{rel}   → FBX/GLB (content ETag)
GET /assets/surface-textures        → Flächen + Blends (§ A9)
```

**Byte-genaue Versionen (P2 T5).** Die Clip-Liste und beide Modell-Infos
(`/characters/{name}/model3d` und `/characters/{name}/model/meta`) liefern fertige
`url`, `low_url` und bei FBX `texture_url` mit `v=<erste 16 SHA-256-Hexzeichen>`.
`low_url` enthält zusätzlich `tier=low`. Clients übernehmen alle URLs unverändert;
`model_rev` bleibt die Kennung für einen Modelltausch, wird aber nicht als `rev`
an Datei-URLs angehängt. Für GLB wird die aktuell gewählte Meshopt-Lieferkopie
versioniert, für Downloads weiterhin das Original ausgeliefert.

Clip- und Charaktermodell-Dateirouten nutzen `http_files.snapshot_response`:
Pfadwahl, Öffnen und `fstat` erfolgen unter dem Publikations-Schloss (bei Modellen),
ETag und Stream stammen aus demselben offenen Deskriptor. Nur eine exakt passende
`v` erhält `Cache-Control: public, max-age=31536000, immutable`; fehlende oder alte
Versionen liefern aktuelle Bytes mit `no-cache`. Passendes `If-None-Match` ergibt
304 mit denselben Cache-Headern. Schreiber veröffentlichen neben dem Ziel
bereitgestellte Dateien per `atomic_replace`, niemals durch In-place-Schreiben.
Der Prozess-LRU umfasst 4096 Einträge und nutzt Gerät, Inode, Größe, mtime und
ctime; gleiche Werte innerhalb eines groben Dateisystem-Ticks bleiben ein Restrisiko.


- **404 ist überall der Normalzustand**, solange kein Modell verfügbar ist.
  Nach erfolgreicher Mesh-Erzeugung ist ein Charakter bereits als statisches GLB
  verfügbar; das anschließende Rigging ersetzt dieses erst nach erfolgreicher
  Verarbeitung. ETag/304 auf allen Binärdateien; `model_rev` erkennt auch
  Regenerationen derselben `signature` ohne Reload.
- `floors` ist float (2,5 = Dach/Attika zählt halb); `height_m` =
  geschätzte Gesamthöhe; `width_m` = geschätzte reale Raumbreite (macht
  den Inhalts-Maßstab explizit). `offset_*` ±25 Welt-Meter.
- Rig-Typen: `mixamo` (humanoid, EIN GLB, `mixamorig:`-Konvention, Textur
  eingebettet — Charakter-Bakes kommen meist OHNE Finger und tragen dann 52
  statt der 69 Knochen des Clip-Referenz-Rigs `shared/models/rig/reference.fbx`;
  das Retargeting beim Abspielen gleicht das aus) · `generic` (FBX + separates
  basecolor-Bild, keine Bibliotheks-Clips → prozedurales Idle) ·
  `none` (Gebäude/Räume/Props sowie Charakter-Meshes vor erfolgreichem Rigging,
  unrigged GLB; keine Bibliotheks-Clips oder Zusatzknochen-Bewegung). Richtwert
  ≤ ~30 MB, Texturen ≤ 2048; Raum-/Gebäude-Texturen gern als JPEG eingebettet.
- **Metal-Roughness (AV3D-14):** GLBs können eine kombinierte MR-Textur
  tragen (G = Roughness, B = Metalness, Faktoren 1.0, TEXCOORD_0);
  Koexistenz-Verhalten des Clients (MR vorhanden → nutzen + neutrale
  Env-Map, sonst Metalness neutralisieren) ist Vertrag. Kleine uniforme
  MR-Maps sind valide, keine Fail-Bake-Artefakte.
  **Ausnahme FIGUREN (Befund 2026-07-26):** Charakter-Bakes liefern
  ~0,5 Metalness über Haut/Stoff (gemessen Ø B = 127) — physikalisch
  Unsinn. Renderer setzen bei Charakter-Modellen `metalness = 0`
  (Roughness-Kanal derselben Map bleibt aktiv); die Env-Map-Regel gilt
  nur für Gebäude/Räume/Props. Langfristig gehört die MR-Einbettung im
  Charakter-Workflow des Gateways abgeschaltet oder der Bake repariert.
- **Asset-Größen:** Face-Count/Texturgröße werden pro Generierung
  gesteuert (Dialog; Auto-Pfad „Furnish": Face = clamp(6000 × größte
  Kante, 2000, 20000), Textur 512/1024/2048 nach Größe). Für den Client
  ändert sich nichts — Signaturen + ETags erkennen alles.

## A8. Animation & Aktivität

- Clips: FBX „Without Skin" (reine Keyframes) auf dem EINEN Referenz-Rig
  `shared/models/rig/reference.fbx` (`mixamorig:`-Namen, 69 Knochen) — jeder
  Import retargetet darauf, die Quelle ist egal (CMU-Mocap, gekaufte Packs,
  fremde FBX aus dem Inbox-Import). Offenes `kind`-Vokabular
  (idle/walk/run/sit/…); **Sets** = Unterverzeichnis
  (`female`/`male`/`animal`/frei); Fallback-Kette
  `<set>/<kind>` → … → `<kind>` über `animation_sets` des Charakters.
  Dateiregeln und Bibliotheks-Layout: `shared/models/clips/README.md`.
- **Server-authoritativ:** `activity_animation` (per Worldmap) bestimmt
  den Clip; nennt der Server keinen, steht die Figur (Pose `standing`). Die
  Keyword-Heuristik `activityToClipKind` im Client ist gelöscht (2026-08-28,
  Task 13 plan-posen-plaetze.md).
- **Feste Fortbewegungs-Posen** (2026-10-25, `app/core/movement.py`):
  `standing`, `walking`, `running`, `swimming`, `treading_water`, `crawling`,
  `crawling_rest`. Welcher Clip eine Situation spielt, wird NUR über diese
  Posen eingestellt — der mitgelieferte Katalog nennt die freien
  Werkstatt-/CMU-Clips (öffentlich), die Welt-Schicht darf sie überschreiben
  (lokal z. B. lizenzierte). Nicht umbenennbar, der mitgelieferte Eintrag ist
  nicht löschbar (eine Welt-Kopie schon). Die vier Nur-Fortbewegungs-Posen
  (`swimming` … `crawling_rest`) sind keine Tätigkeit
  (`pose_catalog.activity_catalog()`). `GET /assets/animation-clips` liefert
  `movement_poses: {pose: {kind, public_kind}}` — `kind` aus dem effektiven
  Katalog, `public_kind` aus dem mitgelieferten; der Client spielt `kind`
  und fällt ohne Datei zuerst auf `public_kind` zurück
  (`clipCoverage.clipKindChain`). Welche Pose eine Bodenart verlangt, steht
  bei `movement` in § A9. Pro Figur zeigt
  `GET /characters/{name}/animations` die Zuordnung samt gefundener Datei
  entlang der Set-Kette (Game-Admin → Character → 3D).
- **Übergänge hängen an Posen** (2026-10-25): `shared/config/clip_transitions.json`
  nennt in `from`/`to` Pose-Schlüssel (oder `*`), in `kind` den Brücken-Clip.
  Die Shared-Datei enthält nur Regeln mit freien Brücken; Regeln mit lizenzierten
  Brücken liegen im World-Layer (`clip_transitions_world`), der Shared je `(from,to)` ersetzt.
  Der Server übersetzt sie für den Client in Clip-Regeln
  (`transition_clips`: gespielte und mitgelieferte Clip-Art beider Posen;
  `animation_clips.client_transition_rules`); `transitions` trägt die
  Pose-Regeln für den Editor. Fehlt der Brücken-Clip, gibt es keinen Übergang.
  Entry bridges for prop actions additionally accept `walking -> @stand`,
  `@seat`, `@ground` or `@lie` (as `to` only from `walking`; as `from` only to
  `*`, the EXIT clip of every pose of that group — shipped: `@seat -> *`
  get-up-chair, `@lie -> *` get-up-bed, no ground exit). The server
  first calls `resolve_transition('walking', pose)` with its existing precedence;
  only if no rule matches does it resolve `walking -> @<group>`, using the
  target pose's `group` in `pose_catalog.get_catalog('pose')`, including pair
  poses. A pose rule therefore wins. Unknown groups are rejected on save and
  ignored with a warning on shared-table load. Access preview and runtime use
  the same `_entry_capability` guard and measured travel. Leaving a pose works
  the same way the other round (`animation_clips.resolve_pose_transition`):
  the pose's own rule (`sitting at table -> *`) first, then `@<group> -> *`.
  Every server exit lookup goes through it — `exit_clip` of a departure, of a
  prop-action cancel, and the stand point of `room_stand`. The client resolver
  is unchanged: pose keys never equal `@seat` etc., and these server entry
  targets do not expand into client clip rules. For prop-action phases the
  native client resolves the POSE rules itself (plan E3 decision 14,
  `AnimaNative.Orders.PoseTransitions`, vector
  `shared/test-vectors/pose_transition.json`): the listing's `pose_rules`
  (the RUNTIME table `effective_transitions` the server resolves on — a world
  rule whose bridge clip is unavailable falls back to the shared rule, a
  world-only one is dropped; `animation_clips.client_pose_rules`) plus
  `pose_groups` (`{pose: stand|seat|ground|lie}`,
  `animation_clips.pose_rule_groups`) in the order of
  `resolve_pose_transition` — entry `walking -> pose`, exit `pose -> standing`.
  The listing's `transitions` are the editor table (`load_transitions`,
  unavailable world bridges included) and are never resolved on by a client.
  A change of `pose_rules` or `pose_groups` counts as a transition change of
  the listing (native `ClipListingDiff.TransitionsChanged`).
- **Brücke aus einer Paar-Pose** (2026-11-02, Folge-Pose F2,
  plan-folge-pose.md): Nach einem Paar hält ein Renderer die gespielte
  Hälfte `<kind>__<role>` als Clip, den die Figur verlässt (native
  `Figure.PlayPair`: `currentKind = clipName`).
  Eine Regel mit einer Paar-Pose als `from` erscheint in `transition_clips`
  darum als ihre Hälften `<kind>__a` / `<kind>__b` und die Hälften ihres
  Abschluss-Clips (`finale_animation` oder Paket-Automatik) — nie als die
  bloße Paar-Art, die keine Figur spielt. `kind` darf in einer solchen Regel
  `{a, b}` sein, eine Brücke je Clip-Rolle (zwei Figuren desselben Sets
  bekämen sonst dieselbe Brücke); eine Hälfte ohne eigene Brücke fehlt in
  `transition_clips`. Eine Solo-Pose mit Abschluss nennt zusätzlich ihren
  Abschluss-Clip als `from`. Die Renderer ändern sich nicht: Sie suchen wie
  bisher `clipTransition(currentKind, kind)` (Smokes
  `scripts/smoke_follow_pose.py` [9]–[10], `scripts/smoke_follow_bridge_client.mjs`).
  Serverseitige Leser einer Regel nehmen die Brücke über
  `animation_clips.rule_kind(rule, role)`; ohne Rolle hat eine Regel je Rolle
  keine Brücke. Die Folge-Pose selbst ist eine gewöhnliche Pose an einem Platz,
  neue Payload-Felder gibt es nicht; liegt ihr Slot nicht am Rollenpunkt, springt
  die Figur dorthin wie beim Aufstehen ohne Clip.
- **Loop oder letztes Bild** (2026-09-13, E5): Jeder Clip der Auflistung trägt
  `loop` — `true` = wiederholen, `false` = letztes Bild halten (Three.js
  `LoopOnce` + `clampWhenFinished`). Das Kennzeichen setzt der Admin NACH dem
  Import je Kind und Set im Poses-Tab (`PATCH /assets/animation-clips/
  {library}/{rel}` mit `{loop}`, geschrieben ins Sidecar `<kind>.json`); ein
  dort gesetztes `loop` schlägt die `geometry.loop`-Messung des Imports. Es
  gilt für Solo- UND Paar-Clips. Ein Kind OHNE Eintrag in der Auflistung gilt
  im Client als Loop — Locomotion darf nie stehen bleiben.
- **Wiederholungen eines Loops** (2026-11-09): Neben `loop` trägt jeder Clip
  der Auflistung `loop_count` — wie oft ein Loop-Clip läuft, bevor er sein
  letztes Bild hält: eine ganze Zahl 1..99, `null` = endlos (fehlt das Feld im
  Sidecar, ist der Loop endlos). Bei `loop: false` ist es immer `null` — ein
  Einmal-Clip läuft einmal. Gesetzt im Poses-Tab neben dem Loop-Schalter
  („Repeats“, `PATCH … {loop_count}`, 400 für alles außer 1..99/`null`),
  geschrieben ins selbe Sidecar wie `loop` und mit derselben Reichweite (Kind
  im Set, beide Hälften, jede Variante). Der Client spielt einen gezählten Loop
  als Three.js `LoopRepeat` mit `repetitions = loop_count` und
  `clampWhenFinished` (Browser-Szene `clipLoop.ts` (E3 gelöscht)); was DANACH kommt,
  entscheidet der Kontext: eine Pose bleibt stehen (letztes Bild), ein
  Abschluss (§ A8c) gibt an den Clip der Aktion zurück, der Zauber-Pose nimmt
  der Server sie nach `duration_s × loop_count` wieder ab
  (`spell_engine.end_cast_pose_after_clip`, Systemzeit, nur im Prozess).
  Prüfung: `scripts/smoke_clip_loop_count.py`,
  `scripts/smoke_clip_loop_count.py`.
- **Übergangsclips mit Weg** (2026-09-25, plan-bruecken-root-motion): Der
  Import legt je Solo-Clip fest, was mit dem waagerechten Weg der Wurzel
  geschieht — `root_motion` = `strip` (Default, Hüfte bleibt am Ursprung),
  `keep` (der Weg der Quelle bleibt) oder `foot_lock` (der Weg wird aus den
  aufgesetzten Füßen neu aufgebaut; der Import verweigert Ergebnisse über
  1,5 cm Fußdrift auf dem Referenz-Rig). Paar-Clips ignorieren den Parameter;
  ein Loop-Schnitt zusammen mit `keep`/`foot_lock` wird abgelehnt — **ein Loop
  trägt nie einen Weg**. Die Auflistung liefert pro Clip
  `root_motion: {mode, travel_m} | null` (`travel_m` = `[x, z]` am Clip-Ende im
  Clip-Rahmen, +Z vorwärts, +X links der Figur, Meter des Referenz-Rigs; das
  Ausrichten per `…/orient` dreht ihn mit).
  - **Nur haltende Brücken bewegen die Figur**: ein Übergang mit `accel` ≤ 0
    und einem Clip mit `mode` `keep`/`foot_lock`. Eine anlaufende Brücke
    (`accel` > 0) läuft selbst los, ihre Schritte sind die des Gehens.
  - Der Weg steht in der **Hüftspur der FBX (XZ), Frame 0 ist der Ursprung**.
    Der Client skaliert ihn wie die senkrechte Hüftbewegung (Ruhe-Hüfthöhe
    der Figur ÷ Ruhe-Hüfthöhe des Referenz-Rigs aus `/assets/animation-rig`;
    ohne Rig spielt der Clip am Platz, eine Warnung) und dreht ihn mit der
    Gierung der Figur.
  - **Der Stehbezug ist die Ruhe-Hüfthöhe des Referenz-Rigs** (113,032
    Einheiten; `standingHipsRef` / `rigHipsHeight` in `packages/scene-render`,
    EINE Regel für Client und Admin-Vorschauen): auf dem Referenz-Rig steht
    ein angepasster Clip so hoch wie die Rohaufnahme, nicht darüber. Der
    Idle-Median (110,179) ist nur der Rückfall, wenn kein Rig geliefert wird
    (eine Warnung je Sitzung) — mit ihm schwebten alle Figuren 2,7–3 cm.
    Die `root_drop`-Werte der Platztypen sind gegen denselben Bezug
    hergeleitet (Abschnitt Platztypen). Die Fuß-Fixierung hat deshalb keine
    Hebetoleranz mehr.
  - **Der Import setzt aufgesetzte Füße auf den Rig-Boden** (2026-09-26,
    `app/blender/scripts/_foot_plant.py`, `cmu_clip._plant_feet`): Der
    Import überträgt nur Drehungen, und die Beine des Schauspielers sind
    anders lang als die des Rigs (CMU 111: rechts 2,69 cm länger → rechter
    Fuß auf dem Rig ~2,4 cm in der Luft). Wo die QUELLE einen Fuß aufgesetzt
    hat und er auf der Sohle steht (Knöchel mindestens halb so hoch über dem
    Ballen wie in der Ruhepose), zieht eine Zwei-Knochen-IK auf UpLeg/Leg
    ihn auf den Rig-Boden; der Fuß behält seine Weltdrehung. Das gilt für
    JEDEN Modus eines Solo-Clips, beim CMU- wie beim FBX-Import (dort nur,
    wenn die Quelle Zehenknochen trägt). Mit `foot_lock` wird zusätzlich jeder
    aufgesetzte Lauf waagerecht gepinnt (Knöchel auf dem Mittel seiner
    Welt-XZ), erst danach wird der Weg gebaut und gegen die 1,5 cm geprüft.
    Ein Fuß, den der Schauspieler wirklich hebt (`drinking`), bleibt oben.
    Sidecar: `geometry.foot_plant` (nur korrigierte Füße, Aufbau in
    `shared/models/clips/README.md`). Bestehende Clips profitieren erst
    beim Neuimport.
  - **Nach Clip-Ende bleibt der Versatz stehen** (die Figur springt nicht
    auf den Sitz zurück), bis der Besitzer der Position ihn übernimmt:
    - Ein **NPC ohne Route** übernimmt ihn nur in die Wurzel — sein Ziel ist
      schon der Server-Aufstehpunkt. Steht die Figur danach höchstens
      `STAND_ADOPT_M` = 0,25 m davon entfernt (die Rasterweite
      `STAND_GRID_M` der Server-Stehsuche), **behält sie ihren Platz**,
      solange der Server dieselbe Position schickt
      (Browser-Szene `standSettle.ts` (E3 gelöscht)); weiter weg läuft sie hin.
    - Ein **NPC auf Reise** übernimmt ihn, sobald die Reise läuft UND die
      Brücke vorbei ist. Während der Brücke ruht die Routen-Nachführung (kein
      Schritt, keine Drehung). Der Server startet die Route ohnehin erst
      nach der echten Cliplänge (§ A11, `starts_in_s`).
    - Der **Avatar** übernimmt ihn in Wurzel und Ziel und meldet danach
      seine Position.
  - **Der Server rechnet denselben Weg in den Aufstehpunkt um**
    (`room_stand.bridge_stand_point`): Sitz-XZ + `travel_m`, gedreht mit der
    Kompass-Blickrichtung `f` des Sitzes (`x' = x·cos f + z·sin f`,
    `z' = −x·sin f + z·cos f`) und skaliert mit
    `height_cm / 100 / ref_height_m`. Das gilt nur, solange der Charakter noch
    auf dem aufgelösten Sitz steht (`SEAT_MATCH_M` = 0,05 m), und mit dem
    EFFEKTIVEN Pose-Key; `stand_up` sucht den freien Punkt von dort aus.
    Server und Client weichen um das Proportionsverhältnis der Figur ab
    (Körpergröße gegen Hüfthöhe) und um die Neuberechnung pro Figur (nächster
    Punkt).
  - Gemessen (Referenz-Rig): `get-up-chair` `travel_m` [0,035, 0,553],
    Drift 1,05 cm (2026-09-26 neu importiert mit Aufsetzen und Pinnen:
    beide Füße stehen den ganzen Take, `foot_plant` rechts bis 8,35 cm
    gesenkt, bis 2,68 cm gepinnt); `get-up-bed` [−0,574, −0,086], 1,44 cm
    (nicht neu importiert).
  - **Der Client rechnet den Weg pro Figurenmodell auf dem eigenen Skelett
    neu** (`footLockMeasure.relockRootPaths`, einmal je Modell nach dem
    Anpassen bzw. Retargeten der Clips): dieselbe Regel wie der Import,
    Parität über `scripts/fixtures/root_motion_cases.json`. Wie im Import
    liegt der Boden eines Punkts nie über seiner Ruhehöhe (Bind-Pose). Der
    neue Weg ersetzt den importierten nur, wenn er an denselben Kontakten um
    mehr als 0,1 cm weniger driftet (`RELOCK_MIN_GAIN_CM`) — **nie
    schlechter als der Import**; auf dem Referenz-Rig bleibt so für beide
    Brücken dessen eigener Weg. Fehlen Fußknochen oder volle Kontakte, gilt
    ebenfalls der importierte Weg.
  - **Danach pinnt der Client die aufgesetzten Füße pro Rig**
    (Browser-Szene `legPin.ts` (E3 gelöscht), im selben Lauf, in den angepassten Clip
    gebacken): Der Import biegt die Beine für die Proportionen des
    Referenz-Rigs; eine Figur übernimmt nur die Drehungen, also gleiten ihre
    Füße wieder (neuer `get-up-chair` ohne Pin: Test3_mia 3,86 cm, Soldier
    1,59 cm). Pro Fuß und Frame senkt die IK auf UpLeg/Leg den Fuß um seinen
    Abstand zum eigenen Boden, solange er Kontakt hat, und hält im
    aufgesetzten Lauf einen Punkt zwischen Knöchel und Ballen
    (kontaktgewichtet) auf dem Mittel seiner Welt-XZ fest; der Fuß behält
    seine Weltdrehung. Lauf-Regel (≥ 0,2 s voll, 0,1 s Blende), IK und
    Sohlen-Gate sind Zwillinge von `_foot_plant` (`smoke_leg_pin.mjs`
    wiederholt dessen Fälle). Einziger Unterschied: der Import hält den
    Knöchel, der Client den kontaktgewichteten Punkt — die Füße der
    Aufnahmen drehen sich im Stand um 4–9° um die Hochachse, ein gehaltener
    Knöchel schwenkt dann den Ballen. Gemessen am gerenderten Rig mit eigener
    Kontakterkennung (`native/tests/Derivations/bridge_root.md` [6], Grenze
    1,5 cm für beide Brücken; Stuhl / Bett): Test3_mia 0,58 / 0,70,
    Soldier 1,02 / 1,30, Referenz-Rig 0,64 / 1,11 cm. Ein starrer
    2D-Ausgleich (Kabsch) ist damit nicht nötig.
  - **Die Höhe gehört während einer haltenden Brücke der Figur**
    (Browser-Szene `bridgeLift.ts` (E3 gelöscht)): Beim Start setzt der Besitzer die
    Wurzel sofort auf den neuen Boden und gibt die Differenz als Hebung an
    die Figur (`Figure.beginBridgeLift`); sie hält den liegenden oder
    sitzenden Körper damit auf seiner Fläche. Zum ersten vollen Fußkontakt
    wechselt die Hebung auf die, die den tiefsten Fußpunkt des letzten
    Frames auf den Ruheboden des Rigs stellt (pro Rig gemessen), in einer
    Rampe von `LIFT_RAMP_S` = 0,6 s, die nie vor der Einblendung der Brücke
    (`BRIDGE_FADE_IN_S` = 0,25 s) endet. Kommt der Boden erst während der
    Brücke (der Poll trug noch den Sitz), wird die Differenz genauso
    übergeben (`shiftBridgeLift`). Weicht die Liegehöhe von der Höhe ab, auf
    der der Clip aufgenommen ist, bewegt sich der Körper in der Rampe um den
    Unterschied — die Füße gehen vor. Der Avatar setzt beim Aufstehen sein
    Ziel auf den Boden unter dem Sitz. Gemessen, tiefster Fuß am letzten
    Frame des Bett-Aufstehens (NPC und Avatar, Liegehöhe 0,46 und 0,60 m):
    Test3_mia +0,32, Soldier +1,34, Referenz-Rig −0,02 cm
    (`smoke_bridge_lift.mjs`; vorher NPC −32 … −45 cm im Boden, Avatar
    bis +27 cm in der Luft).
  - **Die Drehung einer Brücke gehört der Wurzel**
    (Browser-Szene `bridgeHeading.ts` (E3 gelöscht)): `get-up-bed` dreht den Körper
    beim Aufsetzen auf der Bettkante um ~105°, und diese Drehung steht in der
    Hüftspur — der Clip danach drehte den Körper sofort zurück. Der Client
    misst pro Rig die Beckenrichtung ψ(t) aus dem Quervektor
    LeftUpLeg ↔ RightUpLeg (nicht aus der Hüftdrehung, die mitten in der
    Drehung bis 15° danebenliegt), nimmt sie aus der Hüftspur (Drehung um
    die Senkrechte durch den Ruhepunkt der Hüfte, `RootTurn.pivot`) und
    dreht während der Brücke die Figurwurzel um ψ(t); am Ende behält die
    Wurzel Basis + ψ_end. Gemessen ψ_end: `get-up-bed` −105,8 / −105,6 /
    −104,8°, `get-up-chair` −4,8 / −4,5 / −4,5° (Test3_mia / Soldier /
    Referenz-Rig); der erste Idle-Frame danach bewegt die Füße um 2,3–2,8 cm
    (Bett; ohne Übergabe 7,5–9,1 cm). Die Übergabe ist reine Darstellung —
    der Server kennt keine Blickrichtung für Stehende. Ein Clip mit Drehung,
    der außerhalb einer haltenden Brücke mit Weg spielt, zeigt den Körper
    zurückgedreht (eine Warnung je Clip).
  - **Während einer haltenden Brücke dreht nichts sonst die Figur**
    (`Figure.holdsFacing`): `faceTowards` und `setYaw` merken sich nur die
    letzte verlangte Richtung, die Figur schwenkt nach der Brücke dorthin
    ein. Eine anlaufende Brücke dreht weiter (der Avatar muss sich zur Taste
    drehen). Auch der Startframe macht keinen Schritt mehr: der NPC fragt
    die Schrittsperre des Clips, den der Frame spielen wird.
  - **Der Server-Aufstehpunkt bleibt der Referenzweg**; der Server kennt die
    Modelle nicht. Abstand des Client-Endpunkts zum Server-Punkt je Figur
    (1,70 m, [B10]): Test3_mia Stuhl 9,6 cm / Bett 14,6 cm (importiert 5,2 /
    5,4), Soldier 1,9 / 3,8 (importiert 1,4 / 1,5), Referenz-Rig 0. Der
    Server-Aufstehpunkt kann also bis ~15 cm (Test3_mia/Bett) vom Endpunkt der
    Figur abweichen — innerhalb von `STAND_ADOPT_M`, also bleibt ein NPC
    ohne Route stehen, ein NPC auf Reise wird vom Client-Endpunkt auf seine
    Route gezogen, und der Avatar meldet seinen eigenen Punkt.

## A8a. Paar-Interaktionen — zwei Figuren, ein Clip-Paar, ein Anker

**Clip-Paar.** Ein Paar-Clip besteht aus zwei Dateien, die ZUSAMMEN aufgenommen
wurden: `<kind>__a.fbx` + `<kind>__b.fbx` (Doppel-Unterstrich = Rollentrenner,
sonst gilt die Kind-Regel von § A8). Beide Hälften liegen in EINEM Bezugsrahmen:
Ursprung = XZ-Mitte der beiden Wurzeln am Ankerframe, **+X zeigt von A nach B**,
Boden bei y = 0. Jede Hälfte behält ihre volle Root-Bewegung (Hüft-Position) in
diesem Rahmen — die Annäherung des Handschlags, das Wandern eines Tanzes. Ein
Sidecar `<kind>.json` neben den Dateien trägt `duration_s`, `fps`, `frames` und
`geometry` (`anchor_s`, `root_distance_m`, `roles.{a,b}.anchor_xz_m` = Hüft-XZ
der Rolle am Ankerframe, in m). `GET /assets/animation-clips` liefert pro Clip
`role` (`a`/`b`/leer) sowie `pair_kinds` + `pairs.<kind>` (= Sidecar).

**Rollen nach Geschlecht (2026-09-14).** Das Sidecar kann die beiden Hälften
Geschlechtern zuordnen: `role_gender: {"a": "male", "b": "female"}` (oder
umgekehrt). Gültig ist nur die vollständige Zuordnung Mann + Frau, sonst gilt
das Paar als nicht zugeordnet. Gesetzt wird sie im Poses-Tab → Library
(`PATCH /assets/animation-clips/{library}/{rel}` mit `{"role_gender": {…} | null}`),
geliefert pro Hälfte in der Listing-Zeile (`role_gender`, `{}` = nicht
zugeordnet) und in `pairs.<kind>.role_gender`. Beim Start entscheidet das
Profilfeld `gender`, nicht wer eingeladen hat: Eine Figur PASST zu einer
Hälfte, wenn ihr Geschlecht das der Hälfte ist. Getauscht (Partner spielt A)
wird, wenn der Initiator zu B oder der Partner zu A passt — außer der Initiator
passt zu A oder der Partner zu B (zwei Figuren gleichen Geschlechts). Mann und
Frau spielen also immer ihre eigene Hälfte, eine Frau neben einer
nicht-binären Figur ihre; entscheidet nichts (gleiches Geschlecht, kein
Geschlecht, keine Zuordnung), spielt der Initiator A — abgelehnt wird deswegen
nie. Regel + handgerechnete Tabelle: `interaction_engine.assign_roles`,
`scripts/smoke_pair_role_gender.py`.

**Gruppen-Clips (G1, 2026-11-02, plan-gruppen-animationen.md).** Ein Paar ist
der Fall N = 2 eines Clips mit Rollen `a`..`e` (`animation_clips.CLIP_ROLES`):
`<kind>__a.fbx` … `<kind>__e.fbx`, lückenlos ab `a`. Eine Datei `…__f` ist
keine Rolle, sondern ein gewöhnlicher Kind-Name (Testvektor
`shared/test-vectors/pair_clip_geometry.json`). Das Sidecar nennt die Rollen
in `roles: ["a","b","c"]`; ein Paar-Sidecar ohne `roles` liest sich als
`a`/`b`. `pair` heißt „hat Rollen“, also ab zwei. `pair_kinds` listet nur die
vollständigen Kinds mit GENAU zwei Rollen, `groups.<kind>` die mit drei bis
fünf (`roles`, `duration_s`, `fps`, `frames`, `geometry`, `role_gender`).
Der Rahmen bleibt die Paar-Regel, auf N verallgemeinert
(`app/blender/scripts/_group_frame.py`, handgerechnet in
`scripts/smoke_group_frame.py`):
- Ankerframe = kleinste Summe der Abstände A → jede andere Rolle (bei N = 2
  der kleinste A–B-Abstand).
- +X = A → B.
- Ursprung = Schwerpunkt aller Wurzeln am Ankerframe (bei N = 2 die Mitte).

Der Kontaktabgleich (das Rig hat andere Arme als der Darsteller) verhält sich
je nach Rollenzahl:
- Ein Paar teilt die Lücke wie bisher, jede Hälfte rückt um die Hälfte.
- Eine Gruppe wächst von A aus. Als Nächstes kommt die Rolle mit dem nächsten
  Darsteller-Kontakt (eine Hand beteiligt) zu einer schon eingepassten Rolle.
  Sie rückt um die ganze Lücke auf diese zu; A bewegt sich nie.
- Protokoll: `geometry.contact` beim Paar, `geometry.contacts.<rolle>` mit
  `to`, `hands`, `actor_distance_m`, `rig_distance_m` und `shift_m` bei der
  Gruppe.

Beim Import (`POST /assets/clips-inbox/import|preview`):
- `files` nimmt bis zu fünf Quellen in Rollenreihenfolge.
- `offsets_m: {"<rolle>": [seitlich, hoch, vorwärts]}` ersetzt `offset_b_m`.
  Eine Pack-Angabe nennt die Achse IHRER Engine: „−0,3 auf der Vorwärtsachse“
  ist bei einem Unity-Export vorwärts −0,3, bei einem Unreal-Export
  (Vorwärts = dessen X) seitlich +0,3. Gemessen am Ankerbild einer
  Unreal-Dreierszene: Mit seitlich +0,3 liegt die Hüfte der Rolle 0,10 m unter
  der aufsitzenden Rolle, mit vorwärts −0,3 sind es 0,33 m.
- Die Vorschau liefert `urls.<rolle>`.

`role_gender` einer Gruppe nennt JEDE Rolle (`male`/`female`), nicht alle
gleich, sonst gilt sie als nicht zugeordnet. Der Import leitet sie aus den
Take- bzw. Dateinamen ab („Female…“ / „Male…“). Ihre Rollen werden beim Import
ausgerichtet und danach per `role_shift_cm` (`POST …/orient`,
`{role: [side, up, forward]}` cm je Rolle, auch A): Jede genannte Rolle
rückt mitsamt ihren Alt-Hälften vor der Drehung in der Datei. Die Summe steht
in `geometry.role_shift_cm`, die Rollenpunkte werden an der geschriebenen
Datei neu gemessen. Seit 2026-11-22 gilt das für ein Paar genauso (Rolle a
oder b); das frühere `partner_shift_cm` des Paars wird beim Start einmal nach
`role_shift_cm.b` übertragen (`migrate_partner_shift_roles`) und von
`…/orient` abgelehnt (`scripts/smoke_clip_orient.py` [13]).

**Rollendrehung (2026-11-23).** Jede Rolle eines Paars oder einer Gruppe trägt
zusätzlich eine reine Darstellungsdrehung `geometry.role_turn_deg`
(`{role: [tilt, roll, yaw]}` Grad, kumulativ, je Wert auf (−180, 180] gewickelt;
`POST …/orient` mit `role_turn_deg`, Listing `orientation.role_turn_deg`). Beide
Renderer wenden sie um die Bind-Hüfte der Rolle an (scene-render `roleTurnFix`/
`fixPivot`/`fixRoot`): zuerst der Yaw um die Hochachse des Clip-Rahmens, dann
tilt·side + roll·forward als eine Drehung; Vektor `shared/test-vectors/role_turn.json`.
Sie ersetzt B's `partner_turn_deg` [tilt, roll] und `partner_yaw_deg`; die werden
beim Start einmal nach `role_turn_deg.b` übertragen
(`migrate_partner_turn_roles`) und von `…/orient` abgelehnt
(`scripts/smoke_clip_role_turn.py`). Wie weit Auto-align die bewegte Rolle drehen
darf, steht im Sidecar als `align_turn_deg` (Listing `align_turn`, Standard 45°);
was Auto-align/Align all/eine Hand-Speicherung je Kontaktbeziehung hinterließ, als
`align_status` (Listing mit `summary` = die schlechteste Beziehung). Seit dem
Abend des 2026-11-23: Zustand `auto_unchanged` (passt schon, keine Sperre); eine
sichtbare Wurzel in der Öffnung wird zurückgezogen statt verworfen — gesperrt nur,
wenn das nicht geht (`root_range` / `root_overlap` mit `with` = Platzbuchstabe);
`notes` (`little_depth`, `shallower`, `support_corrected`, `no_change`) mit
`stroke_mm` / `shallower_mm` / `support_fix_mm` / `root_pulled` sind Anmerkungen. Seit 2026-11-24 (die
Start-Überlappung, `pairAlign.ts` THE START OVERLAP) dazu `overlap_reduced` (`overlap_fix_mm`, `overlap_pair` "X↔Y",
`overlap_worst` = das Kapselpaar), `overlap_remains` (`overlap_left_mm`, `left_pair`, `left_worst`) und
`overlap_third` (`third_mm`, `third_pair`, `third_worst`: die andere Rolle gegen eine dritte Person); Texte je
höchstens 120 Zeichen.

**Gruppen abspielen (G3, 2026-11-03).** Eine Gruppe spielt wie ein Paar, nur
mit mehr Figuren:
- Jedes Mitglied spielt SEINE Hälfte `<kind>__<role>` (Rolle aus
  `interaction.role`, `a`..`e`) am EINEN Anker der Gruppe.
- Sein Weltpunkt ist `anchor + R(yaw)·root`, mit
  `x = ax + rx·cos(yaw) + rz·sin(yaw)` und `z = az − rx·sin(yaw) + rz·cos(yaw)`.
  Das ist dieselbe Drehung, mit der der Server die Spielzustands-Positionen der
  Mitglieder schreibt (`interaction_engine._rotate`).
- Höhe: ohne Platz der Boden unter der Figur; auf einem Platz dessen
  Slot-Höhe, für JEDE Rolle, denn die Gruppe hält einen Platz.
- Fehlt einer Figur ihre Hälfte, wird sie nicht an den Anker gestellt. Sie
  leiht sich nie die Wurzel einer anderen Rolle.
- Testvektor `shared/test-vectors/group_role_points.json`: drei Rollen bei
  90°, fünf bei 180°, eine Fünfer-Rolle auf einem Platz. Handrechnung in
  `scripts/smoke_group_role_points.py`. Gegenprobe gegen den Server
  in `scripts/smoke_group_role_points.py`.
- Der Abschluss (§ A8c) einer Gruppe nennt die Rolle des Mitglieds, `a`..`e`.
- **Leere Rollen (2026-11-08).** Eine Gruppe darf kleiner sein als ihr Clip:
  Eine Gruppen-Aktion (`participants` 3..5 = Rollenzahl des Clips = die
  HÖCHSTzahl) läuft mit drei Personen (Auslöser + zwei Eingeladene,
  `prop_action_engine.GROUP_MIN_PEOPLE`) bis `participants`. Die Rollenwahl
  bleibt die oben beschriebene; Rollen, die niemand nimmt, bleiben LEER.
  `interaction.members` (und `roles.clip` der Lauf-Zeile) nennen nur die
  besetzten Rollen, in Clip-Reihenfolge, mit Lücken (`{a, c, e}` ist gültig).
  JEDE Rolle darf leer sein, auch `a` (drei Männer auf einem Clip mit einer
  Frauen-Rolle A). Eine leere Rolle hat keine Figur, keinen Slot, keinen
  Rollenpunkt und keinen Abschluss: Ein Client zeichnet für sie NICHTS und
  leitet aus der Rollenzahl des Clips keine fehlende Figur ab; jede
  vorhandene Figur spielt wie immer ihre eigene Hälfte am Anker. Paare
  (`participants` 2) und Solo bleiben genau.

**Echte Körpergrößen (Owner-Entscheidung 2026-11-20).** Die Ausrichtung eines Paar-/Gruppen-Clips wird in der
Pose-Bibliothek an zwei 1,70-m-Figuren gemessen; im Spiel hat jede Figur ihre echte Größe. Darum skaliert der Client
den HORIZONTALEN Wurzelpfad jeder Hälfte mit dem eigenen Verhältnis `a = Größe / 1,70 m` um den KONTAKT-DREHPUNKT C
des Clips: `p' = C + a·(p − C)` im Clip-Rahmen, danach `anchor + R(yaw)·p'` wie oben. Ein körperfester Kontaktpunkt
`p + c` landet so bei `C + a·(p + c − C)` — liegt er im 1,70-m-Clip auf C, bleibt er dort, für jede Größe.
- C = `pair_pivot_cm: [seitlich, vorwärts]` (cm, Clip-Rahmen, je ±300) aus dem `<kind>.json`, geliefert pro Hälfte
  in der Listing-Zeile (`null` bei Solo-Clips). Geschrieben von Auto-align beim Speichern
  (`PATCH /assets/animation-clips/{library}/{rel}` mit `{"pair_pivot_cm": [x, z] | null}`): der Punkt des Kontaktziels
  (Kanalöffnung bzw. Punktziel) der empfangenden Figur am TIEFSTEN Schlüsselbild nach dem Lauf, über mehrere
  Kontaktrelationen gemittelt. Ein Orient-Bake dreht ihn mit dem Yaw mit und verwirft ihn bei Tilt/Roll
  (`animation_clips.orient_pair_pivot`); Verschiebungen lassen ihn stehen.
- Ohne gespeicherten Drehpunkt gilt der Ursprung des Clip-Rahmens (0, 0) — nach der Rahmenregel oben der Schwerpunkt
  der Rollenwurzeln am Ankerframe (beim Paar die Mitte der beiden Wurzeln). Jeder Paar-Clip wird also skaliert, nie
  nur ein Teil.
- Die Platzierung ist nur horizontal: Boden-/Platzhöhe und die pro Rig skalierte Hüfthöhe bleiben, wie sie sind. Den
  senkrechten Rest schließt der vertikale Größenausgleich (nächster Absatz).
- Partner Bs Tilt/Roll/Yaw sind Winkel und bleiben; ihr Drehpunkt (`fixPivot`) ist Bs skalierte Wurzel plus seine
  eigene Bind-Hüfte, folgt der Regel also von selbst. Die renderer-only `shift_cm` einer Paar-/Gruppenhälfte ist eine
  Länge der 1,70-m-Anordnung und wird mit `a` multipliziert (bei Solo-Clips bleibt sie absolut, siehe
  "Horizontal clip calibration").
- `a = 1` (1,70 m oder keine Größe) reproduziert die bisherige Platzierung bitgenau. Die Vorschau der Pose-Bibliothek
  normiert auf 1,70 m; nur ihr Schalter „Real heights“ (Places-Ansicht) zeigt die Besetzung in Profilgrößen mit
  beiden Ausgleichen — währenddessen sind Auto-align und Speichern aus, weil beide 1,70-m-Daten messen und ablegen.

**Vertikaler Größenausgleich (Owner-Entscheidung 2026-11-25, neu gefasst 2026-11-26).** Nichts wird gespeichert.
Beim Start einer Paar-/Gruppen-Interaktion (und wenn sich ihre Anordnung ändert: Mitglieder, Clips, Körper, Anker)
TASTET der Renderer eine Schleife des Clips ab — `PAIR_HEIGHT_SAMPLES` = 24 Phasen, ohne Rendern, ohne Ausgleich,
ohne Sekundärbewegung —, mit jeder Figur dort, wo ihre Hälfte sie in dieser Phase hinstellt: auf IHREM Bodenpunkt,
in ihrer Größe, mit ihrem Körper. Je Phase und Rolle: Bodenhöhe, Hüfte, Beine (Welt). Je Phase und Kontaktrelation:
die GERADE ACHSE des Teils (die Kette in Bind-Lage am posierten Körper, der Wurzelwinkel des Clips eingerechnet:
Wurzel P, Richtung u, Länge L) und die ÖFFNUNG O der empfangenden Figur (Kanal, Mund oder Hand, wie der Renderer sie
auflöst). Gelände, Figurengröße und die Lage der Öffnung an DIESEM Körper stecken damit schon in den Zahlen.
- KONTAKTPHASE einer Relation: die abgetastete Phase, in der O dem Segment P … P + L·u am nächsten ist. LÜCKE dort:
  `λ = ⟨(O − P)_xz, u_xz⟩ / |u_xz|²` (λ ≥ 0; eine fast senkrechte Achse nimmt `⟨O − P, u⟩`), `Δ = P_y + λ·u_y − O_y` —
  wie weit die Achse dort, wo sie waagrecht der Öffnung am nächsten kommt, über ihr vorbeiläuft. |Δ| < 5 mm zählt als 0.
- Geschlossen durch einen KONSTANTEN Hüft-Versatz `o` je Figur und Clip (`o_r − o_p = Δ`), den beide Renderer nach
  der Clip-Pose und vor Phase B anwenden (Hüfte senkrecht um `o`, eine Zwei-Knochen-Bein-IK hält jedes aufgesetzte
  Fußgelenk, der Fuß behält seine Weltdrehung), gewichtet mit dem eigenen Gewicht der Paar-Aktion. Die Pose-Routine
  setzt vor jedem Frame jeden Knochen zurück, den sie im letzten Frame geschrieben hat (Hüfte UND die Bein-Drehungen),
  sofern er noch ihren Wert trägt — ein Mixer schreibt einen unveränderten Wert nicht neu (gehaltener, eingefrorener
  oder geklemmter Clip).
- WER NIMMT DIE LÜCKE (`pairRoleClass`/`pairRoleRange`, über ALLE abgetasteten Phasen): eine Figur auf einem Platz
  (Möbel) oder auf dem eigenen Anker einer Möbel-Aktion nimmt nichts. Je Phase das tiefste Gelenk der Figur
  (Fußgelenke, Knie); ein Gelenk ist UNTEN, wenn es höchstens 12 % seiner Beinlänge darüber liegt, OBEN ab 22 %,
  dazwischen zählt es nicht (Hysterese). Ein Bein ist aufgesetzt, wenn es in mehr Phasen unten als oben ist; sein Knie
  gehalten, wenn das Knie es ist. Liegend/sitzend (Median Hüfte unter 22 cm über dem tiefsten Gelenk), getragen
  (Median tiefstes Gelenk mehr als 35 cm über dem Boden) oder ohne aufgesetztes Bein: nichts. STEHEND (jedes
  aufgesetzte Bein in den meisten Phasen unter 35° gebeugt, kein Knie gehalten): nur absenken; kniend/hockend: beide
  Richtungen. Der Bereich ist der kleinste, den JEDE Phase erlaubt (12° Restbeugung, nicht zuklappen, gehaltenes Knie
  ≤ 2 cm, kein Knie unter 6 cm über den Boden, |o| ≤ 15 cm).
- LÖSUNG (`pairHeightOffsets`): kleinste Quadrate über alle Relationen in den Bereichen, projiziertes Gauß–Seidel, die
  Figur mit dem größeren Bereich in der verlangten Richtung zuerst. Was bleibt (`residuals`), übernimmt die
  Kettenbiegung.
- EINGABE DER ACHSE (2026-12-08, an echten Modellen gemessen): die gerade Achse einer Relation ist die Kette, WIE SIE
  IN RUHE GERENDERT WIRD (Wurzelgelenk → Spitze, aufgerichteter Zustand und Wurzelwinkel des Clips eingerechnet, ohne
  Biegung) — nie die Bind-Achse der Kette: die hängt steil, wo das gerenderte Teil aufgerichtet ist, und lieferte
  2 mm Lücke, wo das gerenderte Teil die Öffnung um 82 mm verfehlte.
- REFERENZGRÖSSE: stehen alle Mitglieder auf 1,70 m (Paar-Skala 1 ± 1e-6), wird nichts gemessen und nichts
  ausgeglichen — die Ausrichtung des Clips gilt, wie sie gemacht wurde (nativer Client).
- REIHENFOLGE IM FRAME (nativ): der Versatz steht in den Knochen-Posen, BEVOR irgendein Skelett aktualisiert wird
  (Phase A, `PairHeightPose`), weil der Partner-Schnappschuss von Phase B die Posen aller Figuren liest und Kanäle
  und Hände an der Hüfte hängen; als Skelett-Modifier käme er einen Frame zu spät bzw. gar nicht beim Partner an.
- Rechnung: `packages/scene-render/src/pairHeight.ts` (Anwendung `pairHeightPose.ts`), Abtastung in der
  Pose-Bibliothek „Real heights“ (`PlacePreview.measureHeights`) und im nativen Client
  (`native/Figures/FigureManager.PairHeight.cs`: beim Start einer Paar-Aktion und bei jedem Wechsel von Modell,
  Clip, Größe oder Anker, 24 Phasen ohne Rendern, über mehrere Ticks verteilt, höchstens 1,5 ms je Tick; Rechnung
  `native/Core/Figures/PairHeight.cs`, Anwendung `native/Figures/PairHeightPose.cs`). Vektoren `shared/test-vectors/pair_scale.json` (Fälle `H[…]`), Handrechnungen
  `scripts/smoke_pair_height.mjs`.
- Der Wurzelpfad gehört zur Datei, die die Set-Kette der Figur wählt (Cache pro Kind UND Set, wie der Clip-Index).
- Rechnung: `packages/scene-render/src/pairScale.ts`; Handrechnungen in `scripts/smoke_pair_scale.mjs`,
  Browser-Smoke `smoke_pair_root_sets.mjs` (E3 gelöscht) und `scripts/smoke_clip_pair_pivot.py`. Die Spielzustands-Position
  des Servers (`interaction_engine._rotate`) bleibt unskaliert.

**Alt-Hälften (G6, 2026-11-03).** Eine Rolle eines Paars oder einer Gruppe darf
Ersatz-Hälften haben, die mit derselben Szene aufgenommen wurden (eine andere
Bewegung derselben Rolle):
- Datei `<kind>__<role>~<alt>.fbx` neben den Hälften der Szene, `alt` aus
  `[a-z0-9-]`. Sie liegt im Rahmen der Szene: gleicher Anker, gleicher Boden,
  gleicher Kontaktversatz wie ihre Rolle. Ein `~` ohne Rolle davor ist kein
  Alt, sondern Teil eines Kind-Namens.
- Das Sidecar der Szene nennt sie in `alts: {"<role>": ["<alt>", …]}`, die
  Wurzel in `geometry.alts."<role>~<alt>"` (`start_xz_m`, `anchor_xz_m`).
- Import: `fbx_import.import_alt(kind, role, alt, {name, take})` rechnet die
  Szene aus ihren Quellen neu und prüft, dass jeder Rollenpunkt auf 5 mm
  wiederkommt. Geschrieben wird nur die Alt-Datei.
  Die Alt-Hälfte FOLGT der Szene: sie wird über das Importfenster aus
  `source.rebuild` (`window_s`, `yaw_deg`, `level_head`) gerechnet, und die
  dort geordnet vermerkten `orient_bakes` werden auf ihr wiederholt. Ein
  Sidecar ohne `source.rebuild` (Import vor dieser Aufzeichnung) wird
  abgelehnt — Clip mit Überschreiben neu importieren.
- `GET /assets/animation-clips` führt sie NICHT in `clips`, sondern in
  `alt_clips` (Clip-Zeile plus `alt`); `pairs.<kind>.alts` und
  `groups.<kind>.alts` nennen die vorhandenen pro Rolle. Kein anderer Leser
  (Posen, Rollenzahl, Übergänge) sieht sie.
- Ein Client indexiert eine Alt-Hälfte unter `<kind>__<role>~<alt>` und zieht
  ihre Wurzel wie bei jeder Hälfte aus dem rohen Clip.
- Die Interaktion trägt pro Figur `alt` (`""` = die eigene Hälfte der Rolle).
  Die Figur spielt dann `<kind>__<role>~<alt>`, am selben Anker, mit derselben
  Phase. Fehlt die Alt-Hälfte auf dem Rig, spielt sie `<kind>__<role>`.
- Der Server setzt die Spielposition der Figur auf `anchor + R(yaw)·`
  `geometry.alts."<role>~<alt>".anchor_xz_m`.
- Wählen: `POST /play/prop-actions/alt {execution_id, alt}` (Avatar des
  Spielers); `GET /play/prop-actions/state` gibt der eigenen aktiven Zeile
  `alt: {current, options: [{id, label}]}` (erste Option `""`), sonst `null`.
- Abschluss (§ A8c): Hat der Abschluss-Clip dieselbe Alt-Hälfte für die
  Rolle, schließt die Figur in ihr (`finale.alt`), sonst in der eigenen Hälfte.
- Testvektor: `pair_clip_geometry.json` [1] (`x__b~wave` ist eine
  Rollen-Datei, `x__b~`, `x~wave` und `x__f~wave` sind keine).
  Browser-Smoke `smoke_finale_clip.mjs` (E3 gelöscht) [9] prüft den Abschluss-Namen,
  `scripts/smoke_prop_action_group.py` [11] die Auswahl, die Position und den
  Abschluss.

Erzeugung: `scripts/clip_import_cmu.py` (CMU-Mocap → Mixamo-Skelett, Blender
headless) — die CMU-Daten sind frei weitergebbar, anders als Mixamo.

**Zustand (Server).** `app/core/interaction_engine.py` bindet zwei Charaktere an
ein Paar: Profil-Dict `interaction` auf BEIDEN, reine Funktion der SPIELZEIT wie
`journey` (Freeze friert die Geste ein). Auslöser: Katalog-Pose mit `participants: 2`,
deren `animation` ein vollständiges Paar ist (Verb `InteractWith`, Plugin
`plugins/interact`). **Anker:** Hat der Raum einen freien Platz der Gruppe der
Paar-Pose (plan-posen-plaetze.md § 4) mit ≥ `places` freien Slots, ist der
Anker dessen Mitte (Mittelwert der Slots — bei Kapazität 2 die Marker-Position),
`yaw` = Marker-Facing − 90° + `yaw_offset` der Pose (Clip-+X entlang des
Facings; ohne Facing = Süd), und `anchor.place_id` nennt den Platz — beide
Profile halten ihn als `place.slot = "pair"`, das Paar belegt `places` Slots.
Sonst (nur Gruppe `stand`) Anker = Mittelpunkt der beiden Positionen, `yaw` so,
dass Clip-+X auf die Weltrichtung A-Figur→B-Figur fällt (nach der Rollenwahl
oben, nicht Initiator→Partner), `place_id` `null`; eine
Sitz-Pose ohne freien Sitz wird abgelehnt. Der Server setzt beide
Spielzustands-Positionen auf `anchor + R(yaw)·anchor_xz_m` der Rolle (so sehen
Wahrnehmung, Regeln und Karte die beiden dort, wo der Clip sie am Anker hält).
**Neben einem Spieler-Avatar (2026-10-30) kommt der NPC, der Avatar bleibt**
(`interaction_engine.held_participant`; zwei NPCs oder zwei Avatare: Mittelpunkt
wie oben). `yaw` wie oben, aber der Anker wird so gelegt, dass das ERSTE Bild der
Avatar-Hälfte (`geometry.roles.<r>.start_xz_m`, sonst `anchor_xz_m`) genau auf
der Avatarposition liegt: `anchor = avatar − R(yaw)·start_xz_m`. Die Avatar-Position
wird nicht geschrieben. Steht der NPC mehr als 0,3 m neben seinem Startpunkt
`anchor + R(yaw)·start_xz_m`, geht er erst dorthin (Einladung `approaching`) —
auch wenn der Avatar der Eingeladene ist (`walker_of`); die Bindung bei Ankunft
setzt nur ihn. Der Avatar darf ein Hingehen abbrechen, in das er eingeladen wurde
(`POST /play/interact/cancel`; der gehende Avatar nennt seinen Anlauf mit
`{"order_id"}`, s. § A11b „Free pair approach“). Für den eigenen Client heißt das: der Avatar
steht beim Start schon, wo der Clip ihn hält — kein Sprung.
**Ende: KEIN Uhr-Ende.** Eine Interaktion läuft, bis ein SIGNAL sie beendet —
neue Pose/Aktivität (`set_pose_intent`/`clear_pose_intent`), manuelle
Positionsänderung, Reise, Raum- oder Ortswechsel, Einschlafen, NPC-Pooling,
Avatar-`POST /play/interact/end`, oder der Partner tut eines davon. Immer für
BEIDE. Es gibt keine Sicherheits-Obergrenze und keinen Ticker, der beendet:
der Clip wiederholt sich oder hält sein letztes Bild (s. u.).

**Payload (Worldmap, pro Charakter):**

```json
"interaction": {
  "id": "049b7a009533", "scene_id": "049b7a009533", "kind": "handshake", "role": "a",
  "members": {"a": "Ann", "b": "Bob"},
  "anchor": {"x": 10.0, "z": 22.0, "yaw": -1.5708, "place_id": null},
  "clip_duration_s": 2.533, "loop": false, "loop_count": null, "alt": ""
}
```
`members` = Rolle → Name ALLER Beteiligten, die eigene Figur eingeschlossen
(Rollen `a`..`e` in Clip-Reihenfolge; seit G2b, plan-gruppen-animationen.md —
ein Feld `partner` gibt es nicht mehr). Bei einem Paar ist der Partner der Wert
der anderen Rolle; ab den Gruppen-Läufen (G2c) können es 3–5 Rollen sein.
`/play/scene` → `interaction` und `/play/others` → `characters[].interaction`
tragen dieselben `members` neben `pose_key`/`pose_label`.
`null`, wenn keine läuft (auch unter Nebel ausgedünnt). `clip_duration_s` ist
die eigene Länge des Clips aus seinem Sidecar und `loop` sein Kennzeichen
(Poses-Tab → Library, E5), `loop_count` die Wiederholungen eines Loops (`null`
= endlos, beim Einmal-Clip immer `null`; beim Start der Interaktion aus dem
Sidecar übernommen). Ein Ende-Feld gibt es NICHT. `scene_id` names the scene
(the interaction id, for a furniture pair its run's `execution_id`).
**Der Block ist Spielzustand, keine Uhr** (Client-Ausführung E5, Entscheidung 12):
er trägt für HUD und Platzierungs-Gates genau `id`, `scene_id`, `kind`,
`role`, `members`, `anchor`, `clip_duration_s`, `loop`, `loop_count`,
`alt` — kein `started_at_game`, `elapsed_s`, `rate`, `clip_s`, `tempo`
mehr. Clip-Uhr, Tempo, Abschlüsse und gemeinsamer Start eines Paars kommen
aus seinem AUFTRAG (§ A11b „Pair order“, Blöcke `scene` und `pair`).

**Channel readout reports** (plan pair scene Task 5). A client that renders a
running scene reports what its figures measure (`channelReadout.ts`, § the
scene-render README) as `POST /play/scene/readouts` with
`{scene_id, readouts: [{receiver, channel, entering, insertion_of_depth,
part_radius_m, rest_radius_m, depth_m, reaches}]}` → `{accepted: n}`.
`hud/src/game/readoutReports.ts` sends at most one row per (scene,
receiver, channel, entering) and second: the MEANS of `insertionOfDepth` and
`partRadiusM` over that second, the last `restRadiusM`/`depthM`, and
`reaches` = how often `insertionOfDepth ≥ 1` started in it. The server
(`pose_scene.report_readouts`) takes a row only for a running scene whose
members are `receiver` and `entering`, from an admin or a user whose avatar
watches the scene (a member, or someone `perception.addressable_for` reaches:
same room, earshot in the open), and not sooner than 0.8 s after that key's
last one (the clients send once a second; the floor leaves room for network
jitter). Anything else is dropped silently — 200 with `accepted` 0, never 403.
Every beat of the scene (`scene.active`) carries `readouts`: per key the
latest report no older than 5 s with `source: "client"`, `reaches` summed
since the previous beat. A key without such a report gets the server's
ESTIMATE instead (`source: "estimate"`, `pose_scene.estimate_readouts`): from the
clip sidecar's `channel_profile` (`{channel: {share_max, reaches_per_cycle}}`,
measured over one cycle with "Measure channel profile" in Poses → Places) and
the two collision records — `insertion_of_depth = share_max · L / D`, the part's
surface radius, the channel's rest radius and depth, `reaches =
reaches_per_cycle · cycles` since the previous beat (clip clock) when
`share_max · L ≥ D`, else 0; no profile or record = no entry.
Hand-computed: `scripts/smoke_readout_reports.mjs`,
`scripts/smoke_scene_readouts.py`, `scripts/smoke_scene_readout_estimate.py`.

**Der Clip läuft in ECHTZEIT, im Tempo der Szene** — unabhängig vom
Spieluhr-Faktor. Der Server führt pro Szene eine Clip-Uhr (`pose_scene._step_clock`):
`clip_s += Δ(reale, nicht eingefrorene Sekunden) · tempo` (das Tempo VOR dem
Schritt; Grundlage ist die Bewegungsuhr `motion_time`, ein Freeze hält sie an),
fortgeschrieben bei jedem Beat und jeder Auftrags-Revision der Szene. Das Tempo
erneuert jeder Beat aus dem Provider
`scene.tempo(scene_id, members, roles, pose_key, lead_role) -> float | None`,
geklemmt auf [0.2, 1]; ohne Provider oder Antwort 1 (`lead_role` = das Katalogfeld
`lead_role` der Pose, sonst Rolle `a`; `pose_catalog.lead_role_of`). Ein Posenwechsel
(gleiche Id, neuer `clip_key` im Auftrag) startet die Uhr bei 0 und behält das
Tempo. Die Uhr lebt im Serverprozess; der Boot sät sie aus dem Auftrag der Szene.
Die Clients bekommen sie **nur über den Auftrag** (§ A11b): `scene.clip_s` @
`scene.clip_at_motion_s` ist der Startwert, den ein Client genau einmal liest,
wenn er eine schon laufende Szene annimmt; danach zählt er selbst mit
`dt · scene.tempo` (eingefroren gar nicht) — ohne Schnappen, auch wenn eine
Revision ein anderes `clip_s` trägt. Ein neuer `clip_key` startet die lokale
Uhr bei 0. Die Zeile trägt keine Uhr.
Ein Loop-Clip wiederholt sich (`Phase mod clip_duration_s`), ein Einmal-Clip
hält sein letztes Bild (`min(Phase, clip_duration_s)`), ein gezählter Loop
(`loop_count` N) wiederholt sich N-mal und hält dann sein letztes Bild — ab
`N × clip_duration_s` ist die Phase `clip_duration_s`; der Mixer wiederholt nur
die ersten N−1 Durchläufe und spielt den letzten als Einmal-Clip, damit er nie
für ein Bild auf den Anfang springt (`pairClip.ts` → `cycling`). Die Spieluhr entscheidet
also nur, WO der Clip bei einem Poll steht und ob er überhaupt weiterläuft.
Regel und handgerechnete Zahlen: `native/tests/Derivations/pair_realtime.md` und
`native/tests/Derivations/scene_clock.md` (Server: `scripts/smoke_pose_scene_tempo.py`,
`scripts/smoke_scene_orders.py`); native `Core/Orders/SceneClock.cs`, `Core/Figures/PairClip.cs`.

Daneben `place: {id, slot, x, z, facing?, room_id} | null` — der Platz
(Raum- oder Prop-Marker, plan-posen-plaetze.md § 4), auf den der Server die
Figur mit ihrer Pose gesetzt hat: `x`/`z` ist der Weltpunkt des gehaltenen
Slots (`slot` = Index; `"pair"` bei einem Paar, dann die Platzmitte = Anker —
ein Platz trägt höchstens EIN Paar), `facing` das Marker-Facing in
Kompassgrad (fehlt am Marker → `null`). **Der Server hat gestellt; ein Client
zeichnet die Figur auf dem Slot und wählt nicht mehr selbst.** `null`, wenn die
Figur keinen Platz hält (Pose ohne Marker im Raum, verschwundener Marker).
Der Block trägt keine Clip-Uhr (E5, Entscheidung 12): auch ein SOLO-Möbellauf
(`prop_action_engine`, eine Person, kein Schlaf) bekommt seine Uhr aus dem
`scene`-Block seines Auftrags (§ A11b, Clip-Schlüssel `<pose_key>|solo`, ein
Phasenwechsel startet bei 0) — dieselbe Regel wie beim Paar oben (native
`SceneClock` + `Figure.HoldClipAt`). Handgerechnet: `scripts/smoke_pose_scene_tempo.py` [6],
`scripts/smoke_scene_orders.py`, native `OrderCheck` R25.
**Nie ausgedünnt** — die Ausdünnung (`_thin`, § A11) schützt Reise-ROUTEN;
ein Platz (und eine Paar-Interaktion, § A8a) liegt in einem Raum, den die
Fog-Tore bereits durchgelassen haben (Befund Steinbank 2026-08-31: das Gate
nahm jedem NPC in der Spielersicht den Platz, der Client fiel auf seine
Sitz-Heuristik zurück). Das SSE-Ereignis `activity_changed` trägt dasselbe Profilfeld
`place` (`{id, slot, room_id}` oder `null`) neben `activity`/`animation`; der
Avatar setzt freie Körperposen und **raumgebundene Marker** über
`POST /play/self/activity` (`{"activity": ""}` = Pose/Platz löschen und echt
aufwachen — mit `"finish": true`, dem „Beenden“ des HUD, statt dessen in die
Folge-Pose der Pose, wenn sie eine hat (`pose_catalog.follow_pose_for`); die
Steuer-Taste sendet `finish` nie; `{"place_id", "pose"}` = ausdrücklich
gewählter Raum-Marker). `GET /play/self` nennt das Ziel als
`follow: {pose_key, pose_label}` (sonst `null`) — nur für eine FREIE Pose: ein
Paar und eine Möbel-Aktion enden über ihren eigenen Weg und folgen dort
selbst. Das HUD zeigt dann „Beenden → <Pose>“ (`SelfPanel`).
Ein Prop-Marker wird hier mit `409 prop_action_required` abgelehnt.
`GET /play/places` liefert weiterhin Raum-Marker als
`{room_id, places: [{id,label,group,capacity,free,free_slots,poses:[{key,label}]}]}`.
`free_slots` indiziert die Szenen-Slots; freie Körperposen bleiben unabhängig
von Möbeln zulässig.
Prop-Einträge können darin weiterhin Slot-Geometrie tragen, haben aber eine
leere `poses`-Liste; dies ist kein alternatives Möbel-Aktionsangebot.

**Möbel werden ausschließlich über semantische Angebote gewählt:**
`GET /play/prop-actions` liefert die exakte Platzierungs-/Variantenidentität,
Definitionsrevision, Aktion, Partnerauswahl und aktuelle Sperrgründe. Der
Klick auf ein Prop-Mesh öffnet dieses Aktionsmenü, nicht eine aus der
Markergruppe abgeleitete Posenliste. Gesperrte Angebote bleiben mit Grund
sichtbar. `pickPropAction(actionId,target,revision,partner?,consent?,members?)` fordert den
normalen Core-Executor an; eine erfolgreiche Anfrage bedeutet gegebenenfalls
eine offene Zustimmung oder Anlauf, **nicht** sofortige Platznahme.
Raum-Marker verwenden getrennt `pickRoomPose(placeId,poseKey)`.

**Renderer.** Figur-Root = `anchor + R_y(yaw)·clipRoot(t)` mit der three.js-
Y-Drehung (`x' = x·cos + z·sin`, `z' = −x·sin + z·cos`); `clipRoot(t)` ist die
Hüft-XZ der Hälfte (cm → m) — im Client aus dem ROHEN Clip gezogen, weil
`adaptExternalClips` die horizontale Hüftbewegung für alle Clips entfernt. Der
Root wird um `yaw` gedreht, die Körperrichtung steckt im Clip. Nennt der Anker
einen `place_id`, steht das Paar auf der Slot-Höhe dieses Platzes (der Client
kennt sie aus seinem Platz-Inventar, `slots[0].y`), sonst auf dem Boden. Clip-Zeit `t`
ist die Szenen-Uhr des Auftrags (§ A11b „Pair order“: Startwert einmal bei der Annahme,
dann `dt · tempo`, nie nachgezogen); Anker und Hälfte kommen aus dessen `pair`-Block,
der Start ist der gemeinsame Start dort. Die Hälfte `<kind>__<role>` ist eine normale Action der Figur;
fehlt sie auf dem Rig, gilt die gewöhnliche Platzierung + `activity_animation`.
Marker-Blickrichtung und Nachbar-Blick greifen während einer Interaktion nicht.
Der Avatar meldet währenddessen keine Position (die Clip-Bewegung wäre sonst
ein „Move", der die Interaktion serverseitig beendet).

**Numerische Prüfung (§ B5a):** `scripts/smoke_interaction.py` (Anker, Yaw,
Rollen-Positionen, kein Uhr-Ende, Abbruch-Signale, Payload),
`scripts/smoke_clip_loop_flag.py` (das Loop-Kennzeichen: Sidecar schlägt
Messung, Schreiben je Kind und Set),
`native/tests/Derivations/clip_pair.md` (echte FBX-Hälften per FBXLoader:
Root-Bahn am Ankerframe = Sidecar, Anker-Transformation = Server-Formel),
`native/tests/Derivations/pair_realtime.md` (die Echtzeit-Phase: dieselbe Phase
bei Faktor 0,5/1/2, Freeze hält sie, Einmal-Clip klemmt),
`native/tests/Derivations/scene_clock.md` (die Auftragsuhr: Startwert, Tempo-Abschnitte,
kein Schnappen).
Bekannte Grenze des Piloten: Handkontakt ist nicht garantiert — die Proportionen
des Mixamo-Skeletts sind nicht die der Schauspieler (Handschlag: Hände ~25 cm
statt 11 cm auseinander); Körpergrößen-Unterschiede (`height_cm`) skalieren die
Figur, nicht den Abstand. Beides wäre IK, nicht Teil des Piloten.

## A8c. Abschluss-Clip einer laufenden Szene (`finale`)

Eine Pose darf im Katalog einen **Abschluss-Clip** nennen (`finale_animation`, Clip-Kind): bei einer
Paar-Pose ein vollständiges Paar (§ A8a), bei einer Gruppen-Pose ein Clip mit allen Rollen der Pose (auch wenn die
laufende Gruppe Rollen leer lässt, § A8a — jedes Mitglied schließt in der Hälfte SEINER Rolle, eine leere Rolle
hat keinen Abschluss), bei einer Solo-Pose ein Solo-Clip. Ohne das Feld darf ein Paket
einen ableiten (Provider `pose.finale_animation`). WANN er spielt, entscheidet
nicht der Client und nicht der Kern, sondern ein Paket über `pose_scene.begin_finale(scene_id, name,
tempo=…, effects=…)` — für EINE Person der laufenden Szene: eines Möbel-Laufs (`scene_id` = `execution_id`) oder eines
freien Paars (`scene_id` = Interaktions-ID). Der Abschluss reitet als Revision auf dem AUFTRAG
der Szene (§ A11b „Pair order“; E5, Entscheidung 12 — die Worldmap-Zeile trägt keinen `finale`-Block mehr):
`order.scene.finales.<Name>` ist

| Feld | Typ | Bedeutung |
|---|---|---|
| `finales.<Name>` | `{id, kind, role, alt, tempo, duration_s, loop_count, started_motion_s, effects}` | `id` = dieser eine Abschluss; `kind` = Abschluss-Clip; `role` = die Hälfte, die DIESE Person spielt (`a`..`e`, `null` bei Solo); `alt` = deren Alt-Hälfte (§ A8a, G6; `""` = keine, dann `<kind>__<role>`); `duration_s` = echte Länge des GANZEN Abschlusses (Cliplänge × `loop_count` / `tempo`); `loop_count` = Durchläufe des Clips (≥ 1); `tempo` = Abspieltempo 0.2..1 (1 = Eigentempo des Clips; das Paket gibt es mit `begin_finale`); `started_motion_s` = Start auf der Bewegungsuhr; `effects` = optionale Liste neutraler visueller Effekte (fehlt oder `[]` = kein Effekt, siehe „Effekte eines Abschlusses“ unten) |

Server-seitig liefert `pose_scene.finale_for(name)` denselben laufenden Abschluss für Pakete
(`{id, kind, role, alt, elapsed_s, duration_s, loop_count, tempo, effects}`, `elapsed_s` in Systemsekunden —
das Paket `intimacy` wartet damit `duration_s − elapsed_s`).

**Durchläufe.** Trägt der Abschluss-Clip im Sidecar `loop_count` N (§ A8), spielt er N Durchläufe — als
Abschluss gilt die Zahl, ob der Clip loopt oder nicht (Poses → Clip-Bibliothek zeigt das Feld „Times played as
a finale“ auch ohne Loop-Schalter); sonst einen — auch ein Loop-Clip OHNE Zahl spielt einen, denn ein Abschluss
endet immer. Der Server rechnet `duration_s = Cliplänge × N / tempo` und hält Feld, Sperre und das Paket (das an `duration_s − elapsed_s`
das Ende der Aktion knüpft) an dieser Länge fest. Der Client spielt den Abschluss im `tempo` des Felds: seine Uhr
zählt CLIPsekunden (`dt · tempo`), der ganze Abschluss ist `duration_s · tempo` = Cliplänge × N Clipsekunden
lang, jeder der N gleichen Durchläufe also genau eine Cliplänge (real `Cliplänge / tempo`); sein Mixer läuft mit
`timeScale = tempo`. Er seekt die Zeit IM Durchlauf und lässt den Mixer bis zum vorletzten wiederholen; den
letzten spielt er als Einmal-Clip, der sein Ende hält (`finaleClip.ts` → `stepFinale().loop`).

Der Client spielt den Abschluss **einmal pro `id`, von vorn, sobald er ihn im Auftrag zum ersten Mal sieht** —
ein später Client, der die Revision erst nach dem Ende des Abschlusses annimmt, spielt ihn nicht. Paar: die Hälfte
`role` des Paars `kind` am Anker der laufenden Aktion (`pair.anchor` des Auftrags, Wurzel aus der Abschluss-Hälfte wie
in § A8a); Solo: der Clip `kind` (Set-Kette der Figur) an ihrem Platz. Danach zurück in den Clip der Aktion,
dessen Phase auf der Szenen-Uhr des Auftrags unverändert weitergelaufen ist. Der Partner bleibt
in seiner Schleife — der Abschluss gehört nur einer Person. Die Uhr des Clients für den Clip läuft auf der
Frame-Zeit und steht in einer eingefrorenen Welt wie die Paar-Uhr daneben; der Server zählt `elapsed_s` in
Systemzeit. Fehlt der Figur der Clip, entfällt der Abschluss — nie die Aktion. Endet die Aktion (Revision `ended` oder
Auftrag fort), endet auch ein noch laufender Abschluss. Der Server hält den Abschluss bis **4 s nach Clipende**
(`FINALE_SHOW_S`) nur im Prozess (Neustart = weg); solange lehnt er einen neuen Abschluss derselben Person ab.

**Ende nach dem Abschluss.** Ein Paket darf die Szene an den Abschluss knüpfen:
`pose_scene.end_after_finale(scene_id, name, delay_s)` beendet sie `delay_s` ECHTE Sekunden, nachdem `name`s
Abschluss ganz gespielt ist (Start + `duration_s`, also jeder Durchlauf im Tempo des Felds; ohne Abschluss ab
jetzt). Der Travel-Ticker erledigt es (`pose_scene.advance`); der Client sieht danach kein `interaction` mehr.
Handgerechnet für ein freies Paar von Start bis Ende (Tempo je Takt, Szenen-Uhr, `finale_for`, Ende genau
`delay_s` nach dem Abschluss, stille Start-/End-Zeile): `scripts/smoke_pair_scene_flow.py`.

`GET /play/prop-actions/state` liefert pro laufender Zeile eines Möbel-Laufs zusätzlich `has_finale` (die gehaltene Pose hat
einen Abschluss-Clip) und `meters: [{name, value 0..100, rate, label, holdable, held}]` (Füllstände eines Pakets,
`value` auf jetzt hochgerechnet, `rate` = Punkte pro echter Sekunde — das HUD lässt den Balken damit zwischen zwei
Abrufen weiterlaufen, 0 = steht;
Provider `scene.meters`; `holdable` = die Person kann ihren Füllstand per `POST /play/prop-actions/hold`
`{execution_id, hold}` zurückhalten, `held` = sie tut es gerade — das HUD zeigt der eigenen Zeile den Schalter); ein Angebot trägt `finale` (die Pose der Aktion hat einen Abschluss-Clip) — das HUD
markiert es. Ein FREIES Paar zeigt dieselbe Zeile (`SceneMeters`) aus `/play/scene` → `interaction`:
`scene_id` ("" bei einem Paar, das ein Möbel-Lauf besitzt — dessen Lauf-Zeile zeigt es), `meters` (gleiche Form)
und `alt` (`alt_choices`); Zurückhalten per `POST /play/interact/hold {scene_id, hold}`, Alt-Hälfte per
`POST /play/interact/alt {scene_id, alt}` (403 für Außenstehende, 409 für andere Ablehnungen wie `no_scene`).

### Effekte eines Abschlusses

Ein Paket darf `pose_scene.begin_finale(scene_id, name, tempo=…, effects=[…])` eine Liste neutraler visueller
Effekte mitgeben (`order.scene.finales.<Name>.effects`, fehlt oder `[]` = kein Effekt). Der Serverkern ist
vollständig neutral — er weiß nie, was ein Effekt darstellt. Jedes Effektobjekt wird beim Start über
`motion_orders.finale_effect(spec, duration_s=duration_s)` gegen die echte Dauer `duration_s = Cliplänge × loop_count / tempo`
des Abschlusses geprüft; ein ungültiger Eintrag (unbekannter `type` oder ein Feld außerhalb seines Wertebereichs)
wird mit einer Log-Warnung verworfen, während der Abschluss selbst regulär startet. Die gültigen Effekte werden
auf 3 Nachkommastellen gerundet und unverändert in den Auftragseintrag sowie in `pose_scene.finale_for(name)["effects"]`
übernommen.

Der heute einzige Typ ist `"droplets"`:

| Feld | Typ / Bereich | Bedeutung |
|---|---|---|
| `type` | `"droplets"` | Effekt-Art (unbekannter `type` → ungültig) |
| `bone` | String, `1..80` Zeichen | Skelett-Knochen, auf dem der Emitter sitzt (z. B. `"mixamorig:RightHand"`, nicht leer); hat die Figur des Clients keinen solchen Knochen, überspringt er diesen Effekt |
| `axis` | `[x, y, z]` | Ausstoßrichtung im **lokalen** Koordinatensystem dieses Knochens; der Server normiert den Vektor auf Länge 1 (Nullvektor → ungültig) |
| `pulses_s` | `1..12` Zahlen, je ≥ 0 | Zeitpunkte der Stöße in **echten** Sekunden ab Start des Abschlusses; vom Server aufsteigend sortiert. Ein Stoß nach `duration_s` wird verworfen (das Paket kennt die echte Länge nicht); bleibt keiner übrig, ist der Effekt ungültig |
| `count` | `int`, `1..120` | Tropfen pro Stoß |
| `speed_m_s` | `0.1..8` | Startgeschwindigkeit des ersten Stoßes in m/s |
| `decay` | `0.3..1` | Geschwindigkeitsfaktor jedes folgenden Stoßes gegenüber dem vorherigen |
| `spread_deg` | `0..60` | Öffnungs-Halbwinkel des Ausstoßkegels in Grad |
| `size_m` | `0.001..0.03` | Tropfenradius in Metern |
| `color` | `"#rrggbb"` | Hex-Farbe (z. B. `"#f2efe6"`, serverseitig kleingeschrieben) |
| `gloss` | `0..1` | Glanz (`0` matt, `1` nasser Glanz) |
| `stick_s` | `1..300` | Sichtbarkeitsdauer eines gelandeten Tropfens in echten Sekunden; über die letzten 25 % blendet er aus |
| `run_m` | `0..0.2` | Strecke in Metern, die ein gelandeter Tropfen über `stick_s` entlang der Oberfläche bergab rinnt |

**Rein lokale Wiedergabe.** Der Client spielt die Effekte eines Abschlusses ausschließlich lokal ab — nichts wird
an den Server zurückgemeldet. Ein später Client, der den Abschluss selbst nicht mehr abspielt (weil die Revision
erst nach dessen Ende eintrifft), spielt auch keinen seiner Effekte ab. Besitzt das Figuren-Skelett eines Clients
den genannten `bone` nicht, überspringt der Client diesen Effekt stillschweigend. Handgerechnet geprüft durch
`scripts/smoke_finale_effects.py`.

## A9. Terrain & Oberflächen (AV3D-13 v2)

- **Nachtrag 2026-08-20 (E2c) — JAHRESZEITEN.** Eine Art darf je Jahreszeit
  eine andere ihrer gespeicherten Fassungen zeigen; die Auswahl steht in
  `shared/surface_textures/selection.json` (`{"": <Datei>, "<saison>":
  <Datei>}`), aufgelöst wird sie SERVERSEITIG in
  `surface_textures.texture_file`. Der Vertrag ändert sich damit **nicht**:
  Räume und Terrain nennen weiterhin nur die `kind`, und
  `/assets/surface-textures` liefert wie immer genau EINE `url` je Art — nur
  eben die der laufenden Jahreszeit, mit der saisonlosen Fassung als Rückfall.
  Weil jede Fassung ihren eigenen Dateinamen hat, ist auch kein Cache
  betroffen. **Offen:** der 3D-Client holt diese Liste NUR beim Start; ein
  Jahreszeitenwechsel erreicht seine Böden erst beim Neuladen (die
  Admin-Vorschau holt sie bei jedem Mount neu).
- Location sagt per `terrain` WELCHE Art; `/assets/surface-textures`
  sagt WIE: Flächen (`url` kachelbar, `size_m`, Kachelung im
  Welt-Maßstab) oder Zusammenstellungen (`blend` mit `toward`/`zones`/
  `noise`, Zonen von der toward-Kante, `kind:"neighbor"` = häufigste
  Nicht-toward-Nachbar-Art). 404/leer/unbekannt → eingebaute prozedurale
  Fallbacks. 2D-Map-Icons werden NICHT als Boden verwendet
  (es gibt keine Karten-Icons mehr).
- **Die Zuordnung `terrain` → Bibliotheks-Kind macht der SERVER**
  (2026-08-05, plan-grundflaeche.md § 5). Jede Location-Auslieferung, die
  `terrain` trägt (`/world/locations`; **seit E1 NICHT mehr der
  Weltkarten-Payload** — dessen Boden kommt aus den gemalten Flächen,
  § A1.5), trägt daneben
  `surface_kind`: die aufgelöste ID, oder `""`, wenn `terrain` keinen
  Eintrag trifft. Regel: kleinschreiben, trimmen, nachschlagen — ein
  Fehlgriff wird nie geraten. Clients lesen `surface_kind` und schlagen
  NICHTS selbst nach; bei `""` bleibt ihr prozeduraler Boden stehen, genau
  wie bei einer Location ganz ohne `terrain`. (Vorher tat das nur der
  3D-Client und nur für die Weltkarte — die Detailszene bekam ihre Platte
  vom Server, also zwei Wege mit zwei Ergebnissen.)
- **`kind` ist die ID, `name` der Anzeigetext** (2026-07-28). Jeder
  Eintrag — Fläche wie Zusammenstellung — trägt `name`; gespeichert und
  referenziert (terrain, `level_floors`, Raum-Boden-/Wandarten,
  `blend.toward`) wird ausschließlich die ID. Sie ist klein, ohne
  Leerzeichen, nach dem Anlegen unveränderlich und taucht in **keinem**
  Bildprompt auf. Ein Client, der Arten zur Auswahl stellt, zeigt `name`
  und schickt `kind`; fehlt `name`, ist die ID als Wörter zu lesen
  (`dark_stone` → „dark stone"). Die dritte Angabe, die **Description**,
  ist reine Server-/Admin-Sache — sie erzeugt das Bild und steht in
  keinem Client-Vertrag.
- **`material` sagt, WIE eine Art beleuchtet wird** (2026-07-28, optional;
  fehlt = `matte`, also unverändert). `{class, tint, …}`, serverseitig
  geklemmt, und **jede Klasse trägt nur ihre eigenen Zahlen** — ein Spec
  behauptet nie einen Regler, den seine Klasse ignoriert:

  | class | Felder | Shader? |
  |---|---|---|
  | `matte` | — (kein Eintrag) | nein |
  | `water` | map_strength, wave_m, speed, sky_mix, roughness | ja |
  | `ice` | dieselben, aber speed 0 als Vorgabe | ja |
  | `gloss` | map_strength, roughness, metalness | **nein** |
  | `glow` | map_strength, glow | **nein** |

  Nur Wasser und Eis brauchen den Shader, und zwar wegen der Bewegung bzw.
  der Fresnel-Spiegelung; `gloss` und `glow` sind reine Materialwerte, die
  das Standardmaterial ohnehin kann. Eine eigene Klasse `metal` gibt es
  nicht — `gloss` trägt `metalness`. `water` heißt: bewegte Kräuselung aus zwei
  gegenläufig scrollenden Normalmap-Lagen (UV aus der WELTposition, sonst
  hätten Nachbarkacheln eine Naht), niedrige Rauheit und ein Fresnel-Anteil
  Richtung Himmelsfarbe. Beide Renderer bauen das Material aus **einer**
  Routine (`surfaceMaterial` in `@anima/scene-render`); die Himmelsfarbe
  reicht der Client aus seiner Tageszeit durch, die Vorschau einen festen
  Tagwert. Die Textur der Art bleibt die Basisfarbe. Das gilt auch für die
  GEMALTEN Weltflächen (§ A1.5): eine Fläche einer Wasser-Art kräuselt und
  spiegelt dort genauso wie Szenen-Wasser, weil der Boden-Patch des 3D-Clients
  (Keller-Loch) sich an den Wasser-Patch ANHÄNGT statt ihn zu überschreiben
  (Befund 2026-08-14).
- **Eine Zusammenstellung übernimmt das Material ihrer `toward`-Art**
  (2026-07-29) und wendet es NUR auf deren Zonen an. Eine Küste ist eine
  Platte mit einer gebackenen Textur; ohne Maske kräuselte der Sandstreifen
  mit. Der Client backt die Maske in derselben Zonen-Schleife wie die
  Textur — gleiche Kante, gleiche Ausfransung — und der Shader multipliziert
  Kräuselung, Rauheit und Fresnel damit. Gelesen wird sie über die
  KACHEL-UV, während die Wellen aus der WELTLAGE rechnen: die Maske gehört
  zur Kachel, die Wellen laufen über Kachelgrenzen. Trägt die
  `toward`-Art keine Klasse, entsteht keine Maske und nichts ändert sich.
- Das Blend-BAKING (Canvas-Komposition, Noise) bleibt bewusst
  Client-Sache — rein visuell, kein Geometrie-Vertrag.
- **`movement` — WIE man sich über einen Boden bewegt** (2026-10-25, ersetzt
  die früheren Clip-Schlüssel). Ein Gelände-TYP (§ A1.5) nennt nur noch die ART
  der Fortbewegung, nie einen Clip: `walk_run` (Gehen + Laufen, auch wenn der
  Schlüssel fehlt oder ungültig ist), `walk` (nur Gehen, z. B. Sumpf),
  `swim`, `crawl`. Der Server whitelistet den Wert (alles andere fällt weg).

  ```
  types: [ …, {kind: "water", …, "speed_factor": 0.4,
               "meta": {"water": true, "movement": "swim"}} ]
  ```

  WELCHER Clip läuft, sagen die festen Fortbewegungs-Posen (§ A8): bewegen /
  stehen bleiben = `walking`·`running` / Tätigkeit oder `standing` bei
  `walk_run`, `walking` / dito bei `walk`, `swimming` / `treading_water` bei
  `swim`, `crawling` / `crawling_rest` bei `crawl`. Laufen (und der 1,8-fache
  Schritt über `RUN_DISTANCE`) gibt es nur bei `walk_run`; bei `swim` und
  `crawl` verdrängt die Ruhe-Pose auch eine Tätigkeit. Reichweite wie bisher
  (§ A1.5: Wildnis und offene Orte ja, Gebäude und Innenräume nein — dort gilt
  `walk_run`). Der Client bezieht die Antwort aus EINER Stelle für alle
  Figuren (Browser-Szene `walk.ts` (E3 gelöscht) `moveClip`/`idleClip`). Bestandswelten
  stellt eine einmalige Boot-Migration um
  (`app/core/terrain_movement_migration.py`): Wasser mit Clip → `swim`, ein
  abweichender Clip wird Welt-Override der Pose `swimming`/`treading_water`.
- **`move_sink_m` / `idle_sink_m` — wie tief man IN einem Boden steht**
  (2026-08-13, Befund 13). ZWEI whitelistete `meta`-Schlüssel, je eine Zahl in
  Metern (geklemmt 0…1,5, zwei Dezimalen, 0/leer/auf 0 gerundet = Schlüssel
  weg). Die Boden-Normierung setzt den TIEFSTEN Körperpunkt eines Boden-Clips
  auf die Oberfläche — beim Schwimmer ist das ein angewinkeltes Knie, der
  Körper liegt also auf dem Wasser statt darin. Die Absenkung gehört dem BODEN,
  nicht dem Clip: derselbe Zug liegt im See tiefer als in der Furche.

  **Warum zwei Zahlen:** die POSEN hängen verschieden. Der bewegte Schwimmer
  liegt waagerecht, sein tiefster Punkt ist ein Knie handbreit unter dem
  Körper; der Wassertreter steht senkrecht, sein tiefster Punkt ist ein Fuß
  eine ganze Körperlänge tiefer. Auf dieselbe Oberfläche normiert ergibt EINE
  Absenkung für eine der beiden Posen das falsche Bild — Schwimmer abgetaucht
  oder Treter auf dem See stehend. Es gibt bewusst keinen dritten
  Mittelwert-Schlüssel: der Renderer weiß, welcher der beiden Clips läuft.

  Vertrag für die Renderer, in dieser Reihenfolge:
  1. **Wahl nach Zustand:** bewegt sich die Figur → `move_sink_m`; wartet sie →
     `idle_sink_m`, **aber nur, wenn der Boden eine Ruhe-Pose vorgibt**
     (`swim`/`crawl`). Sonst behält die Figur ihren EIGENEN Steh-Clip, und der
     bringt seine eigene Bezugshöhe mit (`sleep` ist auf einem Bett animiert) —
     den zu versenken hieße, den Schläfer durch die Matratze zu schieben. Beide
     Tiefen wirken nur bei `movement: swim`; der Client liest sie bei jeder
     anderen Art als 0.
  2. **Reichweite:** dieselbe wie bei `movement` (§ A1.5 — Wildnis und
     offene Orte ja, Gebäude und Innenräume nein). In einer gefliesten Halle
     im See sinkt niemand ein.
  3. **Verrechnung:** `Absenkung = Clip-Offset × Figurenskalierung + Tiefe`,
     die Tiefe in Weltmetern und NICHT mit der Figur skaliert (ein halber Meter
     Wasser ist für Kind und Riese ein halber Meter); Rückstellung auf exakt
     den Bind-Anker, sobald der Boden-Zustand endet.

  Saat: `water` trägt `move_sink_m` 0,35 und `idle_sink_m` 1,3.

  ```
  types: [ …, {kind: "water", …, "meta": {"movement": "swim",
                                          "move_sink_m": 0.35,
                                          "idle_sink_m": 1.3}} ]
  ```
- **`swim_from_m` — AB WELCHER WASSERTIEFE die Schlüssel oben überhaupt
  gelten** (W4c, 2026-08-23). Ein whitelisteter `meta`-Schlüssel, eine Zahl in
  Metern (geklemmt 0…10, zwei Dezimalen; **0 IST EIN WERT** — „ab der Kante
  schwimmen", das Verhalten jeder Wasser-Art vor dieser Runde — nur Junk lässt
  den Schlüssel weg, fehlender Schlüssel = 1,0 m). Schwimmen war bis dahin eine
  Eigenschaft der ART: ein Schwimm-Boden wurde auf JEDEM Pixel einer
  Wasserfläche, knöcheltief auf der Uferrampe eingeschlossen.

  Vertrag für die Renderer, eine Zeile: `Tiefe = Wasserspiegel − Boden` an der
  Figur (beides liegt vor — lokales Niveau aus `meta.water_profile`, Höhe aus
  der Höhen-Pyramide).
  - `Tiefe ≥ swim_from_m` → SCHWIMMEN: `movement` und die beiden
    Absenkungen wie oben, der Körper hängt unter dem SPIEGEL.
  - `Tiefe < swim_from_m` → WATEN: `walk_run` — eigener
    Geh-/Lauf- bzw. Steh-Clip, Absenkung 0, und der SPIEGEL gilt für die
    Figur nicht (sie steht auf dem Bett). Die Felder werden GEMEINSAM
    abgeschaltet: bliebe das Niveau stehen, hübe `max(Boden, Spiegel)` den
    Watenden auf die Wasseroberfläche.

  Passierbarkeit und Tempo bleiben Sache der ART: `speed_factor` gilt für die
  ganze Fläche, Waten ist ebenfalls langsam. Der Server trägt die Zahl nur
  (Katalog-Sanitizer), gerechnet wird sie im Client
  (Browser-Szene `walk.wadeGate` (E3 gelöscht)). Saat: `river` trägt 1,0 neben Tiefe
  1,2 m und Uferrampe 1,0 m; `water`/`deep_water` nennen keinen Schlüssel und
  bekommen damit dieselbe 1,0.

  ```
  types: [ …, {kind: "river", …, "meta": {"water": true,
                                          "water_depth_m": 1.2,
                                          "shore_ramp_m": 1.0,
                                          "movement": "swim",
                                          "move_sink_m": 0.35,
                                          "idle_sink_m": 1.3,
                                          "swim_from_m": 1.0}} ]
  ```
- **`sway_m` — wie weit das WEHT, was auf einem Boden wächst** (2026-08-14).
  Ein whitelisteter `meta`-Schlüssel, eine Zahl in Metern (geklemmt 0,01…0,5,
  zwei Dezimalen, 0/leer/Junk = Schlüssel weg) = maximale seitliche Auslenkung
  der SPITZE. Vertrag für die Renderer: die Zahl hängt an der ART der Fläche,
  also wehen ALLE Streu-Einträge einer solchen Fläche — Büschel wie
  Modell-Props —, die Flächen-FÜLLUNG dagegen nie (dort animiert allein die
  Wasser-Klasse). Die Auslenkung wächst QUADRATISCH mit der Höhe über dem
  Boden (Fuß steht, Spitze trägt die volle Zahl), jede Instanz bekommt aus
  ihrer Weltlage eine eigene Phase, und Frequenz wie Windrichtung stehen fest
  im Renderer — es gibt dafür keine weiteren Katalog-Schlüssel. **Die Zahl gilt
  je Instanz, nicht je Geometrie** (2026-08-15): wo eine Instanz eigens
  skaliert wird (der Unterwuchs skaliert jedes Büschel auf seine Höhe), teilt
  der Renderer die Amplitude durch diese Skalierung — eine 0,7-m- und eine
  0,4-m-Instanz derselben Geometrie lenken die Spitze beide um genau `sway_m`
  aus. Saat: `grass`
  0,06 und `forest` 0,04; eine Welt-Zeile ersetzt den geteilten Eintrag ganz,
  also fehlt der Schlüssel dort, bis er im Typen-Dialog gesetzt wird.
  **Wie stark ein EINZELNES Prop davon mitmacht, sagt das Prop** (2026-08-14):
  jeder Bibliotheks-Eintrag trägt einen `sway_factor` 0..1 (Default 1, im
  Props-Reiter gesetzt), den `GET /play/terrain` wie `prop_height_m` an den
  Streu-Eintrag hängt — und nur dann, wenn er vom Default abweicht, so dass ein
  fehlendes Feld überall „weht ganz" heißt. Die wirksame Auslenkung ist das
  Produkt `sway_m(Art) × sway_factor(Eintrag)`; ein Findling mit Faktor 0 steht
  still in derselben Wiese, deren Farne voll wehen. Die Art beantwortet „wie
  stark weht es hier", das Prop „wie sehr bewege ich mich darin" — es gibt
  dafür weiterhin keinen Katalog-Schlüssel und keinen Override pro
  Streu-Eintrag. **Die Stillstands-Schwelle liegt bei 0,005 m:** das Produkt
  wird auf zwei Dezimalen gerundet, und der Renderer weist alles unter
  `SWAY_MIN_M` (0,01) ab — ein Produkt unter 0,005 ist damit exakt 0, das Prop
  steht still und bekommt kein eigenes Material. Auf `grass` (0,06) steht
  folglich jeder Faktor bis 0,08 still, auf einer 0,01-Fläche jeder unter 0,5.
  Gewollt: ein Wackeln, das der Shader ohnehin verwirft, soll keinen
  Material-Klon je Fläche kosten.

  ```
  types: [ …, {kind: "grass", …, "meta": {"sway_m": 0.06}} ]
  # so ausgeliefert (nicht so gespeichert — das Feld hängt am Prop):
  areas: [ …, {"meta": {"scatter": [{…, "model": "/assets/props/rock/model",
                                     "sway_factor": 0.0}]}} ]
  ```

  **Wie tief ein Prop im Boden steht, sagt ebenfalls das Prop** (2026-08-20):
  `ground_offset_m` (± Meter, Zentimeter-Schritte, Grenze ±5) hängt genau wie
  `sway_factor` am Bibliotheks-Eintrag und reist nur mit, wenn er nicht 0 ist.
  Jede Instanz wird bei `heightAt(x, z) + ground_offset_m` gesetzt — dieselbe
  Zahl, mit der dasselbe Prop in jedem Raum und an jedem Welt-Punkt steht.
  Ausführlich im Nachtrag 2026-08-20 (§ B2/§ A9/§ A9a) am Ende dieses Dokuments.
- **`undergrowth` — wie viel auf einem Boden VON SELBST wächst** (2026-08-15,
  Erzeugung umgebaut 2026-08-16). Ein whitelisteter `meta`-Schlüssel, eine
  Zahl 0…1 (zwei Dezimalen, 0/leer/Junk = Schlüssel weg) = Anteil der vollen
  Unterwuchs-Dichte des Clients. Der Server liefert NUR diese Zahl; Position,
  Höhe, Distanzen und Geometrie gehören dem Renderer, es gibt dafür keine
  weiteren Katalog-Schlüssel und kein Authoring pro Fläche.

  **Vertrag für die Renderer — KAMERA-LOKAL, nicht pro Fläche.** Der Unterwuchs
  wird NICHT mehr über die ganze gemalte Form vorgebaut, sondern pro ZELLE
  eines ursprungsverankerten 64-m-Rasters im Umkreis von 128 m um denselben
  Anker, den die feinen Höhen-Kacheln nutzen (§ A16.5: der Avatar, solange der
  Spieler ihn steuert, sonst das Kamera-Bodenziel). Basis-Dichte **0,80
  Instanzen/m² × Wert** (0,40 bis zur Sicht-Abnahme 2026-08-16, 0,15 vor dem
  Umbau), Deckel **8000 je Zelle** — ein Schutz gegen handgeschriebenen Unsinn,
  den die auf 1 geklemmte Katalog-Zahl nie erreicht (volle Dichte will 3277 je
  Zelle). Der alte Flächen-Deckel von 20 000 ist ersatzlos weg: er war auf
  einem Quadratkilometer nicht Schutz, sondern die Dichte (0,02/m², sichtbar
  leerer Wald). Damit ist ein 10-km²-Wald lokal exakt so dicht wie eine kleine
  Wiese, und die Kosten sind konstant (~21 Zellen à ~1966 Büschel bei
  forest 0,6).

  Die Verdopplung von 0,40 auf 0,80 ist die Antwort auf den Abnahme-Befund
  „vereinzelte Grasbüschel“: bei 0,40 steht bei vollem Wert alle 1,6 m ein
  Büschel, bei 0,80 alle 1,1 m — und weil ein Büschel 1,25 × seiner Höhe breit
  gezeichnet wird (~0,69 m bei der Referenzhöhe 0,55 m), berühren sich die
  Silhouetten und die Schicht liest sich als geschlossene Grasdecke. Beides
  gehört dem Renderer; der Server liefert weiterhin nur die 0…1.

  **Positionen** kommen aus demselben seed-stabilen Sampler wie die autorierte
  Streu, aber unter EIGENEM Seed **pro (Fläche, Zelle)**:
  `terrain:undergrowth:<area_id>:<cx>,<cz>`. Der Namensraum hält die Schicht
  aus dem Strom der autorierten Props (`terrain:scatter:…`), damit sich
  vorhandene Props nicht verschieben; die Zellkoordinate hält Nachbarzellen
  auseinander — ohne sie stünde dasselbe Büschel-Muster alle 64 m gestanzt in
  der Welt. Eine Zelle sampelt über die Flächen, die sie schneiden, in der
  Terrain-Reihenfolge (last-hit-wins wie `terrain_query`); Fußabdrücke und
  überdeckende Flächen respektiert sie wie normale Streu.

  **Eine Regel gilt NUR für Zellen, nicht für Formen:** die Zelle ist ihre
  eigene Bounding-Box, also wird nie ein Kandidat verworfen, weil er den Ring
  verfehlt — der Sampler läuft mit `triesPerPoint: 1`, damit die
  verbleibenden Ablehnungen (Fußabdruck, darüberliegende Fläche) SUBTRAHIEREN
  statt nachgewürfelt zu werden. Beim Sampeln einer FORM ist das Nachwürfeln
  richtig (ein Ring füllt seine Box nur teilweise); bei einer Zelle würde es
  eine ganze Zellfüllung in die sichtbare Hälfte quetschen, also doppelte
  Dichte an jeder Hauswand.

  Die Schicht weht mit dem `sway_m` der Art (ohne `sway_factor` — sie ist kein
  Prop) und nimmt am Verdeckungs-Korridor teil; ihr LOD und ihr Aussehen
  stehen seit Terrain-Look Stufe 4a unter `undergrowth_style` (unten).
  Saat: `forest` 0,6, `grass` 0,3 und `rock` 0,3; eine Welt-Zeile
  ersetzt den geteilten Eintrag ganz, der Schlüssel fehlt dort also, bis er im
  Typen-Dialog gesetzt wird.

  ```
  types: [ …, {kind: "forest", …, "meta": {"sway_m": 0.04,
                                           "undergrowth": 0.6,
                                           "undergrowth_style": "forest"}} ]
  ```

- **`undergrowth_style` — WAS dort von selbst wächst** (Terrain-Look Stufe 4a,
  2026-12-18). Zweiter whitelisteter `meta`-Schlüssel neben `undergrowth`, ein
  Wort aus der GESCHLOSSENEN Menge `grass` · `meadow` · `forest` · `scrub` ·
  `rocky` · `reeds` (`terrain_types.UNDERGROWTH_STYLES`). Der Sanitizer trimmt
  und senkt ab; Junk, ein unbekanntes Wort und der Default `grass` selbst
  lassen KEINEN Schlüssel zurück — „kein Schlüssel“ ist die eine Schreibweise
  des Defaults. Ohne `undergrowth` > 0 wächst auch mit Stil nichts. Bearbeitet
  im Typen-Formular von Game-Admin (Vegetation → „Undergrowth style“) und in
  World Dev über `add_terrain_type{…, undergrowth?, undergrowth_style?}`.
  Saat: `forest` → `forest`, `rock` → `rocky` (mit `undergrowth` 0,3),
  `grass` behält den Default.

  **Vertrag für die Renderer.** Die Positionen bleiben die des Samplers oben
  (Seed, Dichte, Zellen, Gates unverändert; `shared/test-vectors/undergrowth.json`
  prüft sie weiter) — das sind die ELTERN-Punkte. Alles Weitere leitet der
  Client deterministisch aus dem ab, was der Sampler liefert (x, z, yaw), mit
  EIGENEN Hashes, ohne den Sampler zu ändern:

  - **Element je Elternpunkt**: gewichtete Wahl über die Mischung des Stils mit
    einem Positions-Hash (`UndergrowthStyles.ElementHash`, Zentimeter-Gitter
    der float32-Position, andere Konstanten als der Helligkeits-Hash).
    Mischungen: grass = Gras .90 / hohes Gras .10; meadow = Gras .55 / hohes
    Gras .20 / Blume .25; forest = Farn .32 / Laubstreu .30 / Gras .26 /
    Pilz .06 / Stein .06; scrub = trockenes Gras .55 / Busch .22 / Gras .10 /
    Kiesel .13; rocky = Kiesel .45 / Stein .30 / Gras .25; reeds = Schilf .50 /
    Segge .35 / Gras .15.
  - **Dichter nahe der Kamera**: in Zellen innerhalb 40 m des Ankers bringt
    jeder Elternpunkt 2–6 Klumpen-Kinder (grass/meadow 6, scrub/rocky/reeds 3,
    forest 2) aus der Füll-Mischung des Stils, 0,27…0,9 m um den Elternpunkt,
    mit denselben Gates wie die Eltern (Ring, darüberliegende Flächen,
    Fußabdrücke, Top-Layer-Maske, Hangregel); sichtbar bis 17 m.
  - **Elemente** (Höhe m · Ausblenden → Cull m): Gras 0,26–0,46 · 28→55; hohes
    Gras 0,60–0,95 · 38→70; Blume 0,24–0,44 · 40→70; Farn 0,40–0,75 · 50→85;
    Laubstreu (flach, Ø 0,55–1,0, 2,5 cm über dem Boden, an den Hang geschert)
    · 30→55; Pilz 0,06–0,14 · 12→24; trockenes Gras 0,30–0,52 · 28→55;
    Busch 0,5–1,0 · 48→80; Kiesel 0,06–0,16 · 22→40; Stein 0,18–0,45 · 50→85;
    Schilf 1,1–1,8 · 55→90; Segge 0,50–0,85 · 38→70. Kiesel und Steine sind
    beleuchtete Körper ohne Wind, sinken 30 % ihrer Höhe ein und bleiben auch
    am Steilhang (die Hangregel dünnt nur Pflanzen aus).
  - **Farbregel**: Grundfarbe = Mittelwert der Oberflächen-Textur der Art
    (linear; ohne Textur die Art-Farbe) × die Helligkeitsflecken des Bodens an
    der Instanz (Stufe-3-Makro × Natural-Ground-Tönung), dann um den Anteil des
    Elements zu dessen Eigenfarbe verschoben, ±12 % Helligkeit und ±7 %
    Warm/Kalt je Instanz; Wurzel dunkel → Spitze hell ist in die Textur gemalt.
    Blüten, Samenstände, Rohrkolben, Pilzhüte und Blätter nehmen eine
    Akzentfarbe aus einer kleinen Palette je Element.
  - **Ausblenden statt Poppen**: der Shader schrumpft jede Instanz um ihren Fuß
    mit `1 − smoothstep(start, cull, d)`, `start = fade + h·0,5·(cull − fade)`
    (h je Instanz); die CPU wirft Instanzen erst jenseits von Cull + 10 m weg.
    Die alte Hash-Ausdünnung 30→60 m ist weg.
  - Der Unterwuchs wirft keine Schatten; das Empfangen folgt dem Grafik-Schalter
    „Vegetation shadows“; die Bench-Variante `no-undergrowth` schaltet die
    ganze Schicht ab.
  - **Fernbild** (Terrain-Look Stufe 5, 2026-12-18, nur Client): wo die
    Instanzen ausblenden, übernimmt der Boden-Shader ein prozedurales Muster je
    Stil (grass Büschel-Flecken; meadow dazu Blütensprenkel in der Palette der
    Blume; forest dunklere Streu- und grünere Flecken; scrub dunkelgrüne
    Busch-Klumpen mit Kontaktschatten; rocky graue Kieselsprenkel; reeds Streifen
    mit gelberen/grüneren Flecken). Es moduliert die Albedo der Art (keine feste
    Farbe), Stärke √`undergrowth` (0 = kein Muster), eingeblendet über genau den
    Bereich, in dem die Instanzen schwinden: eine Tabelle der mittleren
    Instanz-Abdeckung je Stil (4-m-Schritte bis 92 m), gerechnet aus der
    Elementtabelle oben samt Jitter (`Core/Ground/FarUndergrowth.cs`, die eine
    Quelle; der Shader druckt sie). Weltverankert, ohne Zeit, stetig über
    Kacheln und Art-Übergänge (dieselben Gewichte wie die Albedo), Merkmalsgröße
    wächst mit der Pixelgröße (zwei Oktaven überblendet), nicht auf Hang-Fels,
    nicht unter Wasser. Teil von „Ground detail“; Bench-Variante
    `no-far-undergrowth`. Kein Payload-Feld.

## A9a. Welt-Props — einzeln gesetzte Props auf der Weltebene (E2.2)

Since v17, each world-props item may carry the same composed `light` block as a prop spec (§ C3), resolved only for its server-selected shown variant and yaw (`height_m` from the object's base, § C3); `sig` changes after light edits. There is one optional `light` per spec; `variants` and every `model_variants` tier map remain URL-only.

Beschlossen 2026-08-19, Programm „Prop-Welt statt Dioramen", Etappe 2 Nr. 2.
Die gemalte Fläche (§ A9, `meta.scatter`) sagt, wie DICHT ein Boden etwas
wachsen lässt — eine Statistik. Eine Statistik kann nicht sagen „DIESER
Findling, HIER, so gedreht". Genau das ist ein **Welt-Prop**: ein Prop aus
der Bibliothek, von Hand an EINEN Punkt in Weltmetern gesetzt, außerhalb
jeder Location.

**Speicher:** eigene Tabelle `world_props` in `world.db`
(`app/models/world_props.py`), CRUD unter `/world/world-props`
(GET/POST/PUT/DELETE, die Formgleiche der Terrain-Flächen nebenan).
Autoriert werden genau sechs Größen: `prop_id`, `x`, `z` (Weltmeter),
`yaw_deg`, `offset_y` und ein optionaler `variant`-Index.

**Deko, sonst nichts (v1, Beschluss E2.1).** Ein Welt-Prop blockiert
NICHTS: er steht in keinem Nav-Grid, er schiebt keine Figur beiseite, er
gehört zu keiner Location. Was umlaufen werden muss, ist ein
Location-Fußabdruck oder eine gemalte Fläche — kein Prop.

**Nie gefoggt.** Der Block wird ungefiltert ausgeliefert, und das ist die
Entscheidung, nicht ein Versehen: reine Deko verrät keine Ortskenntnis,
und ein Schleier, der Möbel wegnimmt, ließe die Wildnis beim Entdecken ihr
Mobiliar wechseln.

**Weiche Obergrenze 500 je Welt.** Ein CREATE darüber wird mit 400
abgelehnt (`at most 500 world props per world`); ein UPDATE nie — eine
volle Welt muss ihre Props noch verschieben dürfen. Ab **200** warnt der
Karten-Editor im Zähler-Chip. Die Grenze ist ein Zeichenbudget, kein
Speicherproblem: heute ist jede Platzierung ein eigener Draw-Call in beiden
Renderern (Instancing des Rests ist vertagt).

### Payload — Wurzelfeld `world_props` in `GET /play/worldmap` (§ A1.3)

Zwei neue Wurzelfelder, immer vorhanden:

| Wurzelfeld | Typ | Bedeutung |
|---|---|---|
| `world_props` | `[{…}, …]` | Die gesetzten Props, in Autorenreihenfolge. **Leere Liste = keine.** Nie gefoggt |
| `world_props_sig` | `str` (10) | Signatur über den FERTIGEN Block — dieselbe Aufgabe wie `terrain_sig`: bewegt sie sich, baut der Client seine Meshes neu, sonst nie. Gehasht über die ausgelieferten Zeilen, nicht über die Tabelle, denn die Zeilen tragen die abgeleitete Hälfte mit (ein im Hintergrund erzeugtes `low`-Mesh ändert keine DB-Zeile und muss trotzdem ankommen) |

Eine Zeile:

```
{ id: "wp_1a2b3c4d",           # Platzierungs-ID, stabil; SEED der Varianten-Formel
  prop_id: "bench-ab12cd",     # Bibliotheks-Prop
  name: "Park bench",          # Anzeigetext aus der Bibliothek (Editor/Debug)
  x: 12.5, z: -40.0,           # WELTMETER
  yaw_deg: 45.0,               # Grad, Drehsinn dieses Vertrags (§ A1.1/§ B2)
  offset_y: 0.0,               # Anhebung ÜBER dem Boden, Meter (±50)
  max_m: 1.8,                  # größte ECHTE Kante der GEZEIGTEN Variante, Meter
  measure: "xyz",              # das EINE Maßstabsgesetz von place() (§ B2)
  fix_euler: {x:0, y:90, z:0}, # Orientierungs-Fix des Props, Grad
  variants: {full: "…", low: "…"},   # Stufen-Karte der PRIMÄREN Variante
  model_variants: [ {…}, {…} ],      # NUR wenn das Prop mehr als eine hat
  variant: 1 }                       # dito — der aufgelöste Index
```

- **Maßstab ist `max_m` + `measure: "xyz"`, nicht `height_m`.** Ein
  Welt-Prop läuft durch dieselbe `place()`-Routine wie ein Szenen-Prop
  (§ B2), also gilt dasselbe Gesetz: größte reale Kante geteilt durch
  größte gemessene Kante, EIN Faktor auf alle drei Achsen. Eine Bank vor
  dem Haus ist damit so groß wie dieselbe Bank im Haus. Die Autorengröße
  der GLB gilt nie — die Normalisierung hat den Maßstab zerstört. (Die
  Streu nebenan skaliert auf eine ZIELHÖHE, weil dort niemand ein einzelnes
  Objekt meint, sondern „kniehoch" oder „baumhoch".)
- **`max_m` und `fix_euler` sind ABGELEITET, nie gespeichert** — genau wie
  die Zusatzfelder der Streu-Einträge (§ A9): eine im Props-Tab korrigierte
  Größe oder ein nachgezogener Fix wirkt beim nächsten Poll. `max_m` gehört
  seit dem Nachtrag 2026-08-24 zur **gezeigten Variante**, nicht zum Prop:
  trägt die Variante hinter `variant` eigene Maße, sind es deren Maße —
  dieselbe Liste, derselbe Index, also kann eine Zeile nie auf ein Mesh
  skaliert werden, das sie gar nicht zeichnet.
- **Der Boden kommt vom Client.** Der Server schickt `offset_y`, der
  Renderer setzt `bottom_y = Bodenhöhe(x, z) + offset_y` mit **seinem**
  Höhen-Sampler (`heightAt`, § A16.5) — derselbe, mit dem die Streu steht.
  Nur so bleibt ein Prop auf dem Relief kleben, das der Client wirklich
  zeichnet, statt auf einem, das der Server einmal gerastert hat.
- **Zeilen ohne Mesh fallen weg.** Ein Prop, das gelöscht wurde oder keine
  aktive Variante mit Mesh hat, erzeugt keine Payload-Zeile — eine Zeile
  ohne Modell wäre ein Loch in jeder Renderer-Schleife. Sichtbar wird so
  eine Platzierung im Karten-Editor (`GET /world/world-props` liefert
  `missing: true`); und das Löschen eines Props räumt seine Platzierungen
  gleich mit weg (`DELETE /world/props/{id}` → `world_props_removed`).

### Welche Variante ein Welt-Prop zeigt

Dieselbe Arbeitsteilung wie überall (§ B2-Nachtrag): **der Server wählt,
der Renderer führt aus.** Zwei Fälle, eine Formel:

```
variant = autorierter Index                              (wenn gesetzt)
        = int(md5(placement_id).hexdigest()[:8], 16) mod n   (sonst)
```

`n` = Anzahl der AKTIVEN Varianten MIT Mesh, also `len(model_variants)`.
Implementierung: `app/models/world_props.variant_index`. Der Index wird
**modulo** gerechnet, nie geklemmt — die Variantenzahl bewegt sich, wenn
ein Admin ein Mesh ergänzt oder löscht, und eine Platzierung darf davon
nicht verschwinden.

Warum die Platzierungs-ID der Seed ist: sie ist die einzige stabile Zahl,
die eine EINZELNE Platzierung hat (eine Streu-Kopie hat Flächen-Seed plus
Instanz-Nummer, eine handgesetzte hat weder noch). Gezogen wird aus dem
MD5 der ID und nicht aus Pythons `hash()`, das pro Prozess gesalzen ist —
sonst zeigte derselbe Findling nach jedem Neustart ein anderes Mesh.

**Handrechnung zur Nachprüfung (§ B5a), 3 aktive Varianten:**

| `placement_id` | `md5[:8]` | als Zahl | `mod 3` |
|---|---|---|---|
| `wp_00000001` | `9b65e854` | 2607147092 | **2** |
| `wp_1a2b3c4d` | `e3f1ba37` | 3824269879 | **1** |
| `wp_deadbeef` | `f33a24d6` | 4080674006 | **2** |
| `wp_c0ffee01` | `ee5538df` | 3998562527 | **2** |

Bei 2 Varianten: 0, 1, 0, 1. Bei 4: 0, 3, 2, 3.

**Auflösung im Renderer:** unverändert `pickModelVariant(spec, tier)` aus
`@anima/scene-render` — die Zeile trägt genau die Felder, die diese
Routine liest.

### Wo Welt-Props NICHT auftauchen

- **Spieler-Karte und Minimap: gar nicht.** Deko ist v1 rein 3D. Eine
  2D-Karte, die jede Bank einzeichnet, ist keine Karte mehr; ob und wie
  ein Landmarken-Prop dort ein Symbol bekommt, ist eine eigene
  Entscheidung.
- **Nav-Grid, Perzeption, Prompts: gar nicht.** Ein Welt-Prop ist für die
  Simulation nicht vorhanden.

## A9b. Prop-Boxen — die Streu wächst nicht durch eine Bank

**Befund des Nutzers:** die Streu (§ A9) stand mitten in einzeln gesetzten
Welt-Props (§ A9a). Der Sampler kannte bis dahin nur gesetzte **Locations**
(`ScatterFootprint`, Befund B18) — und ein Prop ist keine Location.

**Die Regel — es ist keine neue Regel.** Der Server liefert pro Platzierung
die **Grundfläche**, die sie belegt; beide Renderer machen daraus einen
Footprint wie jeden anderen und geben ihn dem geteilten Sampler
(`packages/scene-render/src/scatter.ts`) mit. Im Sampler ändert sich **nichts**
— nur die Quelle ist neu.

```
ausgeschlossen  <=>  footprintBlocks(box, x, z, clearM)
```

also exakt dieselbe Freihaltung, die auch eine Location bekommt: der Abstand
des Streu-Exemplars (`clearM`, halbe Eigenbreite) zählt mit, ein 8-m-Baum hängt
also auch nicht über die Bank.

### Payload — `prop_boxes`

Ein Block, EINE Quelle: `app/models/world_props.prop_boxes()`. Ausgeliefert an
beiden Stellen, an denen der jeweilige Verbraucher ohnehin liest:

| Route | Verbraucher |
|---|---|
| `GET /play/terrain` → `prop_boxes` | 3D-Client (Browser-Szene `ground.ts` (E3 gelöscht)) |
| `GET /world/world-props` → `prop_boxes` | Karten-Editor (`frontend/src/tabs/map/MapTab.tsx`) |

| Feld | Typ | Bedeutung |
|---|---|---|
| `id` | `str` | die Platzierungs-ID (§ A9a) |
| `x`, `z` | `float` | Anker in Welt-Metern — dieselben Zahlen wie in `world_props` |
| `yaw_deg` | `float` | Drehung der Platzierung, 0…360 |
| `half_w` | `float` | halbe REALE Breite (lokales x) **plus Rand** |
| `half_d` | `float` | halbe REALE Tiefe (lokales z) **plus Rand** |

Die realen Maße sind die der **gezeigten Variante** (Nachtrag 2026-08-24) —
aufgelöst über dieselbe Formel wie die Payload-Zeile (`variant` der
Platzierung, sonst `variant_index(id, n)`), damit die freigehaltene Fläche die
Fläche des Meshes ist, das dort wirklich steht. Ein Prop mit Datensatz, aber
ohne jedes Mesh, behält seine Box in den Maßen der primären Variante.

Der Rand ist `world_props.PROP_BOX_MARGIN_M` = **0,25 m**, auf beide
Halbachsen addiert — eine Handbreit blanker Boden um das Objekt. Bewusst EINE
Zahl für alle Props: ein Rand pro Prop wäre ein zweiter Größenregler neben den
echten Maßen, nirgends autoriert.

**Gedreht, nicht achsenparallel.** `ScatterFootprint` ist ein Polygon, und
`propBoxFootprint()` (im geteilten Paket) rechnet die vier Ecken über die EINE
§-A1.1-Abbildung aus — über die lokalen Ecken (−hw,−hd), (+hw,−hd), (+hw,+hd),
(−hw,+hd):

```
x = cx + lx·cos(yaw) + lz·sin(yaw)
z = cz − lx·sin(yaw) + lz·cos(yaw)
```

Eine achsenparallele Box um ein um 30° gedrehtes Prop wäre an zwei Ecken zu
groß (kahler Fleck) und an zwei Ecken zu klein (Baum in der Bank) — beides auf
der Karte sichtbar. Handrechnung dazu in
`native/tests/Derivations/scatter_math.md` Abschnitt (P), inkl. rotem
Gegenversuch (Mutant mit cos 1 / sin 0).

**Was KEINE Box bekommt:**

- eine Platzierung, deren Prop-Datensatz weg ist — sie hat keine Größe und
  rendert ohnehin nichts;
- eine Platzierung **innerhalb der Boundary einer gesetzten Location**: dieses
  Outline schließt die Streu bereits über seine ganze Fläche aus
  (`boundary_contains`), die Box wäre dieselbe Antwort ein zweites Mal in jedem
  Payload jeder Welt. Redundant, nicht falsch — der Sampler liefert mit Box
  dasselbe Ergebnis (Smoke (P5)).

Eine Platzierung, deren Prop nur **noch kein Mesh** hat, bekommt ihre Box
dagegen sehr wohl: der Autor hat sie gesetzt, der Boden ist vergeben.

**Streu-Kopien sind nie in diesem Block.** „Gesetzt" heißt von Hand gesetzt.
Die Instanzen jeder Fläche — der eigenen wie jeder anderen — werden um diese
Boxen herum gesampelt; eine Streu-Kopie dünnt umgekehrt nichts aus.

**Signatur:** `terrain_sig` hasht die Boxen mit (dieselbe Doktrin wie bei der
Streu-Anreicherung, § A9). Eine um einen Meter versetzte Bank bewegt also die
Signatur, der Client holt `/play/terrain` neu und sampelt den Wald um sie herum
neu. Der Karten-Editor braucht das nicht: er lädt `/world/world-props` nach
jedem Prop-Schreibvorgang ohnehin neu.

**Prüfungen (§ B5a):** `native/tests/Derivations/scatter_math.md` (P1)–(P6),
`scripts/smoke_world_props.py` [9].

## A10. Camera & controls

Browser and native share one controller design: FOV 45°, near 0.2, far 800;
`MIN_DIST` 0.8 m, maximum distance 150 m. Pitch follows
`lerp(18°, 62°, sqrt(norm(dist)))` plus a free ±35° offset (total 8..85°),
with exponential easing at about 8/s. Avatar mode follows the figure instead
of a ground target and uses a near pitch of 8°.

| Input | Overview | Avatar mode |
| --- | --- | --- |
| Left / middle / right drag | Orbit / tilt (0.005 rad and 0.25° per px) | Same orbit / tilt |
| WASD / arrows | Move the camera target relative to view yaw | Walk the avatar relative to view yaw |
| Shift + WASD / arrows | — | Run (`NpcWalk.RunSpeed` = 3.5 m/s; the walk `WALK_SPEED` is 1.5 m/s) where the ground allows running; Shift alone and click orders walk |
| Q / E | Turn by ±45° | Turn by ±45° |
| Wheel / + / − | Zoom; wheel-in pulls towards the cursor (`dist *= exp(ΔY * 0.0012)`) | Zoom around the avatar |
| Left release within 4 px | Pick figure → prop/place action → stair/lift → location info → clear selection | Same pick chain; ground clicks never walk |

Mouse dragging never pans the ground. Object actions retain approach walks to
stairs, lifts, props and seats. Pressing movement keys again cancels a bridge
opened out of the walking clip and resumes walking in the same frame, without
opening a start-walk bridge. Bridges out of other poses (chairs, beds, sitting
down) keep their existing holds. NPC and traveller transitions are unchanged.

Room preview starts at distance 22, pitch offset +28°, targeting the tile centre.

## A11. Reise-Payload — server-autoritative Bewegung als Meter-Polyline

> **Furniture approaches are orders, not journeys** (§ A11b, plan E3): a
> prop-action run walks on its published order and never as `travel`; the row
> fields `local_approach` and `prop_action_entry` are gone. `travel` below
> carries the remaining journeys (location trips, free points, party trips).

> **The row block is display state (plan E6 Task 6).** How a traveller moves —
> route, paces, times, floor — is the figure's travel order (§ A11b), which every
> journey publishes through `start_journey`. The row's `travel` keeps only
> `target_id`, `journey_id`, `eta_game`, `eta_hhmm`, `eta_label`, `starts_in_s`
> and `gait`; the motion fields `waypoints`, `progress_m`, `total_m`, `floor_y`,
> `speed_m_s_real`, `pace_m_s_real` and `paces_m_s_real` are gone without
> replacement. Where the semantics below speak of the route and the walked
> distance, they describe the server's journey the order is made from.

Ein Charakter wechselt die Location nicht schlagartig, sondern **läuft eine
Polylinie in Welt-Metern ab**. `GET /play/worldmap` liefert dafür pro
Charakter das Feld **`travel`** — `null`, solange keine Reise läuft.

> **Die Zellen-Ära ist vorbei.** `path` (Location-Kette), `seg`, `frac`,
> `progress_cells` und `cell_seconds_real` sind **ersatzlos gestrichen**;
> die Welt-Einstellung heißt `game.travel_speed_m_s` (Meter pro ECHTER Sekunde,
> Default 1,4, geklemmt auf 0,1…20), nicht mehr `travel_seconds_per_cell`.
> Ein Client, der noch gegen die alten Felder baut, sieht ab E3 nur
> `undefined`.

> **Bewegung läuft in ECHTZEIT (seit 2026-11-05, Nutzerentscheidung,
> `plan-bewegung-echtzeit.md`).** Bis dahin rechnete eine Reise in
> SPIEL-Sekunden, und `*_m_s_real` war „Meter pro Spielsekunde × Zeitfaktor“ —
> bei Faktor 2 lief jede Figur doppelt so schnell. Jetzt läuft jede Reise (auch
> Party-Folger, Annäherungen an Möbel und Prop-Eintrittsclips) auf der
> **Bewegungsuhr** `timeutils.motion_time()`: echte Sekunden, die die Welt
> UNGEFROREN gelaufen ist. Der Zeitfaktor und ein Zeitsprung (`set_game_time`)
> berühren sie nicht, der Welt-Freeze hält sie an. Die Reise speichert
> `started_at_s` (Bewegungsuhr-Sekunden) statt `started_at_game`; `t_cum` und
> `speed_m_s` sind echte Sekunden bzw. Meter pro echter Sekunde. Die
> FELDNAMEN des Payloads bleiben, nur der Faktor ist aus allen Formeln
> verschwunden. Ältere, auf der Spieluhr gestartete Reisen werden beim Lesen
> verworfen (keine Migration, wie v1).

| Feld | Typ | Bedeutung |
|---|---|---|
| `target_id` | `str` | Ziel-Location (identisch mit `movement_target_id`) |
| `eta_game` | Kalenderzeit `\| null` | **projizierte** Ankunft auf der **Spieluhr** (`travel_engine.journey_eta`: exaktes Spiel-Jetzt + echte Restsekunden × eingestellter Zeitfaktor, auch während des Freeze der eingestellte; ändert sich der Faktor, wandert die angezeigte Ankunft, nicht die Figur), als **kanonischer Weltkalender-Stempel** `"Y0002-D109T14:00:00"` (Jahr 4-stellig, Tag im Jahr 3-stellig). Kein ISO-Datum, **keine Weltzeitzone** — die gibt es nicht mehr. Der Client PARST das Feld nicht: es ist der Vergleichs-/Sortierwert, die Anzeige kommt aus den beiden Feldern darunter. **Gefoggt `null`** für jeden außer dem Avatar (§ A12) |
| `eta_hhmm` | `str \| null` | Ankunftszeit als fertiges `"HH:MM"` — vom Server gerendert. **Gefoggt `null`** wie `eta_game` |
| `eta_label` | `str \| null` | Ankunft als vollständiges, lokalisiertes Kalender-Label (z. B. `"Summer, day 17 · 14:23 · Year 3"`; Sprache = die des Avatars). Für Reisen, die über Mitternacht laufen, ist das die einzige vollständige Angabe. **Gefoggt `null`** wie `eta_game` |
| `starts_in_s` | `float \| null` | **ECHTE** Sekunden, bis die Figur losläuft — `null`, sobald sie läuft. Eine Reise kann mit einem verzögerten `started_at_s` beginnen, weil die Figur erst aus ihrer Pose aufsteht (`travel_engine.departure_bridge`): solange spielt der Client den Übergangsclip aus `activity_animation` und bewegt **nichts** — `journey_state` klemmt die Position ohnehin auf den ersten Punkt. **Trägt der Ausstiegsclip einen Weg** (§ A8, Übergangsclips mit Weg), beginnt die Route (im Auftrag, § A11b) mit einem **zeitlosen Abschnitt Sitz → Aufstehpunkt**: Während `starts_in_s` steht die Figur am Sitz (erster Punkt), beim Start schon am Aufstehpunkt; den Weg dazwischen zeigt der Client mit dem Clip, nicht per Interpolation. `starts_in_s = started_at_s − jetzt` (Bewegungsuhr = echte Sekunden; eingefroren `null`). Der Server verzögert den Start um die **echte** Cliplänge, aufgerundet auf die Millisekunde (`travel_engine._departure_start`) — deshalb ist `starts_in_s` bei jedem Zeitfaktor gleich der Cliplänge, und die Route beginnt nie unter dem laufenden Clip. Eine **Annäherung an ein Möbel** (Prop-Aktion, `execution_kind` `prop_action`) startet zusätzlich frühestens **0,3 echte Sekunden** nach der Anfrage (`travel_engine._approach_start`: jetzt + max(Clip, 0,3 s)) — der anfragende Client pollt die Weltkarte direkt nach der Antwort und sieht sie so, bevor sie losläuft, statt einer schon laufenden Figur hinterherzulaufen. Hat die Sitzpose einer solchen Annäherung **keinen Ausstiegsclip mit Weg**, beginnt die Route ebenso mit einem zeitlosen Abschnitt Sitz → freier Stehpunkt — dem Punkt, den auch das einfache Aufstehen wählt (`room_stand.approach_departure`); ohne Clip springt die Figur dort beim Start aufrecht hin wie beim Aufstehen. **Wird NICHT ausgedünnt**: ein Abfahrts-Countdown verrät keine Route, und eine gefoggte Figur, die noch steht, darf nicht extrapoliert werden |
| `journey_id` | `str \| null` | Present only for the avatar, including in `show_all`; always `null` for foreign rows. Both journey starters persist UUID4 hex (32 characters); a supplied party claim is preserved. Pre-update journeys without an ID have `null`. |
| `gait` | `"walk" \| "run"` | The gait the SERVER decided when the journey started (`travel_engine.journey_gait`, stored on the journey as `gait` and baked like `speed_m_s`): **`"run"` when the journey's nominal `speed_m_s` ≥ `RUN_GAIT_RATIO` = 1.5 × the world's walking pace `game.travel_speed_m_s`**, else `"walk"` — a 2.5× `travel_speed` rule runs, a tired 0.7× walks. A furniture approach always walks; a journey stored without the field walks. The client plays the RUN pose's clip family on a `"run"` journey and the WALK pose's otherwise — the ground still decides first (swimming in water, crawling), and a state's `locomotion` override (character row) replaces the walk/run clip. **Not thinned**: it names no route and no goal, only what the figure's legs visibly do, and a fogged traveller animates by it as well. Always present. |

**Required root field `sync`**

`{"clock_age_ms": number, "build_ms": number}` contains nonnegative milliseconds
measured with `time.monotonic()`: clock read → end of the payload builder, and
route entry → completed payload respectively. The builder initially writes
`build_ms: 0.0`; `/play/worldmap` overwrites it, including for `show_all`.
There is no fallback for a missing `sync`.

The builder reads the motion clock once (`motion_time()`, exact float real
seconds) and the game clock once (`game_time_exact()`). The pending
departure and `starts_in_s` use the motion instant; the `eta_*` projection
starts from the exact game instant. Both game instants clamp at the game epoch.

**One baked timeline and the 2 cm rounding proof**

Before `segment_costs`, `_bake_route` removes route points less than
`MIN_WAYPOINT_GAP_M = 0.02` m from the last kept point. The goal always stays;
a too-close predecessor is removed instead, even the start. A collapsed
one-point route is already arrived. Costs are computed on these kept points,
so progress and segment paces share one timeline.

At least one axis differs by ≥ 2/√2 = 1.414 cm for points 2 cm apart. This
exceeds the 1 cm rounding grid, so two-decimal payload coordinates cannot
collapse such a pair. The seat → stand leg is prepended afterward and is
unchanged, even below 2 cm. Older journeys may also have tiny segments; clients
treat a transmitted zero-length segment as timeless.

**Abgang durch die Außentür des Startraums (plan E7, Entscheidung 6)**

Der Wegfinder (`nav_grid`) kennt keine Wände: er sperrt nur Location-Grenzen
und nimmt die des Startpunkts jedes Beins aus. Damit eine Reise nicht durch die
Wand ihres Startraums schneidet, beginnt `_bake_route` (Parameter
`start_room`; `start_journey` liest ihn über `places.where`. Der Walk-Aufrufer
von `motion_orders` reicht den Raum nur durch: sein offener Modus gilt nur für
eine Figur, die in keinem Ort steht, dort bleibt `start_room` also leer und
der Abgang wirkungslos) so:

- Liegt der Startpunkt im Etage-0-Umriss des gespeicherten Startraums
  (`location_entry_geometry(lid)["rooms"]`, Rand eingeschlossen, 0,01 m
  Toleranz; `_start_in_room`) und steht die Figur auf **Etage 0** in einem
  **ummauerten** Raum
  (`not boundary_entry.room_is_open`) mit mindestens einer Etage-0-Außentür
  dieses Raums (`location_entry_geometry(lid)["doors"]`, `room` = Startraum),
  läuft die Route Start → **Innenpunkt** `at_world − outward · 0,5` →
  **Außenpunkt** `at_world + outward · 0,5` der Tür, deren `at_world` dem
  Ziel am nächsten liegt (`_departure_points`, Punkte auf 2 Nachkommastellen —
  derselbe halbe Meter wie `_arrival_point` am Ziel).
- **Umweg um das Umweg-Polygon** (`_detour_polygon`, `_contour_detour`): die
  Gebäudekontur `contour`, wenn die Tür auf ihr liegt (≤ 0,3 m von einer
  Kante), sonst der Umriss des Startraums aus `rooms` (Ort ohne gezeichneten
  Umriss, oder ein ummauerter Raum außerhalb der Kontur). Schneidet die Strecke
  Außenpunkt → nächster Punkt (Tor eines umzäunten Grundstücks, sonst das Ziel)
  das **offene** Innere dieses Polygons, werden die um 0,5 m nach außen
  versetzten Ecken eingefügt (Gehrung `0,5 · (n₁ + n₂) / (1 + n₁·n₂)`, auf
  1,5 m gekappt; Außennormalen aus dem Vorzeichen der Fläche). Beide
  Umlaufrichtungen beginnen an den Enden der Kante, die der Tür am nächsten
  liegt, und hängen gierig die nächste Ecke an, bis die Strecke zum nächsten
  Punkt frei ist (höchstens so viele Ecken, wie das Polygon hat); die kürzere
  Gesamtlänge gewinnt, bei Gleichstand die aufsteigende Richtung.
- **Rückfallkette ohne neues `None`:** Stufe 1 ist die volle Route. Liefert ein
  Bein keine Route oder liegt eine Ecke in einem fremden platzierten Ort, der
  den Außenpunkt nicht enthält (ein umschließender Dorf-Ort, der beides
  enthält, zählt nicht), gilt Stufe 2 — derselbe Weg ohne Ecken (darf das
  eigene Haus schneiden). Scheitert auch die, gilt Stufe 3 — die Route ohne
  Tür wie vor E7. Erst wenn auch die scheitert, gibt es keine Route.
- **Veralteter Startraum:** Liegt der Startpunkt außerhalb des Raumumrisses
  (eine ersetzte oder abgebrochene Reise auf dem eigenen Grundstück lässt Ort
  und Raum stehen), gibt es keinen Abgang durch die Tür — sonst liefe die
  Figur durch die Hauswand zurück ins Haus; es gilt direkt Stufe 3.
- **Nicht gelöst:** Innenräume ohne eigene Außentür und obere Stockwerke
  behalten das gerade Stück; das Bein Tor → Ziel eines umzäunten Grundstücks
  läuft nicht um das Haus (das Tor ist das dem Ziel nächste). Der Client klemmt
  und heilt dort wie bisher.

**Semantik**

- **Die Position ist eine reine Funktion der Bewegungsuhr** (echte Sekunden
  ungefrorener Welt, seit 2026-11-05; vorher der Spieluhr). `speed_m_s` ist
  Meter pro ECHTER Sekunde: es wird beim START aus `game.travel_speed_m_s`
  (Admin → Game) gelesen und auf der Reise festgeschrieben — eine geänderte
  Einstellung re-timet niemanden. **Kein Faktor:** der Zeitfaktor der Spieluhr
  ändert weder Tempo noch Position; nur die projizierte `eta_*` wandert.
  Route und Zeiten bekommt ein Client aus dem `travel`-Auftrag der Figur
  (§ A11b), nie aus dieser Zeile; `pos` (§ A1.4) ist der vom Reise-Ticker
  geschriebene Punkt.
- **`location_id` folgt dem Punkt, nicht der Route.** Unterwegs steht ein
  Reisender meist in der **Wildnis** (`location_id: ""`, § A1.4) — das ist
  der Normalzustand einer Reise, kein Fehler. Die Ziel-Location wird erst
  bei der Ankunft gesetzt.
- **Ankunft erkennt der Client daran, dass `travel` verschwindet.** Der
  Ticker verbucht sie, sobald die Bewegungsuhr das Routenende erreicht hat — also
  nie früher (die halbe Zelle Vorlauf aus v1 gibt es nicht mehr). Seit plan E6
  Task 7 schlägt der Ticker alle **10** echte Sekunden (`_TICK_SECONDS`) und
  zusätzlich einen Sonder-Beat 0,1 s nach jeder fälligen Kreuzung ins Ziel
  (`cross_motion_s`) und Ankunft (`eta_motion_s`) eines lebenden
  `travel`-Auftrags (`travel_orders.due_in_s`, jede Fälligkeit einmal); die
  Ankunft wird also gewöhnlich ≈ 0,1 s nach dem Routenende verbucht (vorher
  bis zu einem 5-s-Takt später). Leben Walk-, Paar- oder Möbel-Aufträge, hält
  der Ticker höchstens `HEARTBEAT_S` = 5 s Abstand (Herzschlag `motion_alive_s`). Clients verzweigen auf **„Feld weg"**, niemals auf das Erreichen
  von `eta_game`.

  **Ausnahme mit derselben Wirkung — die Route KREUZT das Ziel.** Der
  Wegfinder nimmt den Footprint des Ziels für dessen eigene Route aus (sonst
  wäre eine abgewandte Tür unerreichbar), die Route läuft also mitunter durch
  das Gebäude. Steht der interpolierte Punkt eines Takts INNERHALB des Ziels,
  ist die Figur dort — der Server verbucht diesen Takt als Ankunft und schickt
  ihn durch dasselbe Zugangs-Gate (`check_access` + `accessible_when`).
  `travel` verschwindet dann vor `eta_game`. Für Clients ändert das nichts:
  die Regel bleibt „Feld weg = angekommen", und `location_id` folgt wie immer
  dem Punkt.

  **Welcher RAUM dabei herauskommt, entscheidet der RESTWEG** (seit E4;
  vorher ein 0,5-m-Umkreis um den letzten Wegpunkt): ist
  der Restweg der Reise höchstens `_GOAL_WINDOW_S` = 5 echte s ×
  `speed_m_s` der Reise (unabhängig vom Zeitfaktor; seit plan E6 Task 7 eine
  eigene Konstante, vom 10-s-Takt getrennt),
  gilt die Figur als auf dem Schlussanflug und bekommt den Raum hinter der
  angepeilten Außentür. Sonst ist es der ANKUNFTSRAUM
  des Ziels — dann ist die Figur irgendwo anders ins Gebäude gelaufen und
  hat auf den Raum hinter jener Tür keinen Anspruch. Der Umkreis war für die
  häufigste Geometrie falsch: läuft der Schlussanflug WANDPARALLEL auf die
  eigene Tür zu (der Wegfinder liefert das laufend), liegt die Route ihre
  letzten Meter schon im Footprint — der Ticker erwischt die Kreuzung ein
  paar Meter vor der Tür, und 0,5 m Umkreis nannten das „woanders".
- **Ankunft ist nicht garantiert.** Verweigert die Zugangsregel am Ziel den
  Eintritt — `rules.check_access` ODER das `accessible_when` des Ziels —,
  endet die Reise auf dem letzten Routenpunkt VOR dem Ziel („Standoff");
  bei einer vorzeitigen Ankunft (s. o.) auf dem letzten Punkt des BEREITS
  GELAUFENEN Stücks, nie einem weiter vorn. Auch dann verschwindet `travel`
  einfach.
- **Freeze:** der Welt-Freeze hält Spieluhr UND Bewegungsuhr an, also stehen alle Reisen; der Auftrag
  sagt es (§ A11b).
- **Ein laufender Restzeit-Countdown rechnet in ECHTEN Sekunden**,
  aus dem Auftrag (`eta_motion_s` gegen `motion_now`, § A11b) — NICHT `eta_game`
  gegen eine lokale Uhr (die Spieluhr läuft mit Faktor und kann springen, die
  Ankunft auf ihr ist nur eine Projektion).
  Das Wurzelfeld `game_time` nennt zwar das Spiel-Jetzt dieses Payloads, aber
  nur zum ANZEIGEN: zwischen zwei Polls läuft es nicht weiter. Der
  ANGEZEIGTE Ankunftszeitpunkt kommt immer aus `eta_hhmm`/`eta_label` —
  fertig gerendert, weil kein Client einen Weltkalender rechnen soll.
- **Fog (§ A12) gilt auch für Reisende:** ein Charakter in einer dem Avatar
  unbekannten Location fehlt komplett — mitsamt seiner Reise. Der
  `target_id` im eigenen Block wird NICHT verschwiegen (wie
  `movement_target_id`), wohl aber der Name: `movement_target_name` bleibt
  leer, solange der Avatar das Ziel nicht kennt.
  **In der Wildnis bleibt ein Reisender dagegen stehen** — die
  Sichtweiten-Regel für Wildnis-Charaktere (§ A12) gilt für ihn NICHT: eine
  Reise läuft die meiste Zeit durchs Freie, und eine Figur, die dafür die
  ganze Reise lang verschwindet, ist genau der Fehler, den § A11 seit E4
  beschreibt. Seine Zeile bleibt, ausgedünnt nach der nächsten Regel.
- **Die ANKUNFT ist Avatar-Wissen** (Ausdünnung seit **E6**). Im gefoggten
  Payload sind bei allen anderen Charakteren `eta_game`, `eta_hhmm` und
  `eta_label` `null`: die Ankunftszeit datiert eine Route zu einem Ort, den
  der Avatar nicht kennen muss. `journey_id` ist für Fremde ebenfalls immer
  `null`. Die Schlüssel bleiben stehen, damit „nicht mitgeteilt" von „leer"
  unterscheidbar ist. Es bleiben `starts_in_s` (Abfahrts-Countdown ohne
  Routenwissen), `gait` (what the legs visibly do, no route) und
  **`target_id`**, eine opake Id, die der Fog nie verborgen hat (wie
  `movement_target_id`, dessen NAMEN die Figurenliste sehr wohl
  zurückhält). Was ein Fremder von seiner Route zeigt, regelt die Sicht auf
  seinen Auftrag (§ A11b). `show_all=1` (Admin) liefert alles ungekürzt.

**Client-Erwartung**

1. Eine reisende Figur wird aus ihrem `travel`-Auftrag gezeichnet (§ A11b);
   die Zeile `travel` liefert nur Ziel, Ankunft, Abfahrts-Countdown und
   Gangart. Ohne Auftrag bleibt `pos` die Position.
2. Blickrichtung/Clip bleiben Client-Sache (Laufrichtung aus dem aktuellen
   Segment); `activity_animation` wird bewusst NICHT auf „walk" gezwungen
   (§ A8).

**Ein Vokabular mit dem Spieler-Panel.** `GET /play/scene` trägt für den
Avatar denselben Block in Ein-Personen-Form: `target_id`, `eta_game`,
`eta_hhmm` und `eta_label` bedeuten dort dasselbe — `eta_game` also auch
dort der kanonische Kalender-Stempel, die Anzeige weiterhin aus den beiden
gerenderten Feldern. Zusätzlich `progress_m` und `total_m` (gelaufene
Strecke und Länge der Route, für die Restweg-Anzeige des Panels),
`target_name` und `arrived`; eine Route fehlt — das Panel zeichnet keine Karte.
`POST /play/travel` antwortet mit genau diesem Block unter `journey`.

**Verifikation** — numerisch nach dem Prinzip § B5a: der Verify-Modus difft
die Welt-Position der Figur gegen den Routenpunkt ihres Auftrags (Toleranz
ε = 0,01 Welt-Meter) und meldet Objekt/Feld/Ist/Soll als Zahlen — keine
Screenshot-Beurteilung. Der Payload selbst ist handgerechnet abgesichert:
`scripts/smoke_worldmap_travel.py` (Polylinie 30 m + 40 m bei 1,0 m/s,
eingefrorene Uhr bei t = 35 s ⇒ genau die sieben Anzeigefelder, keines der
Bewegungsfelder, `eta_game` `Y0001-D001T12:01:10`; bei laufender Welt und
Faktor 2 `Y0001-D001T12:01:45`). Die **Echtzeit-Regel** beweist
`scripts/smoke_motion_realtime.py`: dieselbe Reise legt bei Faktor 1 und
Faktor 4 pro echter Sekunde dieselbe Strecke zurück, ein Faktorwechsel mitten
in der Reise versetzt die Figur nicht, der Freeze hält sie an. Die
**Ausdünnung** prüfen dieselbe Datei (Fall 6: gefoggter Fremder ⇒ die drei
Ankunftsfelder `null`, `target_id` bleibt) und
`scripts/smoke_fog_worldmap.py` (Fall 6: Reisender 100 m entfernt, also weit
außerhalb jeder Sichtweite, steht trotzdem mit `pos` im Payload).

**Avatar with its own journey** (since plan E6 Task 4; the `avatarDrive`
state machine — `PLAYER` / `SERVER` / `CANCELLING`, the remembered cancelled
journey and its suppression — is deleted without replacement). The avatar is a
participant of its own `travel` order (§ A11b) and gets the whole route; its
client plays that order like any other (`OrderPlayer`, server-driven, as in a
furniture run) and **reports nothing** while it lives (§ A15). A walk key
during the journey gives it up (`FigureManager.GiveUpTravel`): the order is
let go where the figure is drawn (event `aborted`), its id released, and the
client calls `POST /play/travel/cancel`; the server's `cancel` order that
answers it is skipped by the avatar's own client at every delivery, so the
figure never jumps back. From then on the avatar walks freely (§ A15: first
report `action`, then `tick`/`stop`). The distance between the drawn point
and the server's pure point is at most √(3² + (2 s · v)²) — the lateral
offset plus the travel clock's longitudinal error (`TravelClock.SnapS`):
4.10 m walking at 1.4 m/s, below `_POS_STEP_FLOOR_M` 5.0; running at 2.1 m/s
5.16 m, covered by the free-walk term of `pos_step_allowance` only from a
report age Δt ≥ 5.16 / (3 · 1.5) = 1.147 s on — a younger report (e.g. Δt
0.6 s: max(5.0, 2.52, 2.7) = 5.0) is refused with 409
(`native/fixtures/README.md`, `--check embody` P6). A party follower avatar
is server-driven the same way and reports nothing (403 `party_follower`).

**Konsumenten (Stand E5, 2026-08-12, historisch — seit plan E6 Task 6 trägt die Zeile keine Route mehr, der native Client fährt Reisen über den Auftrag, § A11b): beide migriert.** Die v1-Felder haben
damit KEINEN Leser mehr — weder `path` noch `progress_cells`.

* The browser 3D scene (deleted in plan E3) — **P1 Task 3 implemented, historical.** Its route tracking moved to the
  native client and left it again in plan E6 Task 4: a journey now plays its travel order (§ A11b), the row carries
  none of the fields below, and `native/Core/Figures/TravelPath.cs` keeps only the travel line's polyline maths.
  Back then `main.ts` built an `IncomingRoute`
  from `paces_m_s_real`, `progress_m`, `journey_id`, and the map's required
  receipt metadata. `NpcManager` retains separate target/display distances,
  advances them with the import-free helpers in `scene/travelPath.ts`, trims
  the drawn line at the display, and stops the walking animation at the end
  once the root has caught up. The movement-sync overlay counts hard forward
  and backward corrections, arrivals and placement snaps over 0.5 m, and shows
  the maximum absolute target/display error over the last 30 seconds.
  Travellers are collected before grouping by location, including journeys
  with an empty `location_id`. Fogged foreign travellers without a route
  retain their existing dead reckoning.
* The former 2D player MapPanel (removed in plan-native-client Task 8) — **erledigt (E5 Task 1).** Der
  Spieler-Panel ist als Schemakarte der Meter-Welt neu gebaut: Grundrisse in
  echter Größe, gemaltes Gelände, Figuren an ihrem `pos` — und die Reise als
  Linie. Der Typ kommt aus `frontend/src/tabs/map/mapTypes.ts`
  (`WorldmapTravel`, v2-Felder), die eigene v1-Deklaration mit
  `progress_cells`/`path` ist **ersatzlos gelöscht**. Gezeichnet wird der
  REST der Route: `waypoints` ab dem Fußpunkt zur gemeldeten Position
  (`nearestOnPolyline` in `mapMath.ts`, Fälle handgerechnet im Docstring) —
  keine zweite Bogenlängen-Rechnung neben Browser-Szene `travelPath.ts` (E3 gelöscht),
  weil der Server die Position ohnehin liefert. Unter Fog hat nur der Avatar
  `waypoints`, alle anderen zeigen bloß ihren Punkt (§ A12). Mit demselben
  Umbau ist auch der letzte `grid_bounds`-Leser weg: der Kartenrahmen kommt
  aus `world_bounds`. **Seit dem Rückbau 2026-09** ist diese Schemakarte
  zugleich die ZIELWAHL des Travel-Panels — ein Klick auf einen Umriss wählt
  das Reiseziel (die Leiste darunter nennt Name, Luftlinie und den einen
  „Travel“-Knopf), und das eigene Map-Panel ist ersatzlos entfallen.

---

## A11a. `model_sig` — die Modell-Signatur reist im Worldmap-Poll

Ein Charakter hat **ein Mesh je Outfit-Kombination** (`app/core/model3d.py`).
Wechselt die Kleidung oder wird ein Mesh neu
erzeugt, liefert `GET /characters/<name>/model3d` eine andere Datei — und ein
laufender Client muss das mitbekommen.

**Vorher** fragte der 3D-Client dafür alle 20 s **pro Charakter** einen
eigenen `/model3d`-Request an, seriell und ohne ETag: 30 NPCs = 30 Requests
alle 20 s, in 99 % der Fälle mit der Antwort „unverändert".

**Jetzt** trägt jede Charakter-Zeile des Worldmap-Payloads das Feld
**`model_sig`** — genau dieselbe Zeichenkette, die die Modell-Route als
`model.signature` meldet (der Dateistamm des Meshs, das die Auslieferungskette
*exakt → nächstliegende neutrale Outfit-Kombination* wählt). Das ist dasselbe
Muster, mit dem `terrain_sig` und `height_sig` (§ A16) den Boden aktuell
halten, eine Ebene tiefer:

- Der Client vergleicht `model_sig` mit der Signatur, die seine Figuren-
  Bibliothek für diesen Charakter hält. **Gleich → nichts tun.** Kein
  Request, kein Timer.
- **Verschieden →** das alte Mesh wird verworfen und das neue geladen (der
  bestehende Nachladepfad). Ein bestätigender Zwischen-Request entfällt: die
  Signatur im Payload IST die Antwort der Modell-Route.
- **Feld fehlt** = dieser Charakter hat gar keinen Mesh-Speicher (oder ein
  älterer Server) — dann wird für ihn nichts gepollt. Ohne Ersatzmechanik,
  bewusst: eine Figur ohne Mesh hat nichts nachzuladen.

**Kosten auf Serverseite.** Die Auslieferungskette selbst (zwei Profil-Lesungen,
ein Verzeichnislauf, ein gespeichertes Manifest je Kandidat) ist für einen
3-Sekunden-Poll zu teuer. Sie läuft deshalb nur, wenn ein **Änderungs-Token**
sich bewegt hat, das aus dem ohnehin geladenen Profil plus **einem** `stat`
gebaut wird: getragene Outfit-Teile und Items, der freie Outfit-Text, die
`status_effects` (Auslöser der Bild-Modifikatoren) und die mtime von
`<character>/model3d`. Das Token ist absichtlich eine **Obermenge** — ein
Status-Flag ohne Wirkung aufs Aussehen kostet eine überflüssige Neuberechnung,
nie ein verpasstes Modell.

**Nicht ausgedünnt.** Eine Mesh-Signatur ist ein opaker Cache-Schlüssel: sie
nennt keinen Ort und keine Route, und die Zeile, an der sie hängt, hat die drei
Sichtbarkeits-Tore des Fogs (§ A12) bereits passiert.

---

## A11b. Auftrag (`order`) — Bewegungsaufträge (E3)

**Since plan E3 task 4 (2026-11-25).** A motion order tells every client how a
figure moves from where it stands to where the server wants it. The server
decides WHAT (action, furniture, slot, partner, consent) and only ESTIMATES
WHEN, on the motion clock; the client plans the real path on its navmesh and
picks the concrete clips (spec `docs/superpowers/specs/2026-11-25-client-ausfuehrung-design.md`
§ 5b, plan E3 decisions 2–6, 18, 19). A furniture run walks no journey: the
order is the only thing that moves its members (the row fields
`local_approach`/`prop_action_entry` and the answers' `motion` were removed in
E3 task 8), and its times are the server's estimate (below).

**Fields** (`motion_orders.new_order`; numbers rounded to 3 decimals):

| Field | Meaning |
|---|---|
| `order_id` | `ord-<hex>`, new for every new order (a furniture run keeps its id across revisions; a follow pose, a replacement or a `cancel` is a NEW id). Not the execution id — that is private to the participants (`target.execution_id`) |
| `revision` | 1 for a new order, + 1 for every change of THIS order |
| `seq` | global publication number (world_kv `motion_order_seq`), new for every publication (start, revision, cancel) |
| `kind` | `prop_action` · `walk` (task 9: a room change or a stroll, below) · `pair` (plan E5: a free pair from its approach to its end, and a furniture pair or group run — then with `target.execution_id`; "Pair order" below) · `travel` (plan E6: an overland journey; "Travel order" below) · `cancel` |
| `issued_motion_s`, `eta_motion_s`, `flip_motion_s`, `deadline_motion_s` | motion-clock seconds: issued, estimated arrival at the access point, estimated state flip (end of the entry), latest second the server waits. `flip_motion_s` is **absent** while `awaits` is set |
| `status` | `approaching` · `waiting` · `entering` · `active` · `ended` (informative for the client) |
| `awaits` | `""` or `reaction` (a react pair waits for the partner's reaction) |
| `gait`, `speed_m_s` | gait and pace (m per real second); a `cancel` carries 0 |
| `target` | `location_id`, `room_id`, `level`, `floor_y`; a `walk` adds the goal `x`, `y`, `z` (world metres; `location_id` `""` out in the open); a `prop_action` adds `placement_id`, `marker_id`, `place_id`, `slot` (the initiator's) and `execution_id` |
| `hint_route` | rough server waypoints `[[x, z], …]` in world metres: a `walk` out in the open carries the terrain route the server baked (start … target); empty inside a location and on every other kind |
| `snap` | only `cancel` after a teleport |
| `phase` | only a `combined` action: the id of its running phase |
| `actors[]` | per participant: `name`, `role` (actor/partner), `clip_role` (a..e or ""), `height_cm`, `start` {x, y, z, yaw, room_id, level}, `access` {x, y, z, yaw} (floor point the path leads to), `anchor` {x, y, z, yaw, root_offset} (`y` is the body root after the measured pose-root offset; support height = `y + root_offset`), `entry_mode` (`bridge`/`direct`), `sequence[]`, `reports_arrival` (true exactly for a player-controlled figure), `held` (a standing avatar no client plays before the order is `active`, plan E5) and `alt` (the alt half of its `clip_role`, `""` none) — both always written —, and on a `cancel` `stand` {x, y, z, yaw} |
| `scene` | the scene block (plan E5): `scene_id`, `clip_key`, `tempo` (0.2..1), `clip_s` @ `clip_at_motion_s`, `finales` (§ A8c) — on every furniture order except a sleep run, and on every `pair` order ("Pair order" below); absent on `walk` and `cancel` |
| `pair` | the pair block (plan E5): `id` (the interaction id), `kind`, `anchor` {x, z, yaw, place_id}, `loop`, `clip_duration_s`, `loop_count` — exactly on a `pair` order |
| `travel` | the route block (plan E6): `started_at_s`, `waypoints` `[[x, z, t], …]` (`t` in route seconds) and `cross_motion_s` — exactly on a `travel` order; a non-participant gets `{started_at_s, window}` instead ("Travel order" below) |

`sequence[]` names phases, never clips: `{step, pose_kind, pose_key, nominal_s}` with
`step` `exit` · `walk` · `entry` · `loop` (· `phase` · `finale` later). A
furniture run: `exit` only when the figure sat or lay when the run started
(pose kind = the catalog group of the pose it left, `nominal_s` = its exit
bridge), `walk` when it walks, `entry` (the target pose, `nominal_s` = the
catalog length of the entry clip, 0 for `direct`), `loop`. A switch in place
and a follow pose have no `exit` and no `walk`. A `cancel` has one `exit`
per actor (the pose it left) and the actor's `stand`. Yaws are compass
degrees.

**Times since task 7** (no journey any more: the server estimates and the run
flips on its own timer). Per member `eta_i = issued + exit_s + L_i / speed + 0.5`
(`L_i` = the length of the member's planned path to its access, `speed` frozen
at the start), `eta = max(eta_i)`, `flip = eta + the longest entry`,
`deadline = eta + max(10, 0.5 · (eta − issued))`. An NPC member counts as
arrived at its own `eta_i` (its position is written onto the access); a member
with `reports_arrival` only through `POST /play/order/arrived` (below). Once all
have arrived the entry begins (`status entering`, `flip` = the latest arrival +
the longest entry) and the run becomes active at `flip`. The deadline counts only
while somebody has not arrived (`approach_timeout`). A run that ends while a
member is still on the way gives that member a `cancel` row without steps whose
`stand` is where its order has it by then: the point on its planned path after
`(now − issued − exit_s) · speed` metres (at the earliest the path's first point,
at the latest the access), also written as its position. Without a walk (a switch in
place, a follow pose) issued = eta = the publication second. The runs keep these
times as absolute motion seconds; a server restart shifts every live order by
its downtime (world_kv `motion_alive_s`, written at most every 5 s while orders
live), so nothing flips during the downtime. A shifted order carries
`boot_alive_s` (the stamp the downtime was measured from; it keeps a second boot
from shifting it twice), a field clients ignore.

**Revisions** (spec 5b, two cases). (1) A NEW `order_id` for the same figure
replaces the running chain; the client continues from its current picture
(out of `walk` straight into a new path, out of `entry`/`loop` through an exit
only when the new order lists the figure and its sequence starts with
`exit`, or it is a `cancel` for it). (2) The same `order_id` with a higher
`revision` changes the order in place and never rewinds. A furniture run is
revised when its entry begins (`status entering`, `awaits ""`, `flip` = entry
start + the longest entry clip), when it becomes active (`status active`), when
a `combined` phase changes (`phase`), when all have arrived but the reaction is
still missing (`status waiting`, `awaits reaction`, no `flip`) and when the
reaction comes before the arrival (`awaits ""`, `flip = eta + entry`). The end of a run
without a `pair` block is **never** an `ended` revision: the run's order stays published for
`ORDER_TAIL_S` = 10 s more, and only the members that really got up get ONE
`cancel` order (new id) with their own `stand`. Members kept seated (keep for
a replacing run, a follow pose, a switch in place) are not in it. A run WITH a `pair` block (a
furniture pair or group) publishes after that cancel the revision `status ended`
("Pair order" below), so nobody kept seated plays its half on alone. The pair
clip, the scene clock and the finale come from the order's `scene`/`pair`
blocks (client execution E5); the row carries no clock and no finale
(§ A8a, § A8c).

**Transport.** (1) The row field `order` (§ A1.4) carries the figure's current
order. (2) Every publication sends the topic `orders`
(`sync_topics.order_changed`) to `AtLocation` of the order's location and to
`Avatars` of its participants — no data, never `Everyone`. (3)
`GET /play/orders?since=<seq>` (default-deny, no admin prefix, read-only)
answers `{orders: [...], seq, motion_now}`: every visible order with `seq >
since` (one per `order_id`, oldest first), `seq` = the highest number handed
out, read before the scan; the client asks again with `since = seq` after the
next push. `&windows=1` (plan E7 decision 4) adds the current window of every
visible `travel` order the asker does not take part in, whatever its `seq` and
except one whose newest revision is `ended` ("Travel order" below). Every read
counts one `client_exec_orders_reads` `since` or `windows` (hot-path statistics). (4) The answers of `POST /play/prop-actions/request` and
`/respond` carry the whole `order` when the avatar is a participant. (5)
`POST /play/order/arrived` `{order_id, x, z, yaw, room_id}` (default-deny, the
session's avatar is the actor; yaw in radians as `/play/pos`): the avatar reached
its access. Accepted (`{"ok": true}`) when the point is within 0.5 m of the
member's `access`, the avatar stands in the target room and the run is still
valid; the position is then written exactly onto the access. Otherwise 409 with
the refusal object (`reason` `order_unknown` · `arrive_too_far` ·
`room_mismatch` · the run's own reason, which fails the run). The client plays
the entry without waiting for the answer and aborts on a refusal. The native
client's `/play/pos` reports around a furniture order (plan E4): one report
with `reason` `action` at the click, sent BEFORE the local order starts (no
approaching run exists yet, so it is an ordinary write; the reservation waits
for its answer at most 0.5 s, the walk does not wait); during the walk at most
a `tick` every 2 s, only in the order's walk state and only while the avatar
stands inside the target room (no `stop`, no `room`); nothing from
`arrived_access` to the end of the loop (or the abort); outside the target room
the server's position of a walking avatar is the plan's (see the cancel `stand`
above). At the order's end the client reports a `stop` at once. A `/play/pos`
report inside the target room is written without interrupting the
run; one from elsewhere interrupts it as before and stays written — the cancel's
`stand` of a member whose OWN position, room or location write ended the run is
that written point, never its walk point; once the avatar has arrived (and in
the entry) it is `server_owned`.

**Visibility** (`motion_orders.visible` / `for_observer`, decision 4). A
participant sees the whole order. Anybody else sees it only when a
participant stands in the observer's own room (out in the open: the open
world, location `""`) AND that participant's row passes the worldmap row
gates for the observer (fog, sight, veil — `world_ops._visible_row` with the
context `world_ops.row_visibility_ctx(observer)`, built once per request).
Out in the open that means sight, never "everybody outdoors". A
non-participant gets the movement fields only: `order_id`, `revision`,
`seq`, `kind`, the four times, `status`, `gait`, `speed_m_s`, `target`
without `execution_id` and `slot`, `hint_route`, `snap`, `phase`, and per
actor `name`, `start`, `access`, `anchor`, `entry_mode`, `sequence`,
`stand` — never `awaits`, roles or the execution id.
An order needs an observer: without a lens (no avatar, nothing released) a
row carries no `order` and `GET /play/orders` lists none — except for an
**admin**, who then is the **overseer** — the admin spectator, who also gets the
worldmap unfogged (`fogged: false`, payload field `spectator: "admin"`): rows and
`/play/orders` carry the route window of every `travel` order (as a
non-participant sees it: no `waypoints`, no `journey_id`, no target room or
level) and the movement fields of every other order kind (spectator mode
2026-12-15; plan E7 decision 5 had limited it to `travel`); no row gate and no
participant lookup apply. The worldmap reads no extra profile for a row's order — the observer's
place is read once per build and a participant's place and gate result come
from the row just built (`for_observer(..., here=, seen=)`). A `travel` order
follows its own rule (no place equality, its party followers are participants,
a route window for everybody else; "Travel order" below).

**Rows without `order`** (decision 6). An order stands in row and route while
its run lives, then until its end + `ORDER_TAIL_S` (a `cancel`/`ended` order:
`flip` + `ORDER_TAIL_S`). The worldmap root carries `order_seq`, read
BEFORE the rows: an order published while the rows are built may sit on its
row, but `order_seq` never covers an order that is missing from its row. A
client whose figure runs a SERVER order and whose row carries none ends that
order with a 0.3 s blend into the row's rest placement when `order_seq ≥` the
order's `seq`, and ignores the missing field when `order_seq` is lower (that
poll was built before the publication). A client-local order (`local:n`) is
never ended by a row.

**Walk orders** (`kind walk`, plan E3 task 9, decisions 9–11 and 20). Two
cases, both inside ONE place: a walk never enters or leaves a location (that
is a journey, § A11; `issue_walk` answers `no_route`).
(1) A **room change** inside a location at a decision point (NPC action turn,
`movement_authority.move_character`, the chat room change of an agent, a
force rule): the room setter writes the new room and its stand point AT ONCE;
the order is only the picture of the way there (`start` read before the
setter, `target` = the new room and point) and its flip writes nothing. The
plain setter (admin, teleport, spawn, the scheduler's arrival room, belonging)
issues no walk. (2) A **stroll** (an NPC roaming its home area, a walk inside
one room): the position stays where it is until the flip, which writes the
target once.
Times: `eta = flip = issued + exit_s + L / speed + 0.5`, no entry; `L` is
the room chain (rooms + doorways + stairs flights, the horizontal part × 1.3)
for a room change, the straight visibility path around the room's furniture
inside one room, and the baked terrain route (`hint_route`) in the open —
the server runs no path search inside a location; the client walks its own
navmesh path, and out in the open follows `hint_route` at the order's pace
with the ground's wade/swim clip, sink, height and underwater ghost (the
slope rule is the route's; no terrain pace: the flip is `L / speed`).
`sequence` = `[exit?] + [walk]`, the `exit` of a held pose (a stroll first
frees a plain seat, or lets go a held pose that needs an exit). At the flip the order is revised to
`status ended` (same id, revision + 1) and stays published for
`ORDER_TAIL_S`. A position write, a teleport (`snap: true`), a journey,
a pair start, a furniture run (quietly, its own order replaces the walk), a
party join end a live walk through ONE choke point (`motion_orders.cancel_for`)
with a `cancel` order whose `stand` is the written point. A live walk is
"on the way" for the NPC action turn, NPC scenes, wanderer settling, linked
swaps and the condition `travelling`; a pair is held off only by a stroll.
The order is persisted on the profile (field `order`) and shifted on a
server start like the runs. A row without an order that changes room lets
the native client walk a client-local order (`local:n`) to the new point.
Checked by `scripts/smoke_walk_orders.py` (W1–W16) and
`scripts/smoke_walk_outdoor.py` (O1–O4).

**Pair order** (`kind pair`, plan E5 "Paare und Gruppen", decisions 1–16). ONE
order carries a pair from its first step to its end, for both pair systems: a
**free pair** (`interaction_engine`, `pair_orders`) from its approach (below) or,
in reach, from its start (`status active`) to its end, stored on both members'
interaction blobs; a **furniture pair or group** run (`prop_action_engine._order`,
`target.execution_id` set, approach and entry as a furniture run above). Solo and
`combined` runs stay `prop_action` but carry a `scene` block too (clip key
`<pose_key>|solo`); a sleep run carries none. `new_order` refuses a `pair` order
without both blocks.
- **`scene`** — the clock. `clip_s` (≥ 0) is the server clip clock
  (`pose_scene._step_clock`) at the motion second `clip_at_motion_s` of the
  publication, FRESH in every revision (stepped with the clip key before the
  change); `tempo` is clamped into [0.2, 1]; `finales` see § A8c. A client reads
  the start value `clip_s + max(0, motion_now − clip_at_motion_s) · tempo` exactly
  once, when it takes over a scene already running, then counts `dt · tempo` on its
  own (frozen: not at all). One clock per order id serves every actor the order
  names, so all halves read the same clip second in the same frame. A new
  `clip_key` or `scene_id` restarts it at 0, a new `tempo` opens a new section,
  another `clip_s` in a later revision is never snapped to.
- **`pair`** — the pair. `id` is the interaction id; a free pair's approach reserves
  it before the bind, so it stays the same from the approach to the end. `anchor`
  is the pair anchor of § A8a (`yaw` = the pair yaw, `place_id` `""` on open
  ground), `loop`/`clip_duration_s`/`loop_count` as on the row. Each actor plays
  the half `<kind>__<clip_role>`, or its `alt` half when one is set.
- **`held`** — an actor that is a standing player's avatar the pair forms around (a
  free pair's stayer beside the avatar): no client walks, waits or writes it before
  the order is `active`; its own keys still move it.
- **Joint start** (spec 5i). A client starts the shared clip when every actor it
  plays stands at its access — `T0 = max(arrive_i)` —, at the latest
  `eta_local + 5.0 s` (`PairStart.GraceS`, the heal grace; a freeze moves it). An
  order with `awaits` gets no `T0` and no grace until the revision without it; an
  order with a `held` actor starts at the accept of its `active` revision. With
  entry clips the clock starts after the longest `entry` `nominal_s`, frozen at
  `T0`.
- **Revisions** (same `order_id`, revision + 1): a pose switch in place (new
  `clip_key`), a tempo step, a finale (§ A8c), an alt half, the free pair's bind
  (`active`) and its end. A beat revises the tempo only when it moved by
  `TEMPO_STEP` = 0.05 or more from the tempo last published, or reached a band edge
  it was not at (`motion_orders.tempo_due`). Every scene revision
  (`pair_orders.revise_scene`: tempo, finale, alt half, a new clip key — of a free
  pair or a furniture run), a free pair's bind and every end revision are published
  with `only_current`: a member that has meanwhile been filed under a newer order
  (its cancel, a walk) keeps that one. A furniture run's status revisions
  (`prop_action_engine._revise`: waiting, entering, active, phase, boot) go out
  without it.
- **End** — the revision `status ended` (`eta = flip = now`, no `awaits`), never a
  `cancel` of the pair order itself: a free pair's `end_interaction`; a furniture
  pair's run end after the cancel of whoever got up. On the client every actor the
  order names lets go in the same frame — a free pair releases the own avatar too,
  a furniture pair leaves it to its own run (held at most `OwnPairEndHoldS`).
- **Server start** — the scene stamps (`clip_at_motion_s`, `started_motion_s`)
  shift with the order by the downtime, and the server clip clock is seeded from the
  order (`pair_orders.seed_clock`); a running free pair without an order (from
  before E5) gets its first one.
Checked by `scripts/smoke_scene_orders.py`, `scripts/smoke_pose_scene_tempo.py`,
`scripts/smoke_prop_action_group.py`, native `--check orders` R10–R27d,
`--check pairs` Q3/Q4 and the vector `shared/test-vectors/pair_clip_phase.json`.

**Free pair approach** (`kind pair`, `status approaching`, plan E5 task 6,
decisions 5, 7, 9, 13–16). An accepted invitation whose two stand out of reach
(more than 4.5 m apart, or more than 0.3 m off the first-frame point beside a
player's avatar) is no journey: ONE `pair` order for both, stored with the
invitation (`interaction_invites.order_json`) and published to both. The one
who walks is `walker_of` (the one who said yes; beside a player's avatar the
NPC); the frame is laid around the one who stays: its `access` is its own
position, the walker's its first-frame point. The walker's `sequence` is
`[exit?] walk loop`, the stayer's `[loop]`; `held` is true for a stayer
that is a player's avatar (it is never moved or written), `reports_arrival`
for a walker that is one. `target` adds `invite_id`; `scene` (clip_s 0) and
`pair` (anchor, `id` = the interaction id the bind will use) are set from the
start. Times as a walk: `eta = flip = issued + exit_s + L / speed + 0.5`
(`L` as for a walk; out in the open with `hint_route`). At the flip — and
for a reporting walker only once `POST /play/order/arrived` accepted its
report (same refusals as a furniture order; the server first asks the
furniture runs, then the pair approach) — the pair binds: the SAME order is
revised to `status active` (revision + 1, anchor and accesses laid anew
around the stayer's CURRENT position with the planned yaw, `scene.clip_s` 0
at the bind second); the walker is written onto its point. Before its arrival
a walking avatar's `/play/pos` at the target (the target room, or the open)
is written without ending the approach; after it the report is
`server_owned`. The approach ends without a pair as the revision `status
ended` (eta = flip = now; an NPC walker is first written where the order has
it, as a furniture member's `stand`), never a `cancel` order, and the
invitation fails with a reason the HUD shows: "the approach was interrupted"
(a position/room/location/pose/sleep write of a non-held actor — the held
avatar's own position/room reports never end it, its location/pose/sleep
changes do —, another order filed over either, a player's furniture click
that the server admits), "the other one moved on"
(the stayer stands more than 4.5 m from its planned point at the flip),
"the approach expired" (deadline passed without the report, or the
invitation too old); calling the invitation off or clearing it ends the
order as well. The walker is "on the way" for every gate a stroll holds off
(it may not start a furniture run, `check_can_pair` says "… is travelling"
for any other pair). A server start shifts the order like a walk; an
`approaching` invitation without an order (from before E5) fails with "the
approach was interrupted" and its walker's journey is cancelled; a stored
point journey (an empty `target`, from before E5) is dropped at the boot.
A walking avatar gives the approach up by walking off: a walk key before the
bind ends its order on the client at once and posts `POST /play/interact/cancel`
with `{"order_id"}` (the client never learns the invitation id; the server
finds the approach the avatar walks under that id, else 404) — the invitation
is `cancelled` and the order ends as above. On the client the revision
`ended` of a free pair order (no `execution_id`) releases EVERY figure of
it, the player's avatar included, from any state of its chain (walk, wait,
loop) into the row's placement after the end blend; a furniture order's
`ended` keeps leaving the avatar to its own run. A bind that fails for any
other reason than a refusal is tried again on the next beat, never past the
deadline. Checked by `scripts/smoke_scene_orders.py` part 3 (N1–N7, S1–S6,
K2, H1–H4, V, V2, B, M).

**Travel order** (`kind travel`, plan E6 "Überland und Party", decisions
2–13; `app/core/travel_orders.py`). Every overland journey
(`travel_engine.start_journey`, § A11 — a location trip, a party trip of
`plugins/party`) publishes ONE order from its start to its end; the journey
stays the truth and the order is a pure function of it
(`travel_orders.order_of(name, journey, *, height_cm)`): the journey stores
`order_id` (random `ord-…`, never the journey id), `issued_motion_s`,
`order_start` {`room_id`, `level`, `y`} and `cross_motion_s` in the same
profile write, and no profile keeps a copy of the order.
- **Fields.** `status approaching` until the end; `issued_motion_s` the
  decision second (a journey from before E6: `started_at_s − exit_s`);
  `eta_motion_s = flip_motion_s = started_at_s + t_cum[-1]`;
  `deadline_motion_s` by the usual formula (informative — the ticker decides
  the arrival); `gait`, `speed_m_s` from the journey. One actor (`role
  actor`, `reports_arrival false`, also for the avatar) with `start` = the
  first waypoint (`y`, `room_id`, `level` from `order_start`) and the sequence
  `[exit?] walk loop` (`exit` only with an exit clip, `nominal_s = exit_s`;
  the loop in the rest pose `standing`). `target` = `{location_id` (the
  target location), `room_id` (the asked-for room or `""`), `level 0}`; a
  client uses it neither to park nor for nav, walls or the avoidance map —
  those follow the drawn point. `hint_route` is empty: the block
  `travel = {started_at_s, waypoints, cross_motion_s}` carries the route —
  the stored waypoints exactly (a zero-time seat leg included, § A11
  `starts_in_s`), `t` in route seconds — and `cross_motion_s`, the first
  motion second the route enters the target's footprint (sampled every 1 m,
  bisected to 1 cm; `null` when only the end point touches it).
- **Who sees what.** Participants are the traveller and its party followers
  (`motion_orders.travel_participants`): they get the whole order. Anybody
  else sees it whenever the traveller's ROW passes their row gates (fog,
  sight, veil — no place equality: an avatar in a house sees a traveller out
  in sight), and gets the public fields with a **route window** instead of
  the route: `travel = {started_at_s, window}`, `window` = the route cut to
  route seconds `[τ − WINDOW_BACK_S, τ + WINDOW_AHEAD_S]` = `[τ − 5, τ + 30]`,
  `τ = motion_now − started_at_s`, both edges held at 0 or above and clamped
  to the end, an edge inside a segment linearly interpolated
  (`motion_orders.travel_window`, cut at every read, no revision beat).
  Gone for a non-participant: `waypoints`, `cross_motion_s`,
  `target.room_id`, `target.level`; `eta`/`flip`/`deadline` are the window's
  end `started_at_s + min(max(0, τ + 30), t_cum[-1])` — "known until", never
  the arrival (§ A12). The client merges windows into one track
  (`TravelTrack.Merge`) and holds at the end of a section across a gap.
- **Fresh windows (plan E7 decision 4).** The window is never widened; a
  client that knows less than `TravelWindowRefresh.LeadS` = 10 s ahead of a
  drawn foreign journey (its track's `CoveredUntilS − MotionNow`) asks
  `GET /play/orders?since=<seq>&windows=1`, at most every `SpacingS` = 5 s,
  never while the world is frozen; the answer goes the way of every pull (the
  same id and revision merges its window). With the worldmap poll running (6 s
  while the push stream is connected) the lowest coverage before the next poll
  is 30 − 6 = 24 s > 10 s, so no such request is made. A window cut at the
  route end (`eta_motion_s − motion_now < WINDOW_AHEAD_S − 1` = 29 s, read
  from the order and the `motion_now` of the answer that brought it; an uncut
  window has exactly 30 s) never counts: the last 30 s of every foreign
  journey would otherwise ask every 5 s while the poll runs. The server leaves
  `ended` orders out of `windows=1`.
- **Client.** Along the route the drawn point is exactly
  `journey_state` of the merged points (`TravelTrack`, same arithmetic as the
  server, vectors `shared/test-vectors/travel_track.json`) on its own clock
  (`TravelClock`, anchored at `motion_now` of every poll and `/play/orders`
  pull: at most 20 % faster or slower, a jump with a 0.4 s blend beyond 2.0 s,
  standing while frozen); a poll's `pos` never moves it. Across, only inside
  `TravelNearRingM` = 64 m around the avatar (without one, the camera focus):
  an offset `l` along the shown left normal, `|l| ≤ 3.0` m, from the open-air
  avoidance's lateral share (its longitudinal share is dropped), back to 0 at
  0.5 m/s; the shown normal turns at most π/2 per metre walked. Inside a baked
  footprint the step is clamped on the navmesh; a clamped point more than 3 m
  off the route for `HealGraceS` = 5 s blends onto it in 0.4 s (`healed`).
- **Party followers** get no order: while their leader plays a live
  `travel` order, the row field `follow` (§ A1.4) places them on the leader's
  drawn trail (last 20 m, a point every ≥ 0.25 m), slot `i` at
  `motion_orders.formation_slot(i)` = `(back, side)` = `(1.2 · (i // 2 + 1),
  +0.6 for even i, −0.6 for odd i)` along the left normal — rows of two
  behind the leader; at most 1.0 m/s faster than the leader (target time
  0.5 s), a blend in 0.4 s beyond `FollowTrail.SnapM` = 10 m. The server's ticker
  and arrival use the same formula (`travel_orders.slot_point`, vectors
  `shared/test-vectors/follow_formation.json`). A follower of a leader that
  walks freely (no journey) stands on its row's `pos` as before.
- **End.** The arrival (`_settle_arrival`, including the early crossing)
  publishes the revision `status ended` with `eta = flip = now`
  (`travel_orders.ended`, `only_current`); the client blends into the row's
  rest placement (0.3 s). Every other end of a journey — a walk key, a leave
  rule, a refused door, a teleport, a party join, a replacing walk or pair —
  goes through `travel_orders.dropped`: the position written is the pure
  point now (in the target's footprint the standoff point, never an entry
  without the gate), the travel order is retired (a foreign writer that
  places the figure itself: dropped from the index at once) and, unless a
  successor order follows, a `cancel` order with `stand` = that point. The
  tick reconciles both directions (`travel_orders.reconcile`): a live travel
  order without its stored journey leaves the index, a stored journey
  without a live order is published again after 2 s. A travel order is never
  filed over a live order of another kind.
- **Server start.** Travel times are never shifted (journeys run on through
  the downtime): `travel_orders.boot` publishes every stored journey, back-
  filling the order fields of one from before E6 (no room, level 0, the
  ground at its first waypoint); a journey whose arrival lay in the downtime
  arrives on the first beat; one under a live order of another kind is ended
  (`e6_migration`, no position write).
- **Ticker.** The travel ticker beats every 10 s plus once 0.1 s after every
  due crossing and arrival (§ A11); between beats it writes no position the
  client would need — `pos` is for sight, rooms, discovery and followers.
Checked by `scripts/smoke_travel_orders.py`, `scripts/smoke_travel_beat.py`,
`scripts/smoke_travel_order_writers.py`, the vectors `travel_track.json` and
`follow_formation.json`, and native `--check travel` (T1–T8, F1–F6,
`fixtures/README.md` "Travel additions").

**Server start.** `motion_orders.boot()` runs in the lifespan before the
AgentLoop, `periodic_jobs` and the TravelTicker and rebuilds the index from
the live runs (`data.order`); a `cancel` is not persisted and does not
survive a restart (its tail is 10 s). Last it publishes every stored journey's
`travel` order (`travel_orders.boot`, "Travel order" above; never shifted).

Checked by `scripts/smoke_orders_route.py` (R1–R11).

---

## A12. Fog of War im Worldmap-Payload

`GET /play/worldmap` liefert standardmäßig NICHT mehr die ganze Welt, sondern
nur, was der aktive Avatar kennt. Gebaut wird der Payload in EINER Funktion —
`app/core/world_ops.build_worldmap_payload(avatar_name, show_all)`; die Route
macht nur noch Auth, Parameter und 403.

**Sichtbarkeitsregel** — maßgeblich ist `location_visible_to_character`
(`app/models/world.py`): der Ort muss in den `known_locations` des Avatars
stehen (strict — leere Liste = nichts) und ein eventuelles
`knowledge_item_id` muss im Inventar liegen.

| Feld | Gefiltert? | Regel |
|---|---|---|
| `locations[]` | ja | **platzierte** Orte (beide `pos_x`/`pos_z` gesetzt) nur wenn sichtbar. Orte OHNE Meterposition passieren immer — sie stehen nicht auf der Karte und verraten nichts (Template-Stellvertreter) |
| `characters[]` | ja | der Avatar selbst immer; jeder andere nur, wenn seine `location_id` sichtbar ist. Unsichtbarer Ort ⇒ Figur fehlt komplett. **Wildnis** (`location_id: ""` mit `pos`): seit **E6** die Sichtweiten-Regel unten — nur wer nah genug am Avatar steht, ist da; Reisende bleiben (§ A11), solange ein Avatar aktiv ist. **Seit 2026-08-24 zusätzlich der DUNST-Filter** (`plan-fog-schleier-v2.md`, unten): wessen Punkt in einer vom Avatar **unerkundeten** 64-m-Zelle liegt, fehlt ebenfalls — Ausnahmen sind nur der Avatar selbst, wer im **selben Ort** wie der Avatar steht, und wer gar keinen Punkt hat. Diese Regel gilt auch für **Reisende**: eine Figur, die über gezeichneten Dunst läuft, darf nicht sichtbar sein |
| `characters[].movement_target_id` | nein | das Reiseziel bleibt — der Client zeichnet die Richtung |
| `characters[].order` (`kind travel`) | teilweise | seit plan E6: für Nicht-Beteiligte statt der Route nur das **Routenfenster** `[τ − 5 s, τ + 30 s]` (§ A11b „Travel order“) — keine Gesamtlänge, keine Ankunft, kein Zielraum, kein Zielpunkt, solange das Ziel mehr als 30 s entfernt ist. Ohne Fenster könnte kein Client einen fremden Reisenden quer ausweichen lassen; die nächsten 30 s des Weges sieht der Zuschauer ohnehin. Sichtbar ist der Auftrag, wenn die Zeile des Reisenden die Gates besteht. Since plan E7 (decision 5) an **admin without a lens** (overseer, the admin spectator) gets exactly this window on every traveller's row and from `GET /play/orders` — never the whole route; since the spectator mode (2026-12-15) it gets the movement fields of every other order kind as well |
| `characters[].follow` | nein | `{leader, slot}` steht nur, wenn die Zeile des Leiters im selben Payload steht, sonst `null` (§ A1.4) |
| `characters[].movement_target_name` | ja | `""`, wenn das Ziel nicht sichtbar ist. Ohne diese Regel leckten Ortsnamen über die Figurenliste |
| `characters[].travel` | teilweise | der Block bleibt (die Figur ist ja sichtbar), aber bei **jedem außer dem Avatar** sind die drei Ankunftsfelder `null`: `eta_game`, `eta_hhmm`, `eta_label`. Es bleiben `target_id` — opak, wie `movement_target_id` —, `gait` und `starts_in_s`, der Abfahrts-Countdown (§ A11: verrät keine Route, und ohne ihn liefe eine gefoggte Figur los, die noch aufsteht). Bewegungsfelder trägt die Zeile seit plan E6 Task 6 gar nicht mehr (§ A11b). Begründung und Feldliste: § A11 („Die ANKUNFT ist Avatar-Wissen") |
| `events_by_location` | ja | nur Schlüssel sichtbarer Orte |
| `world_bounds` | **nein** | siehe unten |
| `terrain_sig` | **nein** | Gelände wird nie gefoggt (§ A1.5) |
| `game_time` | **nein** | die Spieluhr sieht jeder — Tageszeit ist keine Ortskenntnis |
| `max_step_height_m`, `max_slope_deg` | **nein** | die zwei Lauf-Grenzwerte (§ A1.3, § A15 Nr. 9). Regeln sind keine Ortskenntnis — ein Grenzwert verrät nichts über die Welt |
| `avatar`, `current_location_id` | nein | der Avatar sieht sich selbst |

Unplatzierte Orte gelten dabei als **sichtbar** — sie passieren den Filter, und
damit werden auch die Charaktere und Events, die an ihnen hängen, mitgeliefert
(sie stehen auf keiner Karte und verraten keine Position).

**Sichtweite im Freien (E6).** Draußen gibt es keine Location, an der die
Sichtbarkeit hängen könnte — also entscheidet die **Entfernung**: ein
location-loser Charakter steht im gefoggten Payload genau dann, wenn
`hypot(avatar.pos − char.pos) <= game.discovery_range_m` ist. Das ist
bewusst DIESELBE Zahl, mit der man einen Ort durch Näherkommen entdeckt
(`app/core/discovery.py`, § A1.4) — eine einzige „wie weit sehe ich
draußen"-Einstellung, keine zweite daneben. Drei Fälle geben `false`:
Sichtweite `0` (= abgeschaltet), kein eigener Punkt des Avatars, kein Punkt
des anderen. Der Avatar selbst ist immer dabei, ein **Reisender** ebenfalls
(§ A11) — seine Zeile ist ausgedünnt, aber sie verschwindet nicht mitten auf
der Strecke. **Die Reisenden-Ausnahme gilt nur bei aktivem Avatar:** ohne
einen (eingeloggter Nutzer ohne übernommenen Charakter — die Route reicht
dann `""` durch) kennt die Sicht gar nichts, es passiert keine einzige
Location, und dann steht auch draußen niemand. `show_all=1` kennt die Regel
nicht.

**Zwei Radien, bewusst getrennt.** Draußen gelten zwei Einstellungen
nebeneinander: `game.hearing_radius_m` bestimmt, wen der Avatar HÖRT (die
Nachbarn im Szenen-Panel von `GET /play/scene`, § A1.4/E6), und
`game.discovery_range_m` bestimmt, wen und was er SIEHT (die Wildnis-Figuren
oben und das Entdecken von Orten). Sie dürfen auseinanderlaufen: in einer Welt
mit Hörweite > Sichtweite nennt das Szenen-Panel einen Nachbarn, den die Karte
nicht zeichnet — das ist so gewollt und kein Payload-Widerspruch.

**Gelände ist nie gefoggt.** `GET /play/terrain` kennt keinen Fog-Modus und
kein `all`-Flag: die gemalte Landschaft ist immer sichtbar, verdeckt wird nur,
was in ihr steht. Damit bleibt die Karte auch im Nebel eine Landschaft statt
einer leeren Fläche.

**Neue Wurzelfelder**

| Feld | Typ | Bedeutung |
|---|---|---|
| `world_bounds` | `{"min_x", "min_z", "max_x", "max_z"} \| null` | Ausdehnung der Welt in METERN über ALLE platzierten Orte UND alle gemalten Terrain-Flächen, **vor** dem Filter berechnet. `null`, wenn nichts platziert und nichts gemalt ist. Regel und Randfälle: § A1.3 |
| `fogged` | `bool` | `true` = gefilterte Sicht (`= not show_all`). Clients zeigen daran „hier ist noch Nebel" an, statt eine leere Karte zu vermuten |
| `explored_sig` | `string` | Signatur des **Erkundungs-Gedächtnisses** des Avatars (siehe unten). Ändert sie sich, holt der Client `GET /play/explored` neu. `""` ohne übernommenen Charakter |

### Der Schleier hat ein Gedächtnis

> **Stand seit 2026-08-24 (`plan-fog-schleier-v2.md`): der Schleier ist
> zurück — als DUNST, nicht als Decke.** Zwischen 2026-08-19 (v6 Nr. 8 /
> E1.3) und diesem Tag zeichnete der Client gar nichts; das Gedächtnis lief
> ohne Leser weiter, damit eine Welt, die in der Zwischenzeit gespielt wurde,
> ihre erkundeten Zellen nicht erst ab dem Tag der Neukonzeption kennt. Neu
> sind zwei Hälften, und die erste ist die tragende:
>
> 1. **Der Server filtert FIGUREN** (siehe Zeile `characters[]` oben): wer in
>    einer für den Avatar unerkundeten Zelle steht, verlässt den
>    Spieler-Payload. Der Dunst ist kein Vorhang, den ein Client wegziehen
>    könnte — was darunter liegt, verlässt den Server nicht.
> 2. **Der Client zeichnet Dunst** (Browser-Szene `fogVeil.ts` (E3 gelöscht)): ein
>    halbtransparenter Schleier über unerkundeten Zellen, dessen Deckkraft mit
>    der Kamerahöhe wächst (0 in Bodennähe, voll in der Übersicht). Die
>    Geländeform bleibt lesbar, Props und Bewuchs bleiben gezeichnet — nur die
>    Figuren fehlen, und die fehlen schon im Payload.
>
> Der v2-Dunst spart **nur die erkundeten Zellen** aus, nicht mehr zusätzlich
> die Grundflächen bekannter Orte: ein bekannter Ort steht mit seinem Gebäude
> und seiner Bodenplatte ohnehin sichtbar auf der Karte (die stehen ÜBER dem
> Gelände und tragen den Dunst nicht), und eine zweite Aussparungsregel wäre
> eine zweite Wahrheit darüber, was der Avatar gesehen hat.

Der **Übersichts-Schleier** (nur der Client, nur die Übersichts-Kamera; im
verkörperten Nahmodus gab es ohnehin nie einen Schleier) spart seit
2026-08-16 **zwei** Dinge aus: die Grundflächen der **bekannten Orte** — das
war er immer — **und** die **erkundeten Zellen**, also den Boden, auf dem der
Avatar schon gestanden hat. Vorher blieb ein Wald zwischen zwei Orten für
immer bedeckt, egal wie oft man hindurchging (Befund B14, Option 2).

Das **Gedächtnis ist Server-Wahrheit** (`app/core/exploration.py`, Tabelle
`explored_cells`), nicht Client-Zustand:

- **Raster:** Zellen von `EXPLORED_CELL_M` = **64 m**, **im Weltursprung
  verankert** — Zelle `(cx, cz)` deckt `[cx·64, (cx+1)·64)` auf beiden Achsen,
  `cx = floor(x / 64)`. Dieselbe Kantenlänge wie die Schleier-Kachelung
  (`FOG_TILE_M`) und derselbe Anker wie das Höhengitter (§ A16): eine Welt, die
  an ihrem Rand wächst, darf keine schon erkundete Zelle verschieben. Eine
  ausgesparte Zelle **ersetzt** damit genau eine Kachel, statt ein Loch in ein
  Quad schneiden zu müssen.
- **Markiert wird 3×3** um die Zelle der Position (Nahsicht, kein Fußabdruck),
  und zwar an genau den zwei Stellen, an denen ein Punkt geschrieben wird:
  bei einer **akzeptierten** `POST /play/pos`-Meldung (eine abgelehnte hat
  niemanden bewegt und merkt sich nichts) und im **Reise-Ticker**
  (`advance_all_journeys`) für jeden Charakter mit Punkt.
- **Rein additiv, pro Charakter.** Nichts löscht je eine Zelle, es gibt keine
  UI dafür, und das Gedächtnis eines NPC ist nicht das des Avatars.

**`GET /play/explored`** — Auth wie `/play/terrain` (jeder eingeloggte Nutzer,
kein `all`-Flag), aber strikt für den **eigenen** übernommenen Charakter; ohne
Avatar ist die Antwort leer, nie die eines anderen.

```json
{"cells": ["-1,0", "0,0", "0,1"], "sig": "3"}
```

`sig` ist die Zeilenzahl — weil die Tabelle nur wächst, ist sie eine
Revisionsnummer. Der Client holt den Payload **nur bei Signatur-Wechsel**
(Muster `height_sig`/`terrain_sig`), nie im 3-s-Poll: die Liste ist flach und
vollständig, und eine lange gespielte Welt kann Zehntausende Zellen haben
(60 000 Zellen = 245 km² erkundeter Boden ≈ 600 kB JSON). Das ist ein paar Mal
pro Sitzung bezahlbar und im Poll nicht.

**„Gelände ist nie gefoggt" bleibt** — der Schleier ist ein Übersichts-Effekt
über der Landschaft, kein Vorhang vor ihr. Das Gedächtnis nimmt ihm nur dort
Fläche weg, wo der Spieler ohnehin war; es verrät nichts Neues.

`world_bounds` ist bewusst UNGEFILTERT: Kartenrahmen, Zoom-Anschlag und
Mini-Map-Maßstab dürfen nicht springen, sobald der Avatar einen Ort entdeckt.
Die Ausdehnung verrät nur, wie groß die Welt ist — nicht, was in ihr steht.
Sie darf entartet sein (`min == max`), also nie ungeprüft als Divisor dienen.

**Admin-Override:** `GET /play/worldmap?all=1` liefert die ungefilterte Sicht
(`fogged: false`). Nur für Rolle `admin` — sonst **403**. Ohne aktiven Avatar
ist die gefilterte Sicht leer (nur die rasterlosen Einträge), nicht etwa voll.

**Spielmechanik, keine Sicherheitsgrenze.** Der Filter macht das Entdecken zum
Spielinhalt; er ist kein Mandantenschutz. Wer die Welt wirklich nicht sehen
soll, bekommt keinen Zugang — nicht bloß Nebel.

---

## A13. Die Grundfläche ist ein Raum

`plan-grundflaeche.md` §§ 3/6. **Den Zustand „in keinem Raum" gibt es nicht
mehr.** Jede Location trägt einen **reservierten Raum** mit fester Id
`__ground__` (`world.GROUND_ROOM_ID`) — die Fläche, die kein anderer Raum
einnimmt. Der Server bringt ihn mit (Einmal-Migration, danach
`ensure_ground_room` bei jedem Schreiben); der Autor legt ihn nie an und
kann ihn nicht löschen, nur benennen.

- **Keine Geometrie.** Die Grundfläche trägt kein `layout` und damit kein
  Rezept (`compose_recipe` liefert ohne Layout `None`). Sie taucht in
  **keiner** Platte, keiner Wand und keinem `rooms[]`-Block des Szenen-
  Rezepts (§ B1) auf und wird nie als Fläche gezeichnet. Sichtbar ist sie
  als das, was ohnehin unter den Räumen liegt: **das Weltgelände selbst**,
  mit der Bodenart, die der Layer-Bake dort schneidet (§ A16.7). Bis v6
  Nr. 12 war das eine Etagenplatte, die nur mit einem Grundriss
  (`map3d.outline`) entstand; heute ist der Boden immer da — ohne Grundriss
  gibt es in der Detailszene keine
  Etagenplatte, und das Boden-Kind wird dort nirgends sichtbar.
- **Adressiert wird sie wie jeder Raum, über ihre Id.** `GET /play/scene`
  führt sie in `rooms[]` mit `is_ground: true`; **von dort holen Clients die
  Id** — die reservierte Konstante bleibt Server-Sache und wird in keinem
  Renderer nachgebaut. `POST /play/enter-room` bildet ein leeres `room_id`
  auf sie ab und schickt sie durch dieselbe Regel-Prüfung wie jeden anderen
  Raum: eine Block-Regel kann auch die Grundfläche sperren. Nennt
  `POST /play/enter-room` eine `room_id`, die nicht zur aktuellen Location
  gehört, antwortet der Server mit **409** `{"reason": "not_in_location", "location_id": <aktuelle id oder "">}` (vorher 400).
- **Name am Raum**, wie bei jedem anderen; ohne Namen greift überall dasselbe
  übersetzte Wort (`get_ground_name`). Das frühere Location-Feld
  `ground_name` ist ersatzlos weg.
- **Ankommen:** `entry_room` ist damit **optional** — gesetzt = man kommt
  dort an, leer = man kommt auf der Grundfläche an. Das gilt **nur** für
  Reise, Teleport, Scheduler, Bewegungs-Skills und Admin-Versetzung
  (`world.get_arrival_room_id`), niemals als Austrittsregel und nicht beim
  freien Hineinlaufen (dort entscheidet `boundary_entry.room_at_point`,
  § B1 Nr. 13).
  **Seit 2026-09-28** schlägt der ANGEFRAGTE Raum einer Reise die
  Ankunftsregel:
  `start_journey(…, target_room=, target_pose=)` legt ihn auf die Reise
  (SetLocation „Cafe, Hauptraum", Auto-Schlaf mit `home_room`), und die
  Ankunft (`travel_engine._requested_room`) nimmt ihn, wenn er noch ein Raum
  des Ziels ist und `check_access` ihn erlaubt — sonst gilt die Regel oben,
  ein verweigerter Raum mit `access_denied`-Tagebucheintrag. Vorher lief jede
  NPC-Reise auf die Grundfläche, auch wenn ein Raum genannt war.
- **Hörweite gewöhnlich.** Wer auf der Grundfläche steht, ist in einem Raum
  wie jeder andere und hört nicht mehr in geschlossene Räume hinein — die
  sichtbarste Verhaltensänderung dieses Umbaus.
- **Für Renderer heißt das:** eine Figur, die in keinem Raum-Umriss liegt,
  steht auf der Grundfläche, nicht „nirgends". Die Raum-Heuristik hat damit
  ein gültiges Ziel statt eines Lochs (Client, `groundRoomId` aus dem
  Payload) — vorher behielt sie den Raum der VORIGEN Location.
- **Gezeichnet wird eine Figur auf der Grundfläche an ihrem eigenen `pos`**
  (seit 2026-11-07), auf der Bodenhöhe dort. Die Grundfläche hat keinen Umriss
  und keinen Mittelpunkt (§ A13a) — der Server-Punkt ist die einzige Stelle,
  an der sie stehen kann. Erkannt wird sie am `is_ground` der Raumliste von
  `/world/locations?view=3d`. Nur ohne `pos` bleibt der Ersatzplatz vor dem
  Gebäude bzw. der Ring auf dem offenen Platz. Vorher stand JEDE Figur der
  Grundfläche dort, und der Client zeigte zwei Figuren nebeneinander, die der
  Server 25 m auseinander führte: Was man sah, war nicht mehr, wen man
  ansprechen kann. Leiter und Vektoren: Browser-Szene `npcPlacement.ts` (E3 gelöscht),
  `native/Core/Figures/NpcPlacement.cs`, `shared/test-vectors/npc_placement.json` [6].

### A13a. Die Grundfläche trägt einen REDUZIERTEN Grundriss

Programm „Prop-Welt statt Dioramen", Etappe 2 Nr. 1. **Die Grundfläche bleibt
ohne Geometrie — aber nicht mehr ohne Inhalt.** Der Hof einer Location war
prop-frei, weil „kein Layout" bisher auch „keine Platzierungen" hieß; die
beiden Sätze sind ab hier getrennt. Der Raum `__ground__` DARF ein Layout
tragen, das AUSSCHLIESSLICH aus `props[]` und `markers[]` besteht (samt der
Streufelder einer Platzierung). Der Satz aus § A13 „die Grundfläche trägt kein
`layout`" ist genau in diesem Umfang überschrieben; alles andere dort bleibt
wörtlich gültig.

- **Der Rahmen ist die Location, nicht der Raum.** Die Grundfläche hat kein
  Rechteck und damit keine Minimal-Ecke, an der etwas hängen könnte:
  `props[].at` und `markers[].at` sind **lokale Meter der Location** —
  derselbe Rahmen, in dem `map3d.boundary` liegt (§ A1.1, Präambel v6 Nr. 2).
  Kein `x/y/w/d`, kein `outline`/`outline_curves`, keine `openings`, keine
  `surfaces`, kein `level`, kein `model_at`/`rotation`/`floor_offset_y` und
  keine Raum-Flags (`always_visible`, `no_walls`, `clip_model`).
- **Der Sanitizer wirft den Rest weg, nicht das Ganze**
  (`world_ops._sanitize_ground_layout`): ein für die Grundfläche gesendetes
  Geometriefeld wird verworfen und **protokolliert** (eine Zeile, die die
  Felder nennt) — die Platzierungen bleiben stehen. Sonst gelten dieselben
  Regeln wie für jeden Raum: Zentimeter-Rundung, ±500-m-Klemmung, ≤ 100
  manuelle Platzierungen, Σ `scatter_count` ≤ 120, ≤ 50 Marker. Ein Layout
  ohne Props UND ohne Marker ist kein Layout und wird entfernt.
- **Im Rezept bleibt sie geometrielos.** Die Grundfläche liefert weiterhin
  KEINE Platte, KEINE Wand, KEINEN `rooms[]`-Block (§ B1), keine Türschwelle
  und keinen Beitrag zu `outdoor_rooms`; ihr Rezept trägt `is_ground: true`
  und eine leere `outline`. Was sie liefert, sind Einträge in `models[]`
  (role `prop`) und in `markers[]` — wie bei jedem Raum, nur mit `at` =
  lokaler Meter **verbatim** (Ankerrahmen = Location, keine Minimal-Ecke
  addiert) und ohne Plattenaufschlag: `bottom_y` rechnet wie bei einem
  Außenraum ohne `ROOM_PLATE_TOP`.
- **Sie steht auf dem Gelände.** Wo eine Location ein Relief trägt, IST die
  Grundfläche das Gelände: sie zählt zu den `relief_rooms`, ihre Props und
  Marker werden am eigenen Anker angehoben (derselbe `lift`-Sampler wie bei
  einem Außenraum), und sie flacht das Höhenfeld nirgends ab — sie steuert
  keinen flachen Hull bei.
- **Streuung hält die Boundary ein.** Keep-in ist das Boundary-Polygon der
  Location (konkav zugelassen; ohne gezeichnete Boundary keine Fläche und
  damit keine Streuung), Keep-out sind die Hüllen der Räume auf Ebene 0, die
  Eintrittszonen der `boundary_openings` und die eigenen Marker — dieselbe
  Mechanik wie im Raum, nur ein anderer Rahmen.
- **Spielmechanik unverändert.** Anstand, Regeln, Hörweite, Ankommen und
  Benennung der Grundfläche berührt das alles nicht: sie bleibt der Raum aus
  § A13.
- **Editor:** der Grundriss-Editor bietet die Grundfläche als eigenes Planziel
  an („Yard"); sichtbar ist die Boundary als ihre Fläche, bedienbar sind
  Prop-, Marker- und Streuwerkzeuge — Raumgeometrie (verschieben, skalieren,
  drehen, Umriss, Öffnungen, Oberflächen, Raummodell) ist dort abgeschaltet.
- **Möblieren:** ein Furnish-Auftrag darf die Grundfläche als Ziel haben; der
  Solver rechnet dort in lokalen Metern der Location über dem
  Boundary-Polygon, mit den Eintrittszonen der Boundary-Öffnungen als
  Sperrzonen. **Adressiert wird so ein Auftrag über eine zusammengesetzte
  Id** — `__ground__@<location_id>` —, denn die reservierte Raum-Id ist die
  einzige, die nicht welteindeutig ist; aus demselben Grund weist
  `GET /play/rooms/__ground__/recipe` mit 400 ab: den Hof liefert
  `GET /play/locations/{id}/scene`.

### A13b. Der Flur einer Etage ist ein Raum

Spezifikation `docs/superpowers/specs/2026-09-09-etagen-flur-design.md`. **Was
auf einer Etage kein Raum ist, ist ihr Flur — nicht der Hof.** Jede GENUTZTE
Etage einer Location trägt deshalb einen zweiten **reservierten Raum** mit
fester Id `__floor__<level>` (`world.floor_room_id` / `floor_room_level` /
`is_floor_room`), gebaut nach demselben Gesetz wie die Grundfläche aus § A13:
der Server bringt ihn mit, der Autor legt ihn nie an, löscht ihn nie und kann
ihn nur benennen. Vorher hatte die Fläche zwischen den Räumen einer Etage
zwar Platte und Wände (§ A6), aber keine Identität: eine Tür ohne Ziel riss
dort ein Loch in die Hülle, und wer auf dieser Etage keinen Raum hatte, fiel
auf die Grundfläche zurück — die per Definition Etage 0 ist.

- **Wann er existiert.** „Genutzt" heißt: mindestens ein Raum MIT Layout steht
  auf dieser Etage (`world.floor_levels`; die reduzierte Grundflächen-Ebene aus
  § A13a trägt kein `level` und zählt nie mit). Jede Etage ≠ 0 bekommt ihren
  Flur immer, **Etage 0 nur auf Opt-in**: ohne `map3d.ground_corridor` bleibt
  das Erdgeschoss-Komplement der Hof (gespeichert wird nur das ausdrückliche
  `true`, `world_ops._sanitize_map3d`). Der Abgleich läuft bei jedem
  Schreiben, das die Raumliste oder `map3d` anfasst, und in beide Richtungen
  (`world.ensure_floor_rooms`): eine
  Etage, die ihren ersten Raum bekommt, bekommt den Flur, eine, die ihren
  letzten verliert, verliert ihn — und wer in dem verschwundenen Flur stand,
  landet auf der Grundfläche (`evict_rooms_to_ground`: Charaktere UND
  Äußerungen, erst NACH dem Speichern, nie gegen eine Liste, die den Flur noch
  hat). Ein vorhandener Eintrag wird nie angefasst; ein Flur, den eine
  eingereichte Raumliste vergessen hat, kommt mit seinem gespeicherten Namen
  zurück. Den Bestand holt die Einmal-Migration (`migrate_floor_rooms_once`,
  Marker `migration.floor_rooms_v1`) nach — sie nennt **je Location im
  Boot-Log**, wie viele Flure sie angelegt hat und wie viele Türen jetzt in
  einen Flur führen.
- **Keine Geometrie, kein Layout.** Der Flur ist das Komplement der Räume
  seiner Etage: seine Platte und seine Hülle sind die der Location, er hat
  weder Rechteck noch Umriss noch Öffnungen. Ein für ihn gesendetes `layout`
  wird verworfen und protokolliert (`world_ops._sanitize_rooms_layout`), der
  Grundriss-Apply verwirft einen Flur-Eintrag mit der Warnung `reserved_room`
  (`layout_apply`), und eine reservierte Id auf einem NEUEN Raum weist die
  Location-Schreibroute mit **400** ab („reserved for the storey corridor").
  Der Befund `rooms_without_layout` (§ B1) überspringt ihn wie die
  Grundfläche, und `GET /play/rooms/{room_id}/recipe` antwortet für Grund- wie
  Flur-Ids mit **400**: beide liefert `GET /play/locations/{id}/scene`.
- **Name am Raum**, wie bei jedem anderen; ohne Namen greift überall derselbe
  übersetzte Standard (`world.get_floor_name` über
  `floor_room_display_name`): Etage 0 „Hallway", Etage −1 „Corridor
  (basement)", tiefer „Corridor (basement {n})", darüber „Corridor (floor
  {n})". Die reservierte Id erscheint damit in keinem Prompt und in keinem
  Chip.
- **Die Türregel: eine Tür ohne Ziel führt in den Flur**
  (`scene_recipe._doorways`). Auf einer Etage MIT Flur bekommt eine
  `door`/`passage`, deren Autor kein `to` gesetzt hat, den Flur als ZWEITEN
  Raum — entschieden NACH der Deduplizierung und nur, wenn kein Nachbar
  dieselbe Lücke beansprucht (die gespiegelte Kopie einer Trennwand-Tür nennt
  ihren eigenen Raum und gewinnt).
  Damit ist `outside` dort `false`: **kein Loch in der Hülle** (§ A6); eine
  solche Tür zählt damit auch nicht mehr als Gebäudeeingang — ein Erdgeschoss
  mit Diele meldet also `no_building_entrance` (§ B1), bis eine seiner Türen
  `to: "outside"` trägt oder es seine Hüllentür aus § A13c hat. Auf
  Etagen ≠ 0 fragt der Befund ohnehin nie. Die ausdrückliche Außentür heißt
  weiterhin `to: "outside"`, und eine Etage OHNE Flur behält die alte Regel —
  eine unbeschriftete Tür ist dort eine richtige Außentür.
- **Der Anker steht im Rezept, nicht im Raum.** Ein Flur hat keinen Grundriss,
  also keine Mitte, die ein Client herleiten könnte:
  `GET /play/locations/{id}/scene` liefert sie fertig in `corridors[]`
  (`{room_id, level, anchor}`), deterministisch in vier Stufen —
  Fahrstuhl-Haltepunkt, sonst Treppen-Pad dieser Etage, sonst der freieste
  Punkt eines 0,5-m-Rasters (Gleichstand: kleinstes x, dann kleinstes z), sonst
  der Mittelpunkt des Grundrisses plus dem Befund `corridor_without_floor` in
  `problems[]`. Wortlaut, Bedingungen und Handrechnung stehen in **§ B1**; die
  Szenen-`signature` nimmt die Flur-Etagen als eigenes Token auf, damit ein neu
  entstandener oder verschwundener Flur die Clients wirklich neu laden lässt.
- **Ankommen:** `entry_room` darf von den reservierten Fluren **nur
  `__floor__0`** sein — man kommt in der Diele an, nie in einem Kellerflur;
  jede andere Flur-Id wird beim Speichern verworfen (`world.valid_entry_room`,
  geprüft NACH dem Flur-Abgleich, damit ein Schreibvorgang das Opt-in und die
  Diele als Ankunftsraum in einem Zug setzen kann). Alles Weitere zur
  Ankunftsregel: § A13 und § B1 Nr. 13.
- **Spielmechanik gewöhnlich.** Betreten, Hörweite, Anstand und Regeln
  behandeln den Flur wie jeden anderen Raum: er wird über seine Id betreten,
  `check_access` prüft ihn mit, eine ortsweite Block-Regel sperrt ihn mit —
  eine raumgenaue muss ihn nennen, genau wie die Grundfläche.
- **Die anderen Server-Verbraucher behandeln ihn wie die Grundfläche.**
  Export/Import behalten die reservierte Id unverändert (`content_io`;
  umbenannt käme der Flur als gewöhnlicher Raum an, und `ensure_floor_rooms`
  hängte einen zweiten, leeren daneben), die Raumliste des World-Dev-Prompts
  lässt ihn weg (er ist kein Planziel), und `describe_room` legt nie einen an
  und zählt ihn nicht gegen `max_custom_rooms`, DARF ihn aber beschreiben:
  gematcht wird über seinen Anzeigenamen in der Sprache des Charakters
  (Englisch bleibt im Vergleich, weil ein Modell das Wort schreibt, das es
  gelesen hat).
- **Für Renderer heißt das** (Phase 2, noch nicht gebaut): einen Flur erkennt
  man an `is_floor` und `level` des Spieler-Payloads (§ A14), **nie** an der
  Konstante — die reservierten Ids bleiben Server-Sache wie bei der
  Grundfläche. Figuren dieses Raums stehen am `anchor` aus `corridors[]`,
  Fahrstuhl und Treppe führen dorthin, der Etagenfilter zählt den Flur als
  Raum seiner Etage, und ein gesperrter Flur ist kein Wechselziel — wie eine
  gesperrte Grundfläche.
- **Die Haustür in der Diele steht in § A13c.** Ein Flur hat keine Wände und
  damit keine Öffnungen; ein Erdgeschoss mit Diele trägt seine Außentür an der
  HÜLLE (`map3d.hull_openings`).

---

### A13c. Hüllentüren

Spezifikation `docs/superpowers/specs/2026-09-09-etagen-flur-design.md` § 6.
**Eine Hüllentür ist eine Tür, die auf dem Gebäudeumriss selbst gezeichnet
ist und in den Flur der Etage führt.** Sie schließt die Lücke, die § A13b
aufmacht: der Flur ist das Komplement der Räume seiner Etage, hat also weder
Rechteck noch Wände noch Öffnungen — ein Erdgeschoss, dessen ganze Front Diele
ist, hatte damit keine Wand, in die seine Haustür gehört. Die Tür sitzt
deshalb nicht in einem Raum, sondern in der Hülle.

- **Gespeichert wird sie in `map3d.hull_openings`**, einer Liste von
  `{level, edge, at, width_m, height_m, type, door_prop?, hinge?}` —
  dieselben Felder wie eine Raumöffnung, plus die Etage. Der Sanitizer
  (`world_ops._sanitize_map3d`) reicht jeden Eintrag durch `_sanitize_opening`
  und setzt danach drei eigene Regeln: **höchstens 8** je Location, `level`
  ganzzahlig (unlesbar ⇒ Eintrag verworfen und protokolliert), und `edge` MUSS
  ein **Kantenindex** sein. Ein Buchstabe („N/S/E/W") wird verworfen und
  protokolliert, wie bei den Grenz-Durchgängen: die Buchstaben benennen die
  Seiten eines Raum-Rechtecks, eine Gebäudekontur ist ein Polygon. `edge` ist
  der Index in den **aufgelösten** Etagengrundriss (`level_outlines`-Kaskade,
  § A6; Kante i = Punkt i → i+1), `at` der Bruchteil entlang dieser Kante.
  Ob die Etage überhaupt einen Flur hat, weiß der Sanitizer nicht — das ist
  eine Tatsache der Raumliste, nicht von `map3d` — deshalb entscheidet das
  erst der Composer, mit einem Befund.
- **Geschnitten wird auf der autorierten Kante, ohne Projektion.** Eine
  Raumtür wird entlang ihrer eigenen Außennormale auf die Kontur geschossen
  (`_contour_hit`), weil sie irgendwo im Gebäude steht; eine Hüllentür steht
  schon auf der Kontur, Kante und Position sind GEGEBEN. Der Composer
  (`scene_recipe._hull_doorways`) reicht beides intern als fertigen Treffer an
  `_contour_walls` weiter — das Loch landet exakt auf der gezeichneten Kante,
  ohne Toleranz und ohne dieselbe Zahl zweimal herzuleiten. Geklemmt wird wie
  bei jeder Raumöffnung: die lichte Breite gegen die Kantenlänge, die Position
  so weit hinein, dass das Loch ganz auf der Kante bleibt, die lichte Höhe
  gegen die Wandhöhe (darüber der Sturz als eigener `walls`-Eintrag).
- **Im Payload ist sie ein gewöhnlicher `doorways[]`-Eintrag** (§ B1) mit zwei
  zusätzlichen Feldern:
  - `hull: true` — diese Schwelle ist aus der HÜLLE geschnitten, nicht aus
    einer Raumwand. Wer fragt, wessen Wand das war: niemandes, sie IST die
    Wand.
  - `outward_normal: [nx, nz]` — die Außennormale der Kante, mit derselben
    Flächenformel gemessen, aus der `_contour_walls` seine Windung nimmt. Sie
    steht im Payload, weil es hier keinen durchbohrten Raum gibt, an dessen
    Hülle ein Konsument die Außenseite ablesen könnte.

  `along` ist die **Kantenrichtung a→b**, nicht die Richtung einer Raumwand,
  und `rooms` enthält genau einen Eintrag: den **Flur** der Etage — einen Raum
  ohne Wände. `outside` ist `true`. Beides zusammen bestimmt Angel und Blatt:
  ein autoriertes „left" ist das Ende, aus dem die Windung des Umrisses kommt,
  und das Türblatt hängt in einem Stück der HÜLLE statt in einer Raumwand,
  weil der Flur keine hat. Der Türschwung folgt `outward_normal` (§ B1
  `models[].door.swing`) — eine anders gewickelte Kontur dreht das Vorzeichen
  mit, damit das Blatt in beiden Fällen nach außen aufgeht.
- **Nicht gegen Raumtüren dedupliziert.** Eine Hüllentür durchbohrt keine
  Raumwand, ist also nie der zweite Kandidat derselben Lücke; sie wird
  angehängt, nachdem die Raumtüren fertig verschmolzen sind. Wird sie auf
  dieselbe Strecke gezeichnet, auf die schon die Außentür eines Raums
  projiziert, überlappen sich die Löcher und zwei Blätter stapeln sich — das
  verhindert der Editor (1-Meter-Regel unten); der Composer stellt dazu
  KEINEN Befund, weil „zu nah an einer anderen Tür" keine nicht-willkürliche
  Schwelle hat.
- **Zwei Befunde** (§ B1 `problems[]`, beide mit `level`):
  - `hull_opening_without_corridor` — die Etage hat keinen Flur-Raum (auf
    Etage 0 also: das Opt-in `map3d.ground_corridor` fehlt). Die Tür würde die
    Hülle auf eine Etage öffnen, auf der niemand ankommen kann; sie wird
    verworfen. Einmal je Etage, nicht je Tür — der Satz trüge sonst zweimal
    dasselbe.
  - `hull_opening_off_the_outline` — die Tür nennt eine Kante, die der
    Etagengrundriss nicht (mehr) hat: kein Umriss, ein Index außerhalb, oder
    eine Kante der Länge 0. Einmal je Tür, mit der genannten `edge`, damit ein
    neu gezeichneter Umriss die Tür des Autors nicht wortlos verschwinden
    lässt.

  Ein **Fenster** ist der eine stille Fall: es ist per Definition keine
  Schwelle (`_WALKABLE_TYPES`), und die Hülle kennt keine Brüstung — es gibt
  nichts zu melden und nichts zu reparieren.
- **`no_building_entrance` zählt sie mit.** Eine Hüllentür auf Etage 0 ist
  eine `outside`-Schwelle auf Etage 0 wie jede andere, also beantwortet sie
  den Befund ohne eine eigene Regel. Ein Erdgeschoss mit Diele meldet ihn
  damit so lange, bis es entweder eine Raumtür mit `to: "outside"` oder eine
  Hüllentür hat (§ A13b, Türregel).
- **Editor** (Grundriss-Werkbank): im Streifen der Etage ein Werkzeug „Door on
  the building outline", sichtbar **nur auf Etage 0 und nur mit
  eingeschaltetem `ground_corridor`** — auf jeder anderen Etage gibt es keine
  Diele, in die die Tür führen könnte, und das Opt-in liegt im Etagen-Reiter,
  nicht im Plan. Ein Klick auf die Kontur wird zum nächstliegenden
  Kantenlot und setzt `edge`/`at`; der Streifen bearbeitet danach Typ, Breite,
  Höhe, Kante, `at`, Tür-Prop und Angel. Zwei Ablehnungen, beide als Hinweis
  unter dem Plan (kein `window.alert`): mehr als **8** Türen, oder eine Tür
  **näher als 1 m** an einer anderen nach außen führenden Tür derselben Etage
  (Hüllentüren des Entwurfs eingeschlossen — die Vorschau ist entprellt, sonst
  landeten zwei schnelle Klicks beide).
- **Renderer lesen nur.** Türmarker, Schwelle, Türblatt und Türschwung nehmen
  den `doorways[]`-Eintrag, wie sie jeden anderen nehmen; nichts davon prüft,
  ob `rooms[0]` ein Raum mit Rechteck ist, und das Sperr-Gatter (§ A14) fragt
  ohnehin nur Raum-Ids — ein gesperrter Flur färbt seine Hüllentür rot und
  hält ihr Blatt zu, wie bei jedem anderen Raum. Mit derselben Ausnahme wie
  dort: der Raum, in dem der Avatar gerade STEHT, ist von der Sperr-Optik
  ausgenommen, also bleibt die Hüllentür aus dem gesperrten Flur heraus
  gesehen offen — eine Regel gegen das Betreten sagt nichts über das
  Verlassen. Die Schwelle hängt an der
  **Etagengruppe der Kachel**, nicht an einer Raumgruppe — eine Hüllentür
  braucht also keine. Wer aus dem Flur ins Freie läuft, geht durch sie
  (`roomDoor('__floor__<level>')` findet sie als dessen Außentür), und wer
  durch sie hineinläuft, steht im Flur — das entscheidet die
  Raumwechsel-Regel aus § A13b (kein Rechteck hält die Figur, Etage 0, innen
  im Etagenumriss), nicht die Tür. **Türen auf dem Gebäudeumriss (Etage 0)
  SIND Ein- und Ausgänge des Gebäudes** (für `__floor__0`, genau wie
  Raum-Außentüren mit `to: "outside"` für ihren jeweiligen Raum, § B1 Nr. 13 /
  § A15); `boundary_openings` sind ausschließlich Tore in einem Zaun um das
  Grundstück, niemals Gebäudeeingänge.

---

## A14. Der Sperr-Zustand kommt vom Server

`plan-betreten-und-tueren.md` § 5. **Der Server sagt WAS gesperrt ist, der
Client sagt WIE es aussieht.** Beide Spieler-Payloads tragen den Zustand
fertig, samt der Begründung in der Sprache des Spielers; kein Renderer leitet
je eine Sperre selbst ab.

- **`GET /play/scene` → `rooms[]`** (der Spieler-Payload, § A13) — jeder
  Eintrag `{id, name, is_entry, is_ground, is_floor, level, enterable,
  reason}`. `enterable` kommt aus demselben `check_access`, mit dem
  `POST /play/enter-room` ablehnt (`world_ops.build_avatar_rooms`), also
  können angebotener und akzeptierter Raum nicht auseinanderlaufen; `reason`
  ist der Satz der Regel und leer genau dann, wenn der Raum offen ist.
  `is_floor` markiert den Flur einer Etage (§ A13b) so, wie `is_ground` die
  Grundfläche markiert. `level` ist die Etage des Raums: sein Layout-Level,
  `0` für die Grundfläche, `null` für einen Raum ohne Layout — Clients
  brauchen die Etage eines geometrielosen Raums und leiten sie nicht selbst
  her.
- **`POST /play/pos` → Absage-Payload** — die Reihenfolge der Gates ist die
  Begründung, die der Spieler liest: EXIT (`boundary_entry.may_leave` +
  `check_leave`) vor ENTRY (`boundary_entry.may_enter` — Tor-Nähe bei
  eingezäuntem Grundstück, Außentür-Nähe beim Betreten eines ummauerten
  Raums — plus `accessible_when` und `check_access`), erste Absage
  gewinnt. Die Kette steht ausgeschrieben in **§ A15**. (Der frühere
  Himmelsrichtungs-Kompass `GET /world/avatar/neighbors` ist mit dem
  Kachel-Schritt zusammen gestrichen — auf einer Meter-Karte gibt es keine
  vier Pfeile mehr, die man vorab beurteilen könnte.)
- **Trennlinie:** der Sperr-Zustand gehört EINEM Avatar in EINEM Moment und
  steht deshalb **niemals** im signatur-gecachten Szenen-Rezept (§ B1) — das
  ist für alle dieselbe Geometrie. Clients binden ihn zur Render-/
  Interaktionszeit **über die Id**.
- **Was die Renderer daraus machen** (reiner Sicht-Zustand, bewusst nicht
  geteilt; seit E3 nur noch der native Client, `native/Core/Embody/Locks.cs`): er zeichnet eine Türschwelle verschlossen, wenn ein Raum
  auf der ANDEREN Seite gesperrt ist — die Zuordnung läuft über
  `doorways[].rooms`, und der Raum, in dem der Avatar gerade steht, ist von
  der Beurteilung ausgenommen (eine Regel gegen das Betreten sagt nichts über
  das Verlassen, sonst wirkte jeder eigene Raum als Käfig). Die
  Raumwechsel-Heuristik schlägt gesperrte Räume nicht vor (der eigene bleibt
  Kandidat, sonst liefe die Figur im Stehen hinaus), und das
  „Betreten"-Angebot nennt beim gesperrten Ziel den Server-Satz, statt zu
  schweigen.

---

## A15. Plausibilitäts-Meldung — `POST /play/pos` — Melderegel seit 2026-12-08 (Client-Ausführung E4)

*Freies Laufen seit 2026-08-09 (Seamless World E4); seit der Client-Ausführung
E4 eine Ereignis-Meldung statt eines Positionsstroms.*

**Die Meter-Welt hat keine Zellen, also auch keinen Kompass-Schritt.** Der
Client läuft die Figur selbst und **meldet**, wo sie steht; der Server fragt
nicht mehr pro Kante um Erlaubnis, sondern **beurteilt einen gemeldeten
Punkt** auf Plausibilität. `POST /world/avatar/step` ist mit E3 gelöscht und
hat hier keinen Nachfolger pro Richtung.

**Request** `{"x": <metres>, "z": <metres>, "reason": <grund>, "yaw": <radians>, "dir": <radians>, "seq": <number>, "t_ms": <ms>, "session": <token>}` ·
**Antwort** `{ok: true, pos: {x, z}, location_id, room_id}`.

**`reason` (Pflicht)** — warum der Client meldet; fehlt es oder ist es
unbekannt: 400 `"reason must be one of stop, room, action, tick, location"`
(geprüft nach den Stempelfeldern). Jede Meldung mit gültigen Feldern wird je
Grund gezählt (`hot_path client_exec_pos_reasons`, Zeilen
„`/play/pos` <grund>/min" in `scripts/measure_client_execution.py`).

| `reason` | Wann der Client meldet |
|---|---|
| `stop` | die Figur hält an (unter 0,1 m/s für 0,3 s), am Ende eines Möbel-Auftrags, beim Beenden des Clients |
| `room` | nach einem vom Client entschiedenen Raum-/Stockwerkswechsel, nach der `ok`-Antwort von `/play/enter-room` |
| `action` | vor einer Möbel-Reservierung (vor dem Start des lokalen Auftrags) und als erste Meldung nach der Übernahme einer Server-Reise durch eine Laufeingabe (§ A11 „Avatar with its own journey“) |
| `tick` | beim Laufen, frühestens 2,0 s nach der letzten Sendung |
| `location` | der Fußabdruck unter der Figur wechselt — trägt den Grenzpunkt (Punkt und `t_ms` des Samples, in dem der Wechsel erkannt wurde) |

Zwischen zwei Sendungen liegen beim Client mindestens 0,25 s; ein fälliges
Ereignis innerhalb dieses Abstands wird verschoben, nie verworfen. Während
eines Möbel-Auftrags gilt die Einschränkung aus § A11b. **Während der eigenen
Reise meldet der Client nichts** (seit plan E6, Entscheidung 9; Abweichung von
Spec 5h „meldet an Location-Grenzen und beim Halt“): Eintritt und Ankunft leitet
der Server selbst ab (Sonder-Beats, § A11), und eine angenommene Meldung beendet
die laufende Reise — diese Regel bleibt als Netz. Ein Party-Follower meldet
ebenfalls nichts (Absage 1 unten).

**Die Meldung in der Weltkarten-Zeile.** Jede akzeptierte Meldung wird mit
Zähler, technischer Sendezeit und Grund vermerkt; die Zeile des Avatars trägt
sie als `pos_report` (§ A1.4), solange `pos` der gemeldete Punkt ist. Damit
zeichnen die ANDEREN Clients einen fremden Avatar zwischen zwei Meldungen
(Gleiten, höchstens 2,0 s Extrapolation) statt ihn sprunghaft zu setzen.

**Server-Drossel nach Grund:** ein `tick` braucht 1,5 s Abstand zur letzten
AKZEPTIERTEN Meldung (`_POS_REPORT_INTERVAL_S`), jeder andere Grund 0,2 s
(`_POS_EVENT_INTERVAL_S` — 50 ms unter dem Client-Abstand, damit ein pünktlich
gesendetes Ereignis nicht am Uhren-Jitter hängen bleibt). Eine Konstante je
Grund; ein `tick` 0,3 s nach einem Ereignis ist gedrosselt, ein Ereignis wartet
nie auf das `tick`-Intervall.

**Kein Server-Standpunkt beim gelaufenen Raumwechsel** (Entscheidung 5b):
Ein Ortseintritt über `/play/pos` mit `entry_room` und ein
`POST /play/enter-room` mit `{"room_id": …, "walked": true}` (der native
Client nach einem Türdurchgang, gefolgt von der `room`-Meldung) schreiben nur
den Raum; der gemeldete Punkt behält seine Herkunft `(session, seq)`.
`enter-room` OHNE `walked` (der HUD-Knopf „Follow", der keine Figur bewegt)
setzt den Avatar wie bisher auf einen freien Punkt im Zielraum (Herkunft
`null`, der Client übernimmt ihn) — sonst widersprächen sich Raum und Punkt.
Mitgezogene Party-Follower bekommen immer einen Standpunkt.

**Ein frei laufender Avatar-Leiter zieht seine Follower in Formation mit**
(plan E7 Task 7, Entscheidung 7; `app/core/party_trail.py`). Jede AKZEPTIERTE
Meldung eines Party-Leiters kommt — innerhalb der Avatar-Sperre, nach dem
Raumwechsel — auf seine Spur (Punktabstand 0,25 m, eine Lücke über 10 m beginnt
eine neue Spur, die letzten 20 m bleiben; die Zahlen von `FollowTrail`), und
die freien Follower werden auf ihre Formationsplätze dahinter geschrieben
(`formation_slot`/`slot_point` wie bei der Reise, § A11b; Richtung einer Spur
ohne Segment = `dir` der Meldung, sonst ihr `yaw`). Geschrieben wird erst ab
**0,25 m Weg** seit dem letzten Schreiben; die erste Meldung eines Leiters
schreibt nur als `tick`. Beim `stop` werden die Follower **abgesetzt** (wie die
Ankunft einer Reise: ein Platz außerhalb des Leiter-Orts nimmt den gespiegelten
Platz vor dem Leiter, sonst den Leiter-Punkt, dann `stand_up`) und genau **ein**
`presence`-Push geht an den Ort und die Party (`sync_topics.party_settled`,
ohne Daten); ein zweiter `stop` am selben Punkt schreibt nichts — auch nicht,
wenn schon der erste `stop` die erste Meldung des Leiters war (sie gilt als
abgesetzt: ein Leiter, der steht und sich nur dreht, versetzt seine Follower nie). **Sitzende**
(`place`), **schlafende** und **beauftragte** Follower (eigener lebender
Bewegungsauftrag) bleiben, wo sie sind. Fehler werden geloggt, nie gemeldet —
die Meldung des Leiters bleibt angenommen. Der Client des Followers zeichnet
dessen Zeile über `follow` (§ A1.4); die geschriebenen Punkte haben keine
Herkunft.

**Report stamp: `session`, `seq`, `t_ms` (optional together).** The client
creates a random 32-character hex token on each page load (16 bytes from
`crypto.getRandomValues`, also available over HTTP), numbers reports from 1 within that session and records its monotonic
`performance.now()` at send time. This identifies delayed reports even if the
server processes them after the client's 8 s request deadline.

| Field | Validation |
|---|---|
| `session` | String matching `^[A-Za-z0-9_-]{8,64}$` |
| `seq` | Integer from 1 to 2^31−1; booleans and fractional numbers are rejected |
| `t_ms` | Finite number ≥ 0; booleans are rejected |

**`yaw` (optional):** the avatar's facing in radians, view vector
`(sin yaw, 0, cos yaw)` in world x/z. A finite number (booleans and non-finite
values return 400), stored normalised to [−π, π] with the accepted point and
returned as `yaw` on the avatar's worldmap row (§ A1.4). Omitted or null keeps
the stored facing; a refused, stale or throttled report stores nothing.

Omitting all three fields preserves unstamped reporting: server elapsed time,
no ordering check, and a null position origin. Sending only some fields, an
explicit null, or any invalid value returns 400.

The server keeps the current session, its highest accepted sequence and a set
of retired sessions per avatar, under the avatar lock. An unknown token takes
over immediately: it retires the previous token and clears both timing
baselines and the accepted-sequence floor. Terrain and transition gates still
apply to the new session's first report. Retired sessions are silently dropped
with 200 `{ok: false, stale: true}`, without writing or sending a correction.
Within a session, `seq` ≤ the highest accepted number is always stale; ordering
never expires. An unstamped report clears only the client timing baseline,
not session ordering. With two tabs, the last **newly reporting** session wins;
the other tab's reports stay stale until it reloads.

These session sets live for the server process lifetime, without eviction.
After a server restart they are empty: the first report wins initially; at
most one subsequent takeover retires it and ends any exchange between two
open tabs. Each page load starts its own sequence at 1 with a new token.

For consecutive accepted reports of the same session, step allowance uses
`(t_ms - previous_t_ms) / 1000`, clamped to 0.25 s below
(`_POS_ELAPSED_FLOOR_S`, its own constant: clamped at the 1.5 s tick interval
every event would buy 3 × 1.5 × 1.5 = 6.75 m) and 30 s above. An unstamped report uses server monotonic elapsed time.

**Client reconciliation (plan E4 decision 5).** The server writes `pos_session` and `pos_seq`
with the accepted position. Every other position writer clears both. The world
map's avatar row contains position, origin and validated journey from one SQL
snapshot; every other row has `pos_origin: null`. The client keeps no echo ring:
a row WITH an origin is the server's copy of a report and never moves the avatar.
A row WITHOUT origin is a point the server set (admin move, spawn, arrival room,
follower setter) and is adopted ONCE (`ServerPoint.Adopt`): a hard snap, with its
room/storey, when it differs from the last adopted server point by more than
0.01 m and from the shown figure by more than 0.05 m. While the avatar holds a
furniture order, during the grace from the order's end — or from standing up off
a place, whose release writes a stand point without origin — until the answer to
the immediate `stop` report, and for a poll asked before the answer to the last
accepted own report arrived, such a row is only remembered as the last adopted
point, never snapped. A refusal's `pos` is a hard snap too (during a furniture
order only the report rule's base moves). Polls asked before the latest own room
change, correction or seat change are ignored; seat, pair and ride locks defer a
server point to the next poll. A teleport during a walk arrives as the `cancel`
order with `snap: true`.

**Die Gate-Kette, in genau dieser Reihenfolge** (jede Absage trägt
`{reason, message, pos, location_id}`, wobei `pos` der LETZTE GÜLTIGE Punkt
ist — der Client snappt die Figur darauf zurück, damit die beiden Sichten nie
auseinanderstehen):

| # | Prüfung | Absage |
|---|---|---|
| 0 | **Überholt** — eine andere Meldung DESSELBEN Avatars steckt schon im Handler. Der Server wartet nie darauf (das würde pro Meldung einen Threadpool-Worker parken und der Punkt wäre bis dahin ohnehin alt); STILL verworfen wie die Drossel, der Client meldet erneut | 200 `{ok: false, superseded: true}` |
| 1 | Party-**Follower** besitzt keine eigene Bewegung | 403 `party_follower` |
| 1a | **Möbel-Lauf in Annäherung** — der Avatar ist Mitglied eines Laufs mit `status: "approaching"` (Weg UND Einstieg): die Figur bewegt der Server. Eine Meldung in diesem Fenster kommt von einem Client, der den Lauf noch nicht kennt (die Zusage eines NPC startet ihn zwischen zwei Zustandsabfragen); STILL verworfen, kein Fehler-Toast, keine Korrektur. Wer weggehen will, bricht den Lauf über dessen eigenen Abbruch ab | 200 `{ok: false, server_owned: true}` |
| 2 | `x`/`z` sind endliche Zahlen | 400 |
| 2a | **Grund** — `reason` ist einer von `stop`, `room`, `action`, `tick`, `location` (nach den Stempelfeldern geprüft; gezählt wird jede Meldung mit gültigen Feldern — außer einer, die Nr. 1a schon vorher still verwirft: sie wird weder geprüft noch gezählt, der Client sendet dort keine) | 400 |
| 3 | **Nachzügler** — `seq` nicht neuer als die letzte akzeptierte Meldung; STILL verworfen, kein Fehler-Toast, keine Korrektur | 200 `{ok: false, stale: true}` |
| 4 | **Drossel nach Grund** — `tick` 1,5 s, jeder andere Grund 0,2 s seit der letzten AKZEPTIERTEN Meldung; Überschuss wird STILL verworfen, kein Fehler-Toast | 200 `{ok: false, throttled: true}` |
| 5 | **Schrittweite** gegen die vergangene Zeit seit der letzten AKZEPTIERTEN Meldung (Client-`t_ms`, unten auf 0,25 s geklemmt, sonst Serverzeit) | 409 `too_far` |
| 6 | **Location des Punktes** ableiten (`location_at_point`) — entscheidet Nr. 7 | — |
| 7 | Gelände `passability_at` am Punkt (§ A1.5) — **nur in der WILDNIS** (`location_id == ""`); NUR die Passierbarkeit, das Tempo wird hier nie geprüft | 409 `impassable` |
| 8 | **Location-Übergang** — EXIT vor ENTRY | 403 `leave_blocked` / `no_opening` / `no_door` (siehe unten) |
| 9 | **Hangprobe am Punkt** — nur wenn letzter UND gemeldeter Punkt in der WILDNIS liegen: Boden am Punkt gegen den Boden 1,0 m zurück in Laufrichtung (`dir`, optional, Radiant wie `yaw`: Richtung der letzten 0,25 m der Figur; ohne `dir` die Sehne vom letzten Punkt, aber nur bis 1,5 m — eine längere Sehne wird nicht geprüft), nur BERGAUF, über den vollen Meter gilt allein die Steigung (siehe unten). Im Fußabdruck entscheidet das Navmesh | 409 `too_steep` |

**Die Erlaubnis in Nr. 5 hat DREI Terme**, und der dritte ist keine
Verzierung:

```
allowance = max( 5 m,
                 3 × travel_speed_m_s × f × elapsed,
                 3 × 1,5 m/s × f × elapsed )
```

`f` is the avatar's `travel_speed` rule factor (`travel_engine.travel_pace_factor`) —
the very `travel_speed_factor` its worldmap row hands the client, which walks the
avatar at `1,5 m/s × f` (`play.pos_step_allowance`; `_POS_WALK_SPEED_M_S` = der native `NpcWalk.WalkSpeed`, seit 2026-12-17 1,5 m/s, davor 1,4, bis 2026-12-10 3,4 m/s). A 2.5× hero's honest reports
are therefore judged against 2.5× the distance; the 5 m floor stays unscaled.

Boden, **Reisetempo-Term** und **Lauf-Term**, alle in ECHTEN Sekunden. Bis
2026-11-05 trug der mittlere Term den Zeitfaktor der Spieluhr; seit Bewegung
in Echtzeit läuft (§ A11), ist `travel_speed_m_s` schon Meter pro echter
Sekunde und der Faktor fällt weg. Der dritte Term deckt das freie Laufen des
Spielers (1,5 m pro echter Sekunde; rennend 3,5), wenn das Reisetempo darunter liegt. Das Ganze ist eine **Anti-Teleport-Schranke, kein Präzisions-
Anticheat**; ohne Basislinie (frische Sitzung, Übernahme, Admin-Move) wird
der erste Punkt ungeprüft genommen.

**FOOTPRINT GEWINNT — FÜR DIE PASSIERBARKEIT (Nr. 6 vor Nr. 7, Entscheidung
2026-08-13, präzisiert durch Befund 3).** Gemaltes Gelände beurteilt, wo man
STEHEN darf, zwischen den Orten. Liegt der gemeldete Punkt in
IRGENDEINEM platzierten Fußabdruck (eigener wie fremder), entfällt der
Gelände-Check ganz — eine Location wird AUF die Welt gesetzt und erbt nicht
den Boden, den jemand darunter gemalt hat. Sonst wäre eine Halle auf einem
Felsplateau oder ein Dorf auf einer Insel im See ein Ort, in dem man keinen
Schritt tun kann und jede Meldung eine Absage bekommt (Abnahme-Befund B1);
das Tor eines Ortes sind seine Öffnungen und Regeln (Nr. 8), nie der Fels
darunter. Das ist zugleich die **Voraussetzung für das E8-Plateau**: dort
wird die Heightmap unter dem Fußabdruck planiert (sofern der Ort es
verlangt, § A16.4), und der Fels unter dieser Planierung darf die geebnete
Fläche nicht weiter sperren. Diese Passierbarkeits-Regel hängt NICHT am
`draws_built_floor` — sie gilt für jeden Fußabdruck.

Dieselbe Regel gilt im **NPC-Routing** (`nav_grid`): eine Zelle stirbt am
fremden Fußabdruck (SAT) oder am Gelände in ihrer Mitte — Letzteres nur
außerhalb jedes Fußabdrucks. Ohne das wäre ein Ort auf Fels für die Reise
unerreichbar, während sein Avatar darin frei umherläuft. Am GELÄNDE stirbt
sie drinnen also nie; an der STEILHEIT dagegen schon, wenn der Ort nicht
planiert (§ A16.4) — die beiden Ausnahmen sind zwei Regeln, und nur die
zweite fragt `draws_built_floor`.

**TEMPO UND ANIMATION GEHÖREN DAGEGEN DEM OBERSTEN GELÄNDE, SO WEIT WIE DER
HIMMEL REICHT** (Befund 3 der E8-Sichtabnahme, 2026-08-13; Reichweite in
Runde 2 entschieden). Der Fußabdruck nimmt dem Boden das VERBOT, nicht seine
Beschaffenheit — aber nur dort, wo der Ort selbst offener Grund ist: ein Dorf
auf einem See wird durchwatet und mit `movement: swim` auch so animiert,
eine Halle auf demselben See nicht. Die volle Reichweiten-Tabelle (Raum →
Fußabdruck → Wildnis) steht in § A1.5; neutral heißt dort immer Tempo 1,0 UND
`walk_run`.
Server und Client tragen beide Regeln je einmal
(`terrain_query.ground_scope`/`effective_speed_factor` bzw.
`game/walk.groundScope`/`terrainPace`/`moveClip`/`idleClip`); die Reisezeit
(`segment_costs` → Reise-Engine) und der Schritt des Avatars erben sie
automatisch. **Die Gate-Kette oben ändert sich dadurch NICHT** — das Tempo
ist keine Erlaubnis, es wird nirgends geprüft, es wird gelaufen.

**Der Übergang (Nr. 8).** Gleiche Location oder Wildnis → Wildnis ist frei.
Sonst (Geometrie aus `world_ops.location_entry_geometry(location_id)`):

* **EXIT** — `boundary_entry.may_leave(location, geo, current_room, x, z) -> (ok, reason)`:
  * Aus einem **ummauerten Raum** kommt man nur an einer seiner Außentüren auf
    Etage 0 hinaus (`at_door`: `|along| <= width_m/2 + 0.3` m,
    `|across| <= 1.5` m); aus einem **eingezäunten Grundstück**
    (`fenced(location) == True`) nur an einem seiner Tore (`at_gate`, innerhalb
    `1.5` m). Andernfalls **403 `leave_blocked`**.
  * **Keine-Falle-Regel:** ein nicht eingezäunter Ort ohne jede Außentür auf
    Etage 0 lässt aus jedem Raum hinaus.
  * **`entry_room` ist niemals eine Austrittsregel** — es bestimmt
    ausschließlich den Ankunftsraum für Reise, Teleport und Scheduler.
  * **UND** `rules.check_leave` — die Regel-Hälfte, die jeder andere
    Bewegungspfad fragt (`/play/travel`, der Reise-Ticker, der
    SetLocation-Skill, der Scheduler). Geometrie allein ist nicht das Tor:
    eine `confine`- oder Gefahr-Regel muss auch gegen die FÜSSE halten, sonst
    hebt der Bewegungskanal still auf, was `/play/notices` dem Spieler im
    selben Moment sagt.
* **ENTRY** — `boundary_entry.may_enter(location, geo, x, z) -> (ok, reason, room)`:
  * **Eingezäuntes Grundstück** (`fenced(location) == True`): der Punkt muss
    innerhalb `GATE_TOLERANCE_M = 1.5` m eines Tors liegen (`at_gate`), sonst
    **403 `no_opening`**.
  * **Gebäude / ummauerter Raum:** führt der Punkt in einen ummauerten Raum
    (oder über die Gebäudekontur in `__floor__0`), muss er an einer seiner
    Etage-0-Außentüren liegen (`at_door`: `|along| <= width_m/2 + 0.3` m,
    `|across| <= 1.5` m), sonst **403 `no_door`**. Gebäudewände kollidieren
    auch von außen.
  * **Zielraum:** `room_at_point(geo, x, z)` — der Etage-0-Raum am Punkt;
    innerhalb der Gebäudekontur ohne Raum → `__floor__0`; sonst `__ground__`.
  * **UND** `accessible_when` + Zugangsregeln (`check_access`). Das sind exakt
    die Gates, die `/play/travel` vor dem Losgehen anlegt; ein Läufer, der
    daran vorbeispazieren könnte, machte jedes davon zur Dekoration (E3-C1).
* **FREIE GRENZE (nicht eingezäunt).** Eine Location ohne `boundary_openings`
  ist nicht eingezäunt (`fenced == False`) und an ihrer Grundstücksgrenze frei
  begehbar. Gebäudewände und Außentüren im Inneren sowie alle Regel-Gates
  gelten trotzdem. **Hat** eine Location `boundary_openings`, ist das
  Grundstück eingezäunt und nur durch diese Tore betret- und verlassbar.
* **Location → Location** (angrenzende oder **verschachtelte** Fußabdrücke —
  eine Hütte auf einem Dorfplatz) ist beides: EXIT der alten, dann ENTRY der
  neuen.

**DIE HANGPROBE AM PUNKT (Nr. 9) — Höhen-Gate neu 2026-08-13 (E8 Task 1), seit
der Client-Ausführung E4 (Entscheidung 4) nur noch am Punkt.** Bis E8 hat in
dieser Welt keine einzige REGEL nach einer Höhe gefragt: das Szenen-Payload hob
Props, die Renderer drapierten den Boden, und eine Felswand ließ sich so leicht
hochlaufen wie eine Wiese. Bis E4 verglich der Server dafür den Boden unter dem
letzten gültigen Punkt mit dem unter dem gemeldeten — ein WEG-Gate, das bei
einer Meldung alle 2 s über mehrere Meter nichts mehr über den Boden unter der
Figur sagt. Jetzt prüft er nur noch den gemeldeten PUNKT, und nur, wenn der
letzte UND der gemeldete Punkt in der WILDNIS liegen (`current_id == ""` und
abgeleitete Location leer):

```
d   = Einheitsvektor vom letzten angenommenen zum gemeldeten Punkt
Δh  = ground_at(p) − ground_at(p − 1,0 m · d)
Δh <= 0     ->  frei (ein ABSTIEG wird nicht beurteilt)
sonst       ->  STEIGUNG:  atan(Δh / 1,0) > game.max_slope_deg   (Default 40°)
```

Die Probe ist genau `relief.STEP_DISTANCE_M` = 1,0 m lang
(`_POS_SLOPE_PROBE_M`), und `slope_blocks` wendet die STUFEN-Regel nur unter
diesem Meter an — am Punkt gilt also allein die Steigung (Zweitreview W1: eine
0,5-m-Probe lehnte schon ab 38,7° bei der Default-Stufe 0,4 und ab 21,8° bei
`max_step_height_m` = 0,2 ab, während der Client pro Frame-Schritt bis 40°
durchlässt — eine Absage mit hartem Snap alle 2 s). Zwei Lookups im gebackenen
Weltrelief, kein `stand_height_at`, keine zweite `location_at_point`-Suche. Ist
der gemeldete Punkt gleich dem letzten (eine reine Drehung), gibt es keine
Richtung und keine Probe; ohne vorherigen Punkt ebenso. **Im Fußabdruck
entscheidet das Navmesh** — wie bei der Passierbarkeit (Nr. 7) prüft der
Server dort keine Höhe.

**Zwei Grenzwerte statt einem**, weil eine 1-m-Mauer und 1 m Anstieg über 20 m
nicht dasselbe Hindernis sind: das erste klettert niemand, das zweite ist ein
sanfter Hügel. Das Prädikat `relief.slope_blocks` kennt beide; die STUFE greift
unter einem Meter, also im Client-Spiegel (Lauf-Vorgriff pro Frame), die
Hangprobe des Servers misst über den vollen Meter.

**Und sie gelten ZUSAMMEN, nicht entweder/oder** (Review 2026-08-13). Die
Entweder-Oder-Form — Stufe unter einem Meter, Steigung darüber — war aus zwei
Gründen falsch. Erstens messen die beiden Seiten des Spiegels über
VERSCHIEDENE Längen: der Client prüft einen Lauf-Vorgriff von ~0,15 m, der
Server damals einen Melde-Schritt von ~1,12 m. Das ganze Band zwischen
`max_slope_deg` und dem Winkel, den dieselbe Höhe über einen Vorgriff macht
(bei den Defaults 40° bis 69°), war damit für den Client unsichtbar und für
den Server eine Absage — die Figur lief weiter, während der Server sie bei jeder
Meldung zurückschnappte. Zweitens machte die Entweder-Oder-Form jede Steigung durch
LANGSAMES Gehen erkletterbar: 0,1 m pro Meldung verwandelt eine 76°-Wand in
lauter legale „Stufen". Ein Grenzwert, den man durch Geduld umgeht, ist keiner.

**Die Richtung zählt (User-Regel, 2026-08-28)**: das Gate verweigert NUR das
KLETTERN, ein Abstieg geht immer durch — Δh ist vorzeichenbehaftet, und bei
`Δh <= 0` fragt die Regel gar nicht erst nach Stufe oder Winkel. Bergab zu
gehen ist das, was ein Körper ungefragt tut; es zu verweigern liest sich als
Welt, die die Figur grundlos festhält. Der Preis ist benannt und akzeptiert:
man kann irgendwo hinuntersteigen, wo man nicht mehr hochkommt, und dort
stranden — bis 2026-08-28 war genau die Symmetrie des Gates das, was das
verhindert hat.

**Woher die Höhe kommt: EINE Quelle, EINE Antwort**
(`app/core/relief.ground_at` → `world_geometry.ground_y` →
`heightfield.world_height`). Das ist `h_final` (§ A16.1), bilinear aus der
2-m-Kachel gelesen; es gilt drinnen wie draußen. Unter einem GEBAUTEN Ort
(`draws_built_floor`, § A16.4) ist das Feld durch den Plateau-Stempel eben,
unter jedem anderen läuft die Landschaft einfach durch. In einer Welt, in der
niemand etwas modelliert hat, ist es 0 und das Gate vollständig inert.

> **Die ZWEITE Quelle ist gelöscht** (v6 Nr. 12): das szenen-eigene
> 17 × 17-Relief samt `relief.ground_lift_at` / `scene_ground_lift`, dem
> `terrain`-Block im Szenen-Payload und der Auflösungsregel „die innerste
> ENTHALTENDE Location MIT Relief gewinnt". Es gibt EIN Feld; lokales Relief
> autoriert man als Höhenfläche der Karte.

Der Client spiegelt dieselbe Zahl (in der in E3 gelöschten Browser-Szene `main.ts reliefLiftAt` →
`terrainGround.heightAt`): die BILINEARE Lesung des Feldes, denn dieser
Spiegel sagt die Server-Antwort voraus und der Server liest das Feld. Ein
Modell-Raycast kommt dabei nirgends mehr vor — er kannte eine
Mesh-Oberfläche, die der Server nicht kennt, und die beiden Sichten müssen
sich einig bleiben. (Bis E8 Task 4 fehlte dem Spiegel der Welt-Term — das war
das Gummiband auf jedem Welt-Hügel: der Client lief die Figur hoch, der Server
holte sie bei jeder Meldung zurück.)

**Die Standhöhe fragt Nr. 9 seit E4 NICHT mehr.** Von v6 bis E4 maß das Gate
zwischen zwei STANDHÖHEN (`model_surface.stand_height_at`: Gelände plus
gebackene Oberflächen-Raster der Location, Nachtrag „Oberflächen-Raster"
2026-08-27). Weil die Probe jetzt nur in der Wildnis läuft, wo kein Raster einer
Location antwortet, liest sie das nackte Weltrelief; Kisten, Blöcke und
Modell-Wasser im Fußabdruck beurteilt das Navmesh des Clients. Der Leser
`stand_height_at` bleibt (Checks: `scripts/smoke_walk_gate_scene_cache.py`
[S7]/[S8]), hat seit E4 aber keinen Server-Aufrufer.

**Dieselbe Regel im NPC-Routing** (`nav_grid`, E8 Task 4). Eine Zelle ist
blockiert, wenn der Boden AN IHRER MITTE steiler steht als `max_slope_deg` —
gemessen als ZENTRALE Differenz über die je zwei Gegennachbarn
(`rise = hypot(h(x+c,z)−h(x−c,z), h(x,z+c)−h(x,z−c))`, `run = 2 · NAV_CELL_M`).
Dieser `rise` ist ein BETRAG und damit nie negativ, die Kletter-Regel von
2026-08-28 ändert hier also nichts: eine Zelle hat keine Richtung, sie ist
steil oder nicht. Zentral und nicht einseitig: der flache Boden am FUSS einer Klippe erbte sonst
deren Steilheit, und das Ufer jedes Sees wäre unbegehbar. Ausgenommen sind
Zellen INNERHALB eines **GEBAUTEN** Fußabdrucks (Footprint gewinnt; nur DORT
ist das Feld planiert — `draws_built_floor`, § A16.4, und unter einem
natürlichen Ort läuft die autorierte Landschaft durch, die dann genauso
beurteilt wird wie der Boden draußen) und Zellen an einer Öffnung
(`OPENING_EXEMPT_M` = 1,5 m Toleranz + eine Zelle) — die Rampenenden-Ausnahme,
die bis E4 auch `/play/pos` kannte (unten). Die PASSIERBARKEITS-Ausnahme („Footprint
gewinnt" bei gemaltem Untergrund) fragt gar nichts: sie gilt für jeden
Fußabdruck, gebaut oder nicht. Dazu kostet
jeder Höhenmeter `SLOPE_COST_S_PER_M` = 4 Spielsekunden extra, als STRAFE und
nie als Bonus (die A*-Heuristik kennt kein Relief; ein Bonus machte sie
unzulässig). Die Strafe steckt auch in `segment_costs` — die Reisezeit erbt den
Berg — und in der Kosten-Prüfung der Linien-Glättung, die den Umweg um einen
Hang sonst wieder wegzöge; die Sichtlinie lehnt zusätzlich jede Abkürzung über
eine zu steile Zelle ab. Der Routing-Cache hält Öffnungen und beide
Grenzwerte, also stehen sie in seinem Schlüssel: eine neu autorierte Öffnung
ändert weder Gelände noch Höhenfläche noch Platzierung, und ein Admin-Regler
ändert gar nichts an der Welt — beides muss den Router trotzdem neu bauen,
sonst urteilt er nach der Tür und der Grenze von gestern.

**~~Verschachtelung: der INNERSTE UMSCHLIESSENDE Ort MIT Relief gewinnt~~ —
GEGENSTANDSLOS seit v6 Nr. 12.** Die Regel löste auf, welches von mehreren
szenen-eigenen Reliefs an einem Punkt gilt. Es gibt kein szenen-eigenes Relief
mehr und damit keine Auflösung: EIN Feld, und wer es formt, entscheidet der
Bake einmal (`draws_built_floor`, § A16.4). Verschachtelte Orte staffeln sich
über ihre Plateaus — die kleinste Fläche schreibt zuletzt und gewinnt, dieselbe
Ordnung wie bei `location_at_point`.

**Nr. 9 steht NACH dem Übergang (Nr. 8)**, und gerade darum sieht sie nur
noch Wildnis → Wildnis: jeder Punkt, der einen Fußabdruck betritt oder
verlässt, ist schon durch das Übergangs-Gate gegangen, und ein Eintritt, den
die Geometrie erlaubt, darf nicht mit „zu steil" beantwortet werden.

**~~ÖFFNUNGEN SIND RAMPENENDEN~~ — für `/play/pos` GEGENSTANDSLOS seit E4.**
Bis E4 nahm das Gate jeden Punkt innerhalb der Tor-Toleranz (`GATE_TOLERANCE_M`)
oder der Tür-Toleranzbox einer Etage-0-Außentür aus, an beiden Enden des
Schritts, weil eine Tür auf der Kante eines Plateaus liegt. Die Hangprobe läuft
jetzt nur, wenn BEIDE Punkte in der Wildnis liegen; eine Öffnung liegt auf der
Kante eines Fußabdrucks, und ein Punkt darin ist keine Wildnis — es gibt nichts
mehr auszunehmen. Das NPC-Routing behält seine eigene Ausnahme
(`OPENING_EXEMPT_M`, oben).

**Die Meldung nennt das Hindernis** (Lektion aus Befund B1): eine Stufe und
eine Steigung haben zwei verschiedene Sätze, und die Absage wird geloggt wie
jeder andere Grund hier; über den vollen Probe-Meter kann nur die Steigung
feuern. **Ohne Vorpunkt** (frische Sitzung, Übernahme, Admin-Move) gibt es
keine Laufrichtung und Nr. 9 entfällt, ebenso bei einer reinen Drehung (gleicher
Punkt). In einer Welt ganz ohne Relief ist Δh immer 0 und das Gate damit
vollständig inert.

**Nur der gemeldete PUNKT wird beurteilt, nie der Weg dorthin.** Das ist
Absicht: den Pfad serverseitig zu rekonstruieren wäre ein ZWEITES
Bewegungsmodell neben dem, das der Client läuft, also genau das Modell, das
dann mit dem Bild streitet. Der Client läuft auf Navmesh und Boden; der Server
prüft, ob der gemeldete Punkt plausibel (Schrittschranke), begehbar (Gelände,
Hang) und erlaubt (Übergangs-Gate) ist.

**Nebenwirkungen einer akzeptierten Meldung:** eine laufende Reise wird
**abgebrochen** (freies Laufen überschreibt Reisen bewusst — sonst zöge der
Reise-Ticker die Figur beim nächsten Tick auf ihre gebackene Polylinie
zurück), und ein **schlafender Avatar wacht auf** (dieselbe Regel wie bei
`/play/enter-room` und `/play/travel`; sie steht NACH den Gates, denn eine
abgelehnte Meldung hat niemanden bewegt).

**Was der CLIENT dazu tut** (reiner Sicht-/Eingabe-Zustand, nicht Vertrag):
er hält die Figur selbst aus unpassierbarem Gelände (nach derselben Regel:
nur außerhalb der Fußabdrücke — `walk.terrainBlocks`) und aus fremden
Fußabdrücken (`walk.slideBlocked`, Gleiten statt Anhalten), bietet den
Eintritt ab 3 m an
einer Öffnung an und läuft dann auf den Öffnungspunkt zu, und beantwortet ein
4xx mit Gleiten (≤ 8 m) oder Sprung auf den zurückgegebenen Punkt plus einem
Toast pro Grund. **Kein Client-A\*** — Klick-Laufen ist Luftlinie mit
Wandgleiten (E5+, falls mehr gebraucht wird).

**Unter dem Schleier ist der Client STRENGER als der Server, und das ist
hinnehmbar:** ein unentdeckter Ort steht nicht im Weltkarten-Payload, hat
also keine Kachel — `tileAt` antwortet dort nichts, und gemalter Fels unter
diesem Fußabdruck hält die Figur weiter auf, obwohl der Server den Punkt
annähme. Es korrigiert sich beim Entdecken von selbst (die Zeile kommt, die
Kachel entsteht), und die Gegenrichtung wäre ein Leak: eine begehbare Insel
im Fels verriete genau den Ort, den der Schleier verbirgt.

**Verifikation:** `scripts/smoke_play_pos.py` ruft die Handler-Funktion
direkt (ohne Server) gegen eine Wegwerf-Welt und rechnet alle 20 Fälle von
Hand vor — Öffnungspunkte, Schrittschranke (inkl. Echtzeit-Term bei
eingefrorener Uhr, Fall [19]), Gelände und jeden Ast der Übergangs-Gates
inklusive verschachtelter Fußabdrücke ([16]), `check_leave` ([17]) und
Aufwachen ([18]). Fall [20] ist „Footprint gewinnt" mit Gegenprobe: derselbe
Fels-Punkt wird INNERHALB der Location angenommen und, nachdem die Location
gelöscht ist, als `impassable` abgelehnt. Seit E4 dazu: der Grund und
seine Zählung ([24], [27]), die Drossel nach Grund ([13]), die
Elapsed-Untergrenze ([25]), die Hangprobe am Punkt ([23], [23b]; Rampe und
Flanken in `scripts/smoke_slope_gate.py` [4]/[6]), kein `stand_height_at`
im Weg ([26]) und Raumwechsel ohne Server-Standpunkt ([28]; `walked: true`,
Gegenprobe: ohne `walked` steht der Avatar auf einem Server-Punkt). Die
Routing-Hälfte steht in `scripts/smoke_nav_grid.py` [12].

---

## A16. Ein Boden — Höhe, Material und Wasser der offenen Welt

*Neu geschrieben 2026-08-21 (Etappe E6 aus `development_instructions/`
`plan-ein-boden.md`). Dieses Kapitel ERSETZT das alte § A16 („Das Weltrelief"
samt § A16.1 Planierung, § A16.2 Mikro-Relief, § A16.3 Kachel-Höhenfeld), die
drei § B1-Nachträge vom 2026-08-20 („EIN Boden" / „EIN Datum" / „die Natur
zeichnet KEINE Platte") und die fünf Etappen-Nachträge E1/E3/E4/E5a/E5b. Wo
irgendwo sonst im Dokument eine Etage-0-Platte, ein Kachel-Sockel, ein
`level_ground`-Flag, ein Szenen-Relief oder eine gedrapte Bodenfläche steht,
gilt dieses Kapitel.*

**DAS GESETZ, in drei Sätzen.** Es gibt genau EINEN Boden: die Höhenfunktion
`h_final(x, z)`, serverseitig gebacken, von jedem Verbraucher aus denselben
Daten gelesen. Sein MATERIAL ist genau EIN Schnitt: pro Stelle gewinnt ein
Layer, und die Übergangsbreite ist eine Eigenschaft dieses Layers. Die einzige
ebene Sonderfläche ist WASSER, und ihre Höhe ist eine Zahl in den Daten
(`water_level_effective`), keine Schätzung eines Renderers.

Daraus folgt alles Übrige: **kein Renderer misst Dreiecke, um zu erfahren, wie
hoch der Boden ist**, es gibt auf Etage 0 keine Bodenplatte im Szenen-Payload
mehr, und Render-LOD ist reine Sampling-Dichte — nie ein Datenwechsel.

---

### A16.1 `h_final(x, z)` — eine reine Funktion, fünf Backstufen

`app/core/heightfield.HeightModel` hält die ganze autorierte Welt und
beantwortet `final(x, z)` für jeden reellen Punkt. **Jede Rasterung in diesem
Modul — die Übersicht, eine Kachel, jede Mip-Ebene — ist nichts als diese
Funktion auf einem Gitter abgetastet.** Reihenfolge, jede Stufe wegen der
vorigen:

```
1. Höhenflächen          (stärkste Auslenkung gewinnt)
2. Mikro-Relief          (ADDITIV)
3. Wasser-Carve (Karte)  (min, senkt nur, gegen das LOKALE Niveau — W1)
4. Location-Plateaus     (smoothstep-Rampe, kleinste Fläche zuletzt)
~~5. Zonen-Wasser-Carve~~  GELÖSCHT (W1, 2026-08-21)
```

Stufe 5 steht ausdrücklich hinter Stufe 4: ein Teich im Innenhof liegt auf
einem Grundstück, das der Plateau-Stempel eben hobelt — vor dem Stempel
gecarvt wäre er wieder weggehobelt.

> **INVARIANTE 1 — Reinheit über alle Gitter.** Zwei Gitter über demselben
> Modell tragen an jedem gemeinsamen Punkt dieselbe Zahl — **by construction,
> nicht by agreement.** Kein Schritt der Pipeline misst „eine Rasterzelle";
> alle Breiten sind METER. (Vorher taten es zwei: die Kantenregel des
> Mikro-Reliefs fragte die vier GITTER-Nachbarn, und die Plateau-Rampe war EINE
> Zelle breit — dieselbe Welt war auf der 2-m-Kachel eine andere Landschaft als
> auf der vergröberten Übersicht, gemessen Median 0,058 m, p95 0,675 m, **max
> 1,104 m** am selben Weltpunkt.) Die Kantenregel des Reliefs sondiert seither
> bei festen `RELIEF_EDGE_PROBE_M` = 2,0 m — dem Kachel-Schritt, damit die
> Kacheln exakt die Höhen behalten, die sie hatten.

**Wer die Funktion liest:** Serverregeln (`world_geometry.ground_y` →
`heightfield.world_height`, `nav_grid`, die Hangprobe am Punkt von
`POST /play/pos`),
Client-Regeln (Figur, Props, Scatter, Unterwuchs, Klick) und **das Bild** (der
Terrain-Vertex-Shader). Serverseitig ist der Vorrang `Kachel, sonst 0` — die
Übersicht liest der Server überhaupt nicht.

**`height_sig`** hasht alles, was die fünf Stufen lesen: die Höhenflächen, das
Mikro-Relief (`relief_inputs`), die Wasser-Polygone samt ihren drei Zahlen
(`water_basis`, seit W1 mit Profil-Enden und Fließrichtung) und die
Platzierungen der **gebauten** Orte — dafür braucht es kein eigenes Feld: ein Ort, der einen
Raum schließt, tritt in `placed_footprints()` ein, ein Ort, der ihn öffnet,
verlässt sie. Ändert sich die Signatur, holt der Client `GET /play/heightfield`
neu und **verwirft Kachel-Index samt aller geladenen Kacheln** — sonst nie. Wie
`terrain_sig` wird sie **nie gefoggt**: ein Bergrücken ist von weit außerhalb
sichtbar, und ein verstecktes Relief ließe Bild und Laufregel auseinanderlaufen.

---

### A16.2 Stufe 1 + 2 — die Autorierung

**Höhenflächen.** Eine Höhenfläche ist ein Polygon in Weltmetern plus
`height_m` (wie hoch der Boden darin steht) und `falloff_m` (über wie viele
Meter er dorthin ansteigt):

```
h_flaeche(p) = height_m · min(1, Abstand(p, Kontur) / falloff_m)
               für p INNERHALB der Kontur, sonst sagt die Fläche nichts
```

Die Fläche trifft die Welt also **auf ihrer eigenen Kontur** bei 0 und braucht
keinen passenden Nachbarn, um stetig auszusehen. `falloff_m` 0 heißt „kein
Übergang" — eine Wand an der Kante. **Überlappung: die STÄRKSTE Auslenkung
gewinnt** (größter `|Wert|`, bei Gleichstand der höhere) — als Auslenkung
formuliert, damit eine **Senke** (negatives `height_m`) nicht von der 0 der
flachen Welt drumherum geschlagen wird.

> **Bekannte Autorierungsgrenze** (Entscheid 2026-08-13, bewusst so): eine
> schwächere Fläche kann sich nicht RELATIV in eine stärkere einschneiden — ein
> 2-m-Graben quer über ein 9-m-Plateau bleibt Plateau. Wer eine Mulde im
> Hochland will, autoriert sie als eigene Fläche mit der ABSOLUTEN Höhe (7 m),
> nicht als Differenz.

`height_m` ist auf **±300 m** geklemmt (§ A1.7; bis 2026-12-17 ±50 m — die
alte Begründung „der 3D-Client castet seine Kacheln aus fester Höhe“ war
veraltet: der native Client castet jeden Pick-Strahl von der Kamera aus und
begrenzt sein Terrain über min/max der Kacheln).

**Die FORM einer Höhenfläche** (Geländebild Stufe 2, 2026-12-17, Bake-Version
12). `meta.shape` wählt, was die Rampe tut; fehlt der Key (oder steht Unsinn
darin), ist die Fläche das Plateau von oben, Bit für Bit. Mit
`t = min(1, Abstand/falloff_m)` (`t = 1` bei `falloff_m` 0):

```
plateau   h = height_m · t                               (Vorgabe, wird nie gespeichert)
hill      h = height_m · smoothstep(t)                   smoothstep = t²(3 − 2t)
mountain  h = height_m · smoothstep(t) · (1 − roughness · (1 − R(x, z)))
```

`R ∈ [0, 1]` ist ein **geripptes Mehr-Oktaven-Wertrauschen**, rein pro Punkt
(`heightfield.ridge_field`): Oktave i hat die Welle `ridge_wave_m / 2^i` und
das Gewicht `1/2^i` (höchstens 6, Wellen unter 4 m = 2 × `TILE_STEP_M` fallen
weg), eigenen Seed `(seed + i·0x9E3779B9) mod 2^32` mit `seed = FNV-1a(Flächen-Id)`,
ein um `(i+1)·37,5°` gedrehtes und um `(frac(i·0,618034), frac(i·0,754878))` Zellen
verschobenes Gitter, quintische Interpolation mit ANALYTISCHER Ableitung; der
Grat ist `r = (1 − |n|)²`, und jede Oktave wird mit `w = 1/(1 + 0,5·|G|²)`
gedämpft, wo `G` der aufsummierte Gradient der früheren Oktaven ist (in
Einheiten der Grundwelle) — steile Flanken bleiben glatt, Details sammeln sich
in Tälern und an Gratschultern. `R = Σ aᵢ·wᵢ·rᵢ / Σ aᵢ`. Weil der Faktor ≤ 1 ist,
überragt ein Berg nie sein `height_m`; weil `smoothstep(0) = 0`, trifft er die
Welt auf seiner Kontur bei 0 (keine Naht). Negatives `height_m` spiegelt ihn zur
Schluchtlandschaft. Die |max|-Regel zwischen Flächen bleibt. Prüfung:
`scripts/smoke_terrain_shape.py` (Handrechnung im Docstring).

Klemmen (`models.heightfield._sanitize_shape`): `shape` nur `hill`/`mountain`
(sonst kein Key); `roughness` 0…1, fehlend = 0,6; `ridge_wave_m` 16…800 m,
fehlend = 160 m — beide nur neben `shape: "mountain"`. Bergflanken dürfen
steiler als die 40°-Laufgrenze sein (Entscheid 2026-12-17), es wird nichts
gekappt; der Editor warnt nur. Eine Hügel-/Bergrampe ist an ihrer steilsten
Stelle 1,5 × so steil wie die lineare (`heightMath.shapeSlopeFactor`).

**Mikro-Relief der gemalten FLÄCHE.** Zwei whitelistete Felder je **Fläche**
(`meta.relief_amplitude_m`, `meta.relief_wave_m`) erzeugen zufällige kleine
Hügel überall dort, wo diese Fläche liegt — **eingebacken, nicht gerendert**,
also im EINEN Feld, das Server-Gate, Client-Spiegel und beide Renderer lesen.
Es gibt bewusst **keinen TS-Zwilling**.

> **Es ist eine Eigenschaft der INSTANZ, nicht der Art** (Entscheid
> 2026-08-23). Bis dahin trug die Terrain-ART die zwei Zahlen, womit jede Wiese
> einer Welt exakt so hügelig war wie jede andere: „Grasland" konnte nicht
> gleichzeitig eine wellige Hochebene und eine ebene Weide sein. Die Felder
> sind ohne Rückfall-Leser zur Fläche gewandert — die Art kennt sie nicht mehr,
> es gibt keinen Art-Default, und eine Fläche ohne die Keys ist eben. Eine
> einmalige Boot-Migration (`core/terrain_relief_migration.py`) schreibt den
> Wert, den die alte Regel benutzt hätte, in jede Fläche der betreffenden Art
> und räumt die Art-Zeilen leer; das Bild bleibt dabei exakt stehen, weil der
> Seed weiterhin aus dem ART-NAMEN kommt.

```
seed(art)  = FNV-1a 32 über den ART-NAMEN (es gibt KEIN Seed-Feld):
             h = 2166136261; je UTF-8-Byte b:  h = ((h XOR b)·16777619) mod 2^32
rnd(u, v)  = XorShift32((seed + u·73856093 + v·19349663) mod 2^32).next01()·2 − 1
u, v       = floor(x/wave), floor(z/wave);   tx, tz = die Nachkommateile
h_relief   = bilinear(rnd über die vier Ecken) · relief_amplitude_m
```

**Oktaven** (Geländebild Stufe 2): `meta.relief_octaves` k = 1…4 (fehlend, 1 oder
Unsinn = 1, wird nie gespeichert). Oktave i legt dasselbe bilineare Rauschen mit
der Welle `wave/2^i`, dem Gewicht `1/2^i`, dem Seed `(seed + i·0x9E3779B9) mod
2^32` und einem um `(frac(i·0,618034), frac(i·0,754878))` Zellen verschobenen
Gitter darüber; Oktaven unter `RELIEF_WAVE_MIN_M` (4 m) fallen weg, und die Summe
wird durch die verbliebenen Gewichte geteilt — sie bleibt also immer innerhalb
±`relief_amplitude_m`:

```
h_relief = relief_amplitude_m · Σᵢ (1/2^i)·nᵢ(x, z) / Σᵢ (1/2^i)
```

k = 1 ist die Formel oben, unverändert. Die Rand-Regel (eine Mulde wird
abgeschnitten, wo ein Nachbar kein Relief hat) urteilt über die Summe.
`relief_basis` hasht `[Amplitude, Welle, Oktaven]`.

Der Seed ist ein Hash des NAMENS, weil ein gespeicherter Seed durch jede
Katalog-Änderung, jeden Export und jeden Klon mitgeschleppt werden müsste, nur
um den Boden stillzuhalten. Negative Ecken sind sauber definiert
(`& 0xFFFFFFFF`), zwei Flächen derselben Art **mit denselben zwei Zahlen**
setzen sich also nahtlos fort. Der Seed bestimmt das MUSTER, die Fläche, wie
hoch und wie breit es ausfällt: zwei Flächen einer Art mit verschiedenen
Amplituden lesen sich als derselbe Boden, der hier stärker wellt als dort.

**Klemmen.** `relief_amplitude_m` 0,05…2,0 m (fehlend oder 0 = kein Relief).
Die Obergrenze ist eine **Begehbarkeits**-Grenze: zwei Nachbar-Stützpunkte
können sich um höchstens 2·Amplitude über einen Gitterschritt unterscheiden,
auf dem 2-m-Kachelraster also `atan(2·2,0/2,0)` = **63°** im Maximum. Der
Editor **warnt** ab `tile_step_m · tan(max_slope_deg) / 2` (0,84 m bei den
Vorgaben) — beide Zahlen kommen vom Server (`heightMath.reliefWarnAmpM`),
geklemmt wird nichts. `relief_wave_m` **4**…200 m, fehlend = **32 m**; die
Untergrenze ist 2 × `TILE_STEP_M` (**Nyquist**). Beide Klemmen liegen seit dem
Umzug in `models/terrain.py` (`RELIEF_AMPLITUDE_MIN_M`/`_MAX_M`,
`RELIEF_WAVE_MIN_M`/`_MAX_M`, `DEFAULT_RELIEF_WAVE_M`) — beim Sanitizer, der
sie schreibt.

**Welche Fläche an einem Punkt gilt**, ist die Regel von
`terrain_query.kind_at` — die OBERSTE gemalte Fläche, die ihn enthält (letzter
Treffer gewinnt). Eine flache Fläche über einer hügeligen nimmt das Relief also
wieder weg, und zwei hügelige derselben Art entscheidet dieselbe Regel: die
obere antwortet, ganz. Ein Punkt,
den KEINE Fläche bedeckt, bekommt kein Relief: die unbemalte Welt bleibt eben,
und nur deshalb ist das Gitter überhaupt begrenzbar.

**Die Randregel: am Rand hebt das Relief nur noch.** Sondiert man von einem
Punkt aus `RELIEF_EDGE_PROBE_M` = 2,0 m in die vier Richtungen und trägt eine
Probe KEIN Relief (flache oberste Art oder unbemalter Grund), wird der
Rausch-Beitrag auf `max(0, Rauschen)` geklemmt — Positives läuft sanft in den
Nachbarboden aus (das Ufer hebt sich), Negatives endet auf dem autorierten
Niveau. Sonst zöge eine Senke im Gras die Naht des Sees mit sich nach unten.
**Die Probe ist ein METER-Abstand, kein Gitter-Nachbar** — genau das ist
Invariante 1 an dieser Stelle.

---

### A16.3 Stufe 3 + 5 — Wasser senkt sein Bett

> **ÜBERHOLT durch den Nachtrag „Ein Wasser-Gesetz — W1" (2026-08-21).** Es
> gibt keine fünfte Stufe (Zonen-Wasser) mehr, die Art trägt die Vorgaben für
> Tiefe und Rampe, und der Spiegel ist ein PROFIL statt einer Zahl. Was hier
> unverändert weitergilt: das `meta.water`-Flag als EINZIGES Prädikat, der
> Rand-Median als Default, die `min`-Regel des Carves und Invariante 2 — nur
> gegen `water_level_at(x, z)` statt gegen `water_level`.
>
> **Und die Achse dieses Profils ist seit W4a eine POLYLINIE** (Nachtrag
> „W4a", 2026-08-23): eine mit dem Linienwerkzeug gezeichnete Fläche fließt
> entlang ihrer eigenen Mittellinie (`meta.flow_along`), der See ist die
> Polylinie mit EINEM Knoten und die gerade Achse von W1 die mit zweien.

Ob eine Bodenart **Wasser** ist, sagt der Katalog: `meta.water` am Terrain-Typ
(`terrain_types.is_water_kind`) bzw. die Material-KLASSE der
Surface-Bibliothek (`water`/`ice`). **Nie über den Namen** — Arten sind ein
offenes Vokabular, eine Welt darf ihre Seen „lagoon" nennen.

Die drei Zahlen liegen an der **Fläche** (`terrain_areas.meta`) bzw. am
**Raum-Layout** (`layout.*`, Zonen-Wasser), weil zwei Seen in einer Welt auf
zwei Höhen stehen:

| Feld | Typ | Bedeutung |
|---|---|---|
| `water_level` | `float` (Welt-y, m) | Der Spiegel. **Optional**: fehlt er, nimmt die Bake den **Median der Höhe entlang des Umrisses** (alle 2 m abgetastet, gelesen NACH den Plateaus). `models.terrain.save_area` schreibt diesen Wert bei einer gemalten Fläche beim Speichern fest, damit der See nicht mitwandert, wenn jemand einen Hügel daneben malt |
| `water_depth_m` | `float` 0,2…20 (Default **2,0**) | Wie tief das Bett unter dem Spiegel liegt, sobald die Ufer-Rampe durch ist |
| `shore_ramp_m` | `float` 0…20 (Default **3,0**) | Wie weit INNERHALB des Umrisses die volle Tiefe erreicht ist; 0 = Stufe (Becken) |
| `water_level_effective` | `float` (nur Ausgabe) | Der Spiegel, mit dem die Bake wirklich gecarvt hat. Fährt additiv in `GET /world/terrain-areas`, `GET /play/terrain` und `GET /play/terrain-layers` mit und wird **nie** in das Autorenfeld zurückgeschrieben |
| `water_depth_effective` | `float` (nur Ausgabe) | Die TIEFE, mit der die Bake wirklich gecarvt hat: Art-Vorgabe + Flächen-Überschreibung + Klemme, schon aufgelöst. Fährt neben `water_level_effective` mit; der Renderer zieht daraus die Deckkraft (§ A16.3 Nr. 4, W4b) |

Der Median-Default deckt **beide** Fälle mit einer Regel ab: auf einer GEBAUTEN
Location hat der Plateau-Stempel das Grundstück eben gehobelt, also trägt jede
Randprobe die Plateauhöhe und der Median IST sie; auf einer natürlichen ist es
die Landschaft ringsum.

Carve pro Punkt innerhalb des Polygons:

```
h = min(h, water_level − water_depth_m · smoothstep(min(d_innen / shore_ramp_m, 1)))
```

`d_innen` = Abstand zum **Umriss**. `min`, nie Zuweisung: der Carve darf den
Boden nur senken — ein Ufer, das ohnehin unter dem Spiegel liegt, bleibt liegen.
Am Rand (`d_innen = 0`) ist der Carve `min(h, Spiegel)` — die Platte trifft das
Gelände, und genau das ist die Uferlinie.

> **v11 (2026-10-02): DIE OBERSTE GEMALTE FLÄCHE ENTSCHEIDET, OB EIN PUNKT NASS
> IST.** Eine Fläche einer Nicht-Wasser-Art, die in der Malreihenfolge
> (`z_order`, dann Malreihenfolge) NACH einem Wasser kommt, beendet dieses Wasser
> dort, wo sie liegt (`heightfield.water_areas_covered`): kein Carve, kein
> Raster-Texel, Höhenflächen wirken darunter normal. „Innerhalb des Polygons"
> heißt damit „im OFFENEN Teil des Polygons", und `d_innen` ist der Abstand zur
> **Wasserlinie** — dem Umriss, soweit kein Land darüber liegt, plus den Rändern
> der überdeckenden Landflächen, soweit sie im offenen Wasser liegen. Eine in ein
> Meer gemalte Insel bekommt so ein Ufer wie ein Seerand (Bett-Rampe, `sd` = 0 an
> ihrer Kante, Dilatationsring mit negativem `sd` unter dem Land). Wasser über
> Wasser stapelt wie bisher (der Carve nimmt das tiefere Bett), ein Weg über
> einem Fluss ist ein Damm, ein Wald über einem Fluss trockener Wald — der
> Waldboden-LOOK eines Flussbetts ist `meta.bed_kind`. Dieselbe Regel galt schon
> für `terrain_query.kind_at`, die Ebenen-Maske und das `typeAt` des Clients.
> Ein Wasser ohne Land darüber rechnet exakt wie vorher. Prüfung:
> `scripts/smoke_water_topmost.py`.

> **INVARIANTE 2 — kein Texel über dem Spiegel.** Für jede Probe, die tiefer
> als `shore_ramp_m` im Polygon liegt, gilt `h_final ≤ water_level − ε` mit
> `ε = min(water_depth_m, 0,25)`. Damit ist „grünes Terrain sticht fern durchs
> Wasser" **datenseitig** unmöglich, in jedem LOD.
>
> **Das ist ein BEWEIS, keine Stichprobe.** Jenseits der Rampe ist
> `smoothstep(1) = 1` exakt, das zweite Argument des `min` also die KONSTANTE
> `Spiegel − water_depth_m` — was auch immer die Naturhöhe dort tut. Eine
> +40-m-Kuppe mitten im See kommt genauso auf `Spiegel − water_depth_m` heraus:
> ein Gelände-Texel über dem Spiegel in der Tiefzone ist nicht
> unwahrscheinlich, es ist arithmetisch unmöglich.

~~Die Polygone des Zonen-Wassers kommen aus derselben Funktion, aus der auch das
Material kommt.~~ **Gelöscht mit W1** — es gibt kein Zonen-Wasser mehr; ein Raum
auf Kartenwasser trägt nur noch den Verweis `map_water` in seinem
`floor_plan`-Eintrag.

---

### A16.4 Stufe 4 — Gebäude stanzen ihr Grundstück

**`level_ground` gibt es nicht mehr.** Es war ein manuelles Opt-in-Flag; wer
stempelt, ist jetzt eine Eigenschaft der Location selbst und entscheidet
`models.heightfield.draws_built_floor(loc)` — **der eine Name dieses Gesetzes**:

* es gibt ein **`map3d.outline`** (eine gezeichnete Gebäudekontur, ≥ 3 Punkte),
  ODER
* es gibt mindestens einen **geschlossenen Raum** (nicht `always_visible`; die
  Grundfläche `__ground__` zählt nie mit).

Ein natürlicher Ort (See, Lichtung, Wald) stempelt nichts — sein Boden IST das
Relief, seine Zonen sind Layer (§ A16.6). Die gezeichnete `boundary` zählt
nicht mit: sie ist das Grundstück, und wo ein See aufhört zu sein ist kein
Boden. Ein übrig gebliebenes `level_ground` in gespeicherten Daten wird
ignoriert; es gibt **keinen Fallback-Leser**.

**Zielhöhe** = **Median** der Höhen unter dem Grundriss, abgetastet auf dem
2-m-Weltgitter (vorher: eine einzige Probe am garantierten Innenpunkt — ein
Buckel entschied, wo das Haus steht).

**Rampe**, AUSSERHALB des Umrisses, `smoothstep` über

```
w = clamp(PLATEAU_RAMP_FACTOR · sqrt(Fläche/π), 2, 8)   Meter    (Faktor 0,5)
```

und, wenn die Randstufe `Δ = max |h0 − h_bisher|` entlang des Umrisses steiler
wäre als `tan(35°) · w`, verbreitert auf `w = Δ / tan(35°)`.

```
h = h0 + (h_bisher − h0) · smoothstep(d / w)      d = Polygonabstand, 0 innen
```

`h_bisher` ist ausdrücklich der Stand der Pipeline, **nicht** die unberührte
Landschaft: eine Hütte auf dem Dorfplatz läuft auf das Plateau des Platzes
hinunter, nicht auf den Hang darunter. Überlappung: **größte Fläche zuerst,
kleinste schreibt zuletzt** (das Verschachtelungsgesetz von
`location_at_point`).

> **EHRLICHE GRENZE — die 1,5-fache Spitze.** Die 35° sind die MITTLERE
> Steigung, und ein `smoothstep` erreicht das `SMOOTHSTEP_PEAK` = **1,5**-fache
> seines Mittels. Eine bis zur Kappung verbreiterte Rampe hat also einen
> steilsten Meter von `atan(1,5 · tan 35°)` = **46,4°** — immer noch über der
> Laufgrenze von 40°. Ein Ort an einer sehr steilen Flanke behält damit einen
> Rand, den seine Öffnungs-Ausnahme tragen muss (§ A15 Nr. 9). Was der Stempel
> bringt: der Rand ist eine mehrere Meter breite Rampe statt einer
> Ein-Zellen-Klippe von bis zu 68°.

`nav_grid` fragt dieselbe Funktion: die Steilheits-Ausnahme innerhalb eines
Ortes gilt für **gebaute** Orte statt für geflaggte (`Region.level_ground` ist
seither nur noch der interne Feldname dieses Ergebnisses). Die
PASSIERBARKEITS-Ausnahme („Fußabdruck gewinnt" bei gemaltem Untergrund) fragt
gar nichts: sie gilt für jeden Fußabdruck.

---

### A16.5 Die Lieferung — Übersicht, Kacheln, Mip-Pyramide

**Ein Gitter kann nicht beides sein.** Es gibt zwei Rasterungen derselben
Funktion, und **vermischt werden sie nie**:

- die **Übersicht** — ein Gitter über alles, vergröberbar. Ein BILD für die
  Ferne, sonst nichts; **keine Regel liest sie.**
- die **Kacheln** — 256-m-Quadrate im immer feinen **2-m-Schritt**, auf Anfrage
  gerechnet. Alles, was der Boden ENTSCHEIDET, liest diese.

**Das Gitter hängt am WELT-URSPRUNG, nie an `world_bounds`:**

```
origin = floor(min / step) · step − step          # ein Ring AUSSERHALB der Daten
punkte = ceil((max + step − origin) / step) + 1   # und einer dahinter
```

Damit verschiebt eine neu gemalte Fläche am Weltrand **keinen einzigen**
bestehenden Stützpunkt, und weil der komplette Rand außerhalb aller Flächen
liegt, ist er 0: **außerhalb des Gitters gilt der Randwert**, und das bedeutet
exakt „die flache Welt". `step_m` der Übersicht ist standardmäßig **4 m** und
reist MIT dem Datensatz; reicht die Ausdehnung über das Punktbudget (120 000
Stützpunkte), wird der Schritt **verdoppelt**, bis es passt. Diese Vergröberung
ist im Karten-Editor SICHTBAR (die Schreib- und Lese-Antworten von
`/world/height-areas` liefern `step_m`, `default_step_m` und `tile_step_m`) —
eine zweite Verdopplungs-Logik im Client wäre die Zwillings-Regel, die
auseinanderläuft.

**Kachelmaß 256 m, Anker ist der Welt-Ursprung.** Kachel `(tx, tz)` deckt
`[tx·256, (tx+1)·256] × [tz·256, (tz+1)·256]` ab; ihre Stützpunkte SIND globale
Gitterpunkte (`tile_key(x, z) = (floor(x/256), floor(z/256))`). **129 × 129
Punkte — die Ränder gehören dazu, in BEIDEN Nachbarn** (1,57 % Mehrdaten):
bilineares Sampling INNERHALB einer Kachel braucht damit nie einen Punkt der
Nachbarkachel, und weil beide Seiten denselben Punkt tragen, ist der Boden über
die Naht **stetig** statt nur beinahe.

**Zwischen den Stützpunkten ist das Feld BILINEAR**, und zwar in beiden
Sprachen gleich (`heightfield.sample_height` ↔ `@anima/scene-render`
`sampleWorldHeight`):

```
fx = clamp((x − origin_x)/step, 0, cols−1);  i = min(floor(fx), cols−2);  tx = fx − i
fz = clamp((z − origin_z)/step, 0, rows−1);  j = min(floor(fz), rows−2);  tz = fz − j
nord = h[j][i]·(1−tx) + h[j][i+1]·tx
sued = h[j+1][i]·(1−tx) + h[j+1][i+1]·tx
h    = nord·(1−tz) + sued·tz
```

Ein Feld mit weniger als 2 × 2 Punkten trägt kein Relief und antwortet 0.

**Die Mip-Pyramide ist Arithmetik auf der Kachel, keine zweite Auswertung.**
Weil die Mip-Gitter **Teilmengen** des 2-m-Basisgitters sind (4/8/16/32/64 m
sind Vielfache von 2 und teilen die 256 m Kantenlänge), entsteht sie durch
Downsampling.

```jsonc
// GET /play/heightfield  (Auth wie /play/terrain, nie gefoggt)
{ "origin_x": …, "origin_z": …,   // Weltmeter von heights[0][0]
  "step_m": 4.0, "rows": …, "cols": …,
  "heights": [[float, …], …],     // heights[j][i] bei (origin+i·step, origin+j·step)
  "sig": "…",                     // identisch mit worldmap.height_sig
  "tile_m": 256.0, "tile_step_m": 2.0,
  "tiles": ["tx,tz", …],          // der KACHEL-INDEX, sortiert nach tx, dann tz
  "mip_levels_m": [4.0, 8.0, 16.0, 32.0, 64.0],
  "tile_stats": { "1,0": { "min": -9.0, "max": 10.445,
                           "err": [0.5862, 0.85, 1.0, 1.1636, 3.3132] } },
  "tile_stats_complete": true }   // false: der Rest kommt mit den Kacheln

// GET /play/heightfield/tiles?keys=tx:tz,tx:tz   (BATCH_MAX 64 Schlüssel)
{ "sig": "…", "tile_m": 256.0, "step_m": 2.0,
  "mip_levels_m": [4.0, 8.0, 16.0, 32.0, 64.0],
  "tiles": { "1,0": { "origin_x": 256.0, "origin_z": 0.0,
                      "rows": 129, "cols": 129, "heights": [[…], …],
                      "stats": { "min": …, "max": …, "err": […] },
                      // ADDITIV seit HEIGHT_BAKE_VERSION 7 (Wasser v2 K-A E1):
                      // das WASSER-RASTER derselben Kachel, auf demselben
                      // Gitter. FEHLT, wenn die Kachel kein Wasser trägt.
                      "water": { "level": [[float|null, …], …],
                                 // ADDITIV seit v9: die vorzeichenbehaftete
                                 // Distanz zum GEMALTEN Umriss (+ innen,
                                 // − im Dilatationsring, null wie `level`) —
                                 // das einzige Feld, das sagt, wo der Autor
                                 // das Wasser gezogen hat. Der Fluss ist seit
                                 // v9 zusätzlich geglättet (Box, 8 m).
                                 "sd": [[float|null, …], …],
                                 "flow_x": [[float, …], …],   // optional
                                 "flow_z": [[float, …], …] } } } }

// GET /play/heightfield/stats?keys=tx:tz,tx:tz   (höchstens 64 Schlüssel)
{ "sig": "…",                     // wie oben ZUERST gelesen, vor jeder Rasterung
  "tile_stats": { "1,0": { "min": …, "max": …, "err": […] } } }
```

**`/play/heightfield/stats` liefert NUR die Statistik** — dieselben Zahlen wie
`tile_stats` der Übersicht, ohne Gitter und damit ohne Kilobytes. Es ist die
andere Hälfte von `tile_stats_complete: false`: ein CDLOD-Client nimmt seinen
größten senkrechten Fehler JE STUFE über alle Kacheln, für die er eine
Statistik hat, also unterschätzt er ihn auf einer Welt mit mehr als 64 Kacheln
und zeichnet die Ferne zu grob, bis diese Kacheln zufällig geladen werden. Der
Client holt den Rest im Hintergrund nach (`scene/ground.ts`, Stapel zu 64) und
rechnet nur seine Stufen-Fehler neu (`TerrainLod.refreshStats`) — die Pyramiden
hängen an den HÖHEN und bleiben stehen. Nicht indizierte Kacheln fehlen in der
Antwort wie beim Kachel-Batch; **über der Kappe antwortet der Endpunkt aber
400 statt zu kürzen**, denn eine still fehlende Statistik liest sich auf der
Client-Seite nicht als „flach dort", sondern als „vollständig".

`err[k]` ist der **größte senkrechte Fehler in Metern**, den ein Renderer
macht, wenn er die Kachel auf Ebene `mip_levels_m[k]` zeichnet statt auf der
2-m-Basis: `max |h_mip − h_basis|` über die Kachel, wobei `h_mip` das grobe
Gitter bilinear zurückinterpoliert.

> **INVARIANTE 3 — `err[k]` ist eine EXAKTE Schranke, keine Stichprobe.**
> Innerhalb einer Basiszelle sind beide Felder bilinear (das grobe auch, weil
> eine bilineare Funktion auf einem Teilrechteck bilinear bleibt), ihre
> Differenz also ebenfalls — und eine bilineare Funktion nimmt ihre Extrema **in
> den Ecken** an. Das Maximum über die Basis-Stützpunkte IST damit das Maximum
> über das Kontinuum.

`min`/`max` sind die Höhen-Spanne der Kachel — die andere Hälfte dessen, was
ein Quadtree-Knoten für Frustum und Occlusion braucht.

**Zwei Schreibweisen desselben Schlüssels, absichtlich verschieden:** in der
QUERY trennt `:` innerhalb eines Schlüssels und `,` zwischen ihnen
(`keys=0:0,1:0,-1:2`); im PAYLOAD heißt die Kachel `"tx,tz"`. Duplikate fallen
auf ihre ERSTE Position zusammen, **die Kappung greift NACH dem Entdoppeln**,
unlesbare Tokens werden übersprungen und **je einmal** geloggt. **Nicht
indizierte Kacheln fehlen einfach in der Antwort** — kein Fehler, kein
Null-Gitter: der Index hat dem Client schon gesagt, dass dort die flache Welt
ist.

**Kosten** (gemessen 2026-08-21, 2×2-km-Welt mit Relief, drei Seen, zwanzig
Grundstücken): Modellbau 20–30 ms, eine Kachel ~80 ms, ihre Statistik ~20 ms,
die 253²-Übersicht ~370 ms. `GET /play/heightfield` liefert die Statistik für
höchstens `TILE_STATS_MAX` = 64 indizierte Kacheln — diese Arbeit ist keine
zusätzliche, sondern nur vorgezogene: die Kacheln landen im Prozess-LRU
(`TILE_CACHE_MAX` = 128, Schlüssel `(Generation, tx, tz)`). Persistiert wird
weiterhin nur die Übersicht.

---

### A16.6 CDLOD — Render-LOD ist Sampling-Dichte, nie ein Datenwechsel

Browser-Szene `terrainLod.ts` (E3 gelöscht) zeichnet das ganze Gelände als EIN
instanziertes Patch-Mesh über einen Quadtree:

| Größe | Wert | Bedeutung |
|---|---|---|
| `PATCH_N` | 32 | Zellen je Achse und Knoten — ein Geometrie-Puffer für alles |
| `MAX_LOD_LEVELS` | 6 | Tiefe des Quadtrees |
| `MIN_LOD_DISTANCE_M` | 128 | Reichweite der feinsten Stufe; jede weitere verdoppelt |
| `MORPH_START` | 0,5 | ab 50 % der Stufen-Range morpht ein Vertex auf seinen groben Zwilling |
| `MAX_PIXEL_ERROR` | 2 | die Schranke, gegen die `err[k]` (§ A16.5) beurteilt wird |
| `MAX_NODES` | 4096 | Sicherung gegen entartete Kameras |

**Die drei Gesetze, die daraus folgen:**

1. **Die Höhe kommt IMMER aus derselben Pyramide.** Der Vertex-Shader zieht sie
   mit vier `texelFetch` + manuell bilinear aus `R32F` — bitgleich zur
   CPU-Formel (`|h_gpu − h_cpu| < 1e-4`, als Smoke assertiert). Der GLSL-Baustein
   dafür ist einmal da (`terrainLodSampleGlsl`, aus `terrainLodGlsl`
   herausgelöst, weil ein Fragment-Shader kein `attribute` deklarieren darf) und
   wird auch vom Wasser-Shader benutzt.
2. **Die SPIEL-Logik sampelt immer die feinste Ebene** (`nodeStep = 0`). Ein
   Höhensprung durch Kachel-Ladezustand ist damit ein Rendering-Übergang
   (Geomorph), nie ein Datenwechsel. Die alte Entweder-oder-Leiter
   („Kachel ODER Übersicht, nie gemischt") ist damit kein Vorrang mehr, sondern
   eine Ladefrage: der Client hält die indizierten Kacheln im Radius
   `HEIGHT_TILE_RADIUS_M` = **560 m** um seinen Anker, der Szenennebel endet bei
   **520 m**, die Naht liegt also konstruktionsbedingt hinter dem Nebelband.
3. **Es gibt kein zweites Boden-Mesh.** Keine Fußabdruckplatte, kein Sockel,
   keine gedrapte Fläche je gemalter Art, keine renderOrder-/polygonOffset-Leiter
   und keine y-Haarlinien. `smoke_layer_cut.mjs` liest die Quellen darauf ab —
   eine Löschung ist das Einzige, was eine positive Prüfung nicht messen kann.

---

### A16.7 Der Layer-Schnitt — `GET /play/terrain-layers`

**Bindende User-Vorgabe (2026-08-21):** Texturen werden nicht mehr
übereinandergelegt, sondern **geschnitten** — pro Stelle gewinnt genau ein
Layer, alles liegt auf EINER Fläche, die Übergangsbreite ist pro Bodenart
einstellbar.

`app/core/terrain_layers.py` bäckt zwei Masken je 256-m-Kachel, auf **denselben
Kachel-Schlüsseln** wie das Höhenfeld (`heightfield.tile_key`) — ein Anker, ein
Fenster, damit Form und Material des Bodens nie über verschiedenen Quadraten
geschärft werden.

| Maske | Auflösung | Format | Filter | Inhalt |
|---|---|---|---|---|
| `id` | **1 m/Texel** (256²) | RG8UI, 2 Byte | **NEAREST** | das PAAR (A, B) der Layer-Indizes an der nächsten Grenze |
| `sd` | **0,5 m/Texel** (512²) | R8 | **NEAREST (texelFetch)** | die SIGNIERTE Distanz zu genau dieser Grenze, in Metern — interpoliert wird im Shader, aus den VIER Texeln des eigenen id-Texels |

> **DAS PAAR IST KANONISCH — und das ist der ganze Trick.** Beide Seiten einer
> Grenze tragen dasselbe (A, B): **A ist immer der SPÄTER gemalte Layer**,
> niemals „der, auf dem ich stehe". Nur das VORZEICHEN von `sd` sagt, auf
> welcher Seite ein Texel liegt. Damit setzen ein NEAREST-Integer-Zugriff und
> eine LINEAR interpolierte Distanz eine durchgehende Kante zusammen: die id
> darf an jeder Texel-Naht auf die andere Seite springen, ohne je zu ändern,
> WELCHE zwei Materialien gemischt werden, und wo der Schnitt genau läuft, kommt
> allein aus der interpolierten Distanz — subtexel-scharf, in jedem Zoom, ohne
> ein einziges zusätzliches Dreieck. Wäre das Paar nach „der Layer hier"
> geordnet, kippten A und B über der Linie, das Vorzeichen mit ihnen, und die
> Kante risse an jeder Naht auf.

> **…UND KANONISCH IST ES NUR JE GRENZE.** Stehen in einer Nachbarschaft
> MEHRERE Grenzen (die Westwand eines Zimmers und die Küche an seiner Nordwand;
> der Rand eines Strandes gegen den Wald und sein Rand gegen den See), dann las
> ein Texel sein PAAR von der einen und sein VORZEICHEN von der anderen — und
> beides zusammen ergab einen Boden, der an keiner von beiden liegt. Gemessen an
> den Masken der laufenden Welt (Befundrunde 2026-08-21, Wohnzimmerboden
> „Terrace House", Welt −1551,95 / −761,50): id-Texel = Paar der Westwand
> (`wood | grass`) bei 2,75 m, sd-Texel = Vorzeichen der Nordlinie
> (`rubber | wood`) bei 2,75 m, komponiert `A = wood, sd = −2,77` → **Wiese,
> drei Meter innerhalb des Raums.** 627 solche Texel in den drei fotografierten
> Regionen, 0 danach. Drei Regeln halten das Paar seitdem zusammen:
>
> 1. **Eine Grenze ist ein LAYER-Wechsel, kein Rangwechsel.** Zwei Formen
>    derselben Bodenart, die sich berühren (ein Strand in drei Strichen gemalt),
>    haben keine Kante dazwischen; eine Naht dort hat vorher das Distanzfeld
>    ringsum von der echten Kante weggezogen.
> 2. **Ein Texel nimmt nur Grenzen an, an denen sein EIGENER Layer beteiligt
>    ist.** „Liege ich auf A's Seite" ist für einen dritten Boden keine Frage
>    mit Antwort — sie wurde als „B" gelesen.
> 3. **Ein id-Texel und die vier sd-Texel darunter sprechen von EINER Grenze:**
>    die id nimmt die nächste der vier, alle vier werden gegen DIESES Paar
>    signiert. Jenseits der Breite, in der der Übergang überhaupt noch gezeichnet
>    wird (`collapse_band_m` = halbe Blendbreite + Rausch-Ausschlag + 1 m
>    Reserve), **kollabiert das Paar auf (own, own)**: ein Texel tief in einem
>    Boden braucht keinen Zweitplatzierten, und keinen zu nennen ist genau das,
>    was aus einer Mittelachse keinen Haarstrich der falschen Art mehr macht.
>    Die Distanz bleibt dabei unverändert.

> **…UND DESHALB DARF DIE INTERPOLATION DAS id-TEXEL NIE VERLASSEN**
> (Befundrunde 2026-08-21, zweiter Durchgang). Regel 3 hält die vier sd-Texel
> EINES id-Texels zusammen und verspricht jenseits davon nichts — ein
> LINEAR-Filter der Hardware aber greift einen halben Texel ÜBER den Rand des
> id-Texels hinaus, in Texel, die zum Nachbarn gehören und gegen dessen Grenze
> signiert sind. Das Vorzeichen heißt „auf A's Seite MEINES Paares", also sind
> zwei Texel mit zwei Paaren zwei Zahlen auf zwei Skalen, und zwischen ihnen zu
> mischen ist Arithmetik über verschiedene Einheiten. Gemessen an den Masken der
> laufenden Welt (Wohnzimmer „Terrace House", Welt −1553,0 / −759,9): das Texel
> bei −1553,25 trägt **+1,26 m** gegen das Paar `wood | grass` der Westwand, sein
> Nachbar bei −1552,75 trägt **−1,26 m** gegen `rubber | wood` der Küchenlinie —
> benachbart, entgegengesetzt, beide für ihr eigenes Paar richtig. Der gefilterte
> Griff kam bei (−1552,95 / −759,95) auf **+0,47** und malte damit einen Streifen
> **Küchen-Gummiboden anderthalb Meter tief im Wohnzimmer**, entlang der ganzen
> Mittelachse der beiden Grenzen. Deshalb liest der Shader die Distanz per
> `texelFetch` und interpoliert die VIER Texel seines eigenen id-Texels selbst
> (`@anima/scene-render` `lcSdAt` / `layerSdBlockAt`) — **bilinear und über die
> Texelmitten hinaus EXTRAPOLIERT statt geklemmt**: ein Distanzfeld ist lokal
> eine Ebene, also ist der Viertelmeter bis zum Texelrand exakt, und wo zwei
> id-Texel dieselbe Grenze nennen, rekonstruieren beide dieselbe Ebene — die
> Kante bleibt über die Naht hinweg stetig und subtexel-scharf. Zahlen der
> Abnahme: 10 032 Sonden auf 0,05 m durch beide geschlossenen Räume und die
> Pool-Zone, 26 Texel tiefer als 0,5 m im Raum falsch → **0**; dieselbe
> Rekonstruktion über 100 × 100 m offenes Gelände: 9 Abweichungen → 6, alle
> innerhalb des Rausch-Ausschlags einer weichen Kante.

**Warum eine Integer-Textur für die id:** `usampler2D` + `texelFetch`. Eine
Integer-Textur kann *gar nicht* gefiltert werden — NEAREST erzwingt das FORMAT
und nicht eine Sampler-Einstellung, die ein Treiber anders auslegen könnte.

**Quantisierung, ausgeschrieben:** `code = clamp(round(sd · 127/8) + 128, 1,
255)`, zurück `sd = (code − 128) / (127/8)`. 127 Codes je Seite einer EXAKT
darstellbaren Null (128), Schritt 8/127 = 0,063 m, Band ±8 m. Code 0 wird nie
geschrieben. Server: `terrain_layers.encode_sd/decode_sd`; Client:
`@anima/scene-render` `decodeSd`, das seine zwei Zahlen aus dem PAYLOAD liest
und nicht aus einer Konstante.

**DIE PRIORITÄTSREGEL — der letzte enthaltende Eintrag gewinnt**, in dieser
Reihenfolge:

1. gemalte Terrain-Flächen (z_order, dann Malreihenfolge — genau die Regel, mit
   der `terrain_query.kind_at` Punktabfragen beantwortet);
2. je Location, **größte Fläche zuerst** — die KLEINSTE schreibt zuletzt und
   gewinnt (das Verschachtelungsgesetz von `location_at_point`);
3. innerhalb einer Location: offene Zonen, dann geschlossene Räume, je in
   Raum-Reihenfolge.

Die Bake füllt dafür ein Raster aus **Malrängen** (0 = ungemalte Welt, r = die
r-te Fläche der Liste), sodass „wer liegt oben" ein Integer-Vergleich ist.
**Bild und Regeln lesen damit erstmals dieselbe Antwort auf „welche Bodenart ist
hier?".**

**Übergangsbreite `edge_blend_m` — die Franse wird ein Regler.** Am Terrain-Typ
(`meta.edge_blend_m`, 0…8 m, Default **1,5**) und am Etage-0-Raumboden
(`layout.edge_blend_m`, 0…8 m, Default **0**). Der Unterschied ist Absicht: ein
gemalter Boden wächst, **ein Raumboden wird gezeichnet.**

> **DAS EINZIGE Katalogfeld, in dem 0 ein WERT ist** und nicht „nicht gesetzt":
> 0 ist der HARTE SCHNITT — Raumboden, Bordstein, gepflasterter Weg — und
> überlebt deshalb einen Save. Es geht bewusst nicht durch
> `_clamped_meta_number`, sondern durch `terrain_layers.sanitize_edge_blend`.

Der Shader schneidet:

```glsl
// EIN PIXEL, IN METERN BODEN — an der WELTPOSITION gemessen, vor jedem Zweig
float pixelM = max( length( dFdx( world ) ), length( dFdy( world ) ) );
float soft = smoothstep( -0.5*b, 0.5*b, sd );                  // b > 0
float hard = clamp( sd / max(pixelM, 1e-6) + 0.5, 0.0, 1.0 );  // b == 0
w = b > 0.0 ? soft : hard;
```

`b` kommt aus der Layer-Tabelle, **nach Art A**. Die halbe Breite liegt auf
jeder Seite, also sind „1,5 m Übergang" wirklich 1,5 m Boden und nicht drei.
Bei `b = 0` ist der Schnitt ein **ein Pixel breiter** Schritt, wo die Kamera
auch steht: nah ist ein Pixel zentimeterklein und die Kante rasiermesserscharf,
fern ist er metergroß und derselbe Ausdruck MITTELT die beiden Böden, statt zu
flimmern. Die Ableitung steht außerhalb jedes Zweigs — eine Ableitung in
Kontrollfluss, der über ein Quad hinweg auseinanderläuft, ist in GLSL ES
undefiniert, und genau dieser Zweig läuft an jeder Grenze auseinander.

> **`pixelM` wird an der WELTPOSITION gemessen, nie als `fwidth( sd )`**
> (Befundrunde 2026-08-21, Befund 3). Ein Distanzfeld hat den Gradienten 1, also
> sind beide dieselbe Zahl, **solange das Feld glatt ist** — an einem Texel,
> dessen Nachbar eine andere Grenze nennt, und am Rand des geladenen
> Masken-Fensters ist es das nicht: dort explodiert die Ableitung der GESAMPELTEN
> Distanz, „ein Pixel" wird metergroß, und der harte Schnitt fällt für dieses
> eine Quad auf ein 50/50-Mittel zweier Böden zurück. Das war das
> **hellblaue Aufblitzen einzelner Flächenstücke beim Drehen der Kamera** — die
> Quad-Raster wandert mit der Kamera, also wandern die Flecken. Die
> Weltposition ist per Konstruktion stetig.

Weil `b` nach Art A gelesen wird, ist **eine Art bei zwei Breiten zwei Layer**;
die Tabelle führt Einträge je `(kind, edge_blend_m)` und wächst über die
Terrain-Arten hinaus auf die Boden-Arten (eine Boden-Art trägt sich selbst als
`surface`, weil `surfaces.floor` direkt eine Bibliotheks-Id ist).

**Die Franse ist nicht weg, nur ihr Mechanismus.** Das Rauschen, das die Grenze
organisch aussehen ließ, überlebt unverändert (0,5 m Ausschlag über 2 m
Wellenlänge, `LC_EDGE_NOISE_M`/`LC_EDGE_WAVE_M`) — es schiebt jetzt die LINIE
statt der Alpha, und sein Ausschlag ist auf die halbe Breite gedeckelt: bei
`b = 0` also auf **null**, damit der harte Schnitt auf dem Meter endet, auf dem
er gemalt wurde.

**Der Endpunkt — einer, zwei Modi**, weil es zwei Hälften desselben Fensters
sind:

```jsonc
// OHNE keys — der INDEX
{ "sig": "…", "tile_m": 256.0,
  "id_step_m": 1.0, "sd_step_m": 0.5, "sd_band_m": 8.0,
  "sd_zero": 128, "sd_codes_per_m": 15.875,
  "layers": [ { "index": 0, "kind": "grass", "surface": "grass",
                "edge_blend_m": 1.5, "water": false }, … ],
  "overview": { "origin_x": …, "origin_z": …, "step_m": 8.0,
                "cols": 250, "rows": 250, "id": "<base64 cols·rows·2>" },
  "tile_keys": ["0,0", "1,0", …],
  "waters": [ { "location_id": "…", "room_id": "pond", "kind": "water",
                "polygon": [[295.0,-5.0], …],       // WELT-Meter
                "water_level_effective": 0.0 } ] }

// MIT keys=tx:tz,tx:tz — die BATCH, höchstens BATCH_MAX = 16 Kacheln
{ "sig": "…", …, "layers": […],
  "tiles": {
    "1,0": { "origin_x": 256.0, "origin_z": 0.0,
             "id_size": 256, "sd_size": 512,
             "id": "<base64 256·256·2>", "sd": "<base64 512·512>" },
    "2,0": { "origin_x": 512.0, "origin_z": 0.0, "uniform": 3 } } }
```

`layers[0]` IST der blanke Boden (die `game.default_terrain_kind` der Welt);
eine Fläche, die in der Default-Art gemalt ist, bildet auf 0 zurück statt einen
Zwilling zu bekommen. Byte-Reihenfolge zeilenweise vom Kachel-Ursprung, Texel
`(i, j)` deckt `[i·step, (i+1)·step)`. Eine Kachel ohne jede Grenze antwortet
`uniform` und schickt **kein** Array — der Normalfall draußen, und der
Unterschied zwischen 40 Byte und 384 kB. `waters` führt die Wasser-RAUMBÖDEN in
derselben Form, in der eine gemalte Fläche ihren Spiegel führt — damit ein
Client den Teich eines Raums mit der Maschinerie zeichnet, mit der er einen See
zeichnet. Ein Raum, den der Bake nie gesehen hat (unplatzierte Location), bleibt
**WEG** statt eine geratene Höhe zu bekommen.

> **W1-Nachtrag:** die `waters`-Liste des Index ist ersatzlos gestrichen, und
> ein Wasser-Layer trägt `bed_kind` und malt die Oberfläche seines BETTS.

**Der Vertrag zum Refetch:** die Masken hängen an `terrain_sig` (die gemalten
Flächen + der Art-Katalog) bzw. an `layers_sig` (`floors_basis`, die
Grundrisse). Ein eigener Poll existiert nicht.

**Der Kompositor im Client** (Browser-Szene `layerGround.ts` (E3 gelöscht)) hängt sich
als LETZTES Patch in die Material-Kette der CDLOD-Fläche (`patchHole` →
`applyNaturalGround` → **dies**) — und läuft damit als ERSTES im Shader, weil
jedes Boden-Patch seinen Rumpf direkt hinter `#include <map_fragment>` einsetzt.
Genau das ist verlangt: der Kompositor schreibt die Albedo, die Naturstufen
(Farbflecken, Höhen-AO) arbeiten auf dem KOMPONIERTEN Ergebnis. Das
Terrain-Material trägt **keine `map`** — mit einer wäre `USE_MAP` gesetzt und
die Anti-Kachel-Stufe blendete die Breitprobe der DEFAULT-Art über jeden Wald;
die Anti-Kachelung liegt statt dessen im Kompositor, **pro Layer** (`lcSurface`).
Die Oberflächen liegen in EINER `DataArrayTexture`, eine Schicht je
Layer-Index, jede auf 512² gebracht. Zwei Fenster wie beim Höhenfeld: die
geladenen Kacheln werden zu EINEM Rechteck gepackt (`packLayerWindow`) und
folgen dem Höhen-Anker über dieselbe Wunschmenge; darüber hinaus antwortet die
weltweite GROBE `overview`-Maske — sie trägt keine Distanz, denn bei 8 m/Texel
ist jeder Übergang schmaler als ein Texel, also ist ein harter Schnitt die
einzige ehrliche Antwort.

**Der Unterwuchs liest dieselbe Maske** (User-Entscheidung 5.2): ein Büschel
wächst nur, wo die OBERSTE Bodenart an seinem eigenen Punkt wirklich die Art
ist, der es gehört (`@anima/scene-render` `topLayerAt`, im Client
`layerGround.topLayerIndexAt`). Die Polygon-Occluder bleiben als billiger
erster Durchgang davor — zwei Implementierungen von „oberste Art" sind zwei
Antworten, die auseinanderlaufen werden.

**Kostenbudget** (2 × 2-km-Welt): eine Kachel roh 393 216 Byte (id 131 072 + sd
262 144), ganze Welt **24,0 MB** roh / 32,0 MB base64 (61 Kacheln), ein Fenster
von 9 Kacheln auf der GPU 3,54 MB, Übersichtsmaske (8 m) **127 kB**. Bake einer
Kachel MIT Grenzen ~0,32 s (kalt, danach LRU), ohne Grenze ~0,04 s bei 40 Byte
Antwort. Fragment-Kosten: 1 id-Fetch + **4 sd-Fetches** (die vier Texel des
eigenen id-Texels, die der Shader selbst interpoliert — ein gefilterter Griff
läse den Nachbarn mit) + 4 Array-Fetches (vier statt
zwei, weil die Anti-Kachelung PRO LAYER schmal und breit probt). Dafür ist das
Terrain **1 Draw-Call** statt einem Mesh je gemalter Fläche plus Platten.

---

### A16.8 Der Wasserspiegel — eine Platte, ein Ufer, ein Schwimmer

> **TOT, soweit es die PLATTE und ihr UFER-GLSL betrifft — Wasser v2 K-A
> (E3/E4/E5, Nachtrag „Das Wasser-Raster", Punkte 7a/9/10).** Es gibt kein
> Wasser-Mesh mehr: das Terrain hebt seine eigenen Vertices auf
> `max(h, w_level)` (E3) und schattiert dieselben Pixel als Wasser (E4); der
> Bauer `addMirror`, `scene/waterPlane.ts`, die Attribute `aWaterFlow` /
> `aWaterOpaque`, die Streifen-Schnitte, der Ufer-`discard` und die
> Transparenz-Sortierung sind mit E5 gelöscht. Was von diesem Abschnitt WEITER
> GILT: die Zahlen der Uferkurven (Tabelle unten, ohne `WATER_SHORE_BAND_M` und
> `WATER_FOAM_ALPHA`), die Tiefen-Definition `Pegel − h(x, z)`, und der ganze
> SCHWIMMER-Teil (`floatRootY`, `groundWaterLevel`, `typeAt`) — der liest den
> Spiegel exakt aus `meta.water_profile` und ist von allem Render-Umbau
> unberührt. Der Rest steht hier als Geschichte.

**Die Fläche ist eben, und ihre Höhe IST die Geometrie.** Pro Wasserfläche —
gemalte Karten-Fläche wie Zonen-Wasser, **derselbe Bauer** (`scene/ground.ts`
`addMirror`) — eine **flache Earcut-Platte** auf `y = water_level_effective`,
ohne jede Unterteilung: eine Ebene braucht in der Mitte keine Stützpunkte. Ein
Kilometer See sind ein paar Dreiecke.

`transparent: true`, `depthTest: true`, `depthWrite: false`, gezeichnet nach
dem opaken Gelände. **Kein `renderOrder`, kein `polygonOffset`, kein Lift** —
die Platte ist mit dem Bett konstruktionsbedingt nicht koplanar (Invariante 2,
in jedem Mip).

**Der Spiegel steckt in der Platten-y, nicht in einem Uniform.** Der Fragment
liest seine eigene Weltlage (`vWaterPlane.y`), und die ist bei einer ebenen
Platte genau der Spiegel. Deshalb teilen sich **alle Seen einer Bodenart EIN
Material**, egal auf wie vielen Höhen sie stehen: zwei Seen auf zwei Höhen sind
zwei Meshes, nicht zwei Shader.

**Zwei Bedingungen entscheiden über eine Platte, und beide sind Daten:** die
KLASSE sagt, wie die Oberfläche aussieht (`isWaterClass` — nie die Farbe, nie
der Name der Art), `water_level_effective` sagt, ob die Bake ein Bett gecarvt
hat und auf welcher Höhe. Fehlt der Spiegel, gibt es **keine Platte** — eine
auf Geländehöhe geratene Ebene wäre die alte Drape von vorn. `null` ist die
Form von „der Bake hat das nie gesehen" und darf **nicht** zu 0 werden
(`Number(null)` IST 0, und eine Ebene auf Welt-Null über einem Innenhof-Teich
wäre genau die geratene Höhe). Das AUTORIERTE `water_level` wird bewusst nicht
gelesen: es darf leer sein.

**Das Ufer kommt aus der TIEFE, nicht aus einem Depth-Pass:**

```glsl
float wsDepth = vWaterPlane.y - tlodHeight( vWaterPlane.xz, 0.0 );
if ( wsDepth <= 0.0 ) discard;
```

`tlodHeight` ist **derselbe Lookup, mit dem der Terrain-Vertex-Shader seine
Höhen zieht** (§ A16.6). Kein Screen-Space-Depth, kein Depth-Prepass, kein
zweites Render-Target: der Boden ist bereits eine Funktion, die man fragen kann.
Der **Discard bei `wsDepth ≤ 0`** ist das einzige Band, in dem Platte und
Gelände dieselbe Fläche sind — das ist die Uferlinie, und ein Fragment, das dort
am Tiefentest teilnimmt, flimmert, wie klein sein Alpha auch ist.

> **ÜBERHOLT, soweit es die EBENHEIT betrifft** (Nachtrag „Ein Wasser-Gesetz
> — W1"): der Spiegel einer Fläche mit `flow_dir_deg` ist eine GENEIGTE Ebene,
> und ab W2 zieht der Client seine Platten-Vertices aus
> `meta.water_profile`. Alles andere in diesem Abschnitt bleibt: die Höhe
> steckt weiterhin in der GEOMETRIE der Platte, das Ufer kommt aus der Tiefe,
> `null` wird nie 0 — und der Zonen-Wasser-Vorrang in `typeAt` stirbt mit den
> Zonen-Wassern.

**Die Zahlen** (Browser-Szene `waterPlaneMath.ts` (E3 gelöscht)):

| Größe | Wert | Woher |
|---|---|---|
| `waterOpaqueDepthM(Tiefe)` | **¾ der eigenen Bett-Tiefe** (Default-See: 1,5 m) | Deckung = `smoothstep(0, Band, Tiefe)`. Beim Default-See (`water_depth_m` 2,0 über `shore_ramp_m` 3,0) ist ¾ genau `smoothstep = 0,75`, also `t ≈ 0,6736` → volle Deckung **2,02 m** innerhalb des Umrisses. Ein 0,6-m-Tümpel erreicht gegen die Band-Zahl des SEES nie 1 (0,352) — gegen sein eigenes Band schon (W4b; die feste Konstante `WATER_SHORE_BAND_M` ist mit dem Mesh gelöscht) |
| `WATER_FOAM_BAND_M` | 0,6 m | `1 − smoothstep(0, 0,6, Tiefe)`; endet ungefähr dort, wo das Waten ins Schwimmen kippt |
| `WATER_FOAM_STRENGTH` | 0,6 | wie weit die Gischt das Licht Richtung Weiß zieht |
| `WATER_EDGE_FADE_M` | 0,05 m TIEFE | die Randrampe, die an der Wasserlinie exakt 0 erreicht — beim Mesh gegen den `discard`, seit K-A gegen die trockene Nachbarschaft |

Deckungs-Stützstellen (Default-Band 1,5 m): Tiefe 0,15 → 0,028 · 0,3 → 0,104 ·
0,75 → 0,5 · 1,125 → 0,84375 · 1,5 → 1. Das zusätzliche Rand-Alpha der Gischt
(`WATER_FOAM_ALPHA` 0,15) war eine Eigenschaft der TRANSPARENTEN Platte und ist
mit ihr gelöscht: ein Wasserpixel ist heute opaker Boden.

**Schwimmen liest den Spiegel** — eine exportierte Funktion für Avatar, NPCs und
Reisende (`walk.floatRootY`):

```
root = waterLevel === null ? groundY : max( groundY + sink, waterLevel )
body = root − sink                      (unverändert, figures.Figure.play)
     = waterLevel === null ? groundY − sink : max( groundY, waterLevel − sink )
```

> **Der Übergang fällt aus dem `max`, er ist keine zweite Regel.** Die beiden
> Zweige sind gleich, wo `groundY + sink = waterLevel` — bei einer Wassertiefe
> von **exakt `sink`**. Flacher wird GEWATET (Füße auf dem Bett), tiefer
> GESCHWOMMEN (Körper `sink` unter der Wasserlinie, egal wie tief das Bett
> fällt). Das Maximum zweier stetiger Funktionen ist stetig: ins Wasser laufen
> ist ein glatter Abstieg, ohne Stufe an der Wasserlinie und ohne Stufe am
> Übergang.

Mit dem Wasser-Seed der Welt (`move_sink_m` 0,35, `idle_sink_m` 1,3) und
Spiegel `L`:

| Tiefe | root (Schwimmer) | root (Treter) | body (Schwimmer) | body (Treter) |
|---|---|---|---|---|
| 0,00 | L+0,35 | L+1,30 | L | L |
| 0,35 | L | L+0,95 | L−0,35 | L−0,35 |
| 1,30 | L | L | L−0,35 | L−1,30 |
| 2,00 | L | L | L−0,35 | L−1,30 |

**Woher der Spiegel unter einem Punkt kommt: `typeAt` — und ZONEN gewinnen.**
Ein Raumboden aus Wasser rangiert **über** einer gemalten Fläche, exakt wie
sein Boden im Layer-Bake (§ A16.7 Priorität 2/3); unter mehreren Zonen gewinnt
die LETZTE (`waterPlaneMath.zoneWaterAt`, dieselbe Letzter-gewinnt-Lesung wie
die Maske). Ohne diese Sprosse watete eine Figur mitten im See auf dem gecarvten
Bett zwei Meter unter der Ebene, die sie sah. Kennt der Terrain-Katalog die
Bodenart einer Zone nicht (eine Boden-Art ist eine Surface-Bibliotheks-Id, kein
Terrain-Kind), leiht sie sich die Sink-/Animations-/Tempo-Zahlen der ersten
katalogisierten Art mit `meta.water` — deterministisch nach Schlüssel sortiert;
trockenen Fußes AUF einem See zu stehen ist der sichtbare Fehler, gegen den das
existiert.

**Reichweite wie beim Sink.** `walk.groundWaterLevel(level, scope)` ist der
exakte Zwilling von `groundSink`: eine geflieste Halle im See ist ein BODEN, in
ihr schwimmt niemand (`scope === 'built'` → `null`). Die Passierbarkeit
entscheidet weiter der Server, art-basiert. **KEIN Zusatzabstand über dem
Bett** — ein positiver Clearance höbe einen Watenden von dem Grund ab, auf dem
er steht, und kaufte nichts: die Stetigkeit ist Sache des `max`.

---

### A16.9 Die Szene über dem Boden — was nach E5 im Rezept steht

**Auf Etage 0 gibt es keine Bodenplatte mehr.** Ersatzlos aus `plates[]`
verschwunden sind: die Etagenplatte der Kontur (Oberkante 0,08, Körper 0,14),
die Raum-Bodenplatte je geschlossenem Raum (0,10), die Zonen-Fläche je
`always_visible`-Raum (0,09) und die Overlay-Fläche einer Zone auf einem
Flächenmodell (Modell-Oberfläche + 0,01). Ihr Ersatz ist das gestanzte Plateau
(§ A16.4) für die HÖHE und der Layer-Bake (§ A16.7) für das MATERIAL.

**`plates[]` trägt nur noch DEKLARIERTE Etagen** — `level != 0`. Nicht „oben":
ein Keller auf −1 liegt eine Etage unter dem Gelände und behielte sonst gar
keinen Boden.

**Die Höhenleiter, in einer Funktion:**

```python
storey_floor_y(level, storey) = level*storey + (0.0 if level == 0 else LEVEL_PLATE_TOP)
```

Alles, was auf einem Boden steht, misst von hier plus dem, was der RAUM
darüberlegt (`scene_recipe._plate_top`): **0 auf Etage 0**, sonst
`ROOM_PLATE_TOP` 0,10 (geschlossener Raum), 0,09 (Zone, `slab +
OVERLAY_SURFACE_LIFT`) bzw. 0,08 (Hof). **Die drei Konstanten `LEVEL_PLATE_TOP`
/ `ROOM_PLATE_TOP` / `OVERLAY_SURFACE_LIFT` sind seither ausschließlich die
Datums einer deklarierten Etage** und kommen auf Etage 0 in keinem `top_y`,
`base_y` oder `bottom_y` mehr vor.

Die Laufketten von „Terrace House" (gebaut) und „Salt Quay" (natürlich),
alt → neu:

| Größe | gebaut, ALT | natürlich, ALT | BEIDE, NEU |
|---|---|---|---|
| Etagenplatte Oberkante | 0,08 | — | — |
| Raumplatte / Zonenfläche | 0,10 / 0,09 | 0,01 | — |
| Boden, auf dem gestanden wird | 0,10 | 0,01 | **0,00** (`h_final`) |
| Wandfuß (Raum / Kontur) | 0,10 / 0,08 | — | **0,00**, gesäumt auf −0,14 (s. u.) |
| Prop `bottom_y` | 0,11 | 0,02 | **0,01** |
| Diorama `bottom_y` (ohne Regler) | 0,12 | 0,03 | **0,02** |
| Türschwelle ohne Deklaration | 0,10 | — | **0,00** |
| Gebäudemodell `walk_y_world` | 0,08 + `offset_y` | 0,00 + `offset_y` | **`offset_y`** |
| Aufzugs-Pad (Mitte) | +0,055 | — | **−0,015** (E5a: −0,025; seit Treppen v2 eine `PROP_CLEARANCE` höher) |

**Die beiden NEU-Spalten sind identisch — das ist der Punkt.** Die drei alten
BODEN-Zahlen 0,10 / 0,09 / 0,01 sind die roten Gegenproben dieser Etappe. Die
0,01, die bleibt, ist die Anti-Z-Fight-Haarlinie des PROPS über dem Gelände
(`PROP_CLEARANCE`), nie ein Boden. Eine DEKLARIERTE Etage hat sich um keinen
Millimeter bewegt: die Kontur-Platte der Etage 1 liegt weiter auf
`1·2,8 + 0,08 = 2,88`, die Raumplatte darauf auf `1·2,8 + 0,10 = 2,90`, ein
Keller-Raum auf `−2,8 + 0,10 = −2,70`.

**Vier Sprossen seit v6** (Nachtrag „Oberflächen-Raster", 2026-08-27). Über
diese Datums-Leiter ist eine Sprosse gekommen, und sie steht ganz oben:
**das gebackene Oberflächen-Raster → die Deklaration `walk_y_world` → die
Stockwerks-Platten → das Terrain**. Sprosse 0 ist der Nutzlast-Block `surface`
eines Dioramas oder eines `walkable`-Props, gelesen durch die eine Sample-Formel
(`surfaceHeightAt`) — das höchste antwortende Raster gewinnt, ohne
`plateCeiling`-Kappung, und wo keines antwortet, geht die Leiter unverändert
weiter. `standY = max(Kachel-Antwort, Weltboden)` bleibt, wie es ist: das
Terrain ist weiterhin die Untergrenze. Der `lift` dieses Abschnitts gilt für das
Raster genauso wie für sein Modell — es steht, wo das Modell steht.

**Der Wandfuß bekommt einen SAUM** (Befundrunde 2026-08-21). Ein Wandfuß ist
eine gerade waagerechte Linie, der Boden darunter ist es nicht. Bis E5a fiel das
nie auf, weil der Fuß in einem PLATTENKÖRPER steckte: eine Konturwand auf
`LEVEL_PLATE_TOP` 0,08 über einer Etagenplatte, die bis 0,08 − 0,14 = −0,06
reichte — **0,14 m Material unter dem Fuß**. Die Platte ist weg, der Fuß trifft
das nackte Gelände, und jeder Millimeter, den der Boden unter der Wand wegläuft,
reißt eine beleuchtete Lücke auf.

Also behält die Wand genau diesen Körper als Saum: **auf Etage 0 beginnt ein
Wandstück `WALL_SINK_M` = `LEVEL_PLATE_THICKNESS` = 0,14 m UNTER der Bodenlinie
und ist um denselben Betrag höher** (`scene_recipe`, Kontur- wie Raumwand).

| | ALT (E5a) | NEU |
|---|---|---|
| Etage 0, Kontur | `base_y` 0,00 · `height` 2,85 | **−0,14 · 2,99** |
| Etage 0, Raum | `base_y` 0,00 · `height` 2,85 | **−0,14 · 2,99** |
| Etage 1, Kontur | 3,08 · 2,85 | 3,08 · 2,85 |
| Etage 1, Raum | 3,10 · 2,85 | 3,10 · 2,85 |

Drei Eigenschaften, und alle drei sind der Grund für genau diese Zahl:

* **Die OBERKANTE bewegt sich nicht.** `base_y + height` ist unverändert, also
  ändert sich über dem Boden nichts — kein Fenster, kein Sturz, kein Konsument,
  der `base_y + height` liest.
* **Nur der FUSS bekommt ihn.** Ein Fensterbrüstungsstück beginnt auf dem Boden
  und wird gesäumt; Sturz und Glasband hängen höher und bleiben unberührt. Eine
  **Türschwelle ist keine Wand** — `doorways[].base_y` ist die STANDHÖHE der
  angrenzenden Räume und bleibt 0,00.
* **Eine DEKLARIERTE Etage wird gar nicht gesäumt.** Dort steht die Platte noch,
  und 0,14 ist exakt die Tiefe, in der ein Konturfuß die UNTERSEITE der
  Etagenplatte erreichte (3,08 − 0,14 = 2,94) und aus der Decke darunter zu
  hängen begänne. Das ist die OBERGRENZE des Saums; die UNTERGRENZE ist der
  Plateau-Rampenfall: die Außenfläche einer Wand liegt `WALL_THICKNESS/2` =
  0,035 m außerhalb des Rumpfes, dem der Stempel folgt, und gleich außerhalb des
  Grundstücks darf der Boden mit vollen `max_slope_deg` = 40° fallen —
  0,035 · tan 40° = **0,029 m**. 0,14 trifft die Obergrenze und schlägt die
  Untergrenze um das 4,8-fache. Beide Enden hergeleitet in
  `scripts/smoke_scene_recipe.py` [4a].

**Eine Platzierung auf Etage 0 steht auf dem Gelände AN IHREM EIGENEN (x, z)**
(Befundrunde 2026-08-21). Das Payload nennt jede Zahl gegen das Datum des
Szenen-Rahmens — `y = 0` ist der Boden unter dem ANKER-PIN, EINE Höhe für den
ganzen Ort. Auf einem gebauten Grundstück stimmt das exakt (§ A16.4 stempelt
eben auf genau diese Höhe); auf einem NATÜRLICHEN Ort stimmt es an einem Punkt
und sonst nirgends. Gemessen an „Salt Quay" (Pin-Boden −2,00 m, das Seebett):
seine beiden Ufer-Dioramen sind auf `bottom_y` −0,28 komponiert, werden also auf
−2,28 gezeichnet, während das Gelände unter ihren eigenen Ankern auf +0,277 bzw.
+0,335 steht — **2,56 m und 2,62 m tief begraben**, bei 5,08 m Relief über dem
Ort.

Die Regel ist die der WELT-PROPS (§ A9a), auf die Szene angewandt — der Renderer
hebt um

```
lift = groundAt(x, z) − datum          # datum = Boden unter dem Anker-Pin
```

und sie steht **einmal**, in `packages/scene-render/src/storeyGround.ts`
(`storeyGroundLift`), mit dem Höhen-Sampler als PARAMETER. Der 3D-Client reicht
`heightAt` hinein, die Admin-Vorschau `flatGround(0)` — deren Bühne ist eben,
also antwortet dieselbe Formel dort 0. Keine zweite Regel, keine Ausnahme.

* **`level != 0` wird NICHT gehoben.** Eine deklarierte Etage steht auf einer
  PLATTE; das Gelände reicht nicht an sie heran und darf sie nicht bewegen —
  derselbe Schnitt, den dieses Kapitel schon für `plates[]`, `storey_floor_y`
  und die Figuren-Leiter zieht.
* **Das GEBÄUDE-/FLÄCHEN-Modell auch nicht.** `role: "building"` steht nicht auf
  dem Grundstück, es IST das Grundstück, und es hat sein eigenes Ankergesetz
  (`walk_y_world`, `offset_y`), das die Figuren-Leiter zurückliest.
* **Das `walk_y_world` eines Dioramas fährt MIT.** Sonst stünden die Figuren des
  Raums weiter auf der komponierten Höhe, während die Hütte am Hang sitzt.
* **Raum-Mitte, Stellplätze und Raum-Marker brauchen nichts davon**: die holen
  ihre Höhe ohnehin schon punktweise aus dem Höhen-Sampler (`roomFloorWorldY`,
  oben) — dort wird der Term nur überschrieben, nie doppelt gezählt.
* **Ein `fixed`-Marker (Prop-Marker) bekommt ihn aber sehr wohl.** Er ist aus
  der Bounding-Box SEINES Props komponiert und bleibt sonst unberührt; stiege
  das Prop ans Ufer und die Sitzmarke nicht, säße die Figur in der Luft, wo der
  Stuhl einmal stand. Er wird an seinem EIGENEN Punkt gehoben.

**Und das DATUM selbst ist auch nur eine Höhen-Abtastung** (Befundrunde
2026-08-24, „Terrace House" schwebt). `datum` ist der Boden unter dem Anker-Pin,
im 3D-Client `tile.center.y` — gelesen aus genau dem Feld, das spät eintrifft
und bei jedem neuen Bake wieder wandert, und gelesen **einmal**, beim Bau der
Kachel. Für alles mit einem `lift` ist das folgenlos: `lift = ground − datum`
kürzt das Datum aus `datum + bottom_y + lift` heraus. Für das eine, das die
Regel bewusst NICHT hebt — das Gebäudemodell, das ja das Grundstück IST —, ist
das Datum die ganze Antwort, und ein veraltetes Datum ist exakt die Höhe, in der
das Haus in der Luft hängt.

Also trägt die Kachel ihr Datum genauso nach wie eine Platzierung ihren Lift
(`tileDatumStep` in derselben Datei, `redatumTile` im Client, auf demselben
`heightRevision`-Takt): **der RAHMEN wird bewegt, und die Nachhebung der
Platzierungen zieht denselben Betrag sofort wieder ab** — jedes gehobene Objekt
hängt IM Rahmen, wandert also mit und landet wieder auf `ground(anker) +
bottom_y`. Nur Gebäude, Platten, Wände und Labels stehen danach woanders, und
zwar dort, wo eine mit fertigem Feld gebaute Kachel sie hingestellt hätte. Die
`fixed`-Marker sind das einzige, was der Rahmen nicht trägt (sie sind in
WELT-Koordinaten komponiert) — die werden von `redatumTile` mitgeführt. „Nichts
zu sagen" (kein Sampler, NaN) hält auch hier das Datum fest: eine aus dem Cache
gefallene Kachel darf nicht auf die Welt-Null durchsacken. Der Vorgänger dieser
Prüfung war `main.relevelTiles`; sie ging mit der Bodenplatte („Ein Boden" E3),
deren Drapierung ihre zweite Klausel überwachte. Handzahlen:
`native/tests/Derivations/walk_math.md` § S3.

`offset_y` je Platzierung, `ground_offset_m` je Prop und `model_offset_y` je
Diorama wirken **unverändert** weiter (Entscheidung 4 des Plans) — nur messen
sie jetzt überall von derselben Null, und diese Null ist seit der Befundrunde
die unter dem Objekt statt die unter dem Pin. `layout.floor_offset_y` überlebt als
**reiner Feinjustage-Regler** eines einzelnen Raums (hebt, was IM Raum steht);
seine zwei alten Nebenjobs sind weg: es gleicht keinen zweiten Boden mehr aus,
und es ist **keine Wasserlinie** mehr — dafür gibt es `layout.water_level`
(§ A16.3).

**`floor_plan` — die Etage-0-Räume als Daten.** Additiv im Szenen-Payload, eine
Zeile je Raum auf Etage 0, in Rezept-Reihenfolge:

```jsonc
"floor_plan": [
  { "room_id": "hall",
    "polygon_world": [[-4,-4],[0,-4],[0,-1],[-4,-1]],   // SZENEN-Frame (m)
    "floor_kind": "wood",
    "closed": true },
  { "room_id": "pond", "polygon_world": [...], "floor_kind": "water",
    "closed": false, "water_level_effective": 8.0 }     // ABSOLUTES Welt-y
]
```

* `polygon_world` ist der Raumrumpf im **Szenen-Frame** (lokale Meter um den
  Anker-Pin) — tesselliert und gedreht, also Punkt für Punkt der Rumpf, den auch
  der Bake benutzt.
* `floor_kind` ist die Bodenart: `surfaces.floor`, sonst `"floor"` für einen
  GESCHLOSSENEN Raum und der **leere String** für eine Zone, die keine nennt
  (dort scheint das Gelände durch, und der Bake malt dort ebenfalls nichts).
* `closed` unterscheidet Raum von offener Zone (§ A5).
* `water_level_effective` steht nur auf einem Wasserboden und ist **die einzige
  absolute Welt-y-Zahl in diesem Payload**.
* **Keine Höhen sonst.** Raum-Spots, NPC-Plätze und Labels holen ihre Höhe aus
  dem Höhen-Sampler an genau dem Punkt, um den es geht.

Der Hof (`__ground__`, § A13a) steht nicht drin: er hat keinen Rumpf, er IST das
Grundstück. Etagen ≠ 0 stehen nicht drin: die haben Platten.

**Die Figuren-Leiter im Client — drei Sprossen, alle aus Daten:**

```
tileWalkY(tile, at) =
  1. declaredFloorAt(tile.declaredFloors, …)   ein Raum sagt seinen Boden an
  2. recipeFloorAt(tile.walkPlates, …)         eine DEKLARIERTE Etage (≠ 0)
  3. tile.center.y                             das Gelände
tileGroundY = standY(tileWalkY, heightAt(x, z))
```

Die MESH-Sprosse ist gelöscht, und mit ihr der ganze Strahlenapparat. Die
begehbare Fläche eines Flächenmodells IST die Zahl, die seine Spec deklariert
(`walk_y_world`); wo es keine deklariert, antwortet das Gelände, über das es
gezeichnet wurde. Der Strahl war nur ein Weg herauszufinden, welcher von ZWEI
Böden vorn liegt — es gibt einen. `plateCeiling` **bleibt** und gilt jetzt für
jedes `display` gleich: das ist die Etagen-Frage, und ein ungedeckelter
Plattengriff hübe eine Figur im Erdgeschoss auf die Platte darüber.

**Auf Etage 0 bekommt die LAUFENDE FIGUR keinen `WALK_CLEARANCE_M`** (Sprosse 3
antwortet blank): draußen läuft sie auf genau `heightAt`, und drinnen jetzt auf
ebendiesem Boden. Die Zugabe wird nur auf den beiden DEKLARIERTEN Sprossen
addiert, wo der Boden eine gezeichnete Fläche ist — und auf den Raum-SPOTS
(Mitte, Stellplätze, Sitz-/Liegepunkte), die eine Standmarke sind und keine
Bodenhöhe.

**Raum-Spots kommen aus dem Grundriss** (`scene/tiles.deriveRoomSpots`,
gefüttert aus `floor_plan`; die reinen Regeln in Browser-Szene `ground.ts` (E3 gelöscht)):

* **Raum-Mitte** = Flächen-**Schwerpunkt** des gezeichneten Rumpfes
  (`polygonCentroid`, Shoelace — nicht der Eckenmittelwert, den eine mit zehn
  Punkten gezeichnete Wand gegen die gegenüberliegende zöge). Liegt der
  Schwerpunkt AUSSERHALB des Raums — bei einem L-Grundriss der Normalfall —,
  gewinnt der nächstgelegene Rasterpunkt.
* **Stellplätze** = ein 6 × 6-Raster über 0,78 der Raum-Umschließenden
  (`roomSpotGrid`) mit POLYGON-Test. Jeder Platz bekommt seine EIGENE Datenhöhe;
  `SPOT_FLAT_M` = 12 cm bleibt als Toleranz, gemessen gegen die Höhen-DATEN.
  Unter einem gebauten Raum ist sie konstruktionsbedingt wirkungslos (§ A16.4
  hobelt das Grundstück eben), bei einer offenen Zone hält sie die Traube vom
  Hang, den die Zone hinaufläuft.
* **Bodenhöhe je Raum** (`roomFloorWorldY`): die Deklaration des Payloads, wo es
  eine gibt — ein Dioramen-`walk_y_world`, eine Etagen-Platte, oder die
  `overlay.y` einer Zone auf einem Flächenmodell —, sonst der HÖHEN-SAMPLER an
  genau diesem Punkt.
* **Sitz-/Liegeflächen werden weiter GEMESSEN**, und das ist kein Widerspruch:
  eine Sitzhöhe ist eine Eigenschaft eines OBJEKTS und wird an der eigenen
  Bounding-Box des platzierten Props abgelesen. Nicht mehr gemessen wird der
  BODEN, gegen den sie beurteilt wird. Die Fenster sind für eine 1,70-m-Figur
  hergeleitet (`furnitureUse`): Sitzfläche 0,25…0,70 m über dem Boden, Liegefläche
  zusätzlich mindestens 1,6 × 0,7 m.
* **Tür-Referenz**: kein Strahl. `tile.roomDoors` kommt direkt aus `doorways[]`
  (Position **und** `base_y`).
* **Marker** werden nur noch um die Differenz zwischen dem Boden des RAUMS und
  dem Etagen-Datum verschoben, gegen das der Server sie komponiert hat. Auf einem
  gebauten Erdgeschoss ist diese Differenz 0 und die Schleife ändert nichts —
  genau der Punkt. `fixed`-Marker (Prop-Marker) bleiben unberührt.

**Das szenen-eigene 17 × 17-Relief ist gelöscht** (Entscheidung 1 des Plans,
ohne Ersatzschiene): `scene_recipe.compose_terrain`/`terrain_frame`, der
`terrain`-Block im Payload, `map3d.relief`, `layout.relief_flat`,
`relief.scene_ground_lift`/`has_relief`/`ground_lift_at` und die
Relief-Zweige von `scatter_curves`. **Lokales Relief autoriert man über
Höhenflächen der Karte.** Was an ihre Stelle tritt, ist überall dieselbe Zeile:
`world_geometry.ground_y`. Die Auflösungsregel „die innerste ENTHALTENDE
Location mit einem Feld gewinnt" ist damit weg — es gibt EIN Feld, und wer es
formt, entscheidet der Bake einmal (`draws_built_floor`).
`shared/world_dev_schemas` darf `flat` weiter nennen; es erzeugt kein Feld mehr.

**Admin.** `FloorPlanPreview` zeichnet die Etage-0-Böden als flache texturierte
Polygone auf `y = 0` aus `floor_plan`; eine LEERE Art zeichnet **nichts**.
Etagen ≠ 0 behalten ihre Platten. Die Bühnenplatte liegt auf 0, schreibt keine
Tiefe und wird zuerst gezeichnet — sie ist eine Messhilfe, kein Boden.
`PlanSidePanel` trägt für Etage-0-Räume „Edge transition (m)"
(`layout.edge_blend_m`, 0…8, Default 0 — **0 ist ein Wert**) und für einen
Wasser-Boden „Water level (m)" (optional, leer = der Bake entscheidet),
„Depth (m)" (0,2…20, Default 2,0) und „Shore ramp (m)" (0…20, Default 3,0). Ob
ein Boden Wasser ist, entscheidet die **Material-KLASSE** der Surface-Bibliothek
(`water`/`ice`) — nie der Name, nie die Farbe.

---

### A16.10 Die 2D-Karten schattieren das Relief

Die ehemalige 2D-Spielerkarte (entfernt in plan-native-client Task 8) und die Minimap des 3D-Clients
(`hud/src/hud/Minimap.tsx`) legen dieselbe Schattierung über ihre
Terrain-Farben: `hillshadeImage()` aus `@anima/scene-render` — Normale aus dem
Höhen-Gradienten, Licht aus Nordwest (Azimut 315°, Höhe 45°), neutrales Grau
moduliert, Alpha proportional zur Hangneigung (maximal 0,35; **ebener Grund
schreibt Alpha 0**). Beide rufen mit `MAP_RELIEF_Z_FACTOR` = 3, der
kartografischen Überhöhung: die Quelle ist die **Übersicht** (eine Karte ist die
Fernsicht), und ohne Überhöhung bliebe ein 5-m-Hügel dort rund eine von 255
Stufen. Nachgeladen wird **nur bei Wechsel von `height_sig`**, über den ohnehin
laufenden Worldmap-Poll. Zeile 0 des Bildes ist die nördlichste Gitterlinie und
landet in beiden Projektionen oben, ohne Achsen-Spiegelung.

**Was hier NICHT passiert:** der Karten-EDITOR bleibt bewusst ohne Hillshade —
er zeigt Höhenflächen als eigene Ebene mit Zahl-Label
(`frontend/src/tabs/map/HeightLayer.tsx`), weil ein schattiertes Bild eine
zweite, hübschere Antwort auf „wie hoch ist es hier" wäre, die niemand mit der
Zahl vergleichen kann, die die Regeln benutzen.

**Nebel und Raycasts.** Nebel-Quads werden auf ~64 m gekachelt (`FOG_TILE_M`)
und hängen je Kachel auf `max(Höhe darin) + 5 cm`; **gekachelt wird nur, wo das
Gelände sich bewegt** — ein Schleier-Rechteck, unter dem die Spannweite des
Bodens unter `FOG_FLAT_EPS_M` = 0,25 m bleibt, bleibt EIN Quad. Eine Welt ohne
Relief kostet damit exakt so viele Draw Calls wie vor dem Relief.

---

### A16.11 Die Beweise — welcher Smoke zeigt was (§ B5a)

Numerische Verifikation, nie Screenshots. Jede Zahl wird im Docstring des
Skripts **von Hand aus der Spec hergeleitet**; das Skript misst nur, ob der Code
sie produziert.

**Server — die Höhenfunktion und ihre Stempel**

| Skript | was es herleitet |
|---|---|
| `scripts/smoke_height_bake.py` | die Pipeline: [1b] Wasser-Invariante über die ganze Fläche, [4] Reinheit über 2/4/8/16/32/64-m-Gitter (EXAKTE Gleichheit an allen gemeinsamen Punkten), [6] die `err[k]`-Schranke auf 513², [8] der Zonen-Wasser-Carve nach den Plateaus |
| `scripts/smoke_heightfield.py` | Rasterung, Rampe, Überlappung inkl. Senke, Sanitizer-Klemmen, Signatur/Store/`ground_y`, Ursprungs-Verankerung, Vergröbern, [8] die bilineare Handtabelle, [13] das Mikro-Relief (xorshift Schritt für Schritt, negative Lattice-Indizes, Null-Ring, oberste Art gegen `kind_at`), [14] Übersicht == Kacheln auf dem Kachel-Schritt, [14b] die 4-m-Übersicht gegen die Kacheln, [14d] die Kosten |
| `scripts/smoke_plateau_polygon.py` | der Auto-Plateau auf konkavem Umriss — samt roter Gegenprobe, dass ein gespeichertes `level_ground` nichts mehr stempelt |
| `scripts/smoke_slope_gate.py` | die Hangprobe am Punkt (Wildnis → Wildnis, 1,0 m zurück, nur Steigung) und die Ausnahme für **gebaute** Orte (`draws_built_floor`), plus die rote Gegenprobe „`natural_floor` steht in keinem Payload" |
| `scripts/smoke_nav_grid.py` | Routing: Steilheits-Tod je Zelle, Fußabdruck-/Öffnungs-Ausnahmen, Höhenstrafe |
| `scripts/smoke_world_geometry.py` | `ground_y` als die eine Lesung |
| `scripts/smoke_model_surface.py` | das Oberflächen-Raster (v6): **part 0** die Gründe eines Backens, **part 1** die Zellenregel Knoten für Knoten an einer rein in Python geschriebenen Mini-GLB (80/20/20/90 cm + `null`) samt beider Boxen, `extent_snapped` unter zwei Fixen und der Gültigkeitsprüfung, dazu der WELT-Schritt (`target_m` 20 → `s` 10 → `step` 0,025 Modell-Einheiten, 81×81 Knoten, 80/20/**20** cm an den verschobenen Indizes — die 0,6 Modell-Einheiten unter der Kante sind bei `s` 10 sechs WELT-Meter Luft, also gewinnt die Basis; `target_m` 0 lässt 9×9 @ 0,25; die `max_cells`-Kappe greift NACH der Umrechnung — mit 100 Zellen verdoppelt sich 0,025 bis auf 0,4 Modell-Einheiten = 4 m Welt (6×6); eine v2-Datei liest sich als `stale`), dazu die **Hütte** (geschlossene Hülle, `target_m` 5 → `s` 2: innen und in der Tür antwortet der BODEN, auf der Wand und unter dem Dachüberstand die Dachoberkante) und ihre Gegenprobe mit 0,5 m Innenhöhe (zu niedrig → Dach), **part 2** die Sampler-Handtabelle |
| `scripts/smoke_walk_gate_scene_cache.py` **[S7]/[S8]** | der Server-Leser `stand_height_at` auf demselben Raster (seit E4 ohne Aufrufer in `/play/pos`): 0,3-m-Kiste, 0,8-m-Block, Etage-0-Filter, Anker-Lift, TTL-Cache, der defekte Sidecar, der auf Boden zurückfällt statt zu 500, und das Loch im Raster, das auf die Raum-Deklaration fällt |
| `scripts/smoke_improvement_types.py` **[14]/[15]** | der Bestands-Bake: Kandidaten und `is_done` über `read_surface`, der bei APPLY neu gelesene Fix, `busy` = `CandidateBusy` (verbraucht keinen Versuch) gegen den echten Fehlschlag, das Cache-Vergessen je Subject |
| `scripts/smoke_water_meta.mjs` | was die Admin-UI über Wasser liest und zeichnet: die Leser aus dem freien `meta` (Zahlen, Profil, gewrappte Fließrichtung, Bett-Art), das EINE Prädikat `meta.water` gegen Namen und Material-Klasse, Art-Vorgabe vs. Flächen-Überschreibung, die Yaw-Konvention des Pfeils samt Flächen-Schwerpunkt (W3), und der `map_water`-Verweis des Lageplans |
| `scripts/smoke_height_math.mjs` | die Autorierungs-Arithmetik des Karten-Editors (`heightMath.ts`) |

**Server — Material und Szene**

| Skript | was es herleitet |
|---|---|
| `scripts/smoke_terrain_layers.py` | [1] Raster == `rank_at` == `kind_at` an 500 Gitterproben, die sd-Quantisierung, der Endpunkt in beiden Modi, `uniform`, `waters` |
| `scripts/smoke_terrain_types.py` [9] | die Sanitizer der Katalog-Felder (`edge_blend_m` mit 0 als WERT, Relief-Amplitude/Welle) |
| `scripts/smoke_scene_recipe.py` | die Rezept-Zahlen der neuen Leiter, die roten Gegenproben (0,08 / 0,09 / 0,10 dürfen auf Etage 0 in keinem `top_y`/`base_y`/`bottom_y` auftauchen), `floor_plan`, `draws_built_floor`; **[4a]** der Wandsaum — beide Grenzen des 0,14-Maßes von Hand, die feste Oberkante, der ungesäumte Sturz, die ungesäumte Türschwelle und die unbewegte deklarierte Etage |
| `scripts/smoke_scene_recipe.py` **[7g]/[7h]** | das Oberflächen-Raster am Spec (v6): `code_version` **11** (siehe [7i]), der Block unverändert am Raum-Spec, `walkable` + Block nur am getaggten Prop, die bewegte Signatur — und je Kopie eines mehrvariantigen Props das Raster IHRER Store-Variante |
| `scripts/smoke_room_stand.py` | der freie Stehplatz (§ A1.4): die vier Konstanten, der L-Raum mit `near` im Ausschnitt, der um 30° gedrehte Tisch bei 0,20 m und 0,40 m, zwei Mitbewohner in 0,50 m durch die ganze Gleichstands-Leiter, die Türzone einer 1,0-m-Tür, und der Raum, in dem niemand stehen kann |
| `scripts/smoke_room_return_point.py` | der Stehpunkt im Rückkehrraum (§ A1.4): Aufwachen und Erscheinen landen im Gästezimmer statt auf der Location-Mitte im Bad, der Raum ohne freien Punkt bekommt seinen Innenpunkt, ein Punkt in der Hülle bleibt |
| `scripts/smoke_room_writers.py` | jeder Schreiber von `current_room` (AST über `app/` und `plugins/`) steht mit Begründung in der Liste, wo die Figur danach steht — ein neuer Schreiber ohne Eintrag schlägt fehl, ein verschwundener Eintrag ebenso |
| `scripts/smoke_terrain_query.py` / `scripts/smoke_terrain_areas.py` | `kind_at` und die Flächen-Speicherung, aus der die Priorität kommt |

**Client — Höhe, Schnitt, Wasser, Szene**

| Skript | was es herleitet |
|---|---|
| `native/tests/Derivations/terrain_lod.md` | CDLOD: Stufen-Ranges, Morph-Fenster, `err`-Auswahl gegen `MAX_PIXEL_ERROR`, `h_gpu == h_cpu`, der analytische Klick-Marsch |
| Browser-Smoke `smoke_world_height.mjs` (E3 gelöscht) | EINE Lesung statt zweier — die Zahlen, die der zweite Term nicht mehr erzeugt |
| `native/tests/Derivations/height_tiles.md` | die Ladepolitik: Wunschmenge im 560-m-Radius, Batching, Cache-Kappe |
| Browser-Smoke `smoke_relief_math.mjs` (E3 gelöscht) | das Feld-Lesen und die zwei Reiselinien-Ableitungen (auf Weltfeld + Reiselinie zurückgeschnitten) |
| `native/tests/Derivations/layer_cut.md` | die Schnitt-Arithmetik (sd-Interpolation, `b = 0`-Kante, `fwidth`-AA), EIN Spiegel-Bauer von beiden Quellen gespeist, und die **Löschungs-Prüfung**: die gestrichenen Drape-/Platten-Namen kommen in den Quellen nicht mehr vor, `rebuildAreas` setzt **gar keine** `position.y` |
| Browser-Smoke `smoke_water_plane.mjs` (E3 gelöscht) | [3] die E1-Invariante unabhängig nachgerechnet samt Gegenprobe, die Ufer-Alpha-Stützstellen, [5] die Zonen-Wasser unter einem Punkt (Vorrang vor gemalten Flächen, Letzter-gewinnt, `null` wird nie 0, der Schwimmer am Zonen-Spiegel) |
| `native/tests/Derivations/walk_math.md` | die Figuren-Leiter, die identische Kette gebaut == natürlich, die roten Gegenproben auf 0,10 / 0,09 / 0,01, und dass `walkCeiling`/`acceptsWalkHit`/`groundLift` nicht mehr existieren; **§ S** `storeyGroundLift` — die Seeufer-Zahlen von Hand, die ebene Bühne der Admin-Vorschau, und die drei Nicht-Heber (deklarierte Etage, Gebäudemodell, fehlender Sampler) |
| Browser-Smoke `smoke_surface_math.mjs` (E3 gelöscht) | `surfaceHeightAt`/`highestSurfaceAt` gegen DIESELBE Handtabelle wie der Python-Zwilling (`smoke_model_surface.py` part 2), Zahl für Zahl — Knotenwert, Bilinear-Mitte, `null`-Nachbar, Punkt außerhalb, Yaw, `measure xyz`, `lift`, höchstes gewinnt |
| `native/tests/Derivations/room_spots.md` | Schwerpunkt (inkl. L-Raum, dessen Schwerpunkt draußen liegt), Raster + Polygon-Filter als Schwerpunkt-Rückfall, Möbel-Fenster, Zonen-Wasser-Auswahl |
| `native/tests/Derivations/pair_realtime.md` | die Echtzeit-Phase eines Paar-Clips (§ A8a) auf der Szenen-Uhr des Auftrags (`SceneClock`): Startwert einmal bei der Annahme, ein Frame addiert `dt · tempo`, Freeze hält die lokale Uhr, Loop wickelt / Einmal-Clip klemmt; kein Schnappen pro Poll |
| Browser-Smoke `smoke_pair_clip_tempo.mjs` (E3 gelöscht) | das Szenen-TEMPO (§ A8a/§ A8c): Paar-Uhr `+dt · tempo`, Schnappen nach dem Vorrücken, Klemmen auf [0.2, 1], der Abschluss bei Tempo 0,5 (Clipsekunden, Durchlauf = Cliplänge), [7] die Uhr eines Solo-Möbellaufs am `place`-Block |
| `scripts/smoke_readout_reports.mjs` | the channel readout reports (§ A8a): one row per key and second, means of the insertion share and part radius, the last rest radius and depth, reach edges across window ends, one send per scene, nothing for a figure outside a scene |
| Browser-Smoke `smoke_finale_clip.mjs` (E3 gelöscht) | der Abschluss-Clip (§ A8c): einmal pro `id`, von vorn, eigene Uhr; Gruppenrollen [8]; Alt-Hälften [9] (`<kind>__<role>~<alt>`, Rückfall `base`); Durchläufe `loop_count` [10] |
| `scripts/smoke_clip_loop_count.py` | Wiederholungen eines Loops (§ A8, `loop_count`): Mixer-Modus, echter `AnimationMixer` hält nach N Durchläufen, gezählte Paar-Phase, Moduswechsel im letzten Durchlauf |
| `scripts/smoke_group_role_points.py` | die Rollenpunkte einer GRUPPE (§ A8a, G3): drei Rollen bei 90°, fünf bei 180°, jede Figur auf `anchor + R(yaw)·root` ihrer eigenen Hälfte, auf einem Platz in Slot-Höhe; Vektor `group_role_points.json`, Server-Gegenprobe `scripts/smoke_group_role_points.py` |
| `native/tests/Derivations/pair_storey.md` | die HÖHE eines Paares (§ A8a): ohne Platz steht es auf dem Boden SEINES Raums (`tiles.roomStandY` — Obergeschoss, Keller, Flur), nicht auf dem Gelände unter dem Haus; nur der Grund des Ortes nimmt das Gelände, ein Platz seine Slot-Höhe |
| Browser-Smoke `smoke_marker_floor.mjs` (E3 gelöscht) | die HÖHE eines Raum-Markers im Client (`tiles.deriveRoomSpots`): Raumboden OHNE Diorama-Raster (Deklaration, sonst Gelände) unter der Platzmitte + `offset_y` − Absenkung; die Raummitte bleibt auf dem Raster (Befund 2026-10-20: Tisch in der Raummitte hob den Liegeplatz um 0,69 m) |
| `native/tests/Derivations/undergrowth.md` § J | der Unterwuchs-Filter gegen die Maske, mit Gegenprobe |
| Browser-Smoke `smoke_natural_ground.mjs` (E3 gelöscht) | die drei Naturstufen auf dem KOMPONIERTEN Ergebnis |
| `scripts/smoke_hillshade.mjs` | die Schattierungs-Tabelle samt Überhöhung und den roten Gegenproben |
| `scripts/smoke_terrain_shape.py` | Geländebild Stufe 2 (§ A16.2): Sanitizer der Form-Keys und von `relief_octaves`, Hügel- und Bergpunkte von Hand (Gratfeld Oktave für Oktave), Berg ≤ `height_m` und 0 auf der Kontur, Rauheit 0 = Hügel, Spiegel-Schlucht, grobes Gitter = feines Gitter, Relief-Oktaven von Hand, Signatur über jedes neue Feld, unveränderte Daten = dieselben Bits wie Commit c9151aec5 |


## A17. Die Fernkulisse — `backdrop` im Worldmap-Payload

**Reine Optik: der Server autoriert, der Renderer zeichnet.** Die Fernkulisse
ist ein Gebirgs-Schattenriss am Welthorizont — kein Kollisionskörper, keine
Höhe, kein Nav-Einfluss, nichts, wohin man laufen könnte. Wer die Ferne
sperren will, malt unpassierbares Gelände; die Kulisse schließt den Blick,
nicht den Weg. Sie reist im Worldmap-Poll mit, aus denselben Gründen wie die
beiden Laufgrenzen (§ A1.3): sie ist eine Welt-Einstellung, dieser Poll läuft
ohnehin, und sie wird **nie gefoggt** — eine Silhouette am Horizont ist von
überall sichtbar und verrät nichts über die Welt. **Fehlt der Schlüssel, ist
sie aus** (das ist auch, was ein älterer Server schickt): absent und
ausgeschaltet sind für den Client ein und derselbe Zustand, es gibt keinen
Default-Ring.

```jsonc
"backdrop": {
  "height_m": 120.0,                     // Kammhöhe in Welt-Metern
  "seed": 1,                             // uint32, Profil ist reine Funktion
  "arcs": [[157.5, 202.5]]               // fertige Winkelbereiche in Grad
}
```

**Die Bögen sind serverseitig fertig gerechnet** (`app/core/backdrop.py`). Die
Autorierung nennt Himmelsrichtungen (`game.backdrop_arc`, kommasepariert aus
{N, NE, E, SE, S, SW, W, NW}; leer = Vollring), der Client bekommt nur noch
Grad. Verbindlich ist der Figuren-Kompass dieses Vertrags (§ A1.8): **0 = Süd,
90 = Ost, 180 = Nord, 270 = West**, also Bodenrichtung
`(x, z) = (sin a, cos a)` bei x nach Osten und z nach Süden. Jedes Segment
deckt 45° zentriert auf seine Richtung ab (N = 180 ± 22,5 → `[157.5, 202.5]`),
benachbarte Segmente wachsen zu EINEM Bogen zusammen, und **ein Bogen wickelt
nicht um**: `0 ≤ start < 360` und `start < end ≤ start + 360`, ein über 0
laufender Lauf wird also als `[337.5, 382.5]` geliefert und nicht in zwei
Stücke zerlegt — der Renderer streicht nur von `start` nach `end`. Der
Vollring ist der eine Bogen `[0, 360]`. Die drei Zahlen sind validiert und
geklemmt: `height_m` auf [20; 300] (Default 120), `seed` auf uint32 (Default
1), Unbrauchbares fällt auf den Default zurück (Muster `relief.py`, ein
Warn-Log pro Einstellung). Autoriert wird in `/admin/settings → Game`
(`backdrop_enabled` / `backdrop_arc` / `backdrop_height_m` / `backdrop_seed`);
die Seite ist serverseitig gerendert, die FELDER erscheinen also erst nach
einem Server-Neustart — die WERTE wirken danach mit dem nächsten Poll.

**Verifikation:** `scripts/smoke_backdrop.py` (Kompass gegen die
Richtungsformel, die Handfälle "N" / "N,S" / "N,NE,NW" / Vollring / Junk, die
Klemmen und der Payload-Block; rote Gegenprobe mit der gespiegelten
Grad-Konvention 0 = Nord), Client-Seite in
`native/tests/Derivations/backdrop_math.md`.

## A18–A20. Entfällt seit 2026-08-21 — zusammengezogen in § A16

Die Etappen-Kapitel „Ein Boden" (E1/E3/E4/E5a/E5b) trugen zeitweise die
Nummern § A18 bis § A20. Sie sind zu **§ A16** verschmolzen; die Nummern
bleiben als Stub stehen, weil sie nicht neu vergeben werden dürfen. Die
Code-Kommentare und Smokes, die bis 2026-09-21 auf § A19 Nr. 1–6 zeigten, sind
auf die Zielparagraphen umgehängt; diese Tabelle bleibt als Auflösung stehen
(ältere Stände und Commit-Nachrichten nennen die alten Nummern weiter):

| alte Fundstelle | die Regel steht heute in |
|---|---|
| § A19 Nr. 1 — Etage 0 hat keine Platte mehr, `terrain`/`natural_floor` werden nicht mehr gelesen | § A16.9 |
| § A19 Nr. 2 — die Höhenleiter in einer Zeile (`storey_floor_y` + Raum-Auflage) | § A16.9 |
| § A19 Nr. 3 — die Etage-0-Räume als Daten (`floor_plan`) | § A16.9, Payload-Form in § B1 |
| § A19 Nr. 4 — `surfaces.floor` ist direkt eine Bibliotheks-Art | § A16.7 (Layer-Schnitt), § A16.9 (`floor_kind`) |
| § A19 Nr. 5 — der Wasserspiegel | § A16.8, präzisiert durch die Wasser-Ergänzungen in Teil C |
| § A19 Nr. 6 — das szenen-eigene 17 × 17-Relief ist gelöscht, nichts drapiert mehr | § A16 / § A16.1, Beschluss in der v6-Präambel Nr. 12 |

**§ G1–§ G5 gehören nicht in dieses Dokument.** Code-Kommentare, die sie
nennen, verweisen auf `development_instructions/done/plan-ein-boden.md`; die
davon noch geltenden Regeln stehen hier in § A16.

## A21. Items in der Welt — `GET /play/locations/{location_id}/items`

Neu 2026-11-27 (Plan `docs/superpowers/plans/2026-11-27-items-in-world.md`).
Ein **Item** mit dem Flag `world_placeable` liegt sichtbar im Raum; alle
anderen Items bleiben reine Inventar-/Raumdaten. Props bleiben fest im Raum
und gehören weiter in die Szene (§ B1); Items sind beweglich und reisen in
einem EIGENEN Payload, damit das Szenen-ETag nicht bei jedem Aufheben kippt.

**Anker (Server).** Jeder Raum-Eintrag eines platzierbaren Items trägt
`anchors: [{at: [x, z], y, yaw, on}, …]` — **einen Anker pro Stück** (seit
2026-12-17; vier Becher liegen auf vier Plätzen, `anchors[k]` ist Stück `k`, die
Liste ist nie länger als `quantity`, kürzer nur, wenn der Raum keinen freien
Platz mehr hat) — im **Location-lokalen Meter-Rahmen** der
Szenen-Platzierungen; `y` ist die Höhe über dem Raumboden (auf einem Tisch
schon inklusive Tischplatte), `on` die Platzierungs-ID der Ablagefläche oder
`""`. Er wird nur auf Schreibpfaden gesetzt: Hinlegen per Admin
(`add_item_to_room`), Fallenlassen (Füße des Avatars, `drop_item`),
Einschalten des Flags (`update_item`) und einmal je Serverstart
(`backfill_anchors`; davor stellt `migrate_legacy_anchors` das frühere einzelne
`anchor` einmalig auf `anchors: [anchor]` um). Ein weiteres Stück bekommt einen
eigenen freien Platz gegen ALLE belegten (die anderen Stücke desselben Items
eingeschlossen, `fill_anchors`); Fallenlassen hängt den Platz an den Füßen an,
statt den Stapel zu verschieben. Wer Stücke wegnimmt, nimmt zuerst das
angeklickte (`unit`), sonst die letzten (`take_anchor`). `upsert_location`
repariert Anker, deren Ablage verschwand, sich bewegte oder deren Boden-Item
jetzt unter einem Möbel liegt, und kürzt Anker über `quantity`
(`item_placement.repair_anchors`). Die Platzwahl ist deterministisch pro
`item_id` (`item_placement.compute_anchor`): erst ein freier 5-cm-Rasterpunkt
auf einer Ablagefläche — ein Prop mit `surface: {height_m, rect?}` (Prop-Editor
„Storage surface“, geklemmt auf die Variantenhöhe) —, sonst ein 10-cm-Punkt auf
dem Boden höchstens 1 m vor einer Wand, frei von Props und anderen Items.
Optional beschränkt `rect: {x_m, z_m, width_m, depth_m}` (Mittenversatz und
Größe in Prop-lokalen Metern der unskalierten Grundfläche, skaliert und
geklemmt auf die Variante) die Ablagefläche auf ein Teilrechteck des
Grundrisses.

**Payload.** Pro Betrachter (aktiver Avatar), reiner Lesepfad — versteckte
Items erscheinen nur mit Fund-Zeile, der Abruf schreibt keine:

```json
{"location_id": "loc", "items": [{
  "item_id": "key", "unit": 0, "room_id": "study", "name": "Messingschlüssel", "quantity": 1,
  "at": [2.0, 1.5], "y": 0.75, "yaw": 208.0, "size_m": 0.1,
  "model_url": "/inventory/items/key/model?v=…", "model_version": "…",
  "image_url": "/inventory/items/key/image",
  "actions": [{"id": "look", "label": "Anschauen", "source": "core"},
              {"id": "take", "label": "Nehmen", "source": "core"}]}]}
```

**Eine Zeile pro Stück:** ein Stapel aus vier Bechern sind vier Zeilen mit
derselben `item_id`, `unit` 0–3 und je eigenem `at`/`y`/`yaw` (`anchors[unit]`);
`quantity` bleibt die Größe des ganzen Stapels. Der Client führt ein Stück unter
dem Schlüssel (Raum, `item_id`, `unit`).
`ETag`/`304` wie § B1a (Eingabe-Fingerabdruck: Einträge, Funde, Mesh-Version,
Name/Größe/Flag, Aktionen, Sprache). Ohne Anker kein Eintrag; `model_url` ist
`null`, solange kein GLB existiert — dann zeigt der Client eine
kamerazugewandte Bildkarte der Höhe `size_m`. Ein GLB wird so skaliert, dass
die längste AABB-Kante `size_m` ist, Unterkante auf `y`, gedreht um `yaw`.
Neu laden auf das Sync-Topic `self` (geht bei einer Änderung eines
platzierbaren Items an alle Avatare der Location).

**Aktionen.** `look` (HUD-Modal über `GET /play/room-item/{id}`), `take`
(`POST /play/pickup {item_id, unit}` — nimmt genau das angeklickte Stück; ein
inzwischen fehlendes `unit` nimmt irgendeines), `read` (HUD-`ReadingModal`), Paket-Aktionen über die
Capability `item.actions` (`POST /play/room-item/action`). Vor allem außer
`look` läuft der Avatar hin: `POST /play/room-item/approach {item_id, unit}` →
`{point: [x, z], room_id}` (Location-lokal) — 16 Richtungen im Radius
`0.45 + size_m/2` um das Item, bei einem Tisch-Item um die nächste
Tischkanten-Mitte, frei von Props (Figurradius 0,25 m); nichts frei → `409`.
Ein abgebrochener Weg sendet nichts. Mesh eines Items: Occasion `mesh_item`
(Admin → Items → Mesh, auch „von anderem Item kopieren“). Die Erzeugung fordert
`face_num` Dreiecke an (Feld im Reiter, Vorgabe 20 000, 500–200 000); liefert das
Backend mehr als 5 % darüber, reduziert Blenders `lod`-Skript vor der
Veröffentlichung (`merge_vertices`, UVs/Textur bleiben; bis zu drei Durchgänge, bis
das Ziel erreicht ist oder ein Durchgang nichts mehr bringt). Die eingebettete
Grundfarbe wird auf `texture_px` (Vorgabe 1024, 256–4096, längere Kante) verkleinert:
JPEG bei OPAQUE-Material, PNG bei Alpha-Material, verlustbehaftetes WebP in einem
`EXT_texture_webp`-Platz. Ein bestehendes Mesh verkleinert
`POST /inventory/items/{id}/mesh/reduce {face_num, texture_px}`; `model.json` trägt
`face_num`, `tris`, `tris_delivered`/`reduced_from`, `reduce_passes`,
`texture_px`/`texture_size`/`texture_mime`/`texture_bytes` (Fehler des
Nachschritts als `reduce_error`/`texture_error`, das Mesh erscheint trotzdem). Bild, Mesh und
Reduktion erscheinen als getrackte Aufgaben in der Queue. Wird ein Item mit
`world_placeable` angelegt oder darauf umgestellt und hat es kein Mesh, startet der Server
beides selbst (`item_mesh.ensure_world_assets`: Bild falls fehlend, dann Mesh mit den Vorgaben);
ein gescheiterter Automatik-Versuch steht als `auto_error` in `model.json` und wird erst nach
einem manuellen Erzeugen wieder versucht. Ein Neustart beendet laufende Mesh-Jobs; der
Boot-Schritt `item_mesh.recover_interrupted` setzt ihre `running`-Einträge zurück (`done` mit
vorhandenem Mesh, sonst `none`, Feld `interrupted_at`) und startet die Automatik für
platzierbare Items ohne Mesh neu.

**Verifikation:** `scripts/smoke_item_placement.py`, `smoke_item_anchors.py`,
`smoke_item_world_payload.py`, `smoke_item_actions.py`, `smoke_item_mesh_faces.py`, `smoke_item_texture.py`, `smoke_item_auto_assets.py`, `smoke_item_mesh_recover.py`; Client
`native/tests/ItemPayloadTests.cs` und `native/Check/ItemsCheck.cs`.

---

# Teil B — Ziel-Vertrag v4: das Szenen-Rezept

Kern des Umbaus: EIN Endpoint liefert die komplette darstellbare Szene
einer Location als **fertige Primitive und Platzierungs-Specs**. Der
Client (und die Admin-Vorschau) besitzen danach genau ZWEI generische
Geometrie-Routinen — „Primitiv bauen" und „Modell platzieren" — und
keine einzige eigene Geometrie-Entscheidung mehr.

## B1. `GET /play/locations/{location_id}/scene`

Current scene recipe version: **18** (`SCENE_RECIPE_VERSION = 18`), adding
model-owned water regions on prop and room diorama specs (see § C3).

**Jede Zahl dieses Payloads ist ein WELT-METER.** Der Composer liefert
`k = 1` und `extent_m = plan_width_m`; jedes `_m`-Feld ist damit direkt ein
Meter (§ A1.8). Die drei Skalare `extent_m`, `k` und `storey_m` bleiben
trotzdem im Payload, und Konsumenten rechnen mit dem GELIEFERTEN `k`
(× 1 ist richtig) statt mit einer eigenen Konstante — `extent_m` schon gar
nicht, es ist so groß wie die Location. Einen zweiten Maßstab gibt es in
keinem der beiden Renderer mehr, und `map3d.extent_m` ist auch als
Admin-Regler weg: der Sanitizer verwirft das Feld, es hat keinen Schreiber.

```
{
  signature,                 # deckt map3d + alle Raum-Layouts + Modell-
                             # Metas + Prop-Sidecars der Location ab —
                             # dazu die aktuelle Jahreszeit als Token
                             # (E2c): Prop-Varianten und Boden-Texturen
                             # wechseln mit der Spielzeit, ohne dass ein
                             # gespeicherter Wert sich bewegt; dazu das
                             # gemalte Gelände (`terrain_sig`) und der
                             # walkable-Schalter jedes platzierten Props
                             # (§ B1a: Obermenge aller Payload-Eingänge)
  boundary,                  # [[x,z],…] — der Fußabdruck der Location im
                             # SZENEN-Rahmen (= lokale Meter um den Anker-Pin,
                             # dieselben Punkte wie in der Worldmap-Zeile,
                             # § A1.3). Kein Konsument transformiert sie ein
                             # zweites Mal und keiner synthetisiert ein Quadrat
  extent_m,                  # Breite der Bounding-Box dieses Fußabdrucks in
                             # Metern (= plan_width_m); Laderadius, Viewport
                             # und Backdrop hängen daran. NIE eine Konstante
                             # annehmen (früher 8)
  k, storey_m,               # abgeleitete Skalare (Welt-Einheiten)
  levels: [ { level, floor_y } ],
  style: { wall_color, floor_color, glass_color, glass_opacity, door_color,
           upper_wall_opacity, upper_floor_opacity, room_palette: [...],
           elevator_frame_color, elevator_pad_color, elevator_cabin_color,
           elevator_cabin_opacity, elevator_glass_opacity },
           # Editor-Overlays (Marker/Lineal) bleiben bewusst lokal —
           # Vorschau-AIDs, keine Vertragsgeometrie

  # --- fertige Primitive (Reihenfolge egal, alles Welt-Koordinaten) ---
  plates:  [ { level, outline: [[x,z],…], holes: [ [[x,z],…], … ],
               top_y, thickness,
               texture_kind?, opacity_role: "ground"|"upper",
               room_id? } ],
                                           # holes = Ringe, die aus der Platte
                                           # AUSGESCHNITTEN sind (Nachtrag
                                           # "Treppen v2"): heute genau das
                                           # Treppenloch, sonst leer. Immer da,
                                           # oft `[]`. Jeder Ring ist vom
                                           # Server auf die Kontur SEINER
                                           # Platte geclippt und liegt damit
                                           # immer INNERHALB der `outline`.
                                           # Wer die Platte trianguliert, hängt
                                           # sie als `Shape.holes` an; wer
                                           # BEGEHBARKEIT aus `outline`
                                           # ableitet, muss sie ABZIEHEN —
                                           # sonst läuft man über den offenen
                                           # Treppenschacht
  walls:   [ { level, from: [x,z], to: [x,z], base_y, height, thickness,
               texture_kind?, glass?, window_style?, leaf?, door_style?,
               door_prop?, lintel?, opacity_role, room_id?,
               outward_normal: [nx,nz] } ],
                                           # lintel = das Stück ÜBER einer
                                           # begehbaren Öffnung (Nachtrag
                                           # 2026-08-25): wird gezeichnet wie
                                           # jede Wand, sperrt aber NICHTS im
                                           # Grundriss — wer 2D-Kollider aus
                                           # `walls` ableitet, überspringt es
                                           # leaf = das TÜRBLATT IN der
                                           # Öffnung (Nachtrag 2026-08-25):
                                           # dünn wie ein Glasband, opak in
                                           # `style.door_color`, aus dem
                                           # Fassaden-Culling ausgenommen wie
                                           # eine Scheibe — und ebenfalls kein
                                           # Kollider
  extras:  [ { kind: "elevator_shaft"|"elevator_pad"|"elevator_cabin"|…,
               … je Kind eine feste Primitiv-Form … } ],
                                           # stair_tread / stair_riser /
                                           # stair_stringer (v13, Nachtrag
                                           # 2026-09-09): Auftritt, Setzstufe
                                           # und die zwei geneigten Wangen
                                           # eines Laufs, center+size wie
                                           # jeder extras-Kasten, dazu `level`
                                           # (die untere Etage) und `stair`
                                           # (Index des Laufs); die Wange
                                           # trägt als einziger Kasten eine
                                           # `rotation` [rx,ry,rz] in GRAD
                                           # (Euler XYZ um die Mitte) und
                                           # `side` "left"|"right"
                                           # texture_kind? (v13) an jedem
                                           # opaken Kasten: Kacheln wie eine
                                           # Wand (`applyWorldScaleWallUVs`);
                                           # fehlt es, gilt die `style`-Farbe
                                           # stair_pad: der Trigger am Fuß und
                                           # am Kopf des Laufs, `end`:
                                           # "foot"|"head", `level` = die
                                           # Etage, auf der er liegt — Oberkante
                                           # ist deren Boden + PROP_CLEARANCE,
                                           # wie beim elevator_pad
  stairs:  [ { id, from_level, to_level, at: [x,z], dir_deg,
               run_m, rise_m, steps, tread_m, width_m,
               foot: [x,y,z], head: [x,y,z],
               footprint: [[x,z] × 4] } ],
                                           # DER LAUF ALS DATEN (Nachtrag
                                           # "Treppen v2"): dieselben Zahlen,
                                           # aus denen die `extras`-Kästen
                                           # gebaut sind — niemand misst eine
                                           # Treppe mehr aus ihrem eigenen Mesh
                                           # zurück. `foot`/`head` = die beiden
                                           # STAND-Punkte (Pad-Mitte, y = Pad-
                                           # Oberkante), `footprint` = die
                                           # Grundfläche, `rise_m` = die
                                           # Steighöhe des GANZEN Laufs

  # --- Modell-Platzierungen (eine Spec-Form für ALLES) ---
  models:  [ { role: "building"|"room"|"prop",
               id,
               variants,                   # {"full": url, "low": url} —
                                           # ETag-Endpoints je Auflösungs-
                                           # stufe (Nachtrag v5.3 Nr. 16);
                                           # fehlende Stufe fehlt, {} = kein
                                           # Mesh. Konsument: gewünschte
                                           # Stufe, sonst beste vorhandene
                                           # (pickVariant in
                                           # @anima/scene-render).
               room_id?, level,
               fix_euler: {x,y,z},         # 'YXZ', Grad — vor Messung
               yaw_deg,                    # Eltern-Rotation, +rad im Client
               max_m,                      # Ziel-Ausdehnung in WELT-Metern,
                                           # EIN Faktor auf alle drei Achsen
                                           # (v5 Nr. 2). Seit v6 Nr. 3 IMMER
                                           # eine deklarierte reale Breite —
                                           # Gebäude/Fläche: Sidecar width_m,
                                           # sonst die Boundary-Breite
                                           # (extent_m) plus width_estimated
               measure: "yawed_xz"|"xz"|"xyz",
                                           # woran gemessen wird: yawed_xz =
                                           # GEDREHTE Hülle (Gebäude), xz =
                                           # gefixte XZ-Seite (Dioramen),
                                           # xyz = größte Kante (Props).
                                           # Der Fix steckt gerundet drin
                                           # (v5.1 Nr. 4)
               width_estimated?,           # true = max_m ist nur der
                                           # Notbehelf (Boundary-/Rechteck-
                                           # Breite), die UI soll eichen
               anchor: [x,z], bottom_y,    # Welt; BBox-Unterkante & Zentrum
               clip_outline?,              # [[x,z],…] Welt — Renderer verwirft
                                           # Fragmente AUSSERHALB des Polygons
                                           # (Shader-Discard, beliebige/konkave
                                           # Hüllen; Schnittkanten bleiben offen
                                           # → DoubleSide). Opt-in pro Raum
                                           # (layout.clip_model); Punkte = die
                                           # Raum-Hülle, max. 32.
               cutouts?,                   # NUR Flächen-Locations
                                           # (map3d.area_model, 2026-07-27):
                                           # [[[x,z],…],…] Welt — Renderer
                                           # verwirft Fragmente INNERHALB
                                           # irgendeines Polygons (Union;
                                           # invertierter clip_outline-Test),
                                           # aber NUR solange die Innenansicht
                                           # aktiv ist — Fernsicht zeigt das
                                           # Modell intakt. Inhalt: Gebäude-
                                           # Grundriss als Ganzes + Umriss
                                           # jedes platzierten Indoor-Raums,
                                           # der nicht vollständig darin liegt.
                                           # Max. 16 Polygone × 32 Punkte;
                                           # Schnittkanten offen → DoubleSide.
                                           # Das Modell fadet bei diesen
                                           # Locations NIE.
               placeholder_dims? } ],      # dims-Box bei missing/has_model=false

  # --- Rezept-Vokabular pro Raum (für den Grundriss-Editor) ---
  rooms:   [ { room_id, level, always_visible,
               outline,                    # Raumhülle in SZENEN-Metern
                                           # (v6 Nr. 2 — die [0,1]-Fraktionen
                                           # von früher gibt es nicht mehr)
               openings,                   # normalisiert INKL. gespiegelter —
                                           # Ghost-Öffnungen kommen von HIER,
                                           # nie aus lokaler Spiegel-Logik
               ambience?,                  # v17 daylight share and tint (§ C3)
               overlay? } ],               # NUR Flächen-Locations: Outdoor-Raum
                                           # AUSSERHALB des Grundrisses = Zone
                                           # AUF dem Modell — {centre:[x,z],
                                           # rect:{x,z,w,d}, y}, alles Welt-
                                           # Meter, y = begehbare Modell-Höhe
                                           # (walk_y_world, sonst bottom_y).
                                           # Solche Räume haben KEINE Platten/
                                           # Wände im Payload; NPC-/Marker-/
                                           # Label-Positionen kommen von HIER.

  # --- Figuren & Marker ---
  figures: { base_height_m_world,          # = 1,70 (konstant seit E4)
             stand_clearance: 0.12 },      # Welt-Meter, Konstante
  markers: [ { room_id, id, group, label, capacity,
               at_world: [x,z], slots: [[x,z], …],   # Länge = capacity
               y_world, root_offset, facing?, tilt?, roll?,
               anchor?: [x,z],               # NUR Prop-Marker
               diorama?: true,               # NUR Raum-Marker
               source: "room"|"prop" } ], # ALLE fertig in Welt-Koordinaten
                                           # id = Raum-Marker-ID bzw.
                                           # "<placement.id>/<marker.id>";
                                           # group = Platz-Typ des Posen-
                                           # Katalogs (groups); label =
                                           # Platzierungs-Label, sonst Prop-
                                           # Name, sonst Gruppen-Label;
                                           # root_offset =
                                           # groups[group].root_drop × 1,70;
                                           # Slots in EINER Reihe: Richtung =
                                           # Kompasskurs facing + slot_axis
                                           # (Einheitsvektor (sin, cos)),
                                           # slot_axis Standard 90° = quer zur
                                           # Blickrichtung; Kapazität 1 ⇒
                                           # slots == [at_world]
                                           # (Nachtrag 2026-08-28, v7,
                                           # slot_axis 2026-08-29);
                                           # anchor = Anker SEINER Platzierung,
                                           # dieselbe Zahl wie models[].anchor
                                           # (Nachtrag 2026-08-28): der Punkt,
                                           # an dem die Gelände-Hebung § A16.9
                                           # abgetastet wird (EIN Prop, EIN
                                           # Boden) UND die einzige Verbindung
                                           # Marker → Mesh — models[].id ist
                                           # die PROP-ID und gilt für jede
                                           # Kopie. Fehlt am Raum-Marker;
                                           # diorama = der Raum hat ein
                                           # Diorama-Modell (role "room",
                                           # dieselbe room_id) — DAS ist das
                                           # Klick-Ziel dieses Platzes
                                           # (Nachtrag 2026-08-29, v10).
                                           # Nur `true`, sonst fehlt es.

  # --- Türschwellen & Befunde (2026-08-05) ---
  doorways: [ { level, at_world: [x,z], along: [ux,uz], type, width_m,
                height_m, base_y, rooms: [room_id, …], outside,
                hull?, outward_normal?: [nx,nz], door_style? } ],
                                           # IMMER da, leer = keine Tür
                                           # base_y = STEH-Höhe der Raumseite
                                           # height_m = lichte Höhe; darüber
                                           # steht der Sturz als eigener
                                           # `walls`-Eintrag mit `lintel`
                                           # type = "door" | "passage"; eine
                                           # `door` hat ein Blatt im Loch
                                           # (`walls`-Eintrag mit `leaf`)
                                           # hull = aus der HÜLLE geschnitten,
                                           # nicht aus einer Raumwand
                                           # (§ A13c); dann ist `along` die
                                           # Kantenrichtung a→b und `rooms`
                                           # nur der Flur der Etage
                                           # outward_normal = Außennormale
                                           # der Kante; nur an einer
                                           # Hüllentür, sonst fehlen beide
  problems: [ { kind, location_id?, room_id?, level?, edge?, message } ],
                                           # IMMER da, leer = alles sauber
                                           # level = die betroffene Etage, wo
                                           # der Befund eine hat
                                           # (corridor_without_floor,
                                           #  hull_opening_*)
                                           # edge = die genannte Konturkante
                                           # (hull_opening_off_the_outline)
  outdoor_rooms: [ room_id, … ],

  # --- Etage 0 als Daten (§ A16.9) ---
  floor_plan: [ { room_id, polygon_world: [[x,z],…], floor_kind, closed,
                  water_level_effective? } ],
                                           # IMMER da: eine Zeile je Raum auf
                                           # Etage 0, in Rezept-Reihenfolge.
                                           # Ersetzt die Etage-0-Platten, die
                                           # es seit „Ein Boden" E5a nicht mehr
                                           # gibt — Raum-Spots, NPC-Plätze und
                                           # Labels kommen von HIER, die Höhe
                                           # vom Höhen-Sampler. Felder und
                                           # Randfälle: § A16.9
  boundary_openings: [ { edge, at_world: [x,z], inward: [nx,nz],
                         type, width_m } ],
                                           # OPTIONALER Schlüssel — nur wenn
                                           # die Location autorierte Grenz-
                                           # Durchgänge hat (§ B1 Nr. 13;
                                           # dieselben Öffnungen wie
                                           # `openings` der Worldmap-Zeile,
                                           # § A1.3)
  area_detail: true,                       # OPTIONALER Schlüssel — nur an
                                           # einer Flächen-Location im
                                           # Detail-Modus (map3d.area_model +
                                           # map3d.area_detail). Fade-Gate und
                                           # Zonen-Behandlung hängen daran

  # --- Etagen-Flure ---
  corridors: [ { room_id, level, anchor: [x, z],
                 outline: [[x, z], …] } ],
                                           # IMMER da, leer = kein Flur-Raum
                                           # room_id = "__floor__<level>"
                                           # anchor  = Meter im Szenen-Rahmen
                                           #           wie markers[].at
                                           # outline = der aufgelöste
                                           #           Etagengrundriss, auf dem
                                           #           der Anker berechnet wurde
                                           #           — Clients prüfen damit,
                                           #           ob ein Punkt im Gebäude
                                           #           dieser Etage liegt
                                           # nach level sortiert
}
```

**`corridors[]` — der Anker jedes Etagen-Flurs** (Spezifikation
`docs/superpowers/specs/2026-09-09-etagen-flur-design.md` § 3.2). Jede benutzte
Etage einer Location besitzt einen reservierten Flur-Raum `__floor__<level>`
(wie `__ground__` die Grundfläche). Er hat kein eigenes Layout: seine Platte
und seine Hülle sind die der Location — also hat er auch keine Mitte, die ein
Client aus einem Grundriss lesen könnte. **`corridors[]` liefert diese Mitte
fertig: Clients stellen Flur-Figuren hier auf und führen Lift/Treppe hierher;
sie berechnen keinen eigenen Punkt.** Dazu kommt `outline`: der aufgelöste
Etagengrundriss, auf dem der Anker berechnet wurde — Clients prüfen damit, ob
ein Punkt im Gebäude dieser Etage liegt (die Platten taugen dafür nicht, denn
Etage 0 zeichnet seit E5a keine).

Der Anker ist deterministisch und entsteht in genau dieser Reihenfolge
(`scene_recipe.floor_anchor`, rein):

1. der **Fahrstuhl-Haltepunkt** (`map3d.elevator`), wenn er innerhalb des
   aufgelösten Etagengrundrisses (`outline_source_level`) und außerhalb jeder
   Raumhülle dieser Etage liegt;
2. sonst das erste **Treppen-Pad** dieser Etage mit derselben Bedingung — der
   Fuß einer hier startenden, der Kopf einer hier ankommenden Treppe, genau die
   Landungen aus `stairs[]`, keine zweite Treppen-Rechnung;
3. sonst der Punkt eines **0,5-m-Rasters** über der Bounding-Box des
   Etagengrundrisses, der im Grundriss und außerhalb aller Raumhüllen liegt und
   den größten Abstand zur nächsten Kante (Hülle oder Grundriss) hat;
   Gleichstand → kleinstes x, dann kleinstes z;
4. sonst — die Räume füllen die Etage vollständig — der **Mittelpunkt des
   Grundrisses**, plus der Befund `corridor_without_floor` (mit `level`) in
   `problems[]`: der Flur existiert dann als Zustand, seine Figuren stehen aber
   sichtbar in einem Raum. Nichts wird still repariert.

**Der Grundriss wird genauso aufgelöst wie der der Platte** (Befund
2026-09-09): `level_outlines`-Kaskade, und wo die nichts hergibt, die
GEZEICHNETE Boundary (`map3d.boundary`) — dieselbe Reihenfolge wie in
`_plates`. Ein Gebäude, das nur eine Boundary hat, bekommt damit Platte UND
Anker; vorher zeichnete es die Platte und lieferte keinen Eintrag, und jede
Figur dieses Flurs stand im Hof. Erst wenn BEIDES fehlt, gibt es weder Platte
noch Anker: die Etage liefert **keinen** `corridors[]`-Eintrag, ihr Flur
existiert nur als Zustand. Die WÄNDE teilen diesen Rückfall nicht — eine
Boundary ist eine Grundstücksgrenze und keine Hülle, also bauen
`_hull_doorways`/`_contour_walls` weiterhin nur aus dem Umriss.
`SCENE_RECIPE_VERSION` 13 → **14**: derselbe Datenstand liefert seither einen
`corridors[]`-Block (leer, wo keine Etage einen Flur hat) und den erweiterten
`no_building_entrance`-Satz, also muss jede Szenensignatur sich bewegen.
Handrechnung zu allen vier Stufen und zum Boundary-Rückfall:
`scripts/smoke_floor_rooms.py` Teil 6/6b/6c/6d.

**`doorways[]` — jede begehbare Schwelle der Location als fertiges
Primitiv** (`plan-betreten-und-tueren.md` § 4.1). Eine Schwelle ist EXAKT die
Lücke, die eine Öffnung aus einer Wand schneidet: dieselbe Quelle, dieselbe
Klemmung wie das Wand-Splitting (`scene_recipe._room_wall_edges`), keine
zweite Ableitung.

- **Konsumentenregel: nichts nachrechnen.** `width_m` ist die LICHTE Breite
  in Welt-Metern NACH der Kantenklemmung — nicht die autorierte `width_m`,
  die noch jemand klemmen müsste; `at_world` ist die Mitte dieser lichten Lücke,
  `along` die Einheitsrichtung der Wand (die Schwelle läuft ENTLANG davon).
  `height_m` ist genauso die LICHTE Höhe nach derselben Klemmung gegen die
  Wand (Nachtrag 2026-08-25): `base_y + height_m` ist die Unterkante des
  Sturzes, den der Composer als eigenen `walls`-Eintrag mit `lintel` liefert.
- **`base_y` IST die Steh-Höhe der Raumseite** (Befund 2026-08-16,
  schwebende Schwellen). Der Server rechnet sie: wo das Diorama eines
  angrenzenden Raums seine begehbare Fläche DEKLARIERT (Admin-Dial `walk_y`,
  aufgelöst als `walk_y_world` am Modell-Spec), ist das die Steh-Höhe dieses
  Raums, sonst der Fuß genau der Wand, zu der die Lücke gehört. Grenzt die Tür
  an ZWEI Räume, gewinnt die HÖHERE Steh-Höhe — man tritt ÜBER eine Schwelle,
  nie hinein. Eine Außentür hat nur die Raumseite; die Geländeseite decken die
  Grenz-Marken (`boundary_openings`). Die Regel steht als reine Funktion in
  `scene_recipe.threshold_base_y` und ist in `scripts/smoke_scene_recipe.py`
  [3e] von Hand nachgerechnet.
  **Konsumenten heben NICHT nach:** die Zahl ist ein Kachel-Meter wie jede
  andere im Payload, gehört also in den Kachel-Rahmen (die Schwellen-Quads
  hängen dort, wo auch die Wände hängen) plus höchstens einen konstanten
  Zeichen-Offset gegen Z-Fighting. Der 3D-Client hatte die Höhe gegen seine
  eigenen abgetasteten Raumböden gehoben und dabei Kachel- mit Welt-Metern
  vermischt — Ergebnis: jede Schwelle schwebte 10–15 cm, auf einer Kachel mit
  Plateau beliebig weit.
- **Eine Lücke in der Wand = EIN Eintrag.** Zwei Kandidaten sind dasselbe
  Loch, wenn drei geometrische Fragen zugleich mit Ja beantwortet werden:
  gleiche Wand-RICHTUNG (zuerst — zwei in dieselbe Ecke geklemmte Türen
  liegen null Meter auseinander und trotzdem auf zwei Wänden), gleiche
  Wand-LINIE (die beiden Wandflächen höchstens `SHARE_TOL_M` Meter
  auseinander, plus die Rundung eines gespiegelten `at`), und geklemmte
  Spannen, die sich auf dieser Linie wirklich TREFFEN. So verschmelzen die
  gespiegelte Kopie des Nachbarn, eine von beiden Räumen gezeichnete
  Trennwand-Tür und dieselbe Tür doppelt im selben Raum. Die breitere Spanne
  gewinnt die Geometrie und den ersten Platz: **`rooms[0]` besitzt immer die
  Wand, aus der der Eintrag geschnitten wurde.**
- **`outside` ist GEOMETRIE, kein Autorentext:** nach der Deduplizierung
  heißt genau ein Raum, dass keine zweite Raumwand an dieser Lücke steht —
  sie führt also aus dem Gebäude, auf die Grundfläche. Eine unbeschriftete
  Tür ist damit eine richtige Außentür, kein Durchgang ins Nichts.
  **Ausnahme seit § A13b:** hat die Etage einen Flur-Raum, so beansprucht
  dieser die unbeschriftete Lücke als zweiten Raum — sie ist dann eine
  Flurtür, und `outside` bleibt `false`. Eine richtige Außentür ist eine
  unbeschriftete Tür also nur noch auf einer Etage OHNE Flur; sonst sagt das
  `to: "outside"`. Die GRUNDFLÄCHE steht nie in `rooms`: sie hat keine Wände,
  und `outside` sagt es bereits.
- **`hull` und `outward_normal` — die Tür auf dem Gebäudeumriss** (§ A13c,
  2026-09-09). `hull: true` heißt: diese Schwelle ist aus der HÜLLE
  geschnitten, nicht aus einer Raumwand — `map3d.hull_openings`, die Haustür
  eines Erdgeschosses, dessen Front ganz Diele ist. Dann ist `along` die
  Richtung der Konturkante a→b, `rooms` enthält allein den **Flur** dieser
  Etage (einen Raum ohne Wände, `rooms[0]` besitzt hier also keine Wand),
  `outside` ist `true`, und `outward_normal` nennt die Außennormale der
  Kante — es gibt keinen durchbohrten Raum, an dessen Hülle ein Konsument sie
  ablesen könnte. An einer Raumtür fehlen beide Felder; dort ist die
  Außenrichtung `(along.z, −along.x)` per Konstruktion. Eine Hüllentür wird
  **nicht** gegen die Außentür eines Raums dedupliziert (§ A13c).
- Ein Fenster ist kein Weg hinaus, ein Raum ohne Hülle (Outdoor-Zone,
  `no_walls`, entartete Kontur) hat keine Schwelle, und die Reihenfolge ist
  deterministisch (Etage, Position, Räume) — Konsumenten diffen ganze
  Payloads.

**`problems[]` — Befunde statt stiller Reparatur** (§ 4.3). Der Composer
stellt nur fest; **Floor-Plan-Editor und 3D-Client zeigen es an, mehr nicht**
— keiner leitet die Regel nach, keiner erfindet eine Reparatur. `kind` ist
der stabile Schlüssel, `message` der englische Server-Satz (eine Oberfläche
darf einen `kind`, den sie kennt, übersetzen und fällt sonst auf den Text
zurück; Zahlen stehen NIE im `message`, sondern in eigenen Feldern, weil der
Satz als Ganzes übersetzt wird). Hier beschrieben sind acht Gebäude-Befunde und die Einrichtungsbefunde — die
Etagen-Grundriss-Befunde stehen in § A6, `room_outside_boundary` in der
v6-Präambel Nr. 9 und die Selbstschnitt-Warnung
(`boundary_self_intersection`) in deren Nr. 1, wo sie ohne Namen steht:

- **`no_building_entrance`** — die Location hat eine Kontur, mindestens ein
  Raum MIT HÜLLE steht auf Etage 0 (eine Kontur über lauter
  Outdoor-/`no_walls`-Räumen ist kein Gebäude, dort könnte der Autor gar keine
  Tür setzen), und **keine einzige** Türschwelle auf Etage 0 führt nach
  draußen. Dann kommt niemand hinein, und seit die Fallback-Tür weg ist
  (§ A6) verdeckt das auch nichts mehr. Eine **Hüllentür** auf Etage 0 zählt
  wie jede andere Außentür (§ A13c): der Satz nennt deshalb beide Wege, die
  Raumwand und den Gebäudeumriss der Flur-Etage.
- **`rooms_without_layout`** (Diagnose 2026-08-15) — die Location hat eine
  Kontur und Räume, aber **kein einziger** Raum liefert ein Recipe (Layout
  fehlt oder ist entartet). Ohne Recipe gibt es auch keine Hülle, also bleibt
  `shell_levels` leer und `no_building_entrance` schweigt: die gezeichnete
  Kontur stünde still über gar nichts. `room_count` nennt die Zahl der Räume;
  der GROUND-Raum zählt nie mit — weder als Raum noch mit seinem Rezept: ein
  möblierter Hof (§ A13a) ist kein betretbarer Raum und darf den Befund nicht
  verstummen lassen.
- **`openings_without_walls`** (Diagnose 2026-08-15) — mindestens ein Raum hat
  Öffnungen im Layout, bekommt aber wegen `no_walls` (bzw. Outdoor
  `always_visible`) gar keine Wände: Tür, Fenster, Glas und Schwelle
  entstehen nirgends, während die 2D-Planzeichnung sie weiter zeigt. Ein
  wandloser Raum OHNE Öffnungen ist erlaubt (offene Zone, Pavillon) und
  bleibt still — nur die Kombination meldet sich, einmal pro Location mit
  `room_count` der betroffenen Räume. Es zählen nur die EIGENEN Öffnungen des
  Raums (2026-10-20): die Tür eines ummauerten Nachbarn in eine Terrasse wird
  in deren Rezept gespiegelt (`mirrored`), steht aber in der Wand des
  Nachbarn und wird gebaut.
- **`corridor_without_floor`** (2026-09-09, § A13b) — die Räume einer Etage
  lassen ihrem Flur keine freie Fläche: der Anker fällt auf den Mittelpunkt
  des Etagengrundrisses zurück (Stufe 4 oben), Flur-Figuren stehen also
  sichtbar in einem Raum. `level` nennt die betroffene Etage; repariert wird
  nichts.
- **`hull_opening_without_corridor`** (2026-09-09, § A13c) — auf der Etage
  steht eine Tür auf dem Gebäudeumriss, aber die Etage hat keinen Flur (auf
  Etage 0: das Opt-in `map3d.ground_corridor` fehlt). Die Tür führt damit
  nirgendwohin und wird verworfen. `level` nennt die Etage; **einmal je
  Etage**, nicht je Tür.
- **`hull_opening_off_the_outline`** (2026-09-09, § A13c) — eine Tür auf dem
  Gebäudeumriss nennt eine Kante, die der aufgelöste Etagengrundriss nicht
  (mehr) hat: kein Umriss, ein Index außerhalb, oder eine Kante der Länge 0.
  **Einmal je Tür**, mit `level` und der genannten `edge` — ein neu
  gezeichneter Umriss soll die Tür des Autors nicht wortlos verschlucken.
- **`room_unreachable`** (2026-10-20, `app/core/furnish_findings.py`) — kein
  Weg aus Schwellen, Durchgängen, Treppen (Fuß/Kopf), Fahrstuhl-Halten, Fluren
  und Outdoor-/`no_walls`-Zonen verbindet den Raum mit draußen. Einmal **je
  Raum** mit `room_id` und `level`. Schweigt, solange es gar keine Außentür
  gibt — das sagt schon `no_building_entrance`.
- **`gate_blocked_by_building`** — ein Zaun-Tor (`map3d.boundary_openings`)
  liegt nicht auf offenem Grund, sondern auf einem ummauerten Raum auf Etage 0
  oder innerhalb der Gebäudekontur. Tore gehören in den Grundstückszaun auf
  offenem Grund; Gebäude werden über ihre Außentüren betreten (§ B1 Nr. 13).

**Einrichtungsbefunde** (2026-10-20, `app/core/furnish_findings.py`) — gemessen
an den Rezept-Platzierungen (`at`/`yaw`/`offset_y` komponiert, `dims` der
gezeigten Variante; eine Orientierungs-Korrektur von 90°/270° um y tauscht
Breite und Tiefe), den gebauten `walls` und den `doorways`. Sie tragen
**`scope: "editor"`**: der Grundriss-Editor listet sie, der 3D-Client zeigt sie
dem Spieler NICHT als Hinweis. **Einmal je Raum und Art**, mit `room_id` und
den betroffenen Platzierungen als `prop_ids` (Platzierungs-ids) und
`prop_names` (gleiche Reihenfolge) — Namen stehen nie in `message`. Gestreute
Kopien und Platzierungen mit `on` zählen nur bei `prop_without_model`.

- **`prop_outside_room`** — der gedrehte Fußabdruck reicht in einem ummauerten
  Raum mehr als 0,02 m² über den Raumumriss hinaus (durch die Wand).
  Flaches (< 0,1 m, Teppiche) zählt nicht.
- **`wall_prop_on_floor`** — `mount: wall` unter 0,3 m und niedriger als
  1,6 m. Kamine (`category: fireplace`), Türen und Vorhänge reichen absichtlich
  zum Boden.
- **`wall_prop_facing_wall`** — die Vorderseite (Modell +Z nach Yaw) zeigt
  mehr als 30° von der Innennormalen der nächsten Wand weg, an der das Teil
  hängt (Umrisskante, auf die sein Mittelpunkt fällt, höchstens 0,6 m + halbe
  Tiefe entfernt).
- **`wall_prop_off_wall`** — die Rückseite steht mehr als 0,12 m vor der
  Wandfläche (Kante + 0,035 m), oder es gibt in Reichweite gar keine Wand.
- **`ceiling_prop_through_ceiling`** / **`ceiling_prop_not_hanging`** —
  `mount: ceiling`, Oberkante mehr als 0,03 m über bzw. mehr als 0,4 m unter
  der Decke (= Wandoberkante des Raums über seinem Etagenboden).
- **`prop_in_doorway`** — ein Bodenteil steht mehr als 0,03 m² im Meter vor
  einer Tür oder einem Durchgang derselben Etage, auf der Seite dieses Raums.
- **`prop_in_elevator`** — ein Bodenteil steht mehr als 0,02 m² im
  Fahrstuhlschacht (1,8 m Kantenlänge um `map3d.elevator`).
- **`prop_without_model`** — die Platzierung nennt eine Prop ohne Mesh oder
  eine, die es nicht gibt: im 3D-Client steht dort nichts.

**Damit wandern in den Server:** Wand-Splitting um Öffnungen inkl.
Fenster-Brüstung/-Sturz/Glas UND Tür-Sturz als eigene `walls`-Einträge
(Nachtrag 2026-08-25), Türlücken der
Außenkontur (aus den Schwellen projiziert, § A6), Spiegelungen,
Fahrstuhl-Primitive, Etagenplatten, Raum-Platten, alle Konstanten
(0,07 / 0,14 / 0,96 / 0,92 / 0,12 / < 0,06 /
max(0,6; storey−0,15)), Farben und Opacities (`style`),
Marker-Kompositionen und Türschwellen in Weltkoordinaten, Figuren-Maßstab.

**Was der Client noch tut:** GLB/FBX laden, BBox messen, die EINE
place()-Routine (§ B2) ausführen, Primitive als Box/ExtrudeGeometry
bauen, Texturen kacheln. Dazu weiterhin alles Sicht-/Interaktions-
Zustandliche: Kamera, LOD/Fades, Etagen-Umschalter (per `opacity_role`
und `level` gesteuert), Kamera-Culling (`outward_normal` liegt bei),
Labels, Pathfinding, Tag/Nacht, Terrain-Blends, Animations-Retargeting.

## B1a. Der Poll: `ETag`/`304` und der Eingabe-Cache

`signature` ist als **Poll-Feld** gebaut: ein Client holt die Szene jeder
geladenen Location im Minutentakt und vergleicht genau dieses eine Feld
(`sceneRecipe.sweep`). Gebaut wird es aber ZULETZT, nach der kompletten
Komposition — der unveränderte Fall, also praktisch jeder Fall, zahlte einen
vollen Aufbau **und** eine volle Serialisierung eines Payloads, in dem die
gebackenen Lauf-Gitter mitreisen (einige hundert Kilobyte je Modell).

Zwei Dinge, additiv, am Payload ändert sich **nichts**:

1. **`ETag` = der EINGABE-Fingerabdruck, `Cache-Control: no-cache`.** Nicht
   `signature`, und das aus zwei Gründen: der Fingerabdruck steht fest, BEVOR
   irgendetwas komponiert ist (ein `304` kostet also keine Komposition), und
   er ist der strengere der beiden — er bewegt sich bei jeder Eingabe, ein
   `304` kann also keine Payload-Änderung verdecken, die `signature` zufällig
   nicht abdeckt. Der Tag ist wie jeder ETag **opak**; die Änderungs-Erkennung
   im Client bleibt `signature`. Für einen Browser-Client ist das gratis:
   `fetch` revalidiert von selbst und liefert bei `304` den Rumpf aus seinem
   Cache — im Client steht dafür keine Zeile. Gleiche Schreibweise wie bei den
   Datei-Routen (`http_files.etag_file_response`): Tag in Anführungszeichen,
   `no-cache` auf beiden Antworten.
2. **Ein Eingabe-Fingerabdruck je Location.** Die Signatur lässt sich nicht
   ohne Komposition ableiten (sie hasht die Raum-Rezepte und die Gitter der
   fertigen Specs), also wird das **komponierte Payload** je Location unter
   einem Hash seiner EINGABEN gehalten (`scene_recipe.scene_for_location`,
   acht Locations). Der Fingerabdruck deckt: Code-Version, Jahreszeit,
   den Location-Datensatz selbst (map3d, alle Raum-Layouts, `terrain`,
   `default_door_prop_id`), `terrain_sig`, die Relief-Signatur, die
   Oberflächen-Bibliothek, den Platztypen-Katalog sowie je einen `stat` über
   **jede Datei** in `<storage>/locations/<owner>/model3d/` und in
   `<storage>/props/<id>/` (Sidecars, Meshes, Tier-Dateien, gebackene
   Gitter) — bei den Props aber nur der Props, die die letzte Komposition
   DIESER Location wirklich gelesen hat (`scene_recipe.scene_etag`, seit
   2026-11-07). Während `scene_and_etag` komponiert, notiert
   `props.recording_reads` jede Prop-ID, deren Verzeichnis aufgelöst wird
   (`props._prop_dir` ist die eine Tür zu den Prop-Dateien); der ETag hasht
   genau diese Verzeichnisse plus die Lese-Menge selbst. Vorher war es ein
   `stat` über die **ganze** Bibliothek: fünf neu generierte, nirgends
   platzierte Props bewegten im Live-Betrieb den ETag aller 18 geladenen
   Locations — 93 volle Antworten samt Neukomposition in sechs Minuten für
   unveränderte Payloads. Exakt ist das, weil der Komponist deterministisch
   ist: gleiche übrige Eingaben + gleicher Inhalt der gelesenen Props ⇒
   dieselben Props werden gelesen, dasselbe Payload entsteht. Den Schlüssel
   eines Misses nimmt der Server **vor** der Komposition (`stat` der ganzen
   Bibliothek, danach auf die Lese-Menge beschränkt) — ein Prop, das während
   der Komposition geschrieben wird, erzwingt beim nächsten Poll eine neue.
   Liest eine Komposition die Bibliotheks-LISTE (`props.ALL_PROPS`), fällt
   der ETag auf den bibliotheksweiten Fingerabdruck zurück. Ein `200` trägt
   den ETag, unter dem sein Payload abgelegt wurde. `places` und
   `room_stand` komponieren selbst und zeichnen dabei ihre **eigene**
   Lese-Menge auf (`scene_recipe.compose_recorded` /
   `narrowed_fingerprint`, seit 2026-11-11) — dieselbe Regel, eigene Menge;
   `places.invalidate()` verwirft die komponierten Plätze nicht mehr.
   Nachgewiesen in `scripts/smoke_scene_fingerprint_churn.py` und
   `scripts/smoke_places_read_set.py`. Der
   Fingerabdruck ist absichtlich eine **Obermenge**: eine überflüssige
   Neukomposition ist billig, eine veraltete Szene nicht.

**Die Signatur ist eine Obermenge — das Gesetz.** `signature` deckt **jeden
Eingang ab, den das Payload liest**: eine Mutation, die das Payload verändert,
bewegt die Signatur. Die Gegenrichtung wird bewusst **nicht** versprochen — ein
Eingang, der das Payload nur manchmal erreicht (ein See 40 m weiter), darf die
Signatur bewegen, ohne ein Byte zu ändern. Ein überflüssiges Remount ist billig,
eine veraltete Szene nicht. Der Client baut eine Location **nur** neu, wenn sich
`signature` ändert (`sceneRecipe.sweep`); was die Signatur verpasst, sieht er bis
zum Reload nicht. Gemessen wird das Gesetz in
`scripts/smoke_scene_signature_superset.py`: eine Mutation nach der anderen
(Prop-Tag, Gelände-Art, Gewässer an/aus, Relief, Raum-Layout, Standard-Türprop,
Jahreszeit, Raum-Meta, neue Etage samt Flur) plus Leerläufe, die nichts bewegen
dürfen — verglichen wird das kanonisch serialisierte Payload **ohne** sein
`signature`-Feld.

Zwei Eingänge fehlten bis 2026-09-22 und sind jetzt drin:

* **die `tags` eines Props** (`terrain_sig`-Nachbar `walkable_props`): ob eine
  Platzierung `walkable` und ihr gebackenes Lauf-Gitter mitschickt, entscheidet
  `"walkable" in tags` — und Tags erreichen weder den Placement-Eintrag des
  Raum-Rezepts (dims, Tiers, `model_sig`) noch `model_signature` selbst
  (Mesh-Auswahl + Bild-Teil). Ein entferntes Tag ließ jeden laufenden Client
  weiter über die Kiste gehen.
* **das gemalte Gelände** (`models.terrain.terrain_sig()`): `floor_plan[].map_water`
  entsteht aus den gemalten Flächen und dem effektiven Typ-Katalog; auf der
  Location ist davon nichts gespeichert. Das **Relief** steht bewusst *nicht*
  in der Signatur — `heightfield.water_areas` bekommt Flächen und Katalog als
  Argumente und liest keine Höhe, und kein anderes Payload-Feld fragt das
  Höhenfeld etwas ([M7] misst genau das).

**Was der Fingerabdruck-ETag trotzdem bewahrt.** Der ETag bleibt der
**Fingerabdruck**, nicht `signature`: er steht fest, bevor irgendetwas
komponiert ist (ein `304` kostet also keine Komposition), und er ist der
strengere der beiden — er bewegt sich bei jeder Eingabe, auch bei denen, die
das Payload nur manchmal erreichen. Sobald sich das Payload ändern KANN, hat
sich der Fingerabdruck bewegt, die volle Antwort geht raus, der Client legt sie
ab und remountet genau dann, wenn `signature` es sagt. Nachgewiesen in
`scripts/smoke_scene_cache.py` [2b]/[2d].

Die **Draft-Vorschau** (`POST /play/scene-preview`, § B3) bleibt ungecacht —
sie komponiert einen ungespeicherten Entwurf, der keine gespeicherten
Eingaben hat, die man fingerabdrucken könnte.

## B2. Die EINE Platzierungs-Routine

```
place(mesh, spec):
  1. fix_euler auf 90° GERUNDET anwenden ('YXZ'), BBox messen (v5.1 Nr. 4:
     gemessen wird gerundet, gezeichnet mit dem echten Fix)
  2. EIN Faktor auf alle drei Achsen: s = max_m / gemessene Ausdehnung
     measure "xyz":       max(B_x, B_y, B_z) der gefixten Box (Props)
     measure "xz":        max(B_x, B_z) der gefixten Box (Dioramen)
     measure "yawed_xz":  max(B_x, B_z) der GEYAWTEN Box (Gebäude/Fläche —
                          erst Schritt 3, dann messen: ein schräg
                          gestelltes Haus soll auf sein Grundstück passen)
     `fit_box`, `tile_fit`, `scale_axes` und jede achsengetrennte
     Skalierung sind ersatzlos weg (v5 Nr. 2 / v6 Nr. 3).
  3. Objekt auf seine EIGENE Mitte hängen: BBox mit dem ECHTEN Fix, aber
     OHNE Yaw messen, Mittelpunkt in den Ursprung — dann
     rotation.y = +rad(yaw_deg) als Eltern-Rotation, die das Objekt um
     genau diesen Punkt dreht.
     ✔ Seit **E4** (2026-08-09, Task 3): verbindlicher Drehsinn ist die
     Weltkarten-Konvention (§ A1.1), das frühere Minus ist in allen
     Renderstellen gekippt (§ A1.8). Der Server liefert `yaw_deg`
     unverändert. `markers[].facing` bleibt unberührt (Kompass, § A1.8),
     ebenso der hergeleitete Wand-Yaw in `primitives.ts`.
  4. Aufhängepunkt = anchor; Unterkante der Ergebnis-BBox = bottom_y
     (die Höhe ist yaw-unabhängig, also weiterhin am Ergebnis gemessen)
```

**Revision 2026-08-20 zu Schritt 3/4: gemessen wird VOR dem Yaw.** Bis dahin
lautete Schritt 4 „Ergebnis-BBox messen → XZ-Zentrum = anchor", also wurde die
FERTIGE, gedrehte Hülle mittig auf den Anker gesetzt. Damit hing die Position
eines Objekts an seinem Winkel: gemessen an den Meshes im Feld rutschte das
Ecksofa bei Yaw 45° um **0,50 m**, die Kabelzug-Station um 0,33 m, das
King-Size-Bett um 0,12 m — und bei Yaw 90° wieder auf null zurück, weil dort
beide Boxen dieselbe sind. Ein Anker soll sagen, WO das Objekt steht; drehen
soll es an Ort und Stelle drehen.

Der zweite, schwerere Grund: das alte Datum ist eines, das der SERVER nicht
nachrechnen kann. Er kennt vom Prop nur dessen `bbox` — nie die gedrehte Hülle
des echten Meshes. Die **Prop-Marker** (§ A4) werden aber serverseitig fertig
komponiert und auf genau diesen Anker addiert, also landete jeder Sitz- und
Liegeplatz eines schräg gestellten Props um exakt diese Differenz neben seinem
Prop (User-Befund: die Figur sitzt in der Grundriss-Vorschau woanders als der
Marker im Props-Tab steht). Mit dem Yaw um die eigene Mitte rechnen beide
Enden dieselbe Zahl: die Mitte einer Box IST rotations-kovariant.

Unberührt bleibt das GRÖSSEN-Gesetz: `measure` sagt weiter, worauf gemessen
wird, `yawed_xz` misst weiter die GEYAWTE Hülle (ein schräg gestelltes Haus
soll auf sein Grundstück passen) — das ist die Skalierung, nicht der Sitz.
`verify` (§ B5a) prüft `anchor` achsenparallel weiter an der Welt-BBox-Mitte
und diagonal am Aufhängepunkt der platzierten Gruppe.

Ersetzt die früheren drei Spezialketten vollständig (§ A2 führt nur noch
Diorama und Props als Legacy) — Gebäude, Diorama
und Props unterscheiden sich nur noch in den vom SERVER gelieferten
Spec-Werten, nicht im Code: `measure` sagt, WORAUF gemessen wird, `max_m`,
worauf skaliert wird. Beides ist seit v6 Nr. 3 für alle drei dasselbe
Gesetz — eine deklarierte reale Breite.

## B2a. Größenabgleich Diorama ↔ Props ↔ Figuren — EIN Maßstabsgesetz

Befund (2026-07-24): Dioramen skalieren per Rechteck-Einpassung, Props
und Figuren per reale Meter (× k; k = 1 seit E4). Konsistent ist das nur,
solange der Editor das Raum-Rechteck auf `width_m / plan_width_m` hält — zur
Renderzeit erzwingt das niemand; frei gezogene/alte Räume driften, und
seit Dioramen, Props und NPCs im SELBEN Raum stehen, fällt das sofort
auf (Diorama-Sofa ≠ Prop-Stuhl ≠ Figur).

**Neue Regel (v4): Das Diorama skaliert wie ein Prop.**

- `width_m` deklariert → `max_m = width_m`,
  `measure: "xz"` (width_m ist die größte XZ-Seite; die Höhe folgt
  uniform). Das Raum-RECHTECK hat damit KEINEN Einfluss mehr auf den
  Diorama-Maßstab — es bleibt Grundriss-Fläche für Platte/Wände/
  Begehbarkeit. Anker/Erdung unverändert (`model_at`,
  Etagenboden + 0,12 + `model_offset_y`).
- Ohne `width_m` → Fallback: die reale Breite des Raum-Rechtecks steht ein
  und die Spec sagt es (`width_estimated`), damit die UI nach einer
  Kalibrierung fragen kann statt still nach einem anderen Gesetz zu
  skalieren.
- Der Editor hält weiterhin (v3) die lange Rechteck-Seite auf
  `width_m / plan_width_m` — jetzt nur noch als AID, damit Platte/Hülle
  optisch mit der Diorama-Kante abschließen; ein Überstehen des
  real-size-Dioramas über sein Rechteck ist legitim und wird über
  `width_m`/`model_at` justiert, nicht über das Rechteck.
- Damit gilt raumübergreifend EIN Gesetz: **alles in echten Metern** (seit
  E4 ohne jeden Faktor) — Dioramen (`width_m`), Props (`dims`), Figuren
  (1,70 m + `height_cm`), Öffnungen (`width_m`/`sill_m`/`height_m`),
  Fahrstuhl. **Seit v6 Nr. 3 gilt es auch für die Gebäude-/Flächen-Hülle**:
  auch sie trägt eine eigene Realgröße (`width_m`, gemessen `yawed_xz`) und
  füllt nur noch dann das Bezugsquadrat, wenn keine erklärt ist — die
  frühere Ausnahme „`extent_m × size`" ist gestrichen.
- **Kalibrierung im Game-Admin:** eine Vergleichsfigur (fix 1,70 m,
  skaliert NIE mit) wird IN das Diorama gestellt; der Admin stellt
  `width_m` ein, bis die Möbel zur Figur passen, und `walk_y`, bis sie
  auf dem sichtbaren Boden steht. `width_m` ist damit nicht mehr „am
  Quellbild geschätzt", sondern an der Figur geeicht — die Genauigkeit
  von Props/Markern in diesem Raum hängt direkt daran.

## B3. Draft-Vorschau für den Admin

```
POST /play/scene-preview        # Body: location-Draft (map3d + rooms
                                # inkl. ungespeicherter layouts + terrain)
                                # → identischer Payload wie /scene
```

Gleicher Composer, keine Persistenz. Damit konsumiert die
Game-Admin-Vorschau (`FloorPlanPreview`) dieselbe Vertragsfläche wie der
Client; `planGeometry.ts`-Duplikate (Spiegelung, Edge-Normalisierung) und
die Konstanten-Kopien entfallen ersatzlos.
`floorplan.html` des Clients bleibt Debug-Werkzeug und rendert dann
automatisch identisch.

## B4. Server-vermessene Meshes (Ausbaustufe)

Der Server vermisst jedes GLB einmal beim Ingest (Generierung/Upload)
und legt `bbox_raw` + `bbox_fixed` im Sidecar ab. Dann kann `/scene`
`scale_axes`/absolute Transformen fertig liefern und `place()` schrumpft
auf „Matrix anwenden". Assets ohne Vermessung (Bestand) laufen über die
Spec-Parameter aus § B2 — Koexistenz per Datenlage. (Erst nach B1–B3.)

## B5. Rollen ab v4

**Leitprinzip v4:** Jede Geometrie-Entscheidung existiert genau EINMAL —
im Backend. Beide Renderer konsumieren dieselben server-gerechneten Daten;
die Admin-Vorschau ist nicht länger „Referenz per Reimplementation",
sondern erster Konsument derselben Vertragsfläche. (Das war 2026-07-24 der
Grund für v4: die Geometrie-Ketten lagen damals dreifach — Backend,
Admin-Vorschau, 3D-Client — und jeder Drift-Bug jener Wochen kam daher.
Der Befund selbst ist mit `@anima/scene-render` und § B3 erledigt und mit
**E7** aus diesem Dokument entfernt; das Prinzip bleibt.)

- **Backend** = einzige Geometrie-Autorität (`room_recipe.py` wächst zum
  `scene_recipe`-Composer; Konstanten/Farben ziehen dorthin um).
- **Admin-Vorschau** = Konsument Nr. 1 (`/play/scene-preview`), Referenz
  nur noch fürs Sicht-Verhalten (Toggles, Editor-Overlays).
- **3D-Client** = Konsument Nr. 2 (`/play/locations/{id}/scene`), behält
  ausschließlich Sicht/Interaktion/Animation.
- `/play/rooms/{id}/recipe` bleibt während der Migration bestehen
  (Untermenge von `/scene`); danach Rückbau nach Absprache.

## B5a. Verifikation: Arithmetik statt Screenshots

Screenshot-Vergleiche taugen nicht als Nachweis — weder für eine KI-Session
noch als Regressionsschutz. Verbindlich ab v4:

- **Das Szenen-Rezept ist das Soll.** Jeder Renderer besitzt einen
  Debug-/Verify-Modus, der NACH dem Aufbau für jedes platzierte Objekt
  und Primitiv die Welt-BBox misst und gegen die Spec difft
  (BBox-Unterkante = `bottom_y`, XZ-Zentrum = `anchor`, Ausdehnung =
  Zielbox/max_m; Wände/Platten gegen from/to/base_y/height). Toleranz
  ε = 0,01 Welt-Meter; Ausgabe als maschinenlesbare Tabelle
  (Konsole/JSON), Abweichungen einzeln mit Ist/Soll.
- **Befunde zwischen den Sessions werden als ZAHLEN gemeldet** (Objekt,
  Feld, Ist, Soll — wie die bisherigen Zahlenbeispiele Hörsaal/
  Seeufer), nie als Bildbeschreibung. Screenshots sind nur noch
  für Menschen (Abnahme-Optik), nie Diskussionsgrundlage zwischen
  Sessions.
- Server-seitig sichert der Composer-Smoke dieselben Zahlen (Fixture →
  erwartete Segmente/Transformen hart geprüft).
- Perspektivisch (nach Block N, beschlossen): `place()` + Primitive-
  Builder als GETEILTES TS-Modul für Admin-Vorschau und Client — dann
  ist auch der letzte doppelte Code weg und der Verify-Modus kommt aus
  einer Quelle.

## B6. Divergenz-Fixliste

Stand **E7** (2026-08-13) — jede Zeile am Verbraucher nachgeprüft. Sieben von
acht sind zu; offen bleibt allein #3. Nr. 9 ist 2026-08-27 dazugekommen und
gleich zu (Nachtrag „Oberflächen-Raster (v6)").

| # | Befund | Stand |
|---|---|---|
| 1 | Figuren-Basishöhe Client 1,75 m vs. Vertrag 1,70 m | **Historisch, erledigt (E1/E4):** 1,70 m in Welt-Metern gilt überall (§ A1.1/§ A3), das `× k` ist mit E4 weg — und der Client steht auf 1,70 (Browser-Szene `figures.ts BASE_FIGURE_HEIGHT_M`, E3 gelöscht; Payload-Default `1.7`) |
| 2 | „0,12 × k" in §2e der Rezept-Note | **Historisch, erledigt:** zurückgezogen — 0,12 Welt-Meter konstant (§ A3) |
| 3 | `activityToClipKind`-Keyword-Heuristik im Client | **Erledigt — gelöscht 2026-08-28, Task 13 (plan-posen-plaetze.md):** die Funktion ist aus `figures.ts` raus, `npcs.ts` steht bei leerem `activity_animation` auf `idle`; die Pose kommt aus dem Katalog, ein Marker nennt seit v7 keinen Clip mehr |
| 4 | README des Clients nennt `map-icon-2d` als Bodenquelle; `mapIconUrl()` tot | **Erledigt — aber die Diagnose war FALSCH (E7-Korrektur):** `mapIconUrl()` lebt und liefert das Footprint-Icon der Karte (`frontend/src/tabs/map/PlacementLayer.tsx:78`, Konsumenten `MapTab`, `KnownLocationsEditor`, `LocationEditor`). Nichts daran ist Dead Code, `map_image_2d`/`map_rotation_2d` bleiben ausdrücklich (§ A1.9) (beide gelöscht 2026-09, plan-rueckbau-2d-karte.md). Weg ist nur die README-Zeile des Clients |
| 5 | `implementierung-3d-pipeline.md` nennt `/characters/{name}/model[/meta]` | **Erledigt:** `implementierung-3d-pipeline.md` der Browser-Szene (E3 gelöscht) (als historisch markiert) sagt selbst, dass es diese Routen NICHT gibt, und nennt `GET /characters/{name}/model3d` (JSON) |
| 6 | `placements[].model_url` | **Erledigt:** im Szenen-Payload existiert das Feld nicht mehr (`model_tiers`/`variants` statt dessen, v5-Kopf). `model_url` gibt es nur noch als Feld der Prop-BIBLIOTHEK (`app/core/props.py`) — anderer Namensraum, kein Rest |
| 7 | Diorama-Böden mit Löchern — begehbare Höhe nicht messbar | **Erledigt:** `walk_y` (Meter über Modell-Unterkante) ist Sidecar-Anker mit Admin-Regler; das Rezept rechnet ihn zu `walk_y_world` aus (`app/core/scene_recipe.py`) |
| 8 | Diorama-Maßstab (Rechteck-Fit) ≠ Prop-/Figuren-Maßstab (×k) im selben Raum | **Historisch, erledigt (E4):** § B2a — Diorama skaliert real-size über `width_m` (measure xz), Rechteck-Breite nur noch Fallback; bei `k = 1` sind „real-size" und „Welt-Maßstab" dasselbe. **Seit v6 Nr. 3 auf Location-Ebene gegenstandslos**: das Gebäude-/Flächen-Modell skaliert nach demselben Gesetz (`width_m`, measure `yawed_xz`), es gibt keinen Füllfaktor mehr |
| 9 | Mesh-Oberfläche nicht begehbar (Klippen, Props): die Figur läuft auf dem Land unter dem Diorama statt auf dessen Oberfläche | **Erledigt (v6, 2026-08-27):** ein server-gebackenes Höhenraster je Modell (`app/blender/scripts/heightgrid.py` → `<modell>.surface.json`), inline am Spec (`surface`, am Prop nur mit Tag `walkable`), EINE Sample-Funktion für beide Renderer (`packages/scene-render/src/surface.ts`) und ein zeilengleicher Python-Zwilling, mit dem der Server dasselbe Raster liest (`model_surface.stand_height_at`; bis E4 im Schritt-Tor von `POST /play/pos`, seit E4 ohne Server-Aufrufer). Siehe Nachtrag „Oberflächen-Raster (v6)" |

# Teil C — Ergänzungen zum Vertrag, nach Thema

Die folgenden Abschnitte sind zwischen Juli und September 2026 als datierte
„Nachträge“ entstanden. Sie sind **geltender Vertrag** und hier nach
THEMA sortiert, nicht mehr nach Datum; jede Überschrift nennt in Klammern
die Paragraphen aus Teil A/B, die der Abschnitt präzisiert. Wann welcher
Abschnitt dazukam, steht im **Änderungsverlauf** am Ende des Dokuments —
eine Verweisung wie „Nachtrag 2026-08-25“ findet ihr Ziel dort.

## C1. Wände, Türen und Schwellen

### Eine Wand, ein Besitzer (Kontur vs. Raumhülle)

Wo eine INDOOR-Raumhülle kolinear auf der Gebäudekontur liegt (Toleranz
0,09 m ≈ Wanddicke + Spiel), liefert `/scene` dort KEIN Konturwand-Stück
mehr — die Raumwand besitzt die Strecke (sie trägt Textur und
Öffnungen). Outdoor-Räume lassen die Kontur unberührt. Befund-Anlass:
deckungsgleiche Wände z-fighteten, sobald eine Wand-Textur gesetzt war
(Terrace House, 27 Paare / 16,47 m doppelt — jetzt 0/0).

### Eine Tür ist ein LOCH, kein Schlitz — der Sturz (§ B1)

Zwei Befunde aus der Vorschau und aus dem Blender-Außenbild, ein und dieselbe
Ursache: **die Öffnungen wurden nicht gleich behandelt.** Ein Fenster bekam
Brüstung, Sturz und Glasband, eine Tür bekam eine Lücke — und zwar über die
GANZE Wandhöhe, obwohl ihre `height_m` seit jeher autoriert ist (`world_ops.
_sanitize_opening` verlangt 0,4…10 m). Von innen reichte jede Türöffnung bis
an die Decke; von außen las sich das gleiche Loch in der Kontur wie ein
fehlendes Wandstück, weshalb im Blender-Außenbild „gar keine Türen" zu sehen
waren: ein Schlitz vom Boden bis zur Traufe ist keine Tür.

**Die Regel, ab jetzt eine einzige für alle Öffnungen** (`scene_recipe.
_room_walls` und `_contour_walls`):

| Stück | Fenster | Tür / Durchgang |
|---|---|---|
| unter der Öffnung | Brüstung 0 … `sill_m` | entfällt (man geht hindurch) |
| die Öffnung selbst | Glasband, eigener Eintrag mit `glass` | Lücke |
| über der Öffnung | Sturz `sill_m + height_m` … Wandkopf | **Sturz** `height_m` … Wandkopf, Eintrag mit `lintel` |

Handrechnung an der 3,00-m-Etage (Wandhöhe `max(0,6; 3,00−0,15)` = 2,85) für
eine 1,00 × 2,10 m Tür in der Südwand eines Raums, der 4 m breit ist und
mittig auf der Kontur eines 10 × 8-m-Hauses steht:

| Wand | Stücke | `base_y` | `height` |
|---|---|---|---|
| Raumkante | x 6,0 … 4,5 und x 3,5 … 2,0 | −0,14 | 2,99 |
| Raumkante | x 4,5 … 3,5 (Sturz) | 2,10 | 0,75 |
| Konturkante | x 10,0 … 4,5 und x 3,5 … 0,0 | −0,14 | 2,99 |
| Konturkante | x 4,5 … 3,5 (Sturz) | 2,10 | 0,75 |

Also: **das Loch wird in JEDE Wand geschnitten, die die Tür durchstößt** —
die Kontur eingeschlossen, wie bisher über die Projektion der Außenschwelle
(§ A6/§ 4.2) — und es endet in JEDER dieser Wände auf der Türhöhe. Wo die
Kontur ohnehin einer Raumhülle weicht („eine Wand, ein Besitzer"), weicht auch
der Sturz mit: kein Wandstück dort, kein Sturz dort, die Raumwand trägt beides.
Eine Tür so hoch wie die Wand bekommt keinen Sturz (0 m ist kein Primitiv).

**Die Drahtform ändert sich nicht** — ein `walls`-Eintrag beschrieb schon
immer mit `base_y` + `height` ein beliebiges Band in der Wand, genau wie der
Fenstersturz. Additiv sind nur zwei Felder:

- `walls[].lintel` (bool, fehlt = normal): dieses Stück hängt über einer
  BEGEHBAREN Öffnung. Gezeichnet wird es wie jede Wand — beide Renderer
  brauchten dafür keine Zeile —, aber es sperrt nichts im Grundriss. Wer aus
  `walls` 2D-Kollider ableitet (Browser-Szene `collide.ts` (E3 gelöscht)), überspringt
  es; ohne das Feld wäre jede Tür zugemauert. Der Fenstersturz trägt das Flag
  NICHT: unter ihm liegt die eigene Brüstung, die dort ohnehin sperrt.
- `doorways[].height_m`: die lichte Höhe, geklemmt wie `width_m` geklemmt ist.
  `base_y + height_m` ist die Unterkante des Sturzes — dieselbe Zahl, aus der
  die Kontur ihren Sturz stellt, nie eine zweite Ableitung.

`SCENE_RECIPE_VERSION` 1 → **2**: dieselben Daten liefern andere Wände, also
muss jede Szenensignatur sich bewegen, sonst behalten Client und Cache die
alte Geometrie bis jemand die Location zufällig speichert.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Raumwand: 2 Stücke + Sturz, Sturz auf 2,10 / 0,75, ROTE PROBE „keine Türlücke reicht mehr an die Wandkrone" | `scripts/smoke_scene_recipe.py` **[3]** |
| Kontur: Sturz über dem projizierten Loch, gleiche x-Spanne, Tür so hoch wie die Wand → gar kein Sturz; weichende Kontur überlässt auch den Sturz der Raumwand | ebenda **[4]** |
| `doorways[].height_m`: geklemmt gegen die Wand (9,0 → 2,85), fehlende Autorierung → Wandhöhe, also kein Sturz | ebenda **[3d]** |
| Sturz bekommt keinen Schürzen-Anteil (§ A16.9) | ebenda **[4a]** |
| Kollision: das geflaggte Stück wird kein Segment, ROTE PROBE „ohne Flag wäre die Tür zugemauert" | `native/tests/Derivations/walk_math.md` |

### Das TÜRBLATT — eine Tür ist von außen SICHTBAR (§ B1)

Der Sturz (§ C1, „Eine Tür ist ein LOCH“) hat die Tür zum Loch gemacht, aber ein Loch ist noch
keine Tür: von außen blieb eine Außentür ein dunkles Rechteck Innenraum, im
Blender-Außenbild ein Schatten in der Fassade. **User-Entscheidung (a) vom
2026-08-25: die Öffnung bekommt ein TÜRBLATT** — dieselbe Mechanik, die das
Fenster seit jeher hat, nur opak statt durchsichtig.

**Eine Öffnung, drei Stücke — und das dritte ist die SCHEIBE IM LOCH:**

| Stück | Fenster | Tür | Durchgang |
|---|---|---|---|
| unter der Öffnung | Brüstung 0 … `sill_m` | entfällt | entfällt |
| **in der Öffnung** | **Glasband**, Eintrag mit `glass` | **Türblatt**, Eintrag mit `leaf` | Lücke |
| über der Öffnung | Sturz | Sturz, Eintrag mit `lintel` | Sturz, Eintrag mit `lintel` |

Ein `passage` ist eine autorierte Öffnung OHNE Tür — ein Blatt darin behauptete
eine Tür, die niemand gezeichnet hat —, also bleibt sein Loch leer.

**Die Drahtform ändert sich wieder nicht.** Additiv sind zwei Felder:

- `walls[].leaf` (bool, fehlt = normal): dieses Stück IST die Tür. Es füllt die
  LICHTE Öffnung — vom Wandfuß (`base_y` der Wand ohne Schürze, § A16.9: das
  Blatt steht nicht im Gelände, die Schwelle liegt an seinem Fuß) bis zur
  Türhöhe — und ist so dünn wie ein Glasband: `WALL_THICKNESS ×
  PANE_THICKNESS_FACTOR` = 0,07 × 0,6 = **0,042 m**. Es trägt KEIN
  `texture_kind`; seine Farbe ist `style.door_color`, opak.
  Beide Renderer behandeln es wie eine Scheibe: gezeichnet, aber **aus dem
  Fassaden-Culling ausgenommen** (`wallCullRef` / `tile.outlineWalls`) — die
  Culling-Liste ist die Fassade, und eine Scheibe füllt ein Loch, statt einen
  Raum zu schließen. Und es SPERRT NICHTS: wer 2D-Kollider aus `walls`
  ableitet, überspringt `leaf` wie `lintel`, sonst wäre jede Tür der Welt
  zugemauert.
- `doorways[].type` (`"door"` | `"passage"`): welche begehbare Öffnung das ist.
  Daraus — und nicht aus einer zweiten Öffnungssuche — entscheidet die Kontur,
  ob ihr projiziertes Loch ein Blatt bekommt.
- `style.door_color` (`#4a3a2e`): die eine Farbe, die beide Renderer für ein
  `leaf`-Stück nehmen.

**Wer trägt das Blatt bei Kontur/Raum-Überlappung?** Dieselbe Regel wie beim
Sturz, keine zweite: das Blatt der Kontur wird gegen die Strecken geklemmt, die
einer Raumhülle gewichen sind („eine Wand, ein Besitzer"). Steht die Raumwand
auf der Konturlinie, trägt sie Wand, Sturz UND Blatt allein; steht der Raum
zurückgesetzt im Haus, sind es zwei verschiedene Löcher in zwei verschiedenen
Wänden — beide bekommen ihr eigenes Blatt, genau wie beide ihren eigenen Sturz
bekommen.

Handrechnung, dieselbe 1,00 × 2,10-m-Tür an der 3,00-m-Etage wie oben:

| Wand | Stück | `base_y` | `height` | `thickness` |
|---|---|---|---|---|
| Raumkante | Blatt x 4,5 … 3,5 | 0,00 | 2,10 | 0,042 |
| Konturkante | Blatt x 4,5 … 3,5 | 0,00 | 2,10 | 0,042 |

Also **kein Schürzen-Anteil** (der Sturz hat auch keinen) und keine
Wandstärke: `base_y` ist der Fuß der Wand OHNE die 0,14 m, die deren
volle Stücke ins Gelände reichen.

`SCENE_RECIPE_VERSION` 2 → **3**: gleiche Daten, andere Wände.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Raumwand: Blatt 0,00 / 2,10 / 0,042, ohne `texture_kind`, ROTE PROBE „das Blatt trägt keine Schürze"; ein `passage` bekommt keines | `scripts/smoke_scene_recipe.py` **[3]** |
| Kontur: Blatt über dem projizierten Loch, gleiche x-Spanne wie der Sturz; weichende Kontur überlässt auch das Blatt der Raumwand | ebenda **[4]** |
| `style.door_color` liegt im Stil-Vokabular | ebenda **[9]** |
| Kollision: das Blatt wird kein Segment, ROTE PROBE „ein sperrendes Blatt mauert die Tür zu" | `native/tests/Derivations/walk_math.md` |

### Tür-Props + Slots (v5) (§ B1/B2)

Bis hierher war eine Tür ein **Blatt**: eine dünne dunkle Platte im Loch
(Nachtrag 2026-08-25). Sie bleibt der Normalfall. Neu ist, dass eine Öffnung
statt der Platte ein **Prop** bekommen kann — ein modelliertes Türblatt samt
Zarge aus der Prop-Bibliothek. Das Prop ist ein ganz normaler `models[]`-
Eintrag; neu sind nur sein Mess-Modus (`fit`) und sein Anker (die Angel).

**Es sperrt weiterhin NICHTS.** Ein Tür-Prop ist ein Modell, kein Kollider —
die Kollision liest `models[]` nicht und tut es auch weiter nicht.

#### Auflösung: welches Prop steht in der Öffnung (dreiwertig)

`scene_recipe.door_prop_id(opening, default)` ist die EINE Regel, und alle drei
Verbraucher (Wand-Splitter, Schwellenliste, Modell-Spec) fragen sie:

1. `openings[].prop_id` gesetzt → **dieses** Prop,
2. sonst `openings[].door_prop == "none"` → **kein** Prop (das ist das
   ausdrückliche „hier keine Tür", das den Location-Default aussperrt),
3. sonst `location.default_door_prop_id` (neues Feld, leer = keiner),
4. sonst offener Durchgang mit Blatt wie bisher.

Nur `type: "door"` bekommt eins. Ein Fenster hat Glas, ein `passage` ist ein
Loch OHNE Tür — beide nehmen auch den Default nicht an.

**Und ob überhaupt ein Blatt entsteht, ist eine zweite Frage** —
`scene_recipe.door_has_leaf(opening)`, ebenfalls von Raumwand UND Kontur
gefragt (Nachtrag 2026-08-29). `door_prop: "none"` heißt seit dem, was das
Wort sagt: in diesem Loch hängt **nichts**, kein Prop und auch kein Blatt.
Vorher fiel „keine" auf das flache Blatt zurück, und das zeichnet jeder
Renderer als volle braune Platte — also als Tür (Nutzer-Befund). Das flache
Blatt bleibt erreichbar, weil es das ist, was eine Tür ohne jede Wahl
bekommt: „Location default" an einem Ort, der keine Standard-Tür nennt.

#### Felder

| Feld | Wo | Bedeutung |
|---|---|---|
| `prop_id` | `rooms[].openings[]` (gespeichert) | das Prop dieser Öffnung |
| `door_prop: "none"` | ebenda | ausdrücklich kein Prop UND kein Blatt; sperrt den Default aus, das Loch bleibt leer (`door_has_leaf` → `false`, seit 2026-08-29) |
| `hinge: "left"\|"right"` | ebenda (fehlt = `left`) | an welchem Ende die Angel sitzt, gelesen gegen `along` der Schwelle — für den Autor: links oder rechts, von innen aus diesem Raum auf die Tür blickend |
| `default_door_prop_id` | Location | Standard-Tür des Ortes |
| `door_prop: true` | `walls[]` (nur zusammen mit `leaf`) | dieses Blatt füllt ein Prop → **Renderer zeichnen das Stück NICHT** |
| `measure: "fit"` | `models[]` | in die Öffnung eingepasst statt real-size skaliert |
| `size_m: [w, h]` | `models[]` (nur `fit`) | lichte Breite/Höhe der Öffnung in Weltmetern |
| `door: {opening, hinge, swing}` | `models[]` | `opening` = Index in `doorways[]`, `swing` = ±1 |

`walls[]` behält den Blatt-Eintrag mit Absicht: die Öffnungserkennung der
Grundriss-Hülle (`hull_facts._edge_openings`) benötigt diese Blätter. Nur die beiden Renderer überspringen ihn.
Ein `fit`-Spec trägt
kein `max_m` — die Öffnung ist das Maß.

#### `place()` mit `measure: "fit"` (§ B2, die EINE Ausnahme)

Nicht-uniform, und der einzige Spec, der nicht auf seiner Mitte hängt:

- x → `size_m[0]`, y → `size_m[1]`, **z mit demselben Faktor wie x** (das Blatt
  behält sein Tiefenverhältnis zur Breite),
- die lokale **−x-Kante** und die Unterseite gehen in den Gruppenursprung, z
  bleibt mittig (die Dicke sitzt auf der Wandebene),
- die Skalierung liegt INNERHALB der Yaw-Gruppe — außerhalb würde sie das
  Blatt bei jedem Yaw scheren, der kein Vielfaches von 90° ist.

Der Ursprung der zurückgegebenen Gruppe IST damit die Angel: „Tür öffnen" ist
eine Drehung dieser Gruppe um sich selbst und bleibt reiner Sicht-Zustand je
App (Öffnungswinkel, Nähe, wann überhaupt).

#### Handrechnung Anker + Yaw

Die Schwelle liefert `at_world`, `along = (ux, uz)`, `width_m`, `height_m`,
`base_y` — nichts davon wird nachgerechnet. Dann gilt

```
anchor = at_world ∓ along · width_m/2     (− bei hinge left, + bei right)
yaw    = (atan2(−uz, ux)·180/π + (hinge == "right" ? 180 : 0)) mod 360
bottom_y = base_y,   size_m = [width_m, height_m]
```

`yaw` dreht das lokale +x auf die Richtung, in die das Blatt VON der Angel weg
läuft: three's `Ry(+θ)` bildet lokal +x auf `(cos θ, −sin θ)` ab (§ A1.1), also
löst `θ = atan2(−uz, ux)` genau `+x → along`; bei rechter Angel läuft es gegen
`along`, daher +180°.

Für eine Öffnung bei `at_world` = (x₀, z₀), `width_m` = 1,0:

| `along` | `hinge` | `anchor` | `yaw` | `swing` |
|---|---|---|---|---|
| (1, 0) | left | (x₀ − 0,5 / z₀) | atan2(0, 1) = **0°** | +1 |
| (1, 0) | right | (x₀ + 0,5 / z₀) | **180°** | −1 |
| (0, 1) | left | (x₀ / z₀ − 0,5) | atan2(−1, 0) = −90° → **270°** | +1 |
| (0, 1) | right | (x₀ / z₀ + 0,5) | 270 + 180 = **90°** | −1 |
| (−1, 0) | left | (x₀ + 0,5 / z₀) | atan2(0, −1) = **180°** | +1 |

Die letzte Zeile ist der Fall der Smoke-Fixtur (Südtür von Raum „a": `at_world`
(−2, −1), `along` (−1, 0), Breite 1,0 → `anchor` (−1,5 / −1), `yaw` 180).

#### Woher `swing` kommt

`swing` ist das Vorzeichen, mit dem eine POSITIVE Drehung um y das Blatt nach
AUSSEN öffnet — „außen" ist bei RAUMTÜREN `_door_outward` = `(uz, −ux)`, die
Normale weg von dem Raum, aus dessen Wand das Loch geschnitten wurde
(`rooms[0]`). Hüllentüren tragen ihre Normale selbst — siehe den Nachtrag
2026-09-09 unten.

Dreht man die gesetzte Gruppe um φ, wandert ein Weltversatz (vx, vz) mit

```
d/dφ (vx·cos φ + vz·sin φ, −vx·sin φ + vz·cos φ) |φ=0 = (vz, −vx)
```

Das freie Ende des Blattes liegt bei `v = +along` (linke Angel) bzw.
`v = −along` (rechte). Also ist die Ableitung genau `(uz, −ux)` = außen für
links → **+1**, und ihr Gegenteil für rechts → **−1**.

`SCENE_RECIPE_VERSION` 4 → **5**: dieselben Daten liefern andere `models`/
`walls`, also muss jede Szenensignatur sich bewegen. In der Signatur stehen
zusätzlich `default_door_prop_id` (ein Feld der LOCATION, das keine
Raumsignatur abdeckt) und die Mesh-Signatur jedes aufgelösten Tür-Props (die
URL bleibt beim Neu-Erzeugen gleich).

**Nachtrag 2026-09-09 (§ A13c)** — er gehört NICHT zur v5-Runde oben; am
`swing` selbst ändert sich für keine bestehende Tür etwas (die Rezept-Version
steht seither trotzdem auf 14, wegen `corridors[]` und des
`no_building_entrance`-Satzes, § B1):
„außen" ist seither das `outward_normal` DES EINTRAGS, wo er eines mitbringt,
sonst weiter `_door_outward`. Gerechnet wird das Vorzeichen aus dem Skalarprodukt
`(uz·nx − ux·nz)` (bei rechter Angel gespiegelt) statt aus der Angel allein.
Für eine Raumtür ist `n` per Konstruktion `(uz, −ux)`, das Produkt also +1 —
die Regel oben und jede bestehende Zahl bleiben unverändert. Nur eine
**Hüllentür** kann davon abweichen: ihr `n` ist die Außennormale der
Konturkante, und auf einer andersherum gewickelten Kontur öffnet dasselbe
Blatt bei umgekehrtem Vorzeichen nach außen.

#### Slots: welche Fläche eines Props sich füllen lässt

Ein **Slot** ist ein **Material des Modells**. Wer ein Prop modelliert (oder
prompten lässt), benennt die füllbare Fläche — den Bilderrahmen, die
Fensterscheibe, das Schild — und genau dieser Materialname ist der Slot. Es
gibt keine zweite Auszeichnung, keine Zusatzdatei.

Die Regel steht in **einer** Funktion, `props.detect_slots(material_names)`,
und nirgends sonst. Für jeden Materialnamen `m`, klein geschrieben und
getrimmt:

| `m` | Slot |
|---|---|
| beginnt mit `slot_` | Name = `m[5:]`; Art `material`, wenn der Name in {`glass`, `mirror`, `matte`} steht, sonst `image` |
| ∈ {`picture`, `screen`, `sign`} (ganzer Name) | `{name: m, kind: "image"}` |
| == `glass` | `{name: "glass", kind: "material"}` |
| sonst | kein Slot |

Groß/Kleinschreibung ist egal, Namen werden **klein** gespeichert, **doppelte
fallen weg** (das erste Auftreten gewinnt), die **Reihenfolge ist die des
Modells**. Beispiel von Hand: `["slot_glass", "Slot_Poster", "glass", "SIGN"]`
→ `[{glass, material}, {poster, image}, {sign, image}]` — das zweite `glass`
ist dasselbe wie das erste und fällt weg.

Nur **Raum-Props** (`app/core/props.py`) haben Slots. Map-Props
(`world_props`) bekommen keine.

Ein Prop aus einem **Content-Pack** bringt seine `slots` im mitkopierten
`sidecar.json` mit (`content_io.export_prop_to_zip` / der Prop-Import kopieren
das Verzeichnis unverändert). Erkannt wird nur, wenn ein **Mesh landet**
(Upload oder Generierung), nie beim Import — wer ein Prop zum Teilen baut,
benennt die füllbaren
Materialien also schon im Mesh nach dieser Konvention oder pflegt die Liste vor
dem Export im Prop-Editor.

**Materialnamen müssen die Blender-Veredelung überleben**, sonst zeigt die
Liste auf Flächen, die die gespeicherte Datei nicht mehr hat. Stand heute tut
sie das: Neukodierung (`retexture.py`), Reduktion (`lod.py`) und
Normalisierung (`normalize.py`) fassen `bpy.data.materials` nicht an, der
glTF-Import/Export von Blender reicht den Namen durch. Die **eine** Ausnahme
ist der Vertex-Farben-Bake (`bake_vc.py`): er leert die Materialliste des
Objekts und legt `baked_vc_mat_<i>` an. Deshalb liest die Erkennung erst
**nach** den Veredelungsschritten desselben Ingests. Betroffen sind ohnehin nur
Vertex-Farben-Meshes, die gar keine benannten Flächen mitbringen.

Gelesen wird auf **beiden** Landewegen eines Meshes — es gibt keinen
gemeinsamen Trichter:

| Weg | Auslöser | Reihenfolge |
|---|---|---|
| `props._store_bbox` | Upload, Galerie-Auswahl, gelöschtes Mesh, gelöschte Variante | bake → retexture → LOD → **Slots** → Messung |
| `props._generate` | die img2mesh-Kette (der Normalfall) | `select` → Sidecar-Schreibung mit `bbox` → **Slots** |

`_generate` wählt und misst inline und kommt **nicht** durch `_store_bbox` —
ein Nachbearbeitungsschritt muss in beide Blöcke (Befund 2026-08-27: die
Erkennung stand nur in `_store_bbox` und feuerte für ein GENERIERTES Prop nie).
Die Verkleinerungswege (`_shrink`, `_reduce_to_low`, `_store_lod_stages`)
brauchen keinen eigenen Aufruf: sie wählen ausschließlich in die Stufe `low`,
gelesen werden die Slots aber am `full`-Mesh (`model_path(prop_id)`).

Im Datensatz (`props._prop_record`, immer vorhanden):

| Feld | Bedeutung |
|---|---|
| `slots: [{name, kind}]` | die füllbaren Flächen; `[]` = keine. Auch auf dem schlanken Record — die Szene gleicht dagegen ab |
| `slots_auto: true\|false` | nur im vollen Record: `true` = aus den Materialnamen gelesen (der Editor zeigt „detected"), `false` = von Hand gepflegt |

Solange `slots_auto` **nicht** `false` ist, wird die Liste bei **jedem**
landenden Mesh **neu erkannt** — ein neu generiertes Modell bringt seine
eigenen Flächen mit, statt die des Vorgängers hinter dem Abzeichen „detected"
stehen zu lassen; ein **leeres** Ergebnis zählt genauso (das neue Modell nennt
dann wirklich keine füllbare Fläche). Ein Ergebnis, das dem Gespeicherten
gleicht, schreibt nichts, und ein unlesbares Mesh ändert nichts — nur ein
POSITIVER Befund.

Sobald jemand sie **von Hand setzt**, ist Schluss: ein `POST /world/props/{id}`
mit `slots` (oder der Batch-Save) speichert die Liste und setzt `slots_auto`
auf `false` — ab da fasst kein weiteres Modell sie an, auch eine **geleerte**
Liste nicht (alle Slots löschen ist auch eine Entscheidung). Eine kaputte Liste
ist ein 400, kein stilles Verwerfen.

#### Slot-WERTE: was in der Fläche steht

Was in einer füllbaren Fläche steht, gehört zum **Prop**, nicht zur
Platzierung: die Werte kommen aus den Prop-Defaults (`area_defaults`) und aus
den `slot_values` der Bild-Variante — die Regel steht im Nachtrag
[„Bild-Props (v5)"](#nachtrag-2026-08-27--b2-bild-props-v5--das-bild-reitet-auf-der-variante)
am Ende dieses Dokuments. Im Payload steht das Ergebnis unverändert am
Spec als `slots` (`models[]`, Raum-Prop wie Tür-Prop); fehlt der Schlüssel,
rendert das Prop, wie es modelliert wurde.

#### Der Tausch im Renderer (`applySlotMaterials`)

`packages/scene-render/src/slotMaterials.ts` ist die EINE Routine, die einen
Slot auf ein Mesh schreibt; drei Aufrufer rufen sie (3D-Client
`sceneRecipe.ts`, Admin-Grundriss-Vorschau `FloorPlanPreview.tsx`,
Prop-Betrachter des Props-Reiters `Model3DViewer.tsx`). Sie durchläuft die
gesetzte Gruppe und vergleicht den SLOT-NAMEN jedes Materials mit den
Schlüsseln aus `slots`.

**Der Schlüssel ist der Slot-Name, nicht der Materialname** (Ruling R11): der
Slot-Name ist der Materialname ohne sein `slot_`-Präfix — genau so, wie
`props.detect_slots` ihn beim Lesen des Modells abgestreift hat. Das Material
`slot_picture_1` ist also der Slot `picture_1`; die Routine streift beim
Vergleich **ein** führendes `slot_` ab (getrimmt und klein auf beiden Seiten,
und hinter dem Präfix noch einmal getrimmt, wie auf dem Server). Ein Material
ohne Präfix (`picture`, `glass`) heißt weiterhin wie sein Slot. Der rohe Name
`slot_picture_1` als Schlüssel trifft nichts — den schickt der Server nie.

**Die Regel, die sie korrekt macht: das Material wird JE PLATZIERUNG geklont,
bevor es angefasst wird.** Der GLB-Lader hält eine `THREE.Group` je URL und
gibt sie allen Platzierungen; `Object3D.clone()` kopiert die Knoten, TEILT aber
die Material-Instanzen — ohne Klon hinge das Poster der Diele auch in der
Küche. (Dieselbe Regel wie bei `applyDepthCut`.) Der Aufruf steht deshalb VOR
Schnitt/Clip/Ghost: die klonen ihrerseits, was sie durchlaufen, und übernehmen
das Bild damit von selbst.

- `image` → `loadTexture(url)` (der Lader ist Parameter — Ladepolitik ist
  App-Sache), dann `colorSpace = SRGBColorSpace`, `flipY = false` (glTF-UVs)
  auf `map`, und `color = 0xffffff`, damit ein grauer Grundton das Bild nicht
  herunter multipliziert.
- `preset "glass"` → `GLASS_PRESET` (`opacity` 0,3 · `roughness` 0,06 ·
  `metalness` 0 · `transmission` 0,85 nur, wenn das Material das Feld hat) plus
  `transparent` und `DoubleSide` — eine einseitige Scheibe verschwindet, sobald
  man um die Tür herumgeht.
- `preset "mirror"` → ein **planarer Spiegel auf den eigenen Faces der
  Scheibe** (`packages/scene-render/src/mirrorSurface.ts`). Die Ebene wird
  EINMAL aus den Faces genau dieser Materialgruppe gemessen
  (flächengewichteter Schwerpunkt, Normale aus der Summe der Face-Vektoren,
  `planeOfFaces`); das Material wird durch ein `ShaderMaterial` mit
  Spiegelkamera, schiefer Nah-Ebene und projizierter Textur ersetzt (die Mathe
  von three.js `Reflector.js`, plus die Clipping-Chunks, damit der
  Tiefenschnitt weiter greift), und der Reflexions-Durchgang hängt an
  `mesh.onBeforeRender`. Das Material ist `DoubleSide`, und die Normale wird je
  Frame zur Kamera gedreht: **beide Seiten einer Scheibe spiegeln.** Der
  Payload trägt nur den Wert — die Ebene ist eine Eigenschaft des Meshes vor
  dem Renderer, und in EINER Routine gemessen kann sie zwischen den Renderern
  nicht auseinanderlaufen.

  Während des Durchgangs versteckt sich **nur die Scheibe selbst**
  (`material.visible = false` für die Dauer des verschachtelten Renders;
  `projectObject` überspringt ein Material, das nicht sichtbar ist, einzeln wie
  als Gruppe eines Material-Arrays). Der Rahmen um das Glas und die Kommode,
  auf der der Spiegel steht, stehen damit in ihrem eigenen Spiegelbild — das
  ganze Mesh zu verstecken hatte sie herausgeschnitten.

  **Gespiegelt wird nur eine kohärente Scheibe**: |Σ Face-Vektoren| /
  Σ |Face-Vektoren| ≥ 0,9 (`FACE_COHERENCE_MIN`). Die Schwelle ist gemessen,
  nicht geraten — die Scheiben eines echten Wandspiegel-Props liegen bei
  1,0000, die 134 Splitter einer Tür-Glasfläche bei 0,7384 (und 87° neben dem
  eigenen Sidecar). Darunter — Splitter-Rauschen, oder beide Häute einer
  Scheibe in EINER Materialgruppe — bleibt das Mesh, wie es modelliert wurde,
  und `attachMirror` sagt es EINMAL auf der Konsole, mit Slot-Namen und Grund
  (Schweigen wäre die schlechteste Antwort: der Autor hat „Mirror" gewählt und
  sähe eine gewöhnliche Scheibe).

  **Kosten sind App-Sache**, nicht Paket-Sache: der fünfte Parameter
  `mirror?: MirrorOptions` (`textureSize` px · `maxPerFrame` · `maxDistanceM`
  m) ist die Sichtpolitik des Aufrufers — der 3D-Client setzt 512 / 2 / 12 m
  (`sceneRecipe.ts`), die Grundriss-Vorschau 512 / 1 / 12 m
  (`FloorPlanPreview.tsx`), der Prop-Betrachter nimmt die Vorgaben
  (512 / unbegrenzt / unbegrenzt). `maxPerFrame` ist ein **App-weites** Limit,
  keines je Scheibe: das Paket hält je Wert EINEN `MirrorBudget`
  (`sharedMirrorBudget`), den sich alle so angehängten Spiegel teilen. Gezählt
  wird gegen `renderer.info.render.frame`, und jede gewährte Reflexion ist ein
  verschachtelter Render, der genau diesen Zähler hochzählt — ein Budget je
  Scheibe würde deshalb gar nichts begrenzen.

  Und die Scheiben **wechseln sich ab**: three sortiert die Render-Liste nach
  `material.id`, die Hooks feuern also in jedem Frame in derselben Reihenfolge,
  und ein bloßes „die ersten N gewinnen" hätte dieselben N für immer bedient —
  die Scheibe N+1 wäre NIE gerendert worden, und ein nie gerendertes
  Render-Target ist schwarz, nicht „die letzte Textur". Der Budget-Zähler führt
  deshalb die Scheiben mit, die im letzten Frame gefragt haben, und bedient je
  Frame ein um `maxPerFrame` weitergerücktes Fenster daraus. Drei Scheiben bei
  Limit 2 werden A,B — dann C,A — dann B,C bedient: **eine Scheibe über Budget
  zeigt ein ein bis zwei Frames altes Spiegelbild, keine bleibt schwarz.**

  Die **Distanz-Grenze gilt erst ab dem zweiten Durchgang**: eine Scheibe, die
  noch nie gerendert hat, hat kein altes Bild zu behalten — ihr Render-Target
  ist schwarz. Der erste Durchgang läuft deshalb unabhängig von `maxDistanceM`
  (Budget und Rekursionsschutz gelten weiter), ab dem zweiten entscheidet die
  Distanz. Rekursionsschutz: während ein Spiegel-Durchgang die Szene rendert,
  startet kein zweiter — ein Spiegel im Spiegel zeigt das letzte Bild. Ein
  Mesh, das im Frustum-Culling fällt, erreicht den Hook nie und kostet nichts.

  **Erwartetes Rauschen**: ein Tiefenschnitt-Klon eines Spiegel-Materials lässt
  three einmal „UniformsUtils: Textures of render targets cannot be cloned"
  loggen — `UniformsUtils.clone` kopiert die Textur eines Render-Targets nicht.
  Harmlos, weil `renderMirror` `tDiffuse` und die Textur-Matrix bei JEDEM Draw
  auf die Material-Instanz schreibt, die tatsächlich gezeichnet wird.

  Gewählt wird das Preset in der Oberfläche unter „Pane defaults" (Areas-Reiter
  des Props) und im Bild-Varianten-Dialog; beide bieten „Glass" und „Mirror" an
  (`PRESET_LABELS`, `frontend/src/tabs/props/propTypes.ts`).

Zurück kommt die Liste der Klone. Sie gehört dem Aufrufer: jeder Klon besitzt
die Textur, die für ihn geladen wurde, und `disposeSlotMaterials` gibt beides
frei — bei einer Spiegel-Scheibe zusätzlich das Render-Target und den
Mesh-Hook (Client: beim Stufenwechsel und im `unmountScene`; Vorschau: vor
jedem Neuaufbau).

`three` ist Parameter, kein Import — Paketregel.

#### Grenzen (bewusst)

- Ein Prop-Ausweis, der ins Leere zeigt (oder ein Prop ohne Mesh), behält
  seinen Spec mit leerem `variants` — dieselbe Regel wie bei hängenden
  Raum-Platzierungen. Er bekommt KEINE `placeholder_dims`: eine Ersatzkiste
  wird auf ihren Anker zentriert, und dieser Anker ist eine Kante.
- Modell-Varianten (E2.3) hat ein Tür-Prop nicht — es liefert die primäre
  Stufenkarte.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Öffnung mit `prop_id` → ein `models[]`-Eintrag `role:"prop"`, `measure:"fit"`, `size_m [1,0 / 2,1]`, Anker (−1,5 / −1), `yaw` 180, `bottom_y` 0, `door {0, left, +1}` | `scripts/smoke_scene_recipe.py` **[3p]** |
| `hinge: "right"` → Anker (−2,5 / −1), `yaw` 0, `swing` −1 | ebenda **[3p]** |
| zweite Achse: `along` (0, 1) → Anker (0 / −3,3), `yaw` 270, `size_m [1,6 / 2,1]` | ebenda **[3p]** |
| Blatt bleibt in `walls[]` (Außenrender) und trägt `door_prop` — Raumwand UND Kontur | ebenda **[3p]** |
| Default greift, `prop_id` gewinnt, `door_prop:"none"` leert das Loch (kein Prop, kein Blatt) — und eine Tür ohne Wahl behält das flache Blatt | ebenda **[3p]** |
| ROTE PROBE: Fenster und `passage` bekommen nie ein Tür-Prop, auch nicht per Default | ebenda **[3p]** |
| Prop-Ausweis ins Leere: Spec bleibt, `variants` leer, keine `placeholder_dims` | ebenda **[3p]** |
| Signatur bewegt sich für Location-Default UND neue Mesh-Signatur | ebenda **[3p]** |
| `place()` mit `fit`: 0,5×2×0,1-Kiste auf `size_m [1,0 / 2,1]` → 1,0 × 2,1 × 0,2, Angelkante AUF dem Anker, bei `yaw` 270 läuft die Breite in +z | `scripts/smoke_place_rotation.mjs` **[7]** |
| Materialnamen aus dem GLB (`materials[].name`, Header + JSON-Chunk) | `scripts/smoke_props_slots.py` **[1]** |
| `detect_slots`: Präfix, feste Liste, Groß/Klein, Dedup, Reihenfolge — plus rote Probe („glasses", „slots_x", „picture_frame") | ebenda **[2]** |
| Erkennung läuft beim Modell-Eintreffen NACH bake/retexture/LOD; Record trägt `slots` + `slots_auto true` | ebenda **[3]** |
| …und auf der GENERATIONS-Kette, die `_store_bbox` überspringt (img2mesh-Dienst gefälscht) | ebenda **[3b]** |
| Ein neues Mesh ERSETZT eine Auto-Liste — auch mit leerem Ergebnis | ebenda **[3c]** |
| Patch-Pfad weist kaputte Listen ab und schreibt dabei nichts; gespeicherte Liste ist klein und dedupliziert | ebenda **[4]** |
| Von Hand gepflegte (auch geleerte) Liste überlebt das nächste Modell | ebenda **[5]** |
| Eine Platzierung/Öffnung mit `slot_values` verliert das Feld beim Speichern, und am Spec entsteht kein `slots` daraus | `scripts/smoke_scene_recipe.py` **[3p]** |
| `applySlotMaterials`: das benannte Material bekommt eine `map`, das andere bleibt DASSELBE Objekt, und zwei Platzierungen derselben Cache-Gruppe haben VERSCHIEDENE Material-Instanzen | `scripts/smoke_slot_materials.mjs` **[1]/[2]** |
| `applySlotMaterials` streift das Präfix ab: Materialien `slot_picture_1`/`slot_glass_1` werden von den Schlüsseln `picture_1`/`glass_1` gefüllt — plus rote Proben (roher Name als Schlüssel trifft nichts, `slotpicture_1` ohne Unterstrich ist kein Treffer, nur EIN Präfix fällt) | ebenda **[8]** |
| Glas-Preset setzt `transparent` + die Konstanten, `transmission` nur wo das Feld existiert | ebenda **[3]** |
| Preset `mirror`: die Ebene aus den Faces — Rechteck, Wicklung, gekippt, Bereiche samt Klemmung, degeneriert, NaN-Wache, Flächengewichtung gegen den einfachen Mittelwert, Kohärenzschwelle von beiden Seiten, Budget-Folge mit der Zwei-Spiegel-Lesart (optional ein lokales Prop gegen sein Sidecar, 1 cm / 2°) | `scripts/smoke_mirror_plane.mjs` |
| Preset `mirror`: Spiegel-`ShaderMaterial` auf dem Klon, Nachbar-Material unberührt, gemessen wird die EIGENE Gruppe (`mirrorPlaneOf`), `DoubleSide`, EINE Warnung je Anhängen, erneutes Anhängen gibt das Erste frei, Hook setzen und zurückgeben, geteiltes Budget | `scripts/smoke_slot_materials.mjs` **[9]–[13]** |
| `SLOT_PRESETS` == `MATERIAL_PRESETS`, `mirror` wird angenommen, Unbekanntes abgewiesen, kein Preset auf einer `picture`-Fläche | `scripts/smoke_props_slots.py` **[7]** |


### Blender doors (v15)

`doorways[].door_style` is the resolved style id; absent for prop doors and open gaps.

Door resolution is shared by walls, doorways and model specs: opening prop,
opening style, explicit `door_prop: "none"` (open gap), location prop,
location style, active hull exterior/interior/shop style, then shipped
`panel` outside or `interior` inside. Exterior means the wall lies on the
storey contour; shopfront applies to exterior doors on storey 0. Hull choices
and `door_color` come from the active model's `hull.description`.

A built style door is an ordinary `role: "prop"`, `measure: "fit"` spec with
`id: "door:<sig>"`, full variants under `/assets/doors/<sig>/model?tier=full&v=<source-sha16>`,
`fix_euler: null`, the model's own `size_m` (including casing), and
`door: {opening, hinge, swing, leaf_bbox}`. The anchor is the outer casing
edge on the hinge side, `bottom_y` the threshold base. Glass styles carry
`slots: {"glass": {"preset": "glass"}}`. While a model is queued, no style
spec is emitted and the flat wall leaf stays visible; a ready model marks
that leaf `door_prop: true`, preserving the rectangle for hull facts.

At the style's double-door threshold, two specs share `door.opening`:
`double_a` has the frame and first leaf; `double_b` has the opposite hinge,
its anchor 0.005 m inside that jamb and `bottom_y = base_y + 0.025`.
Both must exist before replacing the flat leaf. Builder `outside` selects
which local z face points outward after yaw; reversing the hinge reverses
that sign. Door-model generation participates in the scene fingerprint, so
finishing a build invalidates the cached payload and ETag (recipe v15).



### Blender windows (v16)

Glass wall entries are the source of window model placement and carry the resolved
`window_style`. Resolution is opening `window_style` → location
`default_window_style` → active hull style `window_style` → `plain`; stale ids fall
through. Hull mappings are fachwerk/holzhuette → timber, steinhaus/burg → stone,
modern → metal. Frame colour uses `hull_frame_color`, then hull palette `frame`,
then style `frame_material`; glass uses palette `glass`, then `glass_tint`.
Bars follow the active hull: on while `hull_ornament_density > 0`; without a hull they are on.

Each ready model emits `{role:'prop', id:'window:<sig>', variants: full, room_id,
level, fix_euler:null, yaw_deg, measure:'fit', size_m, anchor, bottom_y,
slots:{glass:{preset:'glass'}}}`. The shared asset URL is
`/assets/doors/<sig>/model?tier=full&v=<source-sha16>` (the content version and
immutable rule above also apply to door/window models). Width and height come from the pane; model size is
`[width+.16, height+.13]`, anchor is pane start minus wall direction × `.08`, and
`bottom_y` is pane base minus `.07`. Rotation is `atan2(-uz, ux)` in degrees modulo
360. The build uses `.07` wall thickness and derives outside from the pane normal.

A queued or failed build keeps the glass pane. Only a ready model sets
`window_model:true`; both renderers then skip that pane. Width or height ≤ `.15`
keeps the pane without requesting a model. Parallel panes on the same level whose
centres are within `SHARE_TOL_M` represent one window: the first wins, one spec is
emitted, and all duplicate panes are suppressed together once ready. Hull facts
continue to read the original wall rectangles; model readiness changes no holes.



## C2. Treppen und Fahrstuhl

### TREPPEN — man geht in den ersten Stock (§ A6/B1)

Bis hierher gab es genau EINE senkrechte Verbindung: den Fahrstuhl. Der Satz
„Treppen gibt es nicht" ist gestrichen. **Eine Treppe ist kein neuer
Subsystem-Zweig, sondern dieselbe Mechanik wie der Fahrstuhl** — der Server
rechnet sie in `extras`-Kästen aus, die Renderer stellen sie hin.

#### Die Drahtform (Autorenformat)

```json
"stairs": [ { "at": [2.0, -2.0], "from_level": 0, "dir_deg": 90 } ]
```

- `at` = der FUSSPUNKT, wo die erste Stufe beginnt, in lokalen Metern wie
  `map3d.elevator` und jede andere Plankoordinate.
- `from_level` = die untere Etage (ein Kellerlauf ist `-1`). **Ein Lauf endet
  IMMER auf `from_level + 1`.** Wer vom Erdgeschoss in den zweiten Stock will,
  autoriert ZWEI Läufe — das ist die Kette, und fehlt ihr ein Glied, bleibt für
  diesen Sprung der Fahrstuhl.
- `dir_deg` ∈ {0, 90, 180, 270} = Aufstiegsrichtung. Die Vektoren stehen fest,
  niemand rechnet sie zurück: `{0: (0,+1), 90: (+1,0), 180: (0,−1),
  270: (−1,0)}` in (x, z).
- Maximal **8** Läufe je Location; der Sanitizer kappt die Liste und wirft
  jeden Eintrag weg, dem `at`, `from_level` oder ein gültiges `dir_deg` fehlt
  (nicht repariert — eine Treppe, deren Richtung niemand aufgeschrieben hat,
  zeigt sonst irgendwohin).

#### Das Rezept (Server-Konstanten, echte Meter)

| Konstante | Wert | Was |
|---|---|---|
| `STAIR_WIDTH_M` | 1,20 | Stufenbreite QUER zur Steigrichtung |
| `STAIR_TREAD_M` | 0,26 | Auftritt je Stufe ENTLANG der Steigrichtung |
| `STAIR_RISE_M` | 0,20 | NOMINELLE Steigung — nur der Teiler |
| `STAIR_PAD_M` | 0,90 | Kante des Trigger-Pads (Marker, wie `ELEVATOR_PAD_M`) |
| `STAIR_PAD_THICKNESS` | 0,05 | Dicke des Pads |
| `STAIR_PAD_GAP_M` | 0,05 | Luft zwischen Pad-Kante und erster/letzter Stufe |

```
base   = storey_floor_y(from_level, storey)
target = storey_floor_y(from_level + 1, storey)
climb  = target − base
steps  = max(2, round(climb / STAIR_RISE_M))
rise   = climb / steps          # teilt den Etagenabstand GLEICHMÄSSIG
run    = steps · STAIR_TREAD_M
```

Die nominelle Steigung ist nur der Teiler: gerechnet wird mit `rise`, damit die
letzte Stufe EXAKT auf dem oberen Boden landet statt eine Handbreit darunter.
**Stufe *i* ist ein MASSIVER Kasten** vom unteren Boden bis zu ihrem eigenen
Auftritt — eine Treppe, auf der man überall steht, kein Satz schwebender
Platten. *(Seit v13 ERSETZT: Auftritt + Setzstufe + zwei Wangen, siehe den
Abschnitt „TEXTUREN für Treppe und Fahrstuhl“ (§ C2). Die Formel bleibt hier als Herkunft der Zahlen
stehen; `steps`/`rise`/`run` und die Pads gelten unverändert.)*

```
center = at + dir·(i+0.5)·TREAD ,  y = base + (i+1)·rise/2
size   = TREAD entlang der Richtung, (i+1)·rise hoch, WIDTH quer
```

Die **Pad-OBERKANTE ist der Etagenboden + `PROP_CLEARANCE`** (0,01) — dasselbe
Gesetz wie beim `elevator_pad`, also `center_y = Boden + 0,01 − THICKNESS/2`.
(Bis Treppen v2 lag die Oberkante EXAKT auf dem Boden-Datum; das flimmerte
gegen den Boden, den das Pad markiert — siehe den Nachtrag „Treppen v2".)

```
foot = at − dir·(STAIR_PAD_M/2 + STAIR_PAD_GAP_M) , level = from_level
head = at + dir·(run + STAIR_PAD_M/2 + STAIR_PAD_GAP_M) , level = from_level+1
```

#### Handrechnung EG → OG (storey 3,00, `at` = (2, −2), `dir_deg` 90 → +X)

| Größe | Rechnung | Wert |
|---|---|---|
| `base` | `storey_floor_y(0, 3)` — Etage 0 IST das Terrain | 0,00 |
| `target` | `storey_floor_y(1, 3)` = 1·3 + 0,08 | **3,08** |
| `climb` | 3,08 − 0,00 | 3,08 |
| `steps` | `round(3,08 / 0,20)` = `round(15,4)` | **15** |
| `rise` | 3,08 / 15 | **0,205333…** |
| `run` | 15 · 0,26 | **3,90** |

Die beiden `stair_step`-Zeilen der folgenden Tabelle zeigen die **v1-Form**
(ein massiver Kasten je Stufe). Dieses Kind gibt es seit v13 nicht mehr — die
gültigen Primitive sind `stair_tread` / `stair_riser` / `stair_stringer`
(Abschnitt „TEXTUREN für Treppe und Fahrstuhl"). `steps`, `rise`, `run` und
die beiden Pads sind unverändert und deshalb hier nachrechenbar.

| Primitiv | `center` | `size` | `level` |
|---|---|---|---|
| `stair_step` i = 0 (v1) | [2,13 / 0,102667 / −2] | [0,26 / 0,205333 / 1,20] | 0 |
| `stair_step` i = 14 (v1) | [5,77 / 1,54 / −2] | [0,26 / 3,08 / 1,20] | 0 |
| `stair_pad` `foot` | [1,50 / −0,015 / −2] | [0,90 / 0,05 / 0,90] | 0 |
| `stair_pad` `head` | [6,40 / 3,065 / −2] | [0,90 / 0,05 / 0,90] | 1 |

Bei `dir_deg` 0/180 läuft der Auftritt in z: `size` tauscht x ↔ z und das
Zentrum wandert entlang z — sonst ändert sich keine Zahl.

#### Handrechnung Keller → EG (`from_level` −1)

| Größe | Rechnung | Wert |
|---|---|---|
| `base` | `storey_floor_y(−1, 3)` = −3 + 0,08 | **−2,92** |
| `target` | `storey_floor_y(0, 3)` | 0,00 |
| `climb` / `steps` / `rise` / `run` | 2,92 · `round(14,6)` = 15 | 2,92 / 15 / **0,194667** / 3,90 |

Stufe 0 sitzt bei y = −2,822667, Stufe 14 ist 2,92 hoch (Mitte −1,46); das
Fuß-Pad liegt bei −2,935 auf `level` −1, das Kopf-Pad bei −0,015 auf `level` 0.
Der Keller ist damit KEIN Sonderfall, sondern dieselbe Formel.

#### Payload — additiv, zwei neue `extras`-Kinds

- ~~`{kind:"stair_step", …}`~~ — **entfällt seit v13**, ersetzt durch
  `stair_tread` / `stair_riser` / `stair_stringer`
- `{kind:"stair_pad", center, size, level, stair: idx, end:"foot"|"head"}`

`stair` ist der Index des Laufs in `map3d.stairs` — zwei Läufe einer Kette
bleiben unterscheidbar. Dazu `style.stair_color` = **`#8a7a66`**: eine Treppe
ist Mauerwerk, kein Maschinenteil, und muss sich vom Grau des Fahrstuhls
unterscheiden.

**Routing-Regel:** Verbindet eine Treppenkette zwei Etagen, gewinnt sie; der
Fahrstuhl bleibt Fallback.

`SCENE_RECIPE_VERSION` 3 → **4**: dieselben Daten liefern andere `extras`,
also muss jede Szenensignatur sich bewegen.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| EG → OG: 15 Stufen + 2 Pads, Stufe 0 und Stufe 14 nach center/size, beide Pads nach center/size/level/end | `scripts/smoke_scene_recipe.py` **[5s]** |
| `dir_deg` 0: `size` x ↔ z getauscht, Zentrum und Pads wandern in z | ebenda **[5s]** |
| Keller → EG: 15 Stufen, erste bei −2,822667, letzte 2,92 hoch, Pads −2,935 / −0,015 auf `level` −1 / 0 | ebenda **[5s]** |
| Kette aus zwei Läufen behält ihre `stair`-Indizes | ebenda **[5s]** |
| ROTE PROBE: ohne `map3d.stairs` entsteht kein einziges `stair_*`-Primitiv (die Fahrstuhl-Zählung misst also keine Treppe) | ebenda **[5s]** |

### TREPPEN v2 — der Lauf ist DATEN, der Boden bekommt ein Loch (§ A6/B1)

Der Nachtrag „TREPPEN — man geht in den ersten Stock" (v1, 2026-08-25) hat zwei
Dinge ausdrücklich vertagt: die geführte Fahrt ENTLANG des Laufs und das Loch
in der Decke, durch die der Lauf stößt. Beide werden hier nachgeholt, dazu ein
Z-Fighting am Startviereck. **Freies WASD-Steigen bleibt vertagt** (eigener
Strang, braucht eine Server-Höhenleiter für Rampen).

#### Befund

- **Die Figur steigt IN der Treppe.** Die Fahrt setzte EIN Ziel — die Landung
  am Kopf bzw. am Fuß — und überließ die Höhe der generischen Blende der
  Lauf-Maschine. Auf dem Beispiel unten (Lauf 3,90 m, Etage 3,08 m) ist y nach
  einer halben Sekunde zu 86 % da, XZ erst zu 35 %: aufwärts schwebt die Figur
  gut anderthalb Meter über der Stufe, abwärts hängt sie darunter.
- **Das Startviereck flimmert.** `stair_pad` und `elevator_pad` hatten ihre
  OBERKANTE exakt auf dem Etagenboden — koplanar mit genau der Fläche, die sie
  markieren. Jedes andere Boden-Primitiv hält seit „Ein Boden" die
  `PROP_CLEARANCE`-Haarlinie von 0,01 m.
- **Kein Loch.** Eine Platte war ein Ring, und `extras` sind bewusst nicht
  etagengefiltert: die Treppe steht also in der gezeigten Etage und die
  gezeigte Platte deckelt sie.
- **Der Payload sagte nichts über den Lauf.** Nur Kästen. Wer Lauf, Steigung,
  Stufenzahl oder Grundfläche brauchte, hat sie nachgerechnet — die
  Admin-Plan-Vorschau tat genau das, mit einer zweiten Kopie der
  Server-Formel.

#### 1. Pad-Abstand: OBERKANTE = Boden + `PROP_CLEARANCE`

`stair_pad` (Fuß und Kopf) und `elevator_pad` liegen jetzt eine
`PROP_CLEARANCE` (0,01 m) über ihrem Etagenboden:

```
center_y = storey_floor_y(level, storey) + PROP_CLEARANCE − THICKNESS/2
```

Damit wandert das Aufzugs-Pad auf Etage 0 von −0,025 auf **−0,015**, das
Treppen-Fuß-Pad ebenso, das Kopf-Pad von 3,055 auf **3,065**. Kein Renderer
braucht dafür einen `polygonOffset`.

**Der Halte-Punkt ist damit die Pad-Oberkante, nichts mehr dazu.** Ein Client,
der aus einem Pad einen Stopp macht, hat bisher `Oberkante + 0,01` gerechnet,
weil die Oberkante der nackte Boden war; diese eigene Haarlinie **entfällt für
BEIDE Pad-Arten** (`elevator_pad` wie `stair_pad`) — sonst steht die Figur
2 cm über der Etage.

#### 2. `stairs[]` — der Lauf als Daten

Neuer Wurzelblock neben `extras`, EIN Eintrag je autoriertem Lauf, in der
Reihenfolge von `map3d.stairs`. Die `stair_step`/`stair_pad`-Kästen bleiben —
sie sind das MESH; dieser Block ist die GEOMETRIE, aus der sie gebaut sind.
Der Server rechnet einmal und speist beides (`scene_recipe._stair_flights`).

| Feld | Was |
|---|---|
| `id` | Index des Laufs in `map3d.stairs` — dieselbe Zahl wie `stair` an den Kästen |
| `from_level` / `to_level` | untere und obere Etage; `to_level` ist immer `from_level + 1` |
| `at` | `[x, z]` — der FUSSPUNKT, wie autoriert, ebenen-lokal wie die Extras |
| `dir_deg` | Aufstiegsrichtung ∈ {0, 90, 180, 270} |
| `run_m` | Grundriss-Länge des Laufs = `steps · tread_m` |
| `rise_m` | Steighöhe des GANZEN Laufs (der Etagenabstand). **Pro Stufe: `rise_m / steps`** |
| `steps` | Stufenzahl |
| `tread_m` / `width_m` | `STAIR_TREAD_M` 0,26 / `STAIR_WIDTH_M` 1,20, mitgeführt statt gespiegelt |
| `foot` / `head` | `[x, y, z]` — die beiden STAND-Punkte: Pad-Mitte in XZ, Pad-OBERKANTE als y |
| `footprint` | `[[x,z] × 4]` — das Rechteck `width_m × run_m` ab `at` entlang `dir` |

**Umlaufsinn: die beiden Rechtecke laufen GEGENLÄUFIG, das ist Absicht.**
`footprint` läuft GEGEN den Uhrzeigersinn in Kartensicht (x Ost, z Süd) — es
ist Punkt für Punkt die Outline, die die Admin-Plan-Vorschau bisher selbst
gerechnet hat, und sie ist ein SYMBOL. Der Loch-Ring in `plates[].holes`
läuft IM Uhrzeigersinn, dem Umlaufsinn jeder gespeicherten Outline. Wer ein
Loch braucht, nimmt also `plates[].holes` — `footprint` ist kein Ersatz dafür
(es fehlt ihm das Kopf-Pad, und sein Umlaufsinn ist der andere).

`foot`/`head` sind damit genau die Zahlen, die ein Client bisher aus den beiden
Pads zusammengesucht und um 0,01 angehoben hat — **dieses eigene +0,01 im
Client entfällt**, die Anhebung steckt jetzt in der Pad-Oberkante selbst.

**Die Fahrt läuft AUF dem Lauf.** Der Client führt die Figur nicht mehr auf ein
einzelnes Ziel zu, sondern liest die Höhe an ihrer aktuellen XZ aus dem Lauf:
Projektion auf die Achse (`at`, `dir_deg`), `t = clamp(along / run_m, 0, 1)`,
`y = foot.y + t · (head.y − foot.y)`. Das ist bewusst eine **Rampe**, keine
Stufenfunktion: die Figur läuft mit einem Lauf-Clip, Treppenstufen-Ruckeln ist
nicht gewünscht. Quer außerhalb der halben `width_m` gilt der Lauf nicht.

#### 3. `plates[].holes` — der Lauf stößt durch die Decke

Jede Platte trägt jetzt `holes`: eine Liste von Ringen, die aus ihr
AUSGESCHNITTEN sind. Das Feld ist immer da und meist `[]`.

Ein Lauf schneidet sein Loch in die Etage, auf der er ANKOMMT
(`from_level + 1`) — in die Etagenplatte dieser Etage UND in jede Raumplatte
darauf, deren Outline die MITTE des Lochs enthält. Das Loch ist die
Grundfläche VEREINIGT mit dem Kopf-Pad, als EIN achsparalleles Rechteck
entlang `dir`:

```
Länge  = run_m + STAIR_PAD_GAP_M + STAIR_PAD_M      (ab `at`)
Breite = max(STAIR_WIDTH_M, STAIR_PAD_M)
```

— damit fehlt der Boden auch noch dort, wo die Figur von der letzten Stufe auf
die Landung tritt. Die Ecken laufen im UHRZEIGERSINN in Kartensicht, wie jede
gespeicherte Outline.

**Jeder Ring ist auf die Kontur SEINER Platte geclippt** (Task 5, Befund der
Task-2-Review): ein Ring, der über die Outline hinausragt, wird von
`THREE.Shape` nicht auf die Überlappung reduziert, sondern lässt die Platte sich
selbst schneiden und ÜBERLAUFEN — gemessen an einer 8×6-Platte mit einem Ring
2 m über der Ostkante: Deckfläche 82 m² statt 46. Der Server schneidet deshalb
Ring gegen Outline (Sutherland–Hodgman, der Ring als konvexes Clip-Polygon, die
Outline als Subjekt; `scene_recipe.clip_ring_to_outline`), und was in `holes`
steht, liegt **immer innerhalb der `outline`**. Bleibt nichts übrig (< 3 Ecken
oder Fläche < 1e-6 m² — eine Outline, die den Ring nur BERÜHRT), trägt die
Platte kein Loch.

**Ringe sind KANONISCH geschrieben**, im Payload wie nach dem Clip: gerundet
wie jede Outline, im Uhrzeigersinn gewickelt und beginnend an der KLEINSTEN
Ecke (kleinstes x, dann kleinstes z). Das (`along`, `across`)-Gerüst eines
Laufs dreht sich mit `dir_deg`, und Sutherland–Hodgman gibt sein Ergebnis in
der Reihenfolge des SUBJEKTS zurück — ohne diese Regel stünde dasselbe
Rechteck je nach Richtung des Laufs und je nach Startpunkt der Plattenkontur
anders da. Mit ihr gilt: ein Ring, der ganz innen liegt, kommt als DASSELBE
Polygon zurück, Punkt für Punkt, in allen vier Richtungen.

Welche Läufe eine Platte HÖRT, entscheidet weiterhin die Mitte (Etagenplatte:
alle ihrer Etage; Raumplatte: nur die, deren Mitte in ihr liegt); WIE VIEL vom
Ring sie trägt, entscheidet der Clip. Ein Lauf, der in eine Wand stößt, bleibt
ein Autorenfehler — der Composer repariert die Treppe nicht, er hält nur die
Platte heil.

Kommt ein Lauf auf Etage 0 an (Kellerlauf), passiert nichts: dort gibt es seit
„Ein Boden" E5a gar keine Platte.

**Für beide Renderer heißt das zweierlei.** Wer die Platte trianguliert, hängt
die Ringe als `Shape.holes` an (`buildPlate`, gleiches `sy`-Vorzeichen wie der
Außenring). Wer BEGEHBARKEIT aus `outline` ableitet, muss sie ABZIEHEN:
`pointInPolygon(outline) && !holes.some(pointInPolygon)` — sonst läuft die
Figur über den offenen Schacht.

#### 4. Fahrstuhl: zwei Etagen fahren direkt

Kennt eine Location genau zwei Etagen, hat der Fahrstuhl genau EINE Option.
Der Picker klappt dafür nicht mehr auf — der Tastendruck fährt. Der HUD-Chip
sagt dann „Press F to go up" bzw. „…to go down" statt einer Auswahl. Reine
Client-Sache; am Payload ändert das nichts.

#### Handrechnung EG → OG (storey 3,00, `at` = (2, −2), `dir_deg` 90 → +X)

Aus v1 unverändert: `base` 0,00 · `target` 3,08 · `steps` 15 · `run` 3,90.

| Größe | Rechnung | Wert |
|---|---|---|
| `rise_m` | `target − base` | **3,08** (pro Stufe 3,08/15 = 0,205333…) |
| `foot` | `at − dir·(0,45 + 0,05)`, y = 0,00 + 0,01 | **[1,50 / 0,01 / −2]** |
| `head` | `at + dir·(3,90 + 0,50)`, y = 3,08 + 0,01 | **[6,40 / 3,09 / −2]** |
| `footprint` | Breite 1,20 ab `at`, Querachse (0, +1) | **[[2 / −1,4], [5,9 / −1,4], [5,9 / −2,6], [2 / −2,6]]** |
| Loch-Rechteck | Länge 3,90 + 0,05 + 0,90 = 4,85, Breite 1,20 | **[[2 / −2,6], [6,85 / −2,6], [6,85 / −1,4], [2 / −1,4]]** |
| Loch-Mitte | `at + dir·(4,85/2)` | (4,425 / −2) → Etage **1** |

Bei `dir_deg` 0 (Querachse (−1, 0)): `footprint` = [[1,4 / −2], [1,4 / 1,9],
[2,6 / 1,9], [2,6 / −2]], `foot` = [2 / 0,01 / −2,5], `head` = [2 / 3,09 / 2,4].
Kellerlauf (`from_level` −1): `rise_m` 2,92, `foot` y −2,91, `head` y 0,01.

`SCENE_RECIPE_VERSION` 8 → **9**: dieselben Daten liefern einen neuen
Wurzelblock, Löcher in den Platten und verschobene Pads — jede Szenensignatur
muss sich bewegen, sonst behält jeder Client seine alte Szene.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| `stairs[]` auf dem Vertragsbeispiel: id/Etagen/`at`/`dir`, `steps` 15, `run_m` 3,90, `rise_m` 3,08, `tread_m`/`width_m`, `foot` [1,5 / 0,01 / −2], `head` [6,4 / 3,09 / −2], `footprint`; dazu `dir_deg` 0 und der Kellerlauf | `scripts/smoke_scene_recipe.py` **[5t]** |
| `foot`/`head` = Pad-Mitte + halbe Pad-Dicke — Block und Kästen dürfen nicht auseinanderlaufen | ebenda **[5t]** |
| Pad-Abstand: Aufzugs-Pad −0,015, Treppen-Pads −0,015 / 3,065 / −2,935, ROTE PROBEN auf die alten +0,055 und −0,025 | ebenda **[5]/[5s]** |
| Plattenloch: Etagenplatte 1 und der Raum, in dem die Mitte liegt, tragen das Rechteck; ein Nachbarraum derselben Etage nicht; eine Platte ohne Lauf trägt `[]`; ROTE PROBE: ein Kellerlauf schneidet nirgends | ebenda **[2]/[2s]** |
| Zwei Läufe auf DIESELBE Etage: die Etagenplatte trägt beide Ringe in Autorenreihenfolge, der Raum nur den, dessen Mitte in ihm liegt | ebenda **[2s]** |
| Clipping: der Ring x 2…6,85 kommt an der ±5-Kontur UND im Raum „hall" (x 1…5) als x 2…5 an; ein Raum, in dessen Ecke er ragt, trägt nur die Überlappung; ein Ring, der ganz innen liegt, bleibt unverändert; ROTE PROBE: keine Platte trägt das rohe Rechteck | ebenda **[2s]** |
| Kanonische Ringe: ein ganz innen liegender Lauf bleibt unverändert — nach Osten (`dir` 90, Ring x −2…2,85) UND nach Norden (`dir` 0, Ring `[[1,4,−2],[2,6,−2],[2,6,2,85],[1,4,2,85]]` ab der kleinsten Ecke) | ebenda **[2s]** |
| `clip_ring_to_outline` von Hand: Identität (auch bei umgekehrt gewickelter Outline), Ost-Schnitt, Ecken-Schnitt, keine Überlappung → `[]`, blosse BERÜHRUNG → `[]`, Ergebnis im Uhrzeigersinn, Fläche 3,6 m² (beides am RÜCKGABEWERT gemessen) | ebenda **[2c]** |
| `SCENE_RECIPE_VERSION` == 12 (die Konstante gehört dem ganzen Payload: nach dem Marker-`diorama` dieser Runde haben sie die Platz-Typ-Umbenennung und die Kontakt-Höhe des `root_offset` vom 2026-09-08 weitergedreht) | ebenda **[7i]** |
| Begehbarkeit: Punkt IM Loch → keine Platte, Punkt daneben → Plattenoberkante | **noch nicht bewiesen — folgt mit Task 2** (`native/tests/Derivations/walk_math.md`) |
| `stairY`-Rampe: t=0 → `foot.y`, Mitte, t=1 → `head.y`, vor dem Fuß geklemmt, quer daneben `null` | **noch nicht bewiesen — folgt mit Task 3** (ebenda) |
| Fahrstuhl: `{levels:[0,1], current:0}` → einzige Option 1, `{[0,1], 1}` → 0, `{[0,1,2], 1}` → `null` | **noch nicht bewiesen — folgt mit Task 4** (ebenda) |

### TEXTUREN für Treppe und Fahrstuhl, die Treppe ist eine TREPPE (v13) (§ A6/B1)

#### Befund

Treppe und Fahrstuhl waren die einzigen Bauteile, die nur eine Farbe kannten
(`style.stair_color`, `style.elevator_*_color`), während jede Wand und jede
Platte ein `texture_kind` aus der Surface-Bibliothek trägt. Und ein Lauf war
ein KEIL: jede Stufe ein massiver Kasten vom unteren Boden bis zum Auftritt —
von unten und von der Seite ein Klotz, keine Treppe.

#### 1. Drahtform (Autorenformat)

```json
"stairs":        [ { "at": [2.0, -2.0], "from_level": 0, "dir_deg": 90,
                     "texture_kind": "wooden_floor" } ],
"elevator_kind": "dark_stone"
```

- `stairs[i].texture_kind?` — die Art JEDES Kastens dieses Laufs (Auftritte,
  Setzstufen, Wangen, beide Pads). Pro Lauf, keine Kaskade, kein globales
  Treppen-Kind: der Lauf ist wie ein Raum eine eigene Sache mit eigenem
  Streifen im Editor (`PlanStairStrip`).
- `elevator_kind?` — die Art der OPAKEN Fahrstuhlteile: Säulen, Dach, Pads,
  Kabine. Glas bleibt Glas, die Kabinen-Deckkraft bleibt (`PlanElevatorStrip`).
- Beide leer ⇒ exakt das bisherige Bild aus den `style`-Farben. Der Sanitizer
  (`world_ops`) nimmt beide als String ≤ 60 Zeichen mit.

#### 2. Payload — `texture_kind` und `rotation` an `extras[]`

- Jeder opake `extras`-Kasten darf `texture_kind` tragen; die Renderer kacheln
  ihn EXAKT wie eine Wand — Auflösung über die Wand-Kette (kein
  Boden-Fallback), Klon je Kasten, Kachelmaß in die UVs
  (`applyWorldScaleWallUVs`, geteiltes Paket, jetzt auch von `buildExtra`
  gerufen: `buildExtra(THREE, extra, material, tileM)`). Glas trägt nie eines.
- `rotation?: [rx, ry, rz]` in GRAD, Euler XYZ (threes Vorgabe-Reihenfolge)
  um die Kastenmitte; `size` ist die EIGENE Ausdehnung vor der Drehung. Heute
  nur an der Wange. Ein Renderer wendet sie wörtlich an (`mesh.rotation.set`
  in Radiant) — nichts wird zurückgerechnet.
- `stair_step` ist WEG. Ein Lauf ist je Stufe `stair_tread` + `stair_riser`,
  dazu zwei `stair_stringer` (`side` "left"|"right", bergauf gesehen) und
  wie bisher zwei `stair_pad`. Alle tragen `level` (untere Etage) und
  `stair` (Index). Wer Treppenteile filtert, prüft `kind.startsWith("stair_")`;
  ein Pad liegt auf EINER Etage, jedes andere Teil spannt von `level` nach
  `level + 1` (Admin-Solo-Ansicht).
- `SCENE_RECIPE_VERSION` 12 → **13**.

#### 3. Das Rezept je Stufe (Server-Konstanten, echte Meter)

| Konstante | Wert | Was |
|---|---|---|
| `STAIR_TREAD_THICKNESS` | 0,04 | Dicke des Auftritt-Bretts |
| `STAIR_RISER_THICKNESS` | 0,03 | Dicke der Setzstufe |
| `STAIR_STRINGER_DEPTH_M` | 0,16 | Höhe der Wange (quer zur Steigung) |
| `STAIR_STRINGER_THICKNESS` | 0,05 | Dicke der Wange |

`steps`, `rise`, `run`, `base`, `target` wie im Nachtrag 2026-08-25; `tt` =
Auftrittdicke, `inner` = `STAIR_WIDTH_M − 2·STAIR_STRINGER_THICKNESS` = 1,10
(die Breite ZWISCHEN den Wangen).

```
tread i : center = at + dir·(i+0,5)·TREAD ,  y = base + (i+1)·rise − tt/2
          size   = TREAD entlang, tt hoch, inner quer
riser i : center = at + dir·(i·TREAD + RISER/2) ,
          y = base + (i+1)·rise − tt − (rise − tt)/2
          size   = RISER entlang, (rise − tt) hoch, inner quer
```

Die Setzstufe endet unter dem eigenen Auftritt und beginnt auf dem Auftritt
darunter — keine Fläche liegt doppelt.

**Die Wange** ist ein Brett, dessen OBERKANTE die Linie durch die
hinteren-unteren Auftrittkanten ist — von `(0, base − tt)` nach
`(run, target − tt)` in (entlang, y). Damit berührt sie jede Stufe entlang
einer KANTE und teilt mit keiner eine Fläche (kein Z-Fighting), und sie
schließt an Fuß und Kopf bündig mit den Böden ab.

```
θ      = atan2(climb, run)          L = hypot(run, climb)
along  = run/2 + sin θ · DEPTH/2    y = base − tt + climb/2 − cos θ · DEPTH/2
across = ± (STAIR_WIDTH_M − THICKNESS)/2       ("left" = −, "right" = +)
size   = L entlang, DEPTH hoch, THICKNESS quer
rotation: dir ±x → [0, 0, ±θ] ; dir ±z → [∓θ, 0, 0]
```

Das Vorzeichen ist so gewählt, dass das FERNE Ende das hohe ist: eine Drehung
um z um +θ hebt das +x-Ende, eine Drehung um x um +θ SENKT das +z-Ende — also
`−θ` für einen Lauf nach +z. **Ein Kasten lässt sich nicht rechtwinklig
abschneiden:** das Fußende sinkt `cos θ · DEPTH` (≈ 0,13) unter den unteren
Boden über die ersten `sin θ · DEPTH` (≈ 0,10) Meter, das Kopfende reicht
ebenso weit unter den oberen Boden — INS Loch, das der Lauf dort ohnehin
schneidet. Auf Etage 0 verschluckt das Terrain das Fußende; auf einer
deklarierten Etage steckt es im Bodenaufbau (Raumplatte +0,10).

#### Handrechnung EG → OG (storey 3,00, `at` = (2, −2), `dir_deg` 90 → +X)

`steps` 15, `rise` 0,205333, `run` 3,90 wie gehabt; `tt` 0,04.

| Primitiv | `center` | `size` | sonst |
|---|---|---|---|
| `stair_tread` i = 0 | [2,13 / 0,185333 / −2] | [0,26 / 0,04 / 1,10] | level 0 |
| `stair_tread` i = 14 | [5,77 / 3,06 / −2] | [0,26 / 0,04 / 1,10] | Oberkante = 3,08 |
| `stair_riser` i = 0 | [2,015 / 0,082667 / −2] | [0,03 / 0,165333 / 1,10] | |
| `stair_riser` i = 14 | [5,655 / 2,957333 / −2] | [0,03 / 0,165333 / 1,10] | |
| `stair_stringer` | [3,999582 / 1,437218 / −2 ∓ 0,575] | [4,969547 / 0,16 / 0,05] | rotation [0, 0, 38,2997] |

Wange: θ = atan2(3,08; 3,90) = 38,2997°, sin θ = 0,6197748, cos θ = 0,7847797,
L = 4,969547; along = 1,95 + 0,0495820 = 1,9995820; y = −0,04 + 1,54 −
0,0627824 = 1,4372176. Gegenprobe im Client (drei wendet die Euler an): die
lokale Ecke (−L/2, +DEPTH/2, 0) landet auf **(2,00 / −0,04)**, die Ecke
(+L/2, +DEPTH/2, 0) auf **(5,90 / 3,04)** — genau die Oberkanten-Linie.
`dir_deg` 0: `size` x ↔ z, Wangen bei x = 2 ± 0,575, rotation
[−38,2997, 0, 0]; 180 → [+38,2997, 0, 0]; 270 → [0, 0, −38,2997].
Keller → EG: θ = atan2(2,92; 3,90) = 36,8229°, L = 4,872002, Wangen-Mitte
y = −2,96 + 1,46 − 0,0640394 = −1,5640394.

#### Editor

`PlanStairStrip` und `PlanElevatorStrip` tragen je ein `SurfaceKindSelect`
„Texture" aus derselben Bibliotheksliste wie der Etagen-Reiter; leer heißt
„Stair colour" bzw. „Elevator colours".

#### Die Beweise (§ B5a)

| Zahl | Wo |
|---|---|
| 15 Auftritte, 15 Setzstufen, 2 Wangen, 2 Pads; ROTE PROBE „kein `stair_step` mehr"; jede Zahl der Handrechnung oben; Vorzeichen der Neigung für alle vier Richtungen; Keller-Wange | `scripts/smoke_scene_recipe.py` **[5s]** |
| `texture_kind` auf allen 34 Kästen eines Laufs, auf keinem Fahrstuhlteil; ROTE PROBE ohne Kind; `elevator_kind` auf 7 opaken Teilen, auf keiner Scheibe | ebenda **[5s]**, **[5]** |
| `code_version` 13 | ebenda **[7i]** |
| Euler in Radiant, die zwei Oberkanten-Ecken der Wange (±x UND ±z), UV-Maximum je Fläche eines gekachelten Auftritts, `tileM` 0 lässt 0..1 | `packages/scene-render/scripts/smoke_extra_box.mjs` |

## C3. Props, Varianten und Modelle

### Prop authoring: revision-bound actions and stable variant identities

`GET /world/props/{id}` returns `prop.revision` and `prop.actions`.
`GET /world/props/{id}/variants` returns `revision` and variant rows with
persisted UUID `uid` and body markers. Copying a variant mints a fresh UID
and copies its markers and exclusions; deleting/recreating a slot never reuses its UID.
Numeric asset-route indices and file stems remain asset addresses, not action
or draft identities.

`POST /world/props/{id}/bulk` requires the revision the draft was opened with:

```json
{
  "base_revision": "<revision from the read>",
  "general": {"name": "Bench"},
  "actions": [],
  "variants": {"<variant uid>": {"description": "A bench", "markers": []}}
}
```

Each half is optional except `base_revision`. Actions have one canonical write
path (`actions`, not `general.actions`). The response includes `revision`,
`prop` and `variants`. Missing revision or invalid author data returns 422 with
`detail.issues` (`path`, `code`, `message`, `severity`); stale revision returns
409. Rejected requests perform no partial writes. Preserve a conflicted local
draft; do not silently rebase it onto a fresh revision.

Action definitions include stable IDs, name/description, enabled, ability
(`pose`, `combined`, `sleep`, `pair`), pose key, participants, presence policy,
presence interruption, named finite-duration phases, typed AND requirements
and effects. Stat requirements use existing stat IDs, `lt/le/eq/ge/gt` and
finite values; condition requirements use existing condition IDs and boolean
`present`. Effects support stat deltas, mood text, condition add/remove, actor/
partner/both targets and start/success/active timing. Solo actions cannot target
a partner; only combined actions have named phases. Open pose/pair actions
have no completion rewards; sleep permits a once-only success effect on the real
awake-to-asleep transition, but no custom active regeneration rate.

Author documents and sidecars contain no `action_bindings`. The one server
function `prop_actions.derive_bindings(document, variant)` matches every action
to every body marker with the entry pose's catalog group and sufficient capacity.
Sleep uses `lie`; combined actions use only the first phase pose; pairs require
the pose's catalog `places` slots — two, or ONE for a pose that shares a place
(one on the other's lap). A marker's optional `exclude_actions: [action_id]` opts it
out. Unknown excluded IDs are errors. Enabled actions with no matching marker
on any active variant produce the warning "No matching place on any variant".
Changes to actions, markers or exclusions change the author revision.

**Package actions** (2026-10-31, plan-pack-prop-actions.md): a loaded package
may contribute actions through `app.core.prop_action_sources`. They exist at
RUNTIME only — `prop_actions.effective_document(document)` adds every admitted
definition (`match` on category/tags, not in the document's `exclude_actions`)
behind the prop's own actions and names its package in `action_sources`. Every
runtime reader goes through it: `places._GeometryQuery.prop_document`, the
composed bindings, offers, requests and their revalidation. The sidecar, the
editor's save base and every export stay raw. Hence two revisions on the prop
record: `revision` (raw document — the author save base and a placement's stored
provenance) and `action_revision` (the runtime document — what bindings, the
scene's `definition_revision`, offers and requests carry). Without package
actions both are equal. The scene fingerprint, the places cache and the offers
key carry `prop_action_sources.signature()`, so a changed package setting needs
no restart; a running action whose runtime revision is gone ends with
`stale_definition`. Ids of package actions carry the reserved prefix `pack-`.
The prop editor never drafts them: `POST /world/props/{id}/validate` answers
`pack_actions` (every admitted one with `name`, `package`, `package_label`,
`excluded`, read-only) and derives `derived_bindings` on the runtime document;
the author switches one off for this prop through the batch save's
`general.exclude_actions` (deduplicated, `[]` removes the key) or for one place
through the marker's `exclude_actions`.
Proof: `scripts/smoke_prop_action_pack.py`, `scripts/smoke_prop_action_editor.mjs`.

The validate endpoint returns `derived_bindings` keyed by variant UUID, alongside
`issues`, `valid` and `access_previews`. The editor renders these server results
for its current draft; it never maintains another matching rule. Composed runtime
bindings retain action ID, variant UID, marker ID, definition revision, supported,
validation and reason. Invalid support chains and incompatible dependencies block
these derived bindings with their existing reasons.

**A pair sharing one place** (2026-10-31): a pair pose with `places` 1 binds to
any marker of its group, a single seat included. Both partners hold ONE slot —
the one nearest the place centre (`interaction_engine.shared_slot`), one claim —
and each enters at its clip role point instead of the slot position: the place
centre plus the role's `anchor_xz_m` turned by `pair_yaw`
(`interaction_engine.role_point`, roles `a`..`e`), the same point both renderers draw the
pair half at (`pairPoints`). The planner passes it as `point` with the pinned
slot (`plan_approach`, the run's plan); automatic access is
measured back from it; every revalidation recomputes it
(`prop_action_engine._entry_point`). The editor's access preview
(`prop_action_access.preview_access`) lists only that slot, with each role's
access measured from its role point (access role `actor` = clip half A,
`partner` = B). A pose with `places` 2 keeps one slot per
role within 5 cm of its role point. Proof: `smoke_prop_action_runs.py`
`test_a_one_place_pair_shares_one_seat`.

A variant body marker may carry an optional `access` override with `actor` and,
for markers with at least two slots, `partner` points. Each point is `{x,z,yaw}`:
finite oriented local metres relative to footprint centre, floor height, and
compass yaw in degrees. There is no binding-level access point. Author validation
is the read-only `app.core.prop_actions.validate_document(prop)` contract.

Access is automatic for each chosen marker slot and physical role, using the
pose's entry transition root travel and the actual figure height. It shares the
room-marker bridge offset/scale rule: subtract the rotated entry travel from
the chosen body slot and keep the heading required to finish at marker facing.
The sidecar's `geometry.root_motion.turn_deg` measures pelvis heading from
RightUpLeg to LeftUpLeg projected onto XZ: `atan2(L.x,L.z) - pi/2`.
It uses three.js yaw (forward `(sin f, cos f)`), degrees normalised to
`(-180,180]`. Samples with horizontal/length below 0.5 retain the previous
valid heading; leading invalid samples use the first valid heading. The
turn is the accumulated wrapped difference, normalised at the end.
Only a `foot_lock` clip's turn is used (`clip_turn_deg`): both clients take the
turn out of the hips and onto the root only for `foot_lock` clips; a `keep`
clip keeps its turn inside the pose. Every other mode, missing and non-finite
values resolve to zero. `stand_yaw_deg` is null when no heading is stored.

Entry start yaw is `facing - turn`, normalised to `(-180,180]`
(`bridge_start_yaw`); travel is rotated by that start yaw, using
`x' = tx*cos f + tz*sin f`, `z' = -tx*sin f + tz*cos f`.
Both clients set yaw to `access.yaw` and add the clip turn during playback.
Exit travel is rotated by seat facing; end yaw is `facing + turn`
(`bridge_stand_yaw`). Stand-up and prop release persist this yaw in radians
with the stand point (`pos_yaw`), including turns with no travel.
An authored marker role override replaces that point verbatim. Entry still
checks its endpoint against the body slot within 5 cm, and unwalkable points
refuse with `access_not_walkable`.

`app.core.prop_action_migration.normalize_import(document)` is the one-way
pack ingress: it returns a deep-copied canonical document and raises structured
authoring issues for missing state/stat/marker/action dependencies before any
destructive prop replacement. Both standalone prop and bundled-location packs
use it. Canonical exports retain their original sidecar bytes, IDs, marker exclusions and
state references; collections and marketplace dispatch reuse those same paths.
Prop pack preflight canonicalizes guarded relative destination paths before
indexing or validating them. Duplicate canonical destinations—including repeated
raw ZIP names and `sidecar.json`/`./sidecar.json` aliases—are rejected before
standalone replacement or bundled-location insertion. A single accepted alias
is installed at its canonical destination, using exactly the validated document.
Bundled directory IDs and placement references use the same normalized prop ID;
distinct raw directory spellings that collapse onto one ID are rejected rather
than merged. Incompatibility flags therefore survive case/space normalization
and also block actions on dependent supported placements.
Marker IDs must already have the store's canonical lowercase alphanumeric
shape (1–16 characters) and be unique within their variant. Ingress rejects
noncanonical or colliding IDs before replacement; it never lets the store
rewrite a marker ID behind an author or runtime reference.
An existing local prop is never replaced by a bundled dependency. Incompatible
full author revisions (including changed marker geometry) are returned as `action_dependency_issues`, mirrored
in the existing import `warnings` UI channel, and the affected placement carries
`action_dependency_invalid: true`; its composed bindings are blocked.
Imported actions without matching places appear in the existing `warnings` channel;
this does not reject an otherwise valid document.

With the server stopped, run
`./.venv/bin/python scripts/migrate_prop_actions.py --storage /path/to/world`
for a dry report, then append `--apply` to rewrite sidecars. Existing binding
access points are dropped: the old format cannot reliably distinguish authored
points from generated points. Explicit marker `access` overrides are retained.
All old `action_bindings` are removed. An explicitly `supported: false` binding
becomes an exclusion on every otherwise matching marker of that variant only
when its action ID is not the deterministic legacy UUID5
(`NAMESPACE_URL`, `anima:prop-action:{prop_id}:{pose_key}`). Generated legacy IDs,
bindings without matching markers and other old bindings are dropped silently.
Legacy documents without an `actions` key still receive at most one action per
marker group from that group's default solo pose. Explicit `actions: []` remains
decorative.

`migrate_actions(dry_run=True)` inventories raw sidecars without the UID-writing
getter. Its report contains `props` (prop ID, changed flag, variant/action/offer
counts, repair count, proposed document), `changed`, structured `issues`,
`runtime_activated: false` and per-prop `route_checked: false`. Explicit
`dry_run=False` persists valid documents under the existing per-prop author lock;
repeating it writes nothing. Startup calls `prepare_runtime()` after location
preparation and before runtime jobs. It captures raw old binding decisions as
migration input before prerequisite store reads can project them away. These
captured lists are passed only to normalization, never runtime composition.
It first runs stable marker/placement-ID
migration, then prop fields-to-variants, then place-group renaming, and only then
inventories/applies actions and registers their journey owner. Unreadable/invalid
post-prerequisite data refuses startup; repairable legacy IDs are not rejected
before their existing migration can run.
This only writes the current world's prop store, never Shared source assets.
Intermediate commits must not deploy before the full client cutover.

Dry inventory uses an isolated read-only catalog snapshot, not
`db.get_connection()`: missing `world.db` means no world overrides, while
unreadable existing databases/rows are `catalog_snapshot_unavailable` issues,
never a fallback to shared data. Existing DB and WAL files are copied once into
a private `TemporaryDirectory` (0700), source device/inode/size/mtime/ctime
tokens are compared before/after copying, and the copy is queried with SQLite
`mode=ro` using only SELECTs. A concurrent change aborts visibly without retry.
The private copy and any SQLite SHM files are removed on success and failure.
This costs O(DB + WAL size) I/O for an explicit dry inventory (including the
startup pre-activation report), not for imports or ordinary author/offer reads.

`validate_document(prop, *, catalogs=None)` and
`normalize_import(document, *, catalogs=None)` accept the same optional
snapshot: `stats` and `conditions` are existing catalog reference sets;
`poses` and `groups` are normalized by the existing pose-catalog loaders with
explicit world rows. The default still uses the live catalogs. The optional
`known_groups` argument of the existing marker/field-move helpers only prevents
a logging-only catalog lookup from creating a world DB during legacy dry
normalization. No global DB replacement, mutable context override, second
pose/state model or persistent compatibility reader is installed.

Only legacy documents **without** `actions` derive at most one solo action
per marker group present, shared across variants with deterministic per-prop/group
IDs. The group's configured representative/default pose supplies that action;
a group without a default produces none. Explicit `actions: []`
means decorative; creation writes that empty list. Autofurnish creates disabled,
unsupported `suggested` actions only when its solver explicitly supplies a
marker. `local_valid` requires at least one existing bound marker with the
action pose group and enough slots (at least two for pairs); it does not depend
on access and never proves room accessibility or a route. The executor independently checks the
current room, supporters, obstacles, transitions and participants.

Composed prop places retain `placement_id`, `prop_id`, `variant_uid`, `marker_id`
and `action_bindings` with `definition_revision` and room/location provenance.
Their optional marker-level `access` points carry the composed floor `y`;
`floor_y` also supplies the floor height for automatically resolved access,
independently of the body anchor `y_world` and supporting furniture height.
The integer placement `variant` still indexes the **published** mesh list; it
is not the persistent variant UUID or a store index. Stored UUID/revision
provenance survives layout/building/ground sanitization; stale identity and
invalid support chains block bindings rather than retargeting them. A locally
valid binding is not blocked merely because a shared approach point would lie
inside a supporting table: the actual override or automatic point is checked
against current walkability at runtime. Scatter copies never acquire place markers or action targets.
Invalid parent provenance blocks descendants even when the parent has no
actions and the child's approach lies outside its footprint. Layout sanitation
retains `support_reason` (`unknown`, `self`, `cycle`, `depth`) when it removes
an unusable `on`; this diagnostic survives append/import/resave and blocks
actions on the flattened drawing fallback. Explicit dependency repair must
also clear/update that diagnostic; losing `on` during sanitation is not an
intentional floor mount. Scene payload version 20 invalidates older projections.

Body anchors include the entire `on` support transform and object trim/sink.
Role access XZ/yaw composes through placement and room/location rotations, but
access Y uses the room-floor datum (including storey/plate), never supporting
furniture height. Like existing scene `y_world`, storey-zero scene access Y is
terrain-relative; the concrete-world consumer samples the room ground, not the
supporting table. Real execution uses the exact indoor route below, without
teleportation or another-furniture fallback.

### Indoor prop approaches (Core contract)

`prop_action_paths.plan_approach(actor, target, role)` is read-only. Target
requires `location_id`, `room_id`, `placement_id`, `variant_uid`, `action_id`,
`definition_revision`; optional raw `marker_id` and integer `slot` pin the
executor's reservation. Role is `actor` or `partner`. Result contains
`status` (`ok`/`blocked`), `reason`, world-XZ `waypoints`, floor `access`
(`x,z,y,yaw`) and a distinct `entry_anchor` (`place_id`, raw marker/placement/
prop/variant identity, `slot`, `x,z,y,yaw,root_offset`). No slot is claimed and
no action is started. Revisions, actual actor room, selected stable variant,
support provenance and role access are resolved from fresh composed places.
Blocked results have no waypoints/access/anchor, never a straight-line fallback.

The indoor visibility graph reuses `room_stand.room_geometry`: concave room
outline, turned furniture footprints grown by `BODY_R_M`, and opening keep-clear
zones. Wall clearance is `WALL_CLEAR_M`; rounded corner candidates retain 2 cm
slack. Every segment is tested analytically, not by sampling. The shortest
admissible graph route wins deterministically. Same-room requests never cross
an outline edge, even at a door, or detour through another room/the world.
Door-zone corners enter the graph only as useful obstacle geometry. This is not
a new internal-wall schema or cross-room navigation. Floor/access Y retains the
existing scene datum; support height belongs only to the body anchor.

A furniture approach is NOT a journey (plan E3). `prop_action_engine._start`
takes the plan's polyline (`plan_approach`, pinned to the selected marker/slot),
checks once that each member still stands where the plan starts
(`actor_moved`), is in the target room, walks no journey and holds no
interaction, then frees its seat in ONE profile write (`place` None, pose
empty) after recording the departure (`departure_seat`: seat, pose, exit
seconds) in the plan, and publishes the run's order (§ A11b). Departure from a
held seat is the order's `exit` step, not raster relocation. The server writes
no intermediate positions: an NPC member is written exactly onto its floor
access at its own estimated arrival, a player-controlled member when it
reports its arrival (`POST /play/order/arrived`, within `ARRIVE_TOL_M` of the
access); the entry and the activation follow the order's `flip_motion_s`.
Arrival is exactly at floor access, not at the body anchor or a new stand point.

Owned journeys (`execution_kind`/`execution_ref`) remain only for party trip
intents: `party_intent` dispatch dynamically uses the existing party
single-providers (`journey_execution_context`, `journey_arrival_validate`),
without replacing them. A persisted `execution_ref` without a kind is
normalized once to `party_intent`; ordinary journeys remain ownerless. Any
other or unavailable owner is visibly cancelled (`unknown_execution_owner`:
`last_journey_result`, state event, log); a journey left over from the furniture
approaches of before E3 is cancelled at boot (`motion_orders.boot`).
`cancel_journey` accepts exact `journey_id`, `execution_kind` and
`execution_ref` selectors; all supplied selectors must match.

### Durable prop executions

`app.core.prop_action_engine.request(actor, target, action_id, revision,
partner='', request_id='', consent='ask')`, `respond(actor, execution_id, accept)`,
`cancel(actor, execution_id)` and `advance(now: GameTime)` are real Core
operations. A target has exactly `location_id`, `room_id`, `placement_id`,
`variant_uid`; the separate action/revision arguments pin the complete author
snapshot. Results are `{execution_id,status,reason}` plus `effects` when
receipts exist; each targeted numeric result contains its actual clamped
`delta`, never the requested amount. Refusals have an empty execution ID and
`status: refused`. Same actor/request ID with identical parameters returns its
original execution; changed parameters return `request_id_conflict`.
One request per actor is admitted at a time: a request with another request ID
while the actor's previous one is still being admitted (validated, planned,
started) is refused at once with `request_in_progress` (HTTP 409 with that
`detail.reason`; the NPC tool adapter returns the same refusal). It is not
queued; the client retries once the first request has answered. Cancel and
respond do not wait for it.
HTTP and installed tool adapters are described below; clients consume these
same execution IDs instead of interpreting a successful request as seating.

World schema 10 stores `prop_action_runs`, `prop_action_claims` and
`prop_action_effect_receipts`. Runs retain the complete accepted definition
(including every effect), exact target, participants, phase, game-time
progress and terminal reason. Person and exact location/room/placement/
variant/marker/slot claim keys are unique. `prop_action_store.transaction()`
provides a dedicated SQLite connection under `BEGIN IMMEDIATE`; guards are
rechecked and all person/slot claims acquired together. No profile writer or
owner callback runs in that transaction. Existing place allocation sees these
reservations through occupancy; acquisition respects the existing
location-place-before-profile lock order. Consent questions have no claims,
bind the exact execution/invitee and expire after 300 online game seconds.
The accept path accrues that clock and checks expiry under its acquisition
guard before taking any person/slot claim, even if the periodic tick is late.

Runs use reentrant per-execution locks. Every member must arrive at its own
exact floor access (§ A11b: an NPC at its own estimated arrival, a
player-controlled member through its arrival report); the approach deadline is
the order's `deadline_motion_s`. Every terminal path releases only its own
claims; durable pending cleanup is replayable without reopening the terminal
state.
`character.release_prop_action_state(name, execution_id)` compares ownership
under location-place/profile write authority and a final SQL identity guard.
Removal of its own place/pose, canonical awake flag bookkeeping and the
derived stand position share one transaction. No later unconditional pose,
position or wake setter can erase a replacement execution. Owned pair end
defers both this cleanup and its exact-execution interruption until **all**
caller-held keyed/world locks have exited.
Cleanup captures `(pos_x,pos_z,pos_session,pos_seq)` **before** calculating
the standing point. Inside its SQL write transaction it compares all four
columns again before writing any position/origin. A newer canonical/raw manual
position report wins even when it leaves the old solo place intact, including
a same-XZ report with a new origin. Old owned pose/place cleanup still completes.
If the old marker no longer resolves while its furniture remains, the current
position is still the standing-search origin; only a measured exit offset
requires the marker. The existing room-floor free-point selection then releases
the body outside the preserved furniture footprint without inventing an entry
or relocating it to another action target.

Entry requires a discovered real transition asset plus duration and measured,
height-scaled root travel matching access to the selected anchor within 5 cm.
Its segment is checked against the room, doors and unrelated furniture; only
the actual entered placement can be exempted. Missing/mismatched/blocked
representation yields `missing_entry_transition`, `entry_transition_mismatch`
or `entry_transition_blocked`, not an invented clip or a position fallback.
During entry the persisted figure stays at floor access. No profile field
carries the entry: the run's order (§ A11b, revised to `status entering` with
its `flip_motion_s`) tells every client what plays. Only after this
entry interval does Core bind the exact slot and authoritative body position;
neither client derives semantic success from a clip ending.

`interaction_engine.start_interaction_at(actor,partner,pose_key,
execution_id=...,plans=...,commit_profiles=...)` is the bounded exact-target
pair seam. It revalidates durable consent, claims and exact access, sharing
the existing clip/role/geometry machinery. Its required commit callback writes
both owned profiles/positions, active phase, start effects and receipts together.
General Together never automatically selects a prop marker: free pair
capabilities meet at the midpoint; furniture-required capabilities need an
explicit prop action. Both ordinary end and prop cancellation correlate the
actual shared interaction ID/execution reference. An undertaking completes only
from its own exact real end (`ended`/`avatar`), not a generic pose change.
Actual pair removal persists `last_interaction_result` on both participants
with interaction/invitation IDs, partner, pose, start/end stamps and exact
reason. Shared undertakings can recover a lost end-hook delivery from those
matching real receipts; interrupted (`pose`, position, sleep, etc.) ends cancel,
never complete the undertaking or stop a later replacement pair.
`interaction_engine.plan_interaction_at(actor,partner,pose_key,place)` shares
the existing gender-aware clip-role and marker geometry primitives. Before
claims/approaches it resolves and persists `data.clip_roles` (`a`/`b`→person)
and `data.access_roles` (semantic actor/partner→physical access role). Marker
access `actor` represents clip A and `partner` clip B; the corresponding exact
slots come from the clip's measured anchor geometry, not participant order.
Semantic `run.actor`/`run.partner` remain initiator/invitee for effects and
consent. A changed role allocation invalidates the pending consent rather than
silently switching roles. Journeys use the resolved physical access role;
exact-target pair entry verifies the persisted allocation again.

Combined actions advance their named phases (coffee `prepare` then `drink`)
only while valid and active; only the final phase produces semantic success.
Open poses/pairs have normal explicit end and no completion bonus. Bed sleep
uses the canonical awake-to-asleep flag/lifecycle with the already owned lying
slot, never another-bed search or off-map sleep. The sleeping execution keeps
that exact bed through restart until real wake, which completes ownership.
The pre-flag window is durably `active/sleep_pending`: recovery revalidates
ownership and performs the real canonical awake→asleep transition if the flag
is still false, or records the already committed real transition if true.
It cannot remain an awake generic active sleep execution indefinitely.
Pose/manual position/room/location/journey/deletion/pooling/sleep mutations
interrupt before their own profile locks; an outer caller-held lock defers the
callback until all keyed/world locks have exited. Optional presence policy is
also checked on actual room/location/roster mutations, so a transient third
arrival is not hidden between ticks. Internal terminal cleanup is context-scoped
so it cannot recursively cancel another invitation or an unrelated new way.

Offline policy: a process identity and the last game and motion stamps
(`last_game`, `last_motion`) are persisted. The
first tick in a new process credits zero offline duration and preserves only
previously persisted active progress. The downtime of the absolute motion
seconds of a run and its order (arrival, flip, deadline) is shifted out once at
boot (`motion_orders.boot`, § A11b). Freeze pauses the game clock and the
motion clock. The approach deadline and the entry clip count MOTION (real)
seconds, phases, gauges and the invitation GAME seconds.
Clock stamps and newly accrued active progress are committed together.
Existing sleep regeneration remains owned by the sleep mechanic; this executor
invents no bed rate.

**Transactional effects:** `effect_application.apply_effects_to_profile(
profile,effects,now)` is a pure, input-preserving transformation returning
`{profile,changes,results}`. It reuses `status_effects`, `current_feeling` and
`active_conditions`; enabled condition definitions and actual template/actor
stats are resolved by adapters, never invented. Existing condition boosts and
strictly-beyond-duration expiry remain derived, not copied into base values.
Actions support explicit `refresh`/`ignore`; item/activity fields translate into
the same pure logic, but items retain their historical `ignore` and minimum
one-hour/default-two-hour condition policy.

`apply_execution_effects(execution_id,phase,now)` cannot invent a lifecycle
signal. The internal adapter also accepts the caller's dedicated connection,
locked profiles and run snapshot. Lock order is execution → location-place
(where entry requires it) → sorted participant profiles → SQLite write. Bounded
character state/profile writes, receipts `(execution_id,effect_id,phase)`, phase,
elapsed progress and terminal claim release share that connection/commit.
No separately committing profile save runs inside it. History/sync notifications
run only after commit and outside caller-held keyed/world locks.

`start` is after real measured entry; combined success is after final drink;
sleep success observes the actual canonical flag, including recovery before
and after its flag write. Open pose/pair has no success reward. Active numeric
amounts are per game minute; receipts persist processed active seconds, signed
fractional carry and actual cumulative delta per semantic target. Cancellation
settles the last online partial interval; combined time is capped at its actual
remaining phases. Restart/offline/freeze earns no extra time. Capped overflow
(including fractional credit pointing past a cap) is spent, never banked.
Rate settlement uses exact rational fractional credit from decimal authored
rates and elapsed game seconds, making equivalent tick partitions identical.
Credit is bounded before integer conversion, so accepted huge finite positive
or negative rates saturate real 0..100 stats without overflow or stuck claims.
Declared numeric targets are excluded using the evaluation-time snapshot at
both prompt and reply parsing, plus the live profile write guard. Activity-rate
cache keys include actual execution ownership/excluded-stat context; entry/end
reanchor that accounting interval and invalidate cached rates/fractions. A late
reply cannot restore its excluded stat after terminal commit. Unrelated keys
in that response and canonical sleep regeneration retain their ownership.

The installed `interact` package consumes `prop_action.invited` only after
request locks/transaction exit. Normal and temporary NPCs explicitly decide via
`pair_invite` or an on-demand respond turn; no answer remains awaiting consent,
never automatic yes. The executable `InteractWith` reply takes
`{execution_id,answer:"yes"|"no"}` and verifies the actual invitee. A generic
same-pose counter-call or another placement cannot consent to this question.
The run pins action/revision/variant/placement/participants and semantic versus
physical roles; acceptance revalidates them. HTTP, `state_for`, room offers and
effective prompts use the contracts below; final client bindings consume them.
The explicit-consent policy above is only for semantic prop actions. General
temporary Together keeps its previous immediate acceptance and incurs no new
decision-model call or waiting response turn.

Controller verification: `scripts/smoke_prop_action_runs.py` reuses the Task3
real DB/profile/published-variant/scene/way fixture, copies complete shipped
catalogs into private storage for authoring, and forbids external processing.
`--scenario-dir NEW_DIRECTORY` runs separate actual Core processes, stops after
the durable arrival write (position on the access, then the name in `arrived`)
before the entry begins, stops again mid-prepare,
then recovers receipts/progress, checks terminal restart and removed-variant
claim release. Its `execution.json` contains actual stored states, not mock
arrival echoes. These fixtures do not claim playable FBX/3D-client verification.
The scenario also stops before a pending canonical sleep transition and after
atomic wake/bed removal, then restarts to recover sleep and prove old cleanup
preserves a new independent sleep generation. Private fixtures include the
complete public terrain catalog, including `grass`, as well as pose/templates.

`scripts/smoke_prop_action_effects.py` adds real effectful combined execution,
profile/receipt/run rollback, bounded rates, conditions/items, sleep recovery,
explicit executable NPC replies, semantic/physical roles, concurrent replay and
replacement ownership coverage. `--scenario-dir NEW_DIRECTORY` runs four
actual private Core processes: enter/prepare, fail a real SQL receipt write and
roll back, finish drink and stop after effect/receipt/run commit before cleanup,
then restart cleanup/replay without a second reward. `effects.json` retains
actual DB-derived values, profiles, receipts and run snapshots. Fixture FBX
bytes remain test assets, not a claim of playable client media.





### Authorized semantic action APIs and effective prompts

`prop_actions.offers(actor)` returns the actual room's actions that have a place on
their placement (a binding on one of its composed markers — an action without one is
no offer, 2026-10-31), including blocked ones. Each row includes `action_id`, `definition_revision`, exact `target`
(`location_id,room_id,placement_id,variant_uid`), `placement_id`, `variant_uid`,
`distance_m` (metres from the actor to the piece's nearest place, one decimal; `null`
without an actor position — the player panel lists an action once and lets the player
pick among the pieces offering it, nearest first), `label`, `description`, `enabled`, `reason`, `required_partner`, `available_targets`
(per-partner `{partner,enabled,reason}`), `ability` (`pose`/`combined`/`pair`/`sleep`/…), `participants`
(the head count, actor included) and declared `effects`. For the client that starts walking before the
server answers (plan E3, spec 5e) each row also carries only values the preflight already computed
(`prop_actions._entry_fields`): `entry_pose_key` (the pose the entry bridge plays into — a combined action's
first phase; the client resolves the clip with its `PoseTransitions`), `entry_mode` (`bridge`/`direct` of the
actor's successful plan, `""` without one), `pair_yaw_deg` (a pair: `places.pair_yaw` of the planned place in
degrees, else `null`) and `role_point` (`{x, z}`, a pair sharing ONE place: the actor's clip role point =
its entry anchor, else `null`). Both are in the WORLD frame of `places.room_places` — the location's local plan
turned by its `yaw_deg` and moved to `(pos_x, pos_z)`, i.e. the frame of slots and `facing` there (a compass
yaw: 0 = south +z, 90 = east +x) — never tile-local like the scene payload's `markers[].access`. Without a
marker `access` override the client computes the automatic access itself — the body slot minus the entry
travel turned by the facing and scaled by `bridge_scale` (`AnimaNative.Orders.AccessAuto`, vector
`shared/test-vectors/access_auto.json`); it assumes an entry clip WITHOUT a turn (`bridge_start_point` with
`turn` 0) — an entry bridge that turns the figure is open until the client consumes the clip's turn (plan E3,
task 5). A scene marker's `access` (tile-local x/z, floor y, compass yaw) is parsed per role into world metres
(`PlaceEntry.Access`: through the tile frame, plus the slots' terrain lift, yaw plus the frame's yaw, moved with
the slots by the re-lift). A GROUP action (`participants` 3..5, G4 of
plan-gruppen-animationen.md) is offered once per piece with `required_partner` true, no
`available_targets` and `candidates` — the people in the room the player may pick (awake persons, minus
those a package rules out for a "policy" action; busy ones stay pickable). `participants` is the MOST
people a group takes (2026-11-08): the player picks 2 up to `participants - 1` of them (a group runs with
3 people up to its clip's role count, `GROUP_MIN_PEOPLE`; the roles nobody takes stay empty, § A8a).
`enabled` only says whether there are at least two candidates (else `partners_missing`); one exact choice is judged by
`POST /play/prop-actions/check`. Group actions are never offered to an LLM (`_requestable`, the named
`PropAction` request answers `no_such_offer`): only the player starts a group. Checks cover every
present person, awake/exact partners, effective requirements, exclusive claims,
current revision/variant/bindings/capability, real collision route and measured
entry asset. They do not reserve, start, wake, change profiles or queue media.
`missing_entry_transition` means an author must install/select a real solo
walking-to-pose asset/rule; a paired-only kind or pair metadata cannot be used as
an individual bridge. There is no fake/default intro. Default installed rules may
therefore leave furniture actions visibly blocked.

Player routes require the authenticated user's current authorized avatar:

- `GET /play/prop-actions` returns offers; body/query actor cannot select a figure.
- `POST /play/prop-actions/check`: `{target,action_id,revision,members}` → `{enabled,reason}` — the
  read-only preflight of one exact choice (a group's picked people); no claim, no run.
- `POST /play/prop-actions/request`: `{target,action_id,revision,members?,request_id?,consent?}`.
  `members` (2026-11-03, replaces `partner`): the invitees in invitation order —
  distinct names other than the actor — exactly one for a pair, 2 up to
  `participants - 1` for a group action (2026-11-08: a group may be smaller
  than its clip, the roles nobody takes stay empty, § A8a), none for a solo
  action; anything else is `invalid_partner`. `consent` (default `ask`): `ask` waits until EVERY invitee
  has said yes (the run starts with the last "yes"; one "no" ends it as
  `consent_declined`, the row's `declined_by` names who), `react` — pairs only,
  else `invalid_consent` — starts at once and the partner reacts and may push it
  away; every pair action offers both, the requester chooses. Clip roles follow
  the clip's `role_gender` (a group: each gendered person takes the first free
  role of their gender in invitation order, the rest fill the first free roles,
  the roles left over stay empty; no fitting role is `roles_unfit`); every member claims its person and a slot. A request naming the run the actor
  already takes part in (same action, piece and pair) answers that run with
  `already: true` instead of refusing it as `participant_claimed`; an open
  invitation asked again is answered the same way.
  Switching: a run of the actor's own, and for a pair the partner's run that
  involves nobody else (sitting alone, or the pair action the two share), is
  ended by the new request instead of blocking it — their seats count as free
  in offers and planning. `ask` ends nothing before the partner's "yes" (a "no"
  keeps them running); `react` and solo requests end them at once. When every
  participant is already active on the very piece, the new run begins in place:
  no walk, no entry clip — the answer is `active`, and the seat or pair
  arrives with the next worldmap row. An open invitation survives
  a position, pose or journey change of either person; the "yes" checks and
  plans everything anew.
  Extra payload fields are rejected; nonces are scoped to actor and exact input.
  The declared player skill gate checks current skill-block rules and configured
  cost shortfalls for a truly new execution. Only its creator charges the accepted,
  nonfailed request once. Exact actor/fingerprint nonce replay returns the prior
  result without rechecking depleted funds/new rules or charging again; changed
  payload under the nonce refuses without a charge. A weak-lifetime per-nonce
  deferred guard serializes HTTP admission/charging, and Core creation metadata
  comes from the actual SQLite insert/transactional duplicate check, not status
  inference. Paying for an invitation never supplies consent; respond/cancel
  endpoints do not charge.
- `POST /play/prop-actions/respond`: `{execution_id,accept:bool}`, exact invitee only.
- `POST /play/prop-actions/cancel`: `{execution_id}`, either real participant only.
- `GET /play/prop-actions/state`: `{incoming,outgoing,current,recent_results}`.
  Rows carry no motion. A participant released from a place stands up through
  the `cancel` order of the run's end (§ A11b: exit step at the seat, then the
  stand point and yaw), read from its worldmap row or `GET /play/orders`; a
  participant kept seated gets no `cancel` order.

  Rows contain `execution_id,action_id,definition_revision,label,target,actor,
  members,viewer,roles,status,phase,phase_label,reason,can_respond,can_cancel,own_role,
  consent,consents,declined_by,reaction,can_resist`. `members` are the invitees
  (invitation order), `viewer` whose view the row is; `own_role` is `actor` for the
  initiator and `partner` for every invitee. `roles` are the physical roles by
  name: `clip` `{a..e: name}`, `access` `{name: actor|partner}` (clip role A
  enters at the `actor` access, every other role at `partner`). `consent` is
  `ask`/`react` (empty for a solo run); `consents` `{name: pending|yes}` while the
  run waits — `can_respond` is true for an invitee still `pending`. Incoming is only for
  the exact recipient; outgoing is only the initiator's; current is participant
  only. Own terminal rows/effect results disappear after 30 **system** minutes.
  `phase` remains the machine ID (which may be a UUID); `phase_label` comes
  from the immutable admitted combined-action definition, or is empty outside
  an authored phase. Clients display that label, never an inferred fixed
  `prepare`/`drink` vocabulary or raw UUID.
  No foreign consent or overland destination is projected. Core equivalent:
  `prop_action_engine.state_for(actor)`. Sync invalidation targets only those
  participants' `self`/`scene` topics, not a public invitation payload.

**Own run — the order (plan E3).** The answers of `request` and `respond`
carry `order` (§ A11b) when the caller takes part in the run: the run's whole
motion order, which the caller's client plays at once on its own clock — the
same order every participant reads from its row and `GET /play/orders`. The
answers carry no `motion` field (removed in E3 task 8, without alias). A run
that ends early (`cancelled`/`failed` in `/state`) hands the figure back to the
player at its rendered point. Only the own run's end does that: a refused or
failed `request`/`respond` (409 included), a declined invitation and the
cancel of another execution (a withdrawn invitation) say nothing about the
own run — the server keeps the current action on a refusal and ends it only
when a new request replaced it — so the client re-reads `/state` and releases
the figure only if that run is terminal there. Observers see the same run
through the order on the figure's row.

The `cancel` answer is the plain result. Whoever the end really stood up
(and whoever was still on the way) gets ONE `cancel` order with a new id
(§ A11b, decision 19): its `exit` step plays the exit clip of the pose it left,
`actors[i].stand` is where the server put the figure.

Prop-action entry bridges use the pose transition table described above:
`walking -> @seat` covers every target pose whose catalog `group` is `seat`,
including pair poses; `@stand`, `@ground`, and `@lie` work the same way.
The normal `walking -> pose` lookup (including existing wildcard precedence)
runs first; the group lookup happens only when it finds no rule. Both access
preview and runtime use `_entry_capability`, with the existing solo-clip,
metadata and positive finite duration guards. Group targets are valid only
from `walking`; on the `from` side a group is valid only towards `*` — the
exit clip a seat or lie pose without its own exit rule gets up with.
When that clip sets a seated actor down inside the keepout of the furniture it
is leaving (sofa + coffee table), the approach walks on from the clip's end to
the point a plain stand-up picks there (`room_stand.pick_stand`) — waypoints
seat, clip end, stand-up point, … with `step_out` = the stand-up point —
instead of refusing with `start_not_walkable`; only that furniture may hold
the clip's end (`prop_action_paths.seat_escape_ok`, also on revalidation).

**Only for a figure that can play it** (2026-10-30): a solo action (`pose`,
`sleep`, every phase of `combined`) whose pose names a clip kind that the
actor's figure has no clip of — along its set chain (explicit → derived
female/male/animal), then the neutral set, the lookup its client plays from —
is not in `offers` at all (players and the NPC prompt alike), and `check` /
`request` answer `pose_not_for_actor`. A pose without a clip kind passes.
Pair actions keep `missing_pair_animation`.

**The room hears it** (2026-10-30): every run tells its room through one
storyteller line (`source "prop_action"`, in the actor's language, in the
run's room, after all locks; `prop_action_engine._narrate`). The line follows
the catalog `group` of the held pose and names the prop's localized `name`:
taking the place (`sits down on` / `lies down on` / `settles down by` /
`steps up to`, a sleep action `lies down … to sleep`), leaving it (`gets up
from`, `stand`: `steps away from`, waking: `wakes up and gets up from`), an
approach that failed (`does not get to … after all`), an invitation
(`suggests {pose}`), a decline and an unanswered invitation. A pair run starts
and stops through `interaction_engine` and says nothing of its own there; a
seat switch (`keep_seated`) and a run the player called off on the way say
nothing. The chat shows these lines, so a compact action panel needs no
explanatory text of its own.

All author routes below explicitly require admin. `POST /world/props/{id}/validate`
takes `{document}` and returns issues plus `placement:"not_checked"`. Valid
documents also return `access_previews`: action ID → variant UID → marker ID →
slot index string → role → `{x,z,yaw,source:"auto"|"override"}`. The server
computes every bound slot for the 1.70 m reference figure; invalid documents
return an empty preview map. Missing entry transitions omit automatic role
points rather than inventing access; runtime reports `missing_entry_transition`.
The admin workspace submits its **entire unsaved canonical document**: top-level
`actions`, every `model_variants` entry including its stable `uid`, body markers,
marker exclusions and scalar `width_m/depth_m/height_m`. HTTP variant projections
with nested `dims` and UUID-keyed bulk patches are not author documents.
`GET /world/props/{id}/check-targets?location_id=…` supplies only actual saved,
marker-backed placements of this prop and the current room census:
`{revision,rooms:[{id,name,placements:[{target}],persons:[{name,sleeping}]}]}`.
It uses the same read-only scene composition and includes sleeping bystanders;
it creates neither placements nor test people.
`POST /world/props/{id}/check-placement` takes request fields plus an explicit
`actor` and checks the saved exact placement/revision without executing.
The admin remains read-only: `validate` and `check-placement` provide checks,
and `check-placement` includes successful Core plans for inspection. Ordinary
player offers do not expose these diagnostics. Live execution uses only the
player endpoints and their session-avatar authorization.
Refusals are HTTP 409 (or 403 for unauthorized recipient/participant); malformed
input is 422. Checks are read-only even on uncached real scene composition.
`compose_scene(...,read_only=True)`, `scene_inputs(...,read_only=True)`,
`compose_recipe(...,read_only=True)` and published prop/model read-only getters
preserve actual hulls, openings, surfaces and furniture dimensions while skipping
lazy bbox persistence, LOD and visual door/window build queues.

The actions inspector initially shows Name, Description, Enabled, Pose, Persons,
presence and collapsed Effects with a plain summary of the effect rows. Two
persons derives pair ability; solo lie poses offer "Really fall asleep". Coffee
remains a preset whose phases appear under Advanced alongside requirements,
presence interruption and independent copy/remove tools. "Applies to" counts
come from the server's derived bindings for the selected variant. The Overview
status reports "N actions · M places"; Places has no manual binding section.

The actions inspector and places inspector use the same workspace field draft,
global Save/Discard, selected action ID, variant UUID and mounted model viewer.
Actions copied from another prop receive fresh action/phase/requirement/effect
IDs; matching geometry is derived for the destination prop. Coffee exposes exactly preparation and
drinking phases with game-time durations; awake poses/pairs have no completion
reward, and genuine sleep has no additional active regeneration. Effects and
requirements select existing stat/condition references; unknown references stay
visible and repairable rather than disappearing. Mood suggestions use the
existing catalog, while the backend mood remains free text.

On HTTP LAN origins, authoring IDs use cryptographic `getRandomValues` when
`randomUUID` is unavailable. Bindings are derived on the server for each draft;
opening a prop or discarding edits does not create a new draft. There are no
manual binding validity or suggestion adoption controls. Variant selection is one nonwrapping button row, and the active
workspace area survives prop changes without carrying over another prop's draft.
Preparation independently selects an available `making-coffee` presentation,
then `cooking`; drinking selects an available `drinking` presentation. Missing
phase capabilities stay empty repair errors, never unrelated fallback poses.
The isolated viewer explicitly selects an actual configured phase; it does not
read the unused top-level pose for combined actions.

The marker card exposes “Access override” per physical role, numeric x/z/yaw,
“Set on floor” and “Use automatic access”. Access coordinates are oriented
local ground metres relative to the footprint centre, not normalized body-marker
coordinates. The selected action shows all bound marker-slot access rings,
labelled automatic or override, from the server preview map. Viewer access picking
uses the ground plane and allows points outside the model box. Overlays describe
body/access positions and headings, not a claimed room route. Historical model
previews and concurrent surface/water/light/marker tools cannot edit access
points. Removing a marker simply removes that marker and its exclusions;
no binding repair dialog is needed. The marker card shows derived action names
and keeps exclusions and access overrides in a collapsed Advanced section.
Metre conversion delegates to the renderer's canonical `placeTransform`
measurement: 90-degree-snapped fix for scale, exact fix for orientation.
Raw body-marker metre readbacks, access rendering/inverse picking, slot spacing
and reference figures use that same scale, including non-right-angle fixes.

The enabled `set_pose` package also loads the real `prop_action` capability/tool
`PropAction`. An LLM calls it by NAMES — `{furniture,action,partner?}`, stop of the
own runs `{stop:true}`; the server takes the nearest usable piece of that name from
the current offers (`prop_actions.execute`, refusals `no_such_offer` with the
available lines, `partner_required`, the offer's own reason, `nothing_to_stop`).
The exact form `{operation:"request",action_id,revision,target,partner?,request_id?}` /
`{operation:"cancel",execution_id}` stays for the player API and clients.
Actor is bound by the real tool wrapper.
Existing characters without a `prop_action` override receive its runtime default
when the package/global skill is enabled. Explicit per-character disable and
generic skill-block/cost rules still take precedence. `always_load` is not used
as a substitute for runtime activation. Structured refused/failed tool results
remain JSON and are recognized by the shared failure classifier, so refusal
cannot pay a success-only tool cost.
NPC structured action answers use `{prop_action:<same named payload>}` and execute
through that installed skill/Core instead of applying a new narrative pose.
The mandatory NPC renderer context includes `<npc_action_response_contract>` with
the top-level `prop_action` envelope.
This consumer-specific contract is enforced even when a World override replaces
the entire Shared NPC template; a bare tool request is not an NPC answer.
Consent is `InteractWith {partner,answer:"yes"|"no"}` naming who asked (the exact
`{execution_id,answer}` form still works); the open question reaches the invitee's
tool decision through `tool_decision.open_questions`, its roleplay call gets prose.
General temporary Together's legacy acceptance is unchanged.

Effective Shared/World `chat_moment`, both thought templates and `npc_action`
render `prop_actions_block`: one line per furniture name with the action names
requestable NOW (a pair action with its enabled partners), the own runs in words and
the named `PropAction` usage — no ids, revisions, targets, distances or effects (a
room with a package's pair poses once grew an id-carrying block past 200 KB,
`scripts/smoke_prop_action_prompt_block.py`), even when the legacy activity-marker
switch is off. If an override drops mandatory context,
the renderer preserves its custom text, logs a repair warning and appends the
real runtime block. Missing actor context raises instead of silently omitting it. A `chat_moment` rendered for
a chat LLM that calls no tool (`rp_first` roleplay reply, `prop_actions_executable`
false) and the roleplay call of an rp_first thought carry the same lines without
the usage line (`prop_actions.narrative_block`) — its tool decision makes the
action from the prose.
Raw SetActivity never allocates a prop or bypasses action rules; room-owned
markers/free body poses remain. Implicit chat marker/context adoption does not
interrupt an explicitly owned semantic action. Explicit tools, movement and stop
retain their normal interruption authority.

A visible same-room observer sees a foreign furniture approach and entry
through the figure's row `order` (§ A11b): the movement fields only — no
target, execution, partner or consent identity. The row fields
`local_approach` and `prop_action_entry` were removed in E3 task 8 (no alias);
clients play the order and adopt Core's committed `place` after its flip.

The browser host uses HUD bridge **v3** as a clean cutover.
Old browser protocol versions are rejected; no browser furniture-pose alias remains.
Besides `pickPropAction` (its sixth argument `members` carries the people picked for a group
action — then `partner` is unset; a host requests with `members`, else `[partner]`), v3 carries `closePlaceMenu`,
`pickRoomPose`, `respondPropAction(executionId,accept)` and
`cancelPropAction(executionId)`. The bidirectional `prop-actions-changed`
notification invalidates own action state and order after a mutation attempt
(success or refusal) without echoing across the iframe boundary. Own incoming/outgoing/
current/recent state remains session-private; visible NPC motion is not consent.

Before a shared panel sends semantic HTTP, the HUD sends
`{v:3,kind:"prop-action-prepare",request_id,target?}`. For an own request,
`target` is the exact offered prop target, used only to turn the avatar
toward the selected prop before HTTP (restored on refusal). The world host pauses manual
position publishing, drains its already-sent position write, then acknowledges
`{v:3,kind:"prop-action-prepared",request_id,error?}`. HTTP waits for the exact
acknowledgement; preparation errors/timeouts do not execute it. Finally
`prop-actions-changed` carries the same optional correlation ID, even on refusal,
so the host can refresh before releasing that barrier. Ordinary lifecycle
invalidation carries no ID and must not release a different pending mutation.
For B1, the same notification also carries the optional mutation `result`
(the complete answer, including the caller's `order`) and `source:"request"|"respond"|"cancel"`.
The world host consumes that answer immediately, before refreshing state;
a detached HUD must not discard the order. Status-only invalidations
remain possible without a result. This uses the existing bridge version.
This transport correlation is neither a Core execution identity nor a server
request nonce. Disconnection clears pending HUD waits; preparation has a
10-second deadline and does not retry. A stale manual position write therefore
cannot overtake the newly admitted action through the browser's shared panels.

Shared hand-derived motion vectors are in
`shared/test-vectors/prop_action_motion.json`: two room bends, segment paces,
delayed starts, trimmed polylines, freeze, measured entry phase and fitted hips-Y
support-height cases (including nonzero marker root offsets). Runtime
client acceptance is separate from these mathematical/protocol regressions;
see the Task9 handoff for actual browser scenario requirements.

The native client implements prop-action parity (Task 57 / E7-T12): the same
semantic routes, exact placement/variant offers, HUD bridge v3 preparation and
invalidation, authoritative approach paths and measured entry playback. Native
acceptance uses the shared motion vectors and the six offline prop-action
scenarios in `native/fixtures/propactions/` (`--check=propactions`); unavailable
measured clip/support readiness is reported explicitly.

Controller commands (private fixtures only):
`./.venv/bin/python scripts/smoke_prop_action_api.py` and
`./.venv/bin/python scripts/smoke_auth_gate.py`.
Non-unittest loopback HTTP/rendered-prompt/actual streaming tool/effect scenario:
`./.venv/bin/python scripts/smoke_prop_action_api.py --api-scenario-dir /tmp/prop-api-unused`.
Use a never-existing destination. It retains `api-prompt-scenario.json` with real
HTTP state/nonce observations, effective rendered prompts, captured external
model text passed through the actual parser/skill/streaming/postprocessing, and
the completed real 50→65 value/receipt. Fixture media is not playable-client proof.

### Ein Prop, mehrere Modell-Varianten (§ B2)

Ein Prop trägt seit E2.3 nicht mehr ein Mesh, sondern eine **geordnete Liste
aktiver Modell-Varianten** — mehrere Meshes DESSELBEN Gegenstands. Ein
gestreuter Wald ist damit vier Kiefernsorten statt zwanzig Mal derselben
Kiefer. Obergrenze ist `image_generation.prop_variant_max` (Vorgabe 4).

**Payload (`models[]`, Rolle `prop`).** Zwei neue Felder, und sie stehen NUR
an einem Prop mit mehr als einer Variante:

| Feld | Bedeutung |
|---|---|
| `model_variants` | Eine Stufen-Karte (`{tier → url}`) je AKTIVER Variante MIT Mesh, in der Reihenfolge des Props. Jede Karte ist gebaut wie `variants` seit je (§ B1), plus `?variant=<i>` an der URL. |
| `variant` | Index in `model_variants` für DIESE Platzierung. Fehlt = 0. |

Zwei Indizes, die man nicht verwechseln darf: `variant` ist die **Position in
`model_variants`**, das `?variant=<i>` in der URL die **Ablage-Nummer der
Variante im Prop**. Schaltet der Admin Variante 1 ab, stehen im Payload noch
die Varianten 0 und 2 — Position 1 trägt dann `?variant=2`. Ein Renderer
rechnet mit Positionen und schickt URLs unverändert weiter; er leitet nie eine
URL aus einer Position ab.

`variants` bleibt, was es war: die Stufen-Karte der **primären** Variante,
also **`variants == model_variants[0]`**. Das ist kein Kompatibilitäts-Alias,
sondern der definierte Primär-Varianten-Vertrag — ein Konsument, der von
Varianten nichts weiß, rendert weiter genau das, was er vorher gerendert hat,
and the primary variant omits `variant` in its URL
(`…/model?tier=low&v=<source-sha16>`; content-version rule above).
Die primäre Variante ist die **erste AKTIVE** der Liste — nicht
zwangsläufig die zuerst erzeugte.

**Nachtrag 2026-08-20 (E2c) — JAHRESZEITEN.** Eine Variante darf die
Jahreszeiten nennen, die sie zeigt (`seasons` auf dem Prop-Sidecar, Namen aus
`game_seasons` der Welt, unabhängig von Groß-/Kleinschreibung gematcht).
**Wirksam aktiv = manuell aktiv UND (kein Tag ODER aktuelle Spiel-Jahreszeit
dabei)**; „aktiv" heißt ab hier überall dieses Wirksam-Aktiv
(`props._effective_indices` — EIN Tor, das Streuung, Platzierungen und
Welt-Props gemeinsam lesen). **Der Payload ändert seine FORM nicht:** es
kommen keine Felder dazu, es stehen nur andere Einträge in `model_variants`,
und die primäre Variante ist die erste wirksam aktive — die query-lose URL
folgt ihr mit (`/assets/props/<id>/model` liefert dieselbe Datei wie
`model_variants[0]`). Zwei Randregeln: ist KEINE Variante in der Saison, gilt
wieder der manuelle Satz (eine Platzierung wird nie zum Loch), und eine Welt
ohne Jahreszeiten ignoriert die Tags vollständig. Renderer bleiben dumm — sie
sehen nur eine andere Liste. Was sie sehen MÜSSEN, ist der Wechsel: die
Szenen-`signature` (§ B1) nimmt die aktuelle Jahreszeit als Token auf, und
`terrain_sig`/`world_props_sig` hashen ohnehin den angereicherten Block.

**Nachtrag 2026-08-24 — MASSE JE VARIANTE.** Eine Variante ist eine ganze
Fassung des Gegenstands, und Fassungen sind nicht gleich groß: der Setzling
neben der ausgewachsenen Kiefer, die niedrige neben der hohen Mauer. Eine
Variante darf deshalb `width_m` / `depth_m` / `height_m` selbst führen —
jeweils als **Überschreibung** des Prop-Wertes und nach demselben Gesetz wie
`seasons`: gespeichert wird nur, was etwas aussagt, ein fehlender Schlüssel
heißt „so groß wie das Prop". Geklemmt wird wie beim Prop-Feld (`(0, 100]`
Meter); Müll, 0 und negative Werte verlieren den Schlüssel.

Die **Auflösungsregel steht an EINER Stelle** (`props.variant_dims`): *die
eigene Zahl der Variante, sonst die des Props*. Der Prop-Datensatz behält seine
PROP-Maße — das ist, was das Admin-Formular bearbeitet und worüber die
Mesh-Proportionen verteilt werden —, und alles, was weiß, WELCHE Variante es
zeichnet, löst über diese eine Funktion auf: die Platzierung im Raum/Hof (auch
jede Streu-Kopie, über ihren aufgelösten `variant`-Index), das Welt-Prop
(`max_m`), die Boden-Box der Streu-Aussparung (§ A9b) und die Stapel-Regel
(„Teekanne auf den Tisch") für Ziel UND Unterlage. Wer keine Variante in der
Hand hält, bekommt die PRIMÄRE — wie bei jedem anderen unqualifizierten Zugriff
hier. Das betrifft genau einen Leser: die gemalte Terrain-Streu (§ A9,
`prop_height_m`), deren Instanzen erst im Client gesampelt werden und dort ihre
Variante ziehen; sie trägt die Höhe der primären Variante, so wie sie deren URL
trägt.

**Am Payload ändert sich keine Form.** Es sind dieselben Felder mit denselben
Bedeutungen, sie tragen nur die Zahlen der Variante statt die des Props —
Renderer bleiben dumm.

**Wer die Variante wählt: der Server. Wer sie ausführt: der Renderer.**
Der Index steht fertig in der Spec; kein Renderer würfelt und keiner rechnet
ihn nach. Für Streu-Kopien einer Platzierung (`scatter_count`/`scatter_seed`,
§ A4) lautet die EINE Formel

```
variant = (scatter_seed + Instanz-Index) mod Anzahl aktiver Varianten
```

(`app/core/props.py scatter_variant_index`, angewandt in
`app/core/room_recipe.py`, aufgelöst in `app/core/scene_recipe.py
_prop_models`). Beide Eingaben sind gespeicherte Zahlen, also steht derselbe
Baum nach jedem Neuladen wieder an derselben Stelle mit demselben Mesh — und
in Admin-Vorschau wie 3D-Client mit demselben. Eine einzeln gesetzte
Platzierung trägt ihren Index selbst (Editor-Bedienung folgt; heute 0).

Handrechnung zur Nachprüfung (§ B5a): 3 aktive Varianten, `scatter_seed = 7`,
Instanzen 0…5 → `(7+0…5) mod 3` = **1, 2, 0, 1, 2, 0**.

**Auflösung im Renderer.** Genau eine Routine, geteilt:
`pickModelVariant(spec, tier)` aus `@anima/scene-render` — erst die Karte mit
Index `variant` aus `model_variants`, dann die Stufe daraus mit dem
unveränderten `pickVariant`. Ohne `model_variants` ist das Zeichen für
Zeichen das alte `pickVariant(spec.variants, tier)`. Der Index wird MODULO
gerechnet, nicht geklemmt: die Variantenzahl bewegt sich, wenn der Admin ein
Mesh ergänzt oder löscht, und eine Platzierung darf davon nicht verschwinden.

**Ausliefern.** `GET /assets/props/{id}/model?variant=<i>&tier=<t>`.
Ohne `variant` die primäre Variante. Ein Index, für den das Prop keine
Variante hat, ist 404 — nie stillschweigend ein anderes Mesh.

**Nachtrag 2026-08-20: der GEMALTE Gelände-Scatter mischt jetzt auch.**
Er war als einziger ausgenommen, weil seine Instanzen client-seitig in einem
Kamera-Fenster entstehen — es gibt keine Server-Zeile je Kopie, an die ein
Index gehängt werden könnte. Die Zelle liefert ihn: der Seed **ist** stabil
(`scatterCellSeed(area, row, cx, cz)`, eine reine Funktion aus Fläche, Zeile
und Zellindex), und die laufende Nummer des KANDIDATEN in dieser Zelle
ebenfalls. Also gilt dieselbe Formel mit gehashtem Seed —

```
variant = ( FNV-1a(Zellen-Seed) + Kandidaten-Nummer ) mod Anzahl aktiver Varianten
```

— gerechnet im Sampler selbst (`@anima/scene-render` → `scatterVariantIndex`,
und `scatterSeedHash` ist genau der Zustand, aus dem `seededRandom` seinen
Strom startet). Der Server liefert am Streu-Eintrag die LISTE
(`model_variants`, § A9), der Client teilt die Punkte einer Zelle in einen
Eimer je Variante und baut **eine `InstancedMesh` je (Zeile, Variante)**
(`ground.ts buildScatter`). Der Kandidat und nicht der Überlebende wird
gezählt, damit eine Ablehnung wie überall in diesem Modul nur SUBTRAHIERT:
sonst wechselt jeder Baum hinter einem neu gesetzten Gebäude die Art. Bei
einer Variante ist alles Zeichen für Zeichen wie vorher — kein Payload-Feld,
kein zweites Mesh, `variant` steht nicht einmal an der Instanz.

Handrechnung zur Nachprüfung (§ B5a): `FNV-1a('A') = 3 289 118 412`, das ist
durch 3 teilbar, also gehen die Kandidaten 0…5 einer Zelle mit diesem Seed bei
3 Varianten als **0, 1, 2, 0, 1, 2** los; wird Kandidat 2 von einer
darübergemalten Fläche verworfen, bleiben **0, 1, 0, 1** — nicht 0, 1, 2, 0.
Vollständige Ableitung inklusive der Hash-Arithmetik in
`native/tests/Derivations/scatter_math.md` Abschnitt (N).

#### Das Quellbild gehört der Variante

Eine Variante ist nicht nur ein Mesh, sondern eine ganze **Fassung des
Gegenstands** — und dazu gehört das Produktfoto, aus dem sie gemesht wurde.
Das Bild folgt deshalb demselben Gesetz wie die Meshes, über **denselben
gespeicherten Stamm-Suffix**:

| Variante | Mesh-Stamm | Quellbild |
|---|---|---|
| 0 (historisch) | `model` | `source.png` |
| weitere | `model-v<n>` | `source-v<n>.png` |

Der Name folgt dem **Stamm**, nicht der Listenposition — eine gelöschte
Variante in der Mitte benennt das Bild ihrer Nachbarin so wenig um wie deren
Meshes. Und wie bei den Meshes IST diese Benennung der Migrationsweg: ein
bestehendes Prop behält sein `source.png` unangetastet.

Damit ist alles am Bild variantenweise: **Erzeugen** (`image_only` rendert
genau die Variante, die der Admin offen hat), **Hochladen**, **Neu-Meshen**
(liest das Bild SEINER Variante), **Ausliefern** und **Löschen** — eine
gelöschte Variante nimmt ihr Bild mit, und ein wieder freigegebener Stamm
startet ohne Bild. Auch die Herkunft (Backend, Prompt, Negativ, Zeitpunkt)
liegt bei der Variante: der Basis-Stamm behält die Felder des Master-Records
(`backend_image` / `prompt` / `negative` / `source_generated_at`), jede
weitere Variante trägt sie unter `image` an ihrem Varianten-Eintrag.

Befund-Anlass: es gab EIN `source.png` je Prop. Jede weitere Erzeugung
überschrieb es, also verlor jede ältere Variante ihr Bild — und ein
Neu-Meshen dieser Variante machte ein Mesh aus dem **falschen** Bild.

**Ausliefern.** `GET /assets/props/{id}/source?variant=<i>`, mit `<i>` als
**Ablage-Nummer** wie bei `/model`. Ohne `variant` die primäre Variante, also
byte-genau die Datei, die diese URL immer schon geliefert hat — das ist kein
Alias, sondern derselbe Primär-Varianten-Vertrag wie beim Mesh. Ein Index,
für den das Prop keine Variante hat, ist 404.

**Hochladen.** `POST /world/props/{id}/variants/{i}/source` (Multipart,
`file`) — seit 2026-09-21 der einzige Weg; die unqualifizierte Kurzform für
die primäre Variante ist gelöscht. Das Bild wird als PNG mit höchstens 1024 px abgelegt, **Alpha
bleibt erhalten** — ein freigestelltes Bild ist außerhalb des
Objekts transparent, und ein plattgerechnetes Bild gäbe dem Mesher einen
Hintergrund zurück, den er gerade loswerden sollte.

Nachprüfbar in `scripts/smoke_prop_variants.py` (§ B5a, Abschnitte 10–14):
Handrechnung der Namen aus den Stämmen, ein Lauf in Variante 1 lässt
`source.png` byte-identisch, das Neu-Meshen bekommt `source-v2.png` gereicht.

### Maß, Motiv, Einsinken und Marker gehören der VARIANTE — die Nutzlast bleibt Zeichen für Zeichen gleich (§ B2/§ A9/§ A9a)

**Für die Renderer ändert sich nichts.** Dieser Nachtrag steht hier, weil die
Sätze weiter oben („`ground_offset_m` je Prop", „die Maße des Props") die
Quelle falsch benennen, nicht weil ein Feld gewandert wäre.

Ein Prop trug bis heute EIN Maß, EIN Bildmotiv, EIN `ground_offset_m` und EINE
Markerliste; eine Modellvariante durfte die ersten beiden überschreiben. Eine
Variante ist aber eine ganze VERSION des Objekts — der Setzling neben der
gewachsenen Kiefer, der zerbrochene Stuhl neben dem heilen —, und genau diese
vier Angaben unterscheiden sich je Version. Sie liegen deshalb seit heute auf
dem Varianteneintrag und nirgendwo sonst (`app/core/props.py`, Feldtabelle im
Modulkopf); der Master-Datensatz hat die Schlüssel verloren, ohne Fallback-Leser.

| Payload-Feld | vorher gelesen aus | jetzt gelesen aus | Form |
|---|---|---|---|
| `max_m` / `placeholder_dims` / `dims` | Prop, Variante überschreibt | die gezeichnete VARIANTE (`props.variant_dims`) | unverändert |
| `ground_offset_m` (Szene, Welt-Props, Streu) | Prop | die gezeichnete VARIANTE (`props.variant_ground_offset`) | unverändert, Abwesenheit = 0.0 |
| `prop_markers[]` | Prop | die gezeichnete VARIANTE (`props.variant_markers`) | unverändert |
| `prop_height_m` der Streu | Prop | PRIMÄRvariante (die Instanzen werden clientseitig gesampelt) | unverändert |

Wo kein Variantenkontext existiert — die schlanke Prop-Bibliothek
`GET /assets/props`, die Zeile der Bibliotheksliste, der schematische Grundriss —
antwortet die **PRIMÄRvariante**, also dieselbe wie bei jeder anderen
unqualifizierten Frage (`/model` ohne Parameter, `variants` als Element 0 von
`model_variants`).

Der interne Rezept-Zwischenschritt `variant_tiers` trägt die Angaben jetzt pro
Eintrag mit: `{variant, tiers, dims, ground_offset_m?, markers?}` — `markers`
nur auf dem VOLLEN Datensatz, die schlanke Client-Bibliothek bekommt weiterhin
nur `marker_count`. Das ist die eine Liste, in der eine Platzierung ihre
POSITION auflöst, damit eine Zeile nie die Größe der einen und das Einsinken
einer anderen Version bekommt.

**Einmal-Migration** beim Start (`app/core/prop_field_migration.py`, `world_kv`-
gesichert): jedes Prop reicht seine Werte an jede Variante durch, die keinen
eigenen hat; ein selbst gesetzter Variantenwert bleibt stehen; danach fallen die
Schlüssel vom Master-Datensatz. Content-Pakete aus der Zeit davor werden beim
Import durch dieselbe Transformation geschickt.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Maß je Variante: Sanitizer, Auflösung, `max_m`, Stapelregel, ROTE PROBE „`height_m` auf dem Master-Datensatz wird ignoriert" | `scripts/smoke_prop_variants.py` **[18]** |
| Motiv je Variante: Kopie-beim-Anlegen, Rückfall auf den PROP-NAMEN, Aufrufstelle des Renderns, 400 auf den Prop-Route-Feldern | ebenda **[19]** |
| Einsinken + Marker je Variante, die Stapelregel in beide Richtungen (0,75 / 1,05 statt 0,9 / 0,9) und die Migration auf einem handgebauten Vor-Umzug-Sidecar | ebenda **[20]** |
| Zeile eines Welt-Props liest das Einsinken der Variante, die sie zeichnet (−0.4 statt −0.2) | `scripts/smoke_world_props.py` **[3]** |
| Streu-Eintrag: Sanitizer über die echte Schreibroute, ROTE PROBE auf dem Master-Datensatz | `scripts/smoke_terrain_areas.py` **[15]** |

### Dach-Modelle (`roof_only`) (§ B1/B2)

Ein Gebäudemodell ERSETZT die Fernsicht-Hülle: sobald ein Servermodell
eintrifft, nimmt der Client seine aus den § B Primitiven gebaute Hülle weg
(`dropFarShell`), denn das Modell IST das Gebäude. Für gespeicherte Dachmodelle von vor 2026-10
(stored roof models from before 2026-10; `docs/llm-blender-models.md`) gilt
diese Ausnahme: ein **parametrisch über den Umriss gebautes Dach**, ohne Wände. Als
normales Gebäudemodell abgelegt, würde es genau die Wände verstecken, auf die
es gehört.

**Ein Feld, am `models[]`-Spec der Rolle `building`:**

| Feld | Bedeutung |
|---|---|
| `roof_only` | `true` = das Modell ist NUR das Dach. Ein Renderer, der eine eigene Fernsicht-Hülle aus Platten und Wänden baut, LÄSST SIE STEHEN und setzt das Modell obendrauf. Fehlt/`false` = unverändert: das Modell ist das Gebäude und ersetzt die Hülle. |

Alles andere am Spec bleibt das eines Gebäudes — `display: "shell"`, dieselbe
`place()`-Routine (§ B2), dieselbe Maßgabe `measure: "yawed_xz"` mit
deklarierter `width_m`. Das Dach blendet beim Reinzoomen aus wie ein Dach, und
zwar GEMEINSAM mit der Hülle: beide liegen in `roofParts`/`roofMats`.

Drei Stellen im Client, mehr nicht (Browser-Szene `sceneRecipe.ts` (E3 gelöscht)):
`hasBuildingModel` zählt ein `roof_only`-Spec NICHT mit (sonst entstünde die
Hülle gar nicht erst), `applySceneBuilding` überspringt `dropFarShell` und
HÄNGT an `roofParts`/`roofMats` an statt sie zurückzusetzen, und der
Stufen-Tausch entsorgt nur die Material-Klone, die er wirklich ersetzt hat.
Die Label-Höhe misst Hülle + Dach zusammen.

Der Server setzt das Flag aus dem Sidecar des Modells
(`location_model3d` → `get_client_meta` → `scene_recipe._building_model`); es
wird für gespeicherte Dachmodelle von vor 2026-10 weiterhin übernommen.
Neue parametrische Gebäudemodelle entstehen über die Grundriss-Hülle.

### Grundriss-Hülle (`plan_hull`) (§ B1/B2, Nachtrag 2026-10-18)

`plan_hull: true` am `models[]`-Spec der Rolle `building` kennzeichnet eine
von `location_model3d.save_hull_model` gebaute Gebäudehülle. Der Server übernimmt
das Flag aus dem Sidecar. `display: "shell"` und die normale Gebäude-Verankerung
bleiben erhalten; das Modell bleibt beim Betreten sichtbar und wird wie ein
Area-Modell durch `cutouts` geöffnet, statt mit dem Dach auszublenden.

Die Cutouts kommen aus `_outline_world(map3d, level)` für alle benutzten
Raumebenen ≥ 0. Gleiche Punktfolgen werden entfernt; `CUTOUT_MAX_POLYS` und
`CUTOUT_MAX_POINTS` begrenzen die Polygone mit Warnung statt Abschneiden.
Bei Area-Locations bleibt die bestehende Area-Cutout-Regel maßgeblich.
Das Padding stammt aus den GLB-Extras `interior_cutout_padding_m`.
Die Admin-Vorschau aktiviert bereits Cutouts für jede Spec mit `cutouts`.

Im Embodied-Modus öffnet sich die Hülle nur, wenn der Avatar in einem
Innenraum steht, der nicht `always_visible` ist. Die Hülle steht weder in
`roofParts` noch in `roofMats`. Bewusste Grenze: eine `plan_hull`-Hülle nimmt
wie ein Area-Modell NICHT am Korridor-Fade (Occlusion-Fade) teil.

### Ein Prop steht überall gleich tief — `ground_offset_m` (§ B2/§ A9/§ A9a)

Ein Prop trägt seit heute eine eigene **Höhe über dem Boden**: `ground_offset_m`
auf dem Prop-Sidecar, in Metern, negativ versenkt, positiv hebt an. Es ist eine
Eigenschaft des GEGENSTANDS, keine der Platzierung: ein Stamm ohne Wurzelteller,
eine Truhe ohne Bodenplatte, ein Findling, der zur Hälfte in der Erde steckt —
das gilt in jedem Raum, in jedem Hof, in jedem gemalten Wald und an jedem
einzeln gesetzten Punkt der Weltebene gleichermaßen. Vorher gab es dafür nur
`offset_y` je Platzierung, also dieselbe Zahl hundertmal getippt.

**Speicherung (Sidecar).** Ein Feld, eine Darstellung — dieselbe Regel wie bei
`sway_factor` (`app/core/props.py`), nur mit der Vorgabe am anderen Ende:

| Eingabe | gespeichert |
|---|---|
| `-0.2` | `-0.2` |
| `-0.207` | `-0.21` (auf Zentimeter gerundet — die Schrittweite des Reglers) |
| `-99` / `99` | `-5.0` / `5.0` (geklemmt, nie abgelehnt: ein Tippfehler kostet das Limit, nie den Datensatz) |
| `0`, `-0.004` | **kein Schlüssel** |
| `"junk"`, `""` | **kein Schlüssel** |

**ABWESENHEIT IST DIE AUSSAGE.** Ein gespeicherter `0.0` und ein fehlender
Schlüssel wären für jeden Leser dasselbe, also darf nur eines von beiden
existieren. Lesen ist so nachsichtig wie Schreiben streng: `ground_offset_of({NaN})`
ist 0,0, und der Admin-Datensatz (`get_prop`) meldet immer den WIRKSAMEN Wert.

**Die Rechnung, überall dieselbe.** Für JEDE Instanz eines Props:

```
Unterkante = automatische Basis  +  ground_offset_m  [ +  offset_y ]
```

Die automatische Basis bleibt, was sie war (Platte/Datum bzw. Gelände nach dem
Nachtrag 47abc26b), und `offset_y` bleibt, was es war: der additive **Trimm
EINER Instanz**. Beide werden je Pfad an GENAU EINER Stelle addiert:

| Pfad | Basis | wo addiert |
|---|---|---|
| Platzierung im Raum/Hof (auch Streu-Kopien) | Plattenoberkante + `PROP_CLEARANCE` (+ Relief-Probe) | `scene_recipe._prop_models` → `bottom_y`; das Rezept trägt den Wert je Platzierung (`room_recipe._carry_ground_offset`) |
| Prop-Marker derselben Platzierung | dieselbe | `scene_recipe`-Markerpfad (`y_world`) |
| Gemalte Terrain-Streu (§ A9) | `heightAt(x, z)` des Clients | Browser-Szene `ground.ts` (E3 gelöscht), `scatterGroundOffset(entry.ground_offset_m)` |
| Welt-Props (§ A9a) | `heightAt(x, z)` des Clients | Browser-Szene `worldProps.ts` (E3 gelöscht), `worldPropBottom()` |

**Payload-Gesetz (§ A9/§ A9a): fehlt = 0.** Genau wie `sway_factor` reist der
Wert nur mit, wenn er nicht die Vorgabe ist — auf der Streu-Zeile
(`GET /play/terrain`), auf der Welt-Prop-Zeile (`world_props` im
Worldmap-Payload) und auf der Rezept-Platzierung. Beides sind abgeleitete
Fakten über das PROP, nie gespeicherte Felder der Bemalung oder der Platzierung:
ein korrigierter Wert erreicht jeden Client beim nächsten Poll, ohne dass eine
Fläche oder eine Platzierung angefasst wird (die Signaturen bewegen sich mit).

**Marker reiten das Mesh.** Ein versenkter Stamm versenkt seinen Sitzplatz mit —
`y_world − bottom_y` bleibt die komponierte Markerhöhe. Das ist gewollt und
hier festgeschrieben: die Sitzfläche gehört zum Gegenstand, nicht zum Boden.

**Handrechnung (§ B5a).** Raum „a" des Rezept-Smokes, Plattenoberkante 0,10,
Prop-Abstand 0,01, komponierte Markerhöhe 0,30, Prop mit `ground_offset_m −0.20`:

```
bottom_y   = 0.10 + 0.01 − 0.20            = −0.09
Marker     = −0.09 + 0.30                  =  0.21     (Abstand bleibt 0,30)
mit offset_y +0.05:  bottom_y = −0.04,  Marker = 0.26
doppelt gezählt (die klassische Fehlerform) wäre bottom_y = −0.29
```

Belegt in `scripts/smoke_scene_recipe.py` [9a],
`scripts/smoke_terrain_areas.py` [15], `scripts/smoke_world_props.py`
[3], `native/tests/Derivations/scatter_math.md` (H8) und
`native/tests/Derivations/world_props.md` [2a] — jeweils mit rotem Gegenversuch.

**Bedienung.** Props-Tab → Prop → „Ground offset (m)". Der Regler bekommt seinen
Bezug mit (Nutzer-Vorgabe „Maße brauchen Bezug"): eine Seitenansicht mit
Bodenlinie, Metermaß, der 1,70-m-Figur (nie mitskaliert) und der Kiste des Props
in seinen echten Maßen; der Reglerweg folgt der Prop-Höhe (mindestens ±0,5 m,
höchstens das gespeicherte ±5 m), damit ein Schemel in seinen Zentimetern und
eine Tanne in ihren Metern eingestellt wird.

### Ein Prop steht auf einem Prop, und ein Prop darf halb sein (§ B2)

Zwei Eingriffe am Lageplan, beide an DERSELBEN Platzierung und beide ohne ein
zweites Prop in der Bibliothek: den Teekessel auf den Tisch stellen, und den
Tisch zur Hälfte an die Wand stellen.

#### 1. Obenauf — die Stapelregel

**Es gibt KEIN neues Höhenfeld.** Die Platzierung trägt seit je `offset_y`
(Meter, additiv zum Raumboden, ±5 m, Abwesenheit = 0) — das ist das Feld, in
dem eine Stapelung landet. Neu ist nur, wer die Zahl AUSRECHNET.

**Die Regel, ein Satz:** die Unterkante des gestellten Props landet exakt auf
der Oberfläche des OBERSTEN Props, dessen gedrehter Fußabdruck seinen Punkt
überdeckt. Ausgeschrieben über die Basisleiter des Nachtrags 2026-08-20
(automatische Basis + `ground_offset_m` des PROPS + `offset_y` der
PLATZIERUNG):

```
top(Träger)      = ground_offset_m(Träger) + offset_y(Träger) + height_m(Träger)
offset_y(Ziel)   = top(Träger) − ground_offset_m(Ziel)
```

Die automatische Basis kürzt sich weg — Träger und Ziel stehen im selben Raum
auf derselben Platte, gespeichert wird nur die Differenz. Beide Bodenversätze
stehen drin, weil beide echt sind: ein 10 cm eingesunkener Tisch hat seine
Platte 10 cm tiefer, und ein Prop, das selbst einsinkt, soll auf der Platte
stehen und nicht in ihr.

„Darunter" ist ein FUSSABDRUCK-Test, keine Entfernung: jede andere Platzierung,
deren gedrehte Box (`width_m × depth_m`, um `+rad(yaw)` gedreht, § A1.1) den
Punkt der Platzierung enthält, ist Kandidat; von denen gewinnt die mit der
höchsten Oberfläche (Becher auf Tablett auf Tisch). Streu-Kopien zählen nie —
sie entstehen erst zur Compose-Zeit, ein Autor kann auf keine zeigen.

`width_m` / `depth_m` / `height_m` sind dabei die Maße der **gezeigten
Variante** (Nachtrag 2026-08-24), für Ziel wie Träger einzeln aufgelöst: eine
Teekanne auf der HOHEN Variante eines Tisches landet höher als auf der
niedrigen. Der `variant` einer Platzierung ist eine POSITION in der
veröffentlichten Liste, also geht er durch `props.placement_variant`, bevor die
Maße gelesen werden.

**Wo die Regel lebt:** `app/core/props.stack_offset_y` (rein, ohne Bibliothek)
sucht den Träger und übergibt ihn an `props.stack_on_support` — die Formel
selbst, ohne Fußtest. **Kein Renderer rechnet hier etwas**: das Ergebnis steht
in `offset_y`, und beide Renderer lesen weiterhin nur `bottom_y`.

**Seit Furnish v2 (2026-09) speichert der Lageplan die BEZIEHUNG, nicht die
Zahl** (§ A4, „Eltern-Verweis `on`"): „Place on top" schreibt `on` plus die
Pose im Träger-Rahmen, und die Höhe entsteht bei der Komposition aus
`stack_on_support`. Die Route `POST /world/props/stack-y` und ihr Wrapper
`placement_stack_offset_y` sind damit ersatzlos entfallen — es gab keinen
zweiten Aufrufer.

**Bedienung:** Lageplan → Prop-Leiste → „Place on top" (angeboten, sobald
wirklich etwas darunter liegt) und „Place on floor" als Umkehrung — letzteres
nimmt den Eltern-Verweis zurück und lässt das Stück stehen, wo es gezeichnet
ist.

**Handrechnung (§ B5a)** — `scripts/smoke_scene_recipe.py` **[7f]**, Tisch
1,2 × 0,8 × 0,75 m bei (2, 3), Teekessel 0,2 × 0,2 × 0,25 m:

| Fall | Ergebnis |
|---|---|
| Kessel über der Tischmitte | `0 + 0 + 0.75 − 0 = 0.75` |
| 0,55 m aus der Mitte (Halbmaße 0,6 × 0,4) | weiterhin `0.75` |
| derselbe Punkt, Tisch auf Yaw 90° | `lz = 0.55 > 0.4` → **nichts darunter** |
| Tablett (0,05 m) liegt schon auf dem Tisch | `0.75 + 0.05 = 0.80` (das OBERSTE gewinnt) |
| Tisch 5 cm eingesunken | `−0.05 + 0.75 = 0.70` |
| Kessel selbst 5 cm einsinkend | `0.75 + 0.05 = 0.80`, Unterkante wieder `0.75` |
| Payload, Etage 0 | Tisch `bottom_y = 0.01`, Kessel `0.01 + 0.75 = 0.76` |

#### 2. Der Tiefenschnitt — `cut_plane`

Ein halber Tisch an der Wand ist DIESER Tisch mit einer Ebene hindurch, kein
zweiter Bibliothekseintrag. Die Platzierung trägt dafür zwei Felder:

```
cut_keep   # Bruchteil der TIEFE, der stehen bleibt: 0.05 … 1.0
cut_side   # welche Hälfte BLEIBT: "front" | "back"
```

Sanitizer wie bei `ground_offset_m` — **Abwesenheit ist die Aussage**: `1.0`
(ganzes Prop), alles über 1 (geklemmt auf 1.0) und jeder Unsinn schreiben
KEINEN Schlüssel; unter 0,05 wird geklemmt, nie abgelehnt; ohne `cut_side`
steht „back". Streu-Kopien erben keinen Schnitt.

**Geschnitten wird immer quer zur TIEFE** — der lokalen z-Achse des Props — und
die Ebene dreht mit dem Platzierungs-Yaw. `cut_side` benennt die Hälfte, die
STEHEN BLEIBT: `"front"` ist auf dem Plan die obere Kante des ungedrehten
Fußabdrucks (lokal −z), `"back"` die untere (lokal +z). Das Prop hängt an seiner
eigenen Mitte (§ B2 Schritt 3), lokal z läuft also −d/2 … +d/2:

```
back:   z_cut = +d/2 − keep·d,   n_lokal = (0, 0, +1)
front:  z_cut = −d/2 + keep·d,   n_lokal = (0, 0, −1)
n = σ·(sin θ, 0, cos θ)        P = Anker + z_cut·(sin θ, 0, cos θ)      c = −n·P
```

**Payload — `cut_plane` am Platzierungs-Spec (`models[]`, Rolle `prop`):**

```
cut_plane?: { normal: [nx, 0, nz], constant: c }
```

in den Weltmetern des Payloads, mit three.js' eigener Konvention: **behalten
wird, wo `n·p + c >= 0`**. Fehlt = ungeschnitten. Der Server liefert damit ein
FERTIGES PRIMITIV wie Platten und Wände; der Konsument baut genau eine
`THREE.Plane` daraus und rechnet nichts nach.

**Was der Renderer tut** (`applyDepthCut`, `@anima/scene-render/depthCut.ts` —
EINE Implementierung für Admin-Vorschau und 3D-Client): die Ebene NACH dem
Einhängen bauen und mit der Elternmatrix in den Weltraum heben
(`Material.clippingPlanes` ist Weltraum, der Szenen-Payload spricht die Meter
der Location — im Client hebt sie erst die Kachelgruppe mit Pin und Yaw), die
Materialien KLONEN (der Modell-Cache teilt sie), `clippingPlanes` setzen,
`clipShadows` an und `DoubleSide`. Beide Renderer schalten dafür einmalig
`renderer.localClippingEnabled = true`. Ein späteres Nachheben (§ A16.9) ist
harmlos: es verschiebt nur in y, und diese Normale hat keine y-Komponente.

**Die Schnittfläche bleibt OFFEN** — das ist eine Clipping-Ebene, kein CSG.
Bewusst akzeptiert, dieselbe Abmachung wie beim Hüllen-Clip (§ B1); deshalb
DoubleSide und deshalb der Hinweis in der Bedienung, die Schnittkante an eine
Wand zu stellen.

**Bedienung:** Lageplan → Prop-Leiste → „Depth cut (%)" (100 = ungeschnitten)
plus ein Umschalter Vorderteil/Hinterteil.

**Handrechnung (§ B5a)** — `scripts/smoke_scene_recipe.py` **[7g]**, Prop der
Tiefe 2 m bei (2, 3), `keep` 0,5:

| Fall | Ebene |
|---|---|
| back, Yaw 90° | `z_cut = 0`, `n = (1, 0, 0)`, `c = −2` → behalten wo x ≥ 2 |
| front, Yaw 90° | `n = (−1, 0, 0)`, `c = +2` → die komplementäre Hälfte |
| back, Yaw 0°, keep 0,25 | `z_cut = 0.5`, `n = (0, 0, 1)`, `c = −3.5` |
| keep 1,0 | **keine Ebene** |
| Payload: Tisch (Tiefe 0,8) bei Welt (−2,0, −2,5), back, keep 0,5 | `n = (0, 0, 1)`, `c = 2.5` |

### Bild-Props (v5) — das Bild reitet auf der VARIANTE (§ B2)

Ein Rahmen-Prop (Bilderrahmen, Tür mit Scheibe, Bildschirm, Schild) trägt seit
`spec-picture-props.md` **Flächen** im Mesh: die Faces einer erkannten Fläche `k`
liegen auf dem Material `slot_picture_<k>` bzw. `slot_glass_<k>` mit planaren
UVs 0…1. **Welches Bild** darin hängt, ist eine **Variante** des Props (D2) —
keine Eigenschaft der Platzierung (D3: der Platzierungs-Picker ist entfernt) und
kein eigenes Prop.

#### Woher `slots` am Spec kommt

```
spec["slots"] = { **prop.area_defaults, **variante.slot_values }
```

Zwei Quellen, eine Vereinigung, in dieser Reihenfolge. Der Schlüssel ist in
beiden Quellen die **Flächen-ID** — und die ist zugleich der Slot-Name, also der
Materialname ohne `slot_`-Präfix (`slot_picture_1` → `picture_1`). Genau diesen
Schlüssel schlagen die Renderer nach, siehe
[„Der Tausch im Renderer"](#der-tausch-im-renderer-applyslotmaterials).

| Quelle | Wo gespeichert | Wofür |
|---|---|---|
| `area_defaults` | Prop-Sidecar, `{"<area id>": {"preset": "glass"}}` | prop-weite Aussage, gilt **ohne** Variante — die Scheibe einer Tür |
| `slot_values` | **Varianten**-Eintrag in `model_variants`, `{"<area id>": {"image": "<url>"}}` oder `{"preset": …}` | das Bild, das jemand auf DIESE Version des Rahmens gehängt hat |

Die Variante wird mit der EINEN Regel aufgelöst (`_variant_index` → Position in
der veröffentlichten Varianten-Liste → dieser Eintrag), also aus demselben
Eintrag wie das Mesh, das die Kopie zeigt. Eine Platzierung ohne Variante — und
jede Platzierung jedes gewöhnlichen Props — bekommt damit nur die Defaults; ein
**Tür-Prop** (`_door_prop_models`) hat keine Varianten und bekommt ausschließlich
die Defaults. Ist das Ergebnis **leer**, fehlt der Schlüssel `slots` ganz:
„keine Slots" heißt für beide Renderer „render das Mesh, wie es modelliert
wurde", und ein leeres Objekt sagte in jedem Payload jeder Welt dasselbe.

**Kein zweites Tor im Rezept.** Geprüft wird beim SPEICHERN der Variante
(`props.set_variant_slot_values`): die Fläche muss im Prop-Sidecar `areas`
stehen, eine `picture`-Fläche nimmt eine Bild-URL dieser Welt
(`/world/locations/<loc>/gallery/<file>` oder `/characters/<name>/images/<file>`),
eine `glass`-Fläche ein Preset aus `SLOT_PRESETS`. Alles andere ist ein 400, und
gespeichert wird nichts. Das Rezept liest die abgelegten Werte wörtlich.

**Der `label` ist dreiwertig (R10)** — „der Körper hat nichts gesagt" und „der
Admin hat das Feld geleert" sind verschiedene Aussagen:

| `label` im Körper | Wirkung |
|---|---|
| fehlt / `null` | der gespeicherte Name **bleibt** — ein neues Bild benennt die Variante nicht hinter dem Rücken des Admins um |
| `""` | wird aus den neuen Bild-Dateinamen **neu hergeleitet** (auch der Fall einer frisch angelegten Variante) |
| Text | wird wörtlich gespeichert (getrimmt, gekappt) |

**Verschwindet eine Fläche, verschwinden BEIDE Hälften.** Ein erneuter Split
oder ein Mesh, das ein Material nicht mehr nennt, zieht die Fläche aus dem
Sidecar (`_reconcile_areas` bzw. der Split-Landung) — und mit ihr den Eintrag
aus `area_defaults` **und** aus den `slot_values` **jeder** Variante
(`_prune_to_areas`). Der `label` bleibt: er ist der Name der Version, keine
Beschreibung ihrer Werte. Am Spec steht danach kein toter Schlüssel mehr.

#### Felder am Varianten-Eintrag (`GET /world/props/{id}/variants`)

| Feld | Bedeutung |
|---|---|
| `slot_values` | `{}` = diese Variante zeigt nichts Eigenes |
| `label` | Anzeigename; hergeleitet aus den Bild-Dateinamen (Basisname ohne Endung, `", "`-verbunden), bei reinem Glas aus dem Preset |
| `stale` | die **kopierte** Rahmen-Geometrie ist älter als das Mesh, das das Prop jetzt zeigt |

#### Die Kopie und `stale` (R4)

Eine Bild-Variante **kopiert** die primäre GLB unter ihren eigenen Stem
(`ModelGallery.new_path` + `write_sidecar` + `select`), samt `<model>.glb.areas.json`
und Quellbild; die LOD-Stufe entsteht wie bei jeder Variante (`request_low_tier`).
Das spart jede Referenz-Mechanik — Auswahl, Stufen, Signatur und Rezept bleiben
unangetastet — und kostet eine GLB je Bild.

Der Sidecar der Kopie trägt dafür

```json
"copied_from": {"file": "model_1787866010.glb", "signature": "a3fc8b8b6aa0"}
```

und daraus folgt die Antwort auf „veraltet?" ohne Raten:

```
stale  ⟺  copied_from.file ≠ der AKTIVE full-Datei­name der primären Variante
```

Ein Mesh ohne `copied_from` (die primäre Variante selbst, eine hochgeladene
Variante) ist nie veraltet — es ist niemandes Kopie; und solange die primäre
Variante gar kein aktives full-Mesh hat, ist nichts veraltet, weil es nichts
zu vergleichen gibt. `POST …/variants/{i}/recopy`
kopiert erneut (neue Galerie-Datei, die alte bleibt als Historie stehen) und
**behält die `slot_values`**.

#### Signatur

`props._prop_record.model_signature` nimmt `area_defaults` und die
`slot_values` **aller** Varianten mit auf. Ein Bildwechsel ändert weder Mesh
noch Stufe noch URL — ohne das im Schlüssel behielte ein laufender Client das
alte Poster an der Wand. Über `model_sig` an der Platzierung wandert das in die
Raum- und damit in die Szenen-Signatur. Props, die nichts über Bilder sagen,
behalten ihren Schlüssel Zeichen für Zeichen.

#### Handbeispiel

Rahmen-Prop mit den Flächen `picture_1` (Art `picture`) und `glass_1` (Art
`glass`), `area_defaults = {"glass_1": {"preset": "glass"}}`, vier aktive
Varianten, davon Variante 1 mit
`slot_values = {"picture_1": {"image": "/world/locations/demo/gallery/x.png"}}`:

| Platzierung | `slots` am Spec |
|---|---|
| `{"prop_id": "frame", "variant": 1}` | `{"glass_1": {"preset": "glass"}, "picture_1": {"image": "/world/locations/demo/gallery/x.png"}}` |
| `{"prop_id": "frame"}` (ohne Variante → Position 0) | `{"glass_1": {"preset": "glass"}}` |
| `{"prop_id": "frame", "variant": 5}` (5 mod 4 = 1) | wie Variante 1 — ein Index außerhalb wickelt, er 404t nie |
| Tür-Prop ohne `area_defaults` | kein `slots`-Schlüssel |

#### API (admin-only, `app/routes/prop_variants.py`)

| Route | Körper | Antwort |
|---|---|---|
| `POST /world/props/{id}/variants/picture` | `{slot_values, label?}` | `{status, index, variant}` — neue Variante mit Mesh-Kopie |
| `POST /world/props/{id}/variants/{i}/slot-values` | `{slot_values, label?}` | `{status, index, slot_values, label}` |
| `POST /world/props/{id}/variants/{i}/recopy` | — | `{status, index, variant}` |

`label` folgt an beiden Routen der Dreiwertigkeit oben: **weggelassen** heißt
„nicht erwähnt" (Name bleibt bzw. wird bei einer neuen Variante hergeleitet),
`""` heißt „neu herleiten", Text wird gespeichert.

400 mit dem Text des Stores für unbekannte Fläche, LEERE Zuordnung (das ist
eine gewöhnliche Modell-Variante, keine Bild-Variante), falsche URL-Form,
Preset an einer Bild-Fläche (und umgekehrt), erreichten Varianten-Cap (R5) und
die primäre Variante bei `recopy`; 409, solange die Variante generiert — der
Store weist das ein zweites Mal ab, ein Rennen kommt also nicht daran vorbei.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Bild-Variante anlegen: neue Stem-Datei, Mesh Byte für Byte, `.areas.json` + Quellbild wandern mit, `copied_from` zeigt auf die Primär-Datei | `scripts/smoke_props_areas.py` **[5]** |
| `label` aus den Bild-Dateinamen bzw. aus dem Preset | ebenda **[5]** |
| Prüfung: unbekannte Fläche, fremde URL, Preset an Bild-Fläche, Bild an Scheibe, Preset außerhalb `SLOT_PRESETS` — und der Sidecar bleibt Byte-identisch | ebenda **[6]** |
| Der Varianten-Cap gilt auch für Bild-Varianten (R5) | ebenda **[7]** |
| Rezept: `variant: 1` → `slots`, ohne Variante nur Defaults, Tür-Prop nur Defaults, leer → kein Schlüssel, Index außerhalb wickelt | ebenda **[8]** |
| Prop- UND Szenen-Signatur bewegen sich bei geändertem Bild und geänderten Defaults | ebenda **[9]** |
| `stale` nach neuem Primär-Mesh, `recopy` macht frisch und behält die Werte; die alte Kopie bleibt Historie | ebenda **[10]** |
| `label`-Dreiwertigkeit (R10), leere Zuordnung abgewiesen, `recopy` während einer Generierung abgewiesen | ebenda **[11]** |
| Verschwundene Fläche: `area_defaults` UND `slot_values` jeder Variante gehen mit, `label` bleibt, am Spec kein toter Schlüssel | ebenda **[11]** |
| Primäre Variante ohne aktives full-Mesh → nichts ist `stale` | ebenda **[11]** |

#### Das Türblatt als KNOTEN — `door.leaf_bbox` (spec-picture-props.md § 6, D7)

Ein generiertes Türbild zeigt immer Zarge **und** Blatt; bis hierher schwenkte
der Client die ganze Gruppe. Jetzt schneidet Blender das Blatt geometrisch aus
(größte ebene Face-Gruppe im Zargen-Inneren plus ihre Kantenfaces, oder das
Polygon des Admins mit Art `leaf`) und macht es zum eigenen glTF-Knoten
**`leaf`**; der Rest ist der Knoten **`frame`**. Materialien und UVs bleiben,
also bleibt eine Glasfläche im Blatt ein Slot-Material des Blatt-Knotens und
schwenkt mit. Beide Knoten haben Identitäts-Transform (die Welt-Matrix ist in
die Vertices gebacken). Art `leaf` ist eine Fläche ohne Farbe (Ruling R9):
kein Prompt-Fragment, nie ein Slot, nie ein Default, nicht umbenennbar —
nur `key_areas`, die Flächenliste und der Polygon-Pick kennen sie. (Das ist
NICHT das Wandstück `leaf` in `walls[]` — das ist die flache Platte im
Türloch, ein Wandteil; hier geht es um einen Knoten im Prop-Modell.)

Am Tür-Spec (`_door_prop_models`) steht dann

| Feld | Quelle | Bedeutung |
|---|---|---|
| `door.leaf_bbox: {min: [x,y,z], max: [x,y,z]}` | Prop-Sidecar `leaf_bbox` (vom Split-Lauf) | die Box des `leaf`-Knotens in **rohen** y-up-Modell-Metern, VOR der `fit`-Skalierung von `place()`; fehlt, solange das Mesh keinen `leaf`-Knoten hat — dann schwenkt wie bisher die ganze Gruppe |

Der Client (`registerDoorProp`) sucht im platzierten Klon das Kind `leaf`,
hängt es in eine Pivot-Gruppe — Ursprung und Achse liefert die EINE geteilte
Routine **`leafPivot(bbox, fix_euler)`** in `packages/scene-render/src/leafPivot.ts`
(beide Renderer rufen sie: `hangLeafPivot` im 3D-Client, der „Test swing" des
Admin-Viewers) — innerhalb der skalierten Modellwurzel und UNTER dem
Orientierungs-Fix, darum sind die rohen Koordinaten die richtigen — und dreht
(`swingDoorProps`) **nur diese**, per `setRotationFromAxisAngle(axis, winkel)`;
`retargetDoorProp` hängt sie nach dem Stufenwechsel neu. Winkel, Ease und Gate
sind unverändert.

**Ruling R12 (2026-08-28): die Angel ist für BEIDE Angeln die −x-Seite.**
`place()` setzt jedes `fit`-Modell mit seiner −x-Kante in den Ursprung
(§ B2 v5), und `_door_prop_models` dreht eine rechts angeschlagene Tür um
zusätzliche 180° um genau diese Kante (`yaw = atan2(−uz, ux) + 180`). Eine
rechte Tür ist also dasselbe Modell umgedreht, nie gespiegelt. `max.x` bei
rechter Angel setzte die Achse auf die FREIE Kante und schwenkte das Blatt
durch die Zarge. `hinge` liefert weiterhin nur das Vorzeichen (`swing`).

**Ruling R13 (2026-08-28): die −x-Kante ist die des FIX-Rahmens, nicht des
rohen.** `place()` misst die Kiste NACH dem Orientierungs-Fix (`bFix`,
`fix.position.x = −bFix.min.x`), der Pivot hängt aber unter dem Fix in rohen
Koordinaten. Die Regel wird deshalb im Fix-Rahmen ausgesprochen und
zurückgerechnet: die 8 Ecken von `leaf_bbox` mit der Fix-Rotation R drehen
(three-Euler **'YXZ'** = Ry·Rx·Rz, dieselbe Reihenfolge wie `place()`, feine
Winkel), dort **x = min, y = min, z = Mitte** wählen, den Punkt mit Rᵀ
zurückdrehen; die Achse ist Rᵀ·(0, 1, 0). Fix 0 ergibt genau R12
(min.x, min.y, Mitte z; Achse +y). Ein y-Fix von 180° legte sonst die Angel
auf das rohe `max.x` (die freie Kante), ein y-Fix von 90° auf eine z-Kante,
und jeder x/z-Fix kippte die Achse.

Handbeispiel (`scripts/smoke_scene_recipe.py` **[3p]**, `scripts/smoke_leaf_pivot.mjs`):
Sidecar `leaf_bbox = {min: [0.1, 0.1, −0.02], max: [0.9, 2.1, 0]}` (ein
0,8 × 2,0-m-Blatt, 2 cm dick, 2 cm zurückgesetzt in einer 1,0 × 2,2-m-Zarge)
→ `door = {opening: 0, hinge: "right", swing: −1, leaf_bbox: {…}}` wörtlich,
Anker/Yaw/`fit` unverändert; ohne Sidecar-Wert **kein** Schlüssel (nicht
`null`). Pivot `leafPivot(bbox, fix)`: Fix 0 → Punkt (0.1, 0.1, −0.01), Achse
(0, 1, 0); Fix y = 180° → (0.9, 0.1, −0.01) (das rohe `max.x` IST die
Fix-−x-Kante), Achse (0, 1, 0); Fix y = 90° → (0.5, 0.1, −0.02) (die rohe
min.z-Kante), Achse (0, 1, 0); Fix x = 90° → (0.1, 1.1, 0), Achse (0, 0, −1)
(die Achse kippt); Fix z = 90° → (0.1, 2.1, −0.01), Achse (1, 0, 0). Jede
Zahl von Hand, dazu der Gegenbeweis, dass R three's Euler(YXZ) ist. Der Split selbst:
`scripts/smoke_door_leaf_blender.py` (Ring aus vier Quadern um eine
zurückgesetzte Platte → Knoten `frame` 48 / `leaf` 12 Dreiecke, `leaf_bbox`
wie oben, `delete` fügt zu einem Knoten zurück); die Heuristik ohne Blender:
`scripts/smoke_picture_areas.py` Fixture F.

### Bild-Props v2 — Flächen, Türblatt und Orientierung gehören zur MODELLDATEI (§ B2)

**Anlass** (`development_instructions/befunde-bild-props-2026-08-28.md`, Wurzel 1,
gemessen an einem echten Tür-Prop): jede Variante ist eine **eigene**
img2mesh-Generierung — Variante `model-v3` hatte andere Achsen und keinen
`leaf`-Knoten —, aber `areas`, `leaf_bbox`, `rotation` und `area_defaults`
lagen **prop-weit** im Sidecar, der Areas-Tab und der Landing-Hook kannten nur
die Primärvariante, und das Rezept las `leaf_bbox`/`area_defaults` vom Prop-Record.
Entscheid **E1** (`spec-bild-props-v2.md`): **Flächen gehören zur Modelldatei.**

#### Datenmodell

| Wo | Felder | Bemerkung |
|---|---|---|
| Sidecar der **Full-Datei** (`model_<ts>.json`, `props.file_areas` / `props.set_file_areas`) | `areas[]`, `leaf_bbox`, `rotation {x,y,z}`, `areas_run_at`, `areas_error`, `areas_warning`, `key_areas_run[]` | das Gemessene DIESER Datei; `areas_warning` (heute nur die No-Leaf-Notiz) ist seit v2 ein **eigener** Schlüssel neben `areas_error`; `key_areas_run` = welche Arten der letzte automatische Lauf wirklich gesucht hat |
| Sidecar der **Low-Datei** | `inherits_from: <Full-Dateiname>` + Kopien von `areas`/`leaf_bbox`/`rotation` | `file_areas(low)` antwortet über `inherits_from` mit den Werten der Full-Datei (Decimate behält Knoten und Materialien — gemessen); die Kopien sind für einen Leser, dessen Full-Datei verschwunden ist |
| **Varianten-Eintrag** (`model_variants[i]`) | `area_defaults {"<area id>": {"preset": "glass"}}` | neben `slot_values`/`label`; geprüft gegen die Flächen der **eigenen** Datei; eine neue Variante KOPIERT die Defaults ihrer Quellvariante (`_COPIED_ON_ADD`), das Landen ihres Meshes stutzt sie auf das, was die Datei nennt |
| Prop-Sidecar | `key_areas[]` **bleibt** (Ruling V2: der Wunsch für die nächste Generierung) | `areas`, `leaf_bbox`, `rotation`, `area_defaults`, `areas_error`, `areas_run_at` sind **weg** — einmalige Boot-Migration `app/core/prop_areas_migrate.py` (Ruling V0): Werte auf die aktive Full-Datei der Primärvariante (+ Low), der alte `rotation`-Wert auf die aktive Full-Datei **jeder** Variante (Ruling V4 — er galt vor dem Boot für alle; nur eine Varianten-KOPIE bekommt dazu ihre `areas`/`leaf_bbox` aus dem `.areas.json`-Begleiter zurück), `area_defaults` an den Primär-Eintrag; danach **kein** Fallback-Leser |
| **Prop-Record** | `variant_tiers[i]` += `areas`, `rotation`, `area_defaults`, `areas_warning` (immer) und `leaf_bbox` (nur solange das Mesh einen `leaf`-Knoten hat) | die prop-weiten Felder `areas`/`area_defaults`/`leaf_bbox`/`rotation` **entfallen ohne Alias**; `model_signature` nimmt jetzt **jeder** Variante `area_defaults`+`slot_values` und den Fix jeder aktiven Datei mit (eine gedrehte Variante 1 invalidiert die Szenen, die sie zeigen) |

Regel für neue Dateien: die **Orientierung wird je Datei gesetzt**
(`POST /world/props/{id}/rotation?variant=i[&filename=…]`, Muster
`location_model3d.set_rotation`); eine neue Datei derselben Variante (Upload,
Generierung) **startet mit dem Fix der Datei, die sie ersetzt**, ein Split
(`_land_split`) übernimmt den Fix seiner Eingabedatei — die Dial-Vorbelegung
der Befunde. Ein Fix auf der aktiven Full-Datei wird auf die aktive Low-Datei
kopiert; ein Fix, der auf eine erbende Low-Datei zielt, landet auf ihrer
Full-Datei.

#### Rezept

```
entry = variant_tiers[_variant_index(placement, len(model_variants))]   # die aufgelöste Variante
spec["fix_euler"]  = fix_euler(entry.rotation)
spec["slots"]      = { **entry.area_defaults, **entry.slot_values }       # leer → Schlüssel fehlt
spec["leaf_bbox"]  = entry.leaf_bbox                                       # nur wenn vorhanden
```

`_prop_models` liest **je aufgelöster Variante** (`_placement_entry`), nie
einen prop-weiten Wert; `_door_prop_models` liest die **Primärvariante**
(`variant_tiers[0]` — Öffnungen tragen keine Variante, Ruling V1): `fix_euler`,
`door.leaf_bbox` und `slots` aus deren Datei bzw. Eintrag. Neu am
Raum-Platzierungs-Spec: `leaf_bbox` (rohe y-up-Modell-Meter der aufgelösten
Variante), wenn deren Mesh einen `leaf`-Knoten hat — dieselbe Bedeutung wie
`door.leaf_bbox`, ohne Schwenk-Auftrag.

Handbeispiel (`scripts/smoke_scene_recipe.py` **[3p]**, „the PLACED VARIANT
decides"): Prop `frame`, Variante 1 mit `rotation {y: 90}`, `areas [glass_1]`,
`area_defaults {glass_1: glass}`, `leaf_bbox`; Variante 0 ohne alles. Zwei
Kopien in Raum a (x −4…0, z −4…−1), `at [1, 1]` auf Variante 1 → Anker
(−3, −3), `at [2, 1]` auf Variante 0 → (−2, −3): Variante 1 → `fix_euler
{0, 90, 0}`, `slots {glass_1: {preset glass}}`, `leaf_bbox` = ihre Box;
Variante 0 → `fix_euler 0`, **kein** `slots`, **kein** `leaf_bbox`. Tür-Spec
mit `variant_tiers[0].rotation {y: 270}` → `fix_euler {0, 270, 0}`.

#### Routen

`GET/POST/PATCH/DELETE /world/props/{id}/areas[/{area_id}]?variant=<i>`
(Query; ohne = Primärvariante; unbekannter Index 404). `GET` antwortet
`{variant, model_file, areas(+edges), mesh_layout, key_areas, key_areas_run,
area_defaults, leaf_bbox, rotation, blender, last_run, error, warning}` — alles
außer `key_areas` von der aktiven Datei dieser Variante. `POST` mit `mode:
"auto"` nimmt optional `kinds: ["picture","glass","leaf"]` (das „Jetzt
erkennen" des Tabs, E3: **genau** diese Arten). Neu: `POST
/world/props/{id}/variants/{i}/area-defaults {area_defaults}`; ein Prop-PATCH
mit `area_defaults` ist ein 400, das diese Route nennt (`MOVED_TO_VARIANT`).
`POST /world/props/{id}/rotation?variant=i&filename=` antwortet `{status,
variant, filename, rotation, prop}`; ein unbekanntes Prop, eine unbekannte
Variante oder ein fremder Dateiname ist ein 404. Eine Variante **ohne** Mesh
hat keine Datei und damit keine Flächen: `slot_values`/`area_defaults` werden
gegen die Flächen ihrer aktiven Full-Datei geprüft und sind bis zum ersten
gelandeten Mesh nicht setzbar (E1 — es gibt nichts, worauf ein Bild hängen
könnte). Der Landing-Hook (`_areas_after_landing`)
läuft für **jede** Variante (Tor: `key_areas` nicht leer oder Tür-Prop);
`_reconcile_areas(pid, variant)` gibt einer Datei ohne Lesung ihre Liste (aus
dem `.areas.json`-Begleiter, sonst „keine Flächen") und lässt die Defaults
**dieser** Variante ihrer aktiven Datei folgen; `slot_values` bleiben bei
einem Galerie-Klick unberührt (R15, jetzt je Variante), ein Split/Rename/
Delete/Re-Copy auf Variante i stutzt beide Hälften **von i**. Beweise:
`scripts/smoke_props_areas.py` Teil 3 [15]–[17], `scripts/smoke_prop_areas_migrate.py`.

#### Türblatt = Durchstich-Prisma (E2), Restzahl, `adopt` (E6)

**Anlass** (Befunde Wurzel 2, gemessen an `door-wood-f4b1d4`): der v1-Schnitt nahm
nur die sichtbare **Haut** — 432 von 614 Blatt-Dreiecken in einer 1,8-cm-Schicht,
979 Rahmen-Dreiecke als zweite Haut 6 cm dahinter; die Tür war „zu und offen
zugleich". Seit E2 ist das Blatt ein **Prisma**: `picture_areas.prism_faces` nimmt
**jedes** Face, dessen Zentrum in die Blatt-Grundfläche projiziert — über die
**gesamte Tiefe**, ohne Sichtbarkeits- und Normalentest (Vorderhaut, Rückhaut,
Kanten, Klinken **und** der Teil der Rahmen-Rückhaut hinter dem Blatt). Auto:
Grundfläche = `inner` der Blattebene — den Rand messen **nur seitwärts stehende**
Faces (Normale > 18° von der Blattebenen-Normale: Zargen, Riegel, Blattkanten), nie
Faces, die bloß in der Tiefe abweichen (eine fein triangulierte Vorderhaut oder die
Rückhaut würde das Blatt sonst auf die Türmitte beschneiden); kein messbarer Rand →
0, die Silhouette ist die Grundfläche; ein Face, das mehr als ein Viertel der Achse
hineinreicht, ist eine Haut und misst keinen Rand. Manuell: der Client sendet für Art `leaf` `through:
true` (Polygon = alle Faces mit Zentrum im Ring, `Model3DViewer.selectFaces`), der
Server bildet aus den **Zentren** der gelisteten Faces die Grundfläche in deren
Ausgleichsebene und schneidet dasselbe Prisma (`leaf_prism`) — die Client-Liste ist
eine Auswahl, nie die Geometrie-Wahrheit. Ein Face **auf** der Grundflächenkante
(sub-mikron, nur modellierte Meshes) gehört zum Blatt, wenn seine Normale aus der
Grundfläche hinauszeigt (Blattkante), nicht hinein (Zarge). Bild/Glas behalten die
Sichtauswahl. Jeder Lauf mit Blatt meldet `leaf_residual` = Rahmen-Faces, deren
Zentrum mehr als 2 cm innerhalb der Grundfläche liegt, **durch die geschnitten
wurde** (auto: `inner`; manuell: Umriss der Zentren der gelisteten Faces — ein
v1-artiger Hautschnitt der Blattmitte meldet so die Rückhaut dahinter); `leaf_bbox`
wird in der Ebene auf diese Grundfläche geklemmt (`clamp_bbox` — die Angel liegt auf
der Blattkante, nicht auf einem überstehenden Rückhaut-Vertex); > 0 wird
`areas_warning` = `LEAF_RESIDUAL_NOTE` („{n} frame faces remain inside the leaf
footprint — draw the leaf again or check the door"). E6: benannte Materialien
(`slot_<name>`, `picture|screen|sign|glass`) werden beim Landen zu Areas (`mode:
"adopt"`, vor dem Schlüsselfarben-Lauf): Fläche aus den Faces des Materials, **keine**
UV-Umschreibung, keine Backup-Lage, Knotenbaum unverändert; das Material wird auf
den kanonischen Namen `slot_<kind>_<k>` **umbenannt**, wenn es den nicht schon
trägt (`glass*` → glass, sonst picture) — nur unter diesem Namen können Renderer
(`applySlotMaterials`), Delete und Rename die Fläche adressieren; Quelle `adopt`,
von `auto`-Läufen nicht aufgelöst (R14). R16: der Umriss (`edges`) wird auf den
**gewelded** Faces gerechnet — 16 Kanten für ein 4 × 4-Feld nach dem Round-Trip,
nicht 96. Beweise: `scripts/smoke_picture_areas.py` Fixture G (332 Prisma-Faces =
12 Blatt + 320 Rückhaut; v1 hätte 12 genommen; G' mit 16 × 16-Vorderhaut: Rand 0,1,
842 Faces, Hautschnitt der Mitte → Restzahl 8), `scripts/smoke_door_leaf_blender.py`
[H] (Landing 332/168, `through` 10 → 332, Restzahl 2, G' 842 + Restzahl 8),
`scripts/smoke_picture_areas_blender.py` [I] (adopt, Namenskollision) + [H] (R16).

### Oberflächen-Raster (v6) (§ B2)

**Anlass** (User am Ort „Klippen"): „Die Laufhöhe des Avatars ist die Höhe des
Landes darunter und nicht die Oberfläche des Dioramas (also mit Steinen, Höhen
und Tiefen) … Das gleiche gilt für Props." Das stimmte: seit E5b liefert **kein
Mesh eine Höhe**. Die Raycast-Sprosse ist gelöscht (Browser-Szene `ground.ts` (E3 gelöscht)),
`tileWalkY` kannte drei Sprossen, alle aus Daten, Props gar keine — und der
Server prüfte Schritte allein gegen `relief.ground_at`.

Die Antwort ist **kein Client-Raycast**, sondern ein **serverseitig gebackenes
Höhenraster je Modell**: Blender misst einmal, was begehbar ist, das Rezept
schickt das Raster **inline am Platzierungs-Spec**, und **eine** Sample-Formel
macht daraus eine Standhöhe — in beiden Renderern UND im Server-Leser
`stand_height_at` (bis E4 das Schritt-Tor von `POST /play/pos`). Der Renderer misst weiterhin nichts, er liest.

#### Die Entscheide (Kurzfassung)

| Nr. | Frage | Entscheid |
|---|---|---|
| 0 | Mechanik | Server-gebackenes Höhenraster je Modell; kein Client-Raycast |
| 1 | Modell-Kreis | Dioramen (`role:"room"`) + Raum-Props (`role:"prop"`); Gebäude und Karten-Props (`world_props`) bleiben wie heute |
| 2 | Raster | 0,25 m; je Zelle die niedrigste nach oben weisende Fläche, über der ≥ 1,2 m frei ist; keine Fläche = `null` → Terrain |
| 3 | Backzeitpunkt | beim Landen + Improvements-Typ für den Bestand + Neubacken bei Fix-Drehung |
| 4 | Gültigkeit | die Datei trägt `version`, Quell-Identität und Fix; abweichend = fehlend = heutiges Verhalten |
| 5 | Mulden | Terrain bleibt Untergrenze (`standY = max` unverändert) |
| 6 | Server-Prüfung | der Server liest DASSELBE Raster mit derselben Formel |
| 7 | Props | alle Props werden gebacken, Wirkung nur mit Tag `walkable` (Standard: aus) |
| A | Ansatz | Raster im Modell-Rahmen (nach exaktem Fix), eigene Datei neben dem Modell, inline im Rezept, EINE Sample-Funktion in `packages/scene-render` + Python-Zwilling |
| R1 | Ruling | das Raster **schlägt** die `walk_y`-Deklaration (Sprosse 0); `null`-Zellen fallen weiter auf sie zurück |
| R2 | Ruling | Kopffreiheit 1,2 m statt Figurhöhe 1,7 m — eine niedrige Höhle bleibt begehbar, statt die Figur aufs Höhlendach zu heben |
| R3 | Ruling | das höchste antwortende Raster gewinnt (Kiste auf Fels); keine `plateCeiling`-Kappung auf Rastern |

#### Das Backen — was im Raster steht

`app/blender/scripts/heightgrid.py`, gerufen über `runner.run("heightgrid", …)`
und wie jede Blender-Stufe über einen LOD-Slot gegattet.

* **Modell-Rahmen nach exaktem Fix.** Das Skript wendet den Sidecar-Fix
  (`rotation`, Euler `'YXZ'`) an und rechnet in glTF-Achsen zurück — `box_min`,
  `box_max`, `origin` und `values` stehen damit in derselben Achsenlage wie in
  three.js.
* **Zwei Boxen** nach der three-Methode (`Box3.setFromObject`, die 8 Ecken jeder
  Objekt-BBox transformiert): `box` unter dem **exakten** Fix (davon Ursprung,
  Mitte, Unterkante) und `extent_snapped` als Größe unter dem auf 90°
  **gerundeten** Fix — genau der Maßstabsnenner, den `place()` benutzt.
* **Der Schritt sind 0,25 WELT-Meter** (Korrektur 2026-08-28, Datei-`version` 2).
  Das Raster wird im **Modell-Rahmen** ausgelegt, ein generiertes Mesh ist aber
  auf ~1 Einheit normiert und wird erst beim Platzieren mit
  `s = target_m / extent(measure)` skaliert (`placeModelSpec`, dieselbe Formel
  wie `surface_scale`). Der Schritt in der Datei ist deshalb
  **`step = 0,25 / s`** in Modell-Einheiten; `step_world = step · s` steht
  informativ daneben. `target_m` ist die Zahl, mit der der Renderer skaliert —
  beim Raum `width_m`, sonst die längere Seite des Raum-Rechtecks
  (`scene_recipe.diorama_max_m`, `measure: "xz"`), beim Prop `max(width_m,
  depth_m, height_m)` der Variante (`measure: "xyz"`). Ohne `target_m` (0)
  weiß das Skript nichts über die Weltgröße und nimmt den Schritt wie
  übergeben. *(Vorher wurde 0,25 als Modell-Einheit gelesen: ein 10-m-Diorama
  bekam 5 statt 41 Knoten je Seite, Felsen wurden weggemittelt und die Figur
  stand im Stein.)*
* **Knoten** bei `origin + i·step`, `cols = ceil(Breite/step) + 1`, `rows`
  analog in z. Ist `cols·rows > max_cells` (40 000), verdoppelt sich `step` und
  es wird neu gerechnet; das Raster nennt seinen Schritt selbst. Der äußerste
  Ring wird `EDGE_NUDGE` = 1 mm nach innen geschossen, aber am nominellen
  Knoten gelesen.
* **Die Zellenregel:** ein Strahl von oben sammelt ALLE Treffer samt
  Orientierung; genommen wird der **niedrigste nach oben weisende** Treffer,
  über dem bis zum nächsten Treffer (beliebiger Orientierung) mindestens
  `clearance` = 1,2 m frei sind — der oberste hat unendlich Luft und
  qualifiziert immer. Kein nach oben weisender Treffer → `null`, dort antwortet
  das Raster nie. **Die Kopffreiheit sind WELT-Meter wie der Schritt** und
  werden im Bake genauso durch `s` geteilt (`clearance_model = 1,2 / s`),
  bevor das Raster gelaufen wird (Korrektur 2026-08-28, Datei-`version` 3).
  *(Vorher wurden die 1,2 gegen Modell-Koordinaten verglichen: ein auf ~1
  Einheit normiertes Mesh ist nirgends 1,2 Einheiten hoch, also qualifizierte
  nur der oberste Treffer — jedes Raster war die Silhouetten-Oberkante, das
  Hüttendach statt des Hüttenbodens.)*
* **`values`** sind Zentimeter-Ints über `box_min.y`, zeilenweise
  `values[j*cols + i]`, `null` = keine Fläche.

#### Die Datei — `<modell>.surface.json`

`app/core/model_surface.py`. Sie liegt neben ihrem Modell
(`raum_1.glb` → `raum_1.glb.surface.json`), matcht das Modell-Muster der
Galerie absichtlich NICHT und wird beim Löschen des Modells
(`ModelGallery.delete`) mit gelöscht — das Raster stirbt mit seinem Mesh.

```jsonc
{
  "version": 3, "step": 0.025,
  // Buchhaltung, keine Nutzlast: bei welcher Weltgröße die Auflösung gewählt
  // wurde. step_world = step · s = 0,25 m.
  "target_m": 20.0, "measure": "xz", "step_world": 0.25,
  "source": {"name": "raum_1.glb", "size": 812344, "mtime": 1787869178},
  "rotation": {"x": 0.0, "y": 90.0, "z": 0.0},
  "box_min": [-1, 0, -1], "box_max": [1, 1.6, 1],
  "extent_snapped": [2, 1.6, 2],
  "origin": [-1, -1], "cols": 81, "rows": 81,
  "values": [20, 20, null, /* … cols·rows Einträge, zeilenweise … */],
  "hits": 6561,
  "baked_at": "2026-08-27T22:19:36Z", "blender": "4.2.5 LTS"
}
```

**Gültigkeit ist eine Eigenschaft der DATEI** (`read_surface`): sie nennt ihr
Format (`SURFACE_VERSION` = **3** seit 2026-08-28 — eine v1-Datei wurde in der
falschen Auflösung gemessen, eine v2-Datei verglich die Kopffreiheit in
Modell-Einheiten; beide lesen sich damit als `stale` und werden neu gebacken,
umzurechnen gibt es nichts), das Modell, aus dem sie gebacken wurde (Name +
Größe + mtime), und den Fix, unter dem das geschah (je Achse `% 360`, auf 0,1°
verglichen) — und sie muss alle acht Nutzlast-Felder tragen. Weicht eines ab,
liest sie sich als „kein Raster": heutiges Verhalten, nie ein veralteter Boden.
Für die Admin-Zeile unterscheidet `surface_status` `baked` / `missing` /
`stale` — und nennt dort `step` in **Welt-Metern** (`step_world`), denn die
Zeile „baked 81×81 @ 0,25 m" verspricht eine Länge auf dem Boden, nicht in
Modell-Einheiten. Ein Modell ohne jede nach oben weisende Fläche bekommt eine Datei
voller `null` — sonst würde ewig neu gebacken.

#### Am Spec (§ B2)

| Feld | Wo | Bedeutung |
|---|---|---|
| `surface` | `models[]` mit `role: "room"`, und `role: "prop"` **mit** `walkable` | der Nutzlast-Block `step, origin, cols, rows, values, box_min, box_max, extent_snapped` — die Zahlen der Datei unverändert, im Modell-Rahmen |
| `walkable` | nur Prop-Spec | das Prop trägt das Tag `walkable`; ohne das Feld schickt es kein Raster (das Raster einer Tischplatte wäre totes Gewicht in jeder Nutzlast) |

Gebäude-Specs bekommen keins (Entscheid 1). `code_version` steht auf **11** —
die Konstante gehört dem ganzen Payload, nicht diesem Abschnitt, und bewegt
sich mit jeder Änderung an dem, was der Composer bei unveränderten Daten
antwortet (6 = diese Raster, 7 = Platz-Typen an den Markern, 8 = der
`anchor` am Prop-Marker, 9 = `stairs[]` samt Plattenloch, 10 = Marker
`diorama`, 11 = das umbenannte Platz-Typ-Vokabular).

**Die Signatur.** `_signature` nimmt je Raster einen Kurz-Hash des Blocks auf
(`model_surface.block_sig`, 8 Zeichen), unter dem Schlüssel
`role:id:room:variant`. Die **Variante gehört in den Schlüssel**: zwei Kisten
desselben Props im selben Raum können verschiedene Meshes und damit
verschiedene Raster zeigen, und `role:id:room` allein ließe die zweite die erste
überschreiben. So bringt ein frisch gebackenes oder ungültig gewordenes Raster
die Clients zum Neuladen. Die Raum-Metas gehen dafür OHNE ihre Raster in den
Hash — die Zahlen stecken schon in den Kurz-Hashes.

#### Die eine Formel — `surfaceHeightAt` / `surface_height_at`

`packages/scene-render/src/surface.ts` und der zeilengleiche Python-Zwilling in
`app/core/model_surface.py`. Sie ist die exakte **Umkehr von `place()`** (§ B2)
und rechnet in kachel-lokalen Metern, wie jede Spec-Zahl:

```
extent = measure == 'xyz' ? max(ex, ey, ez) : max(ex, ez)   (ex,ey,ez = extent_snapped)
s  = max_m / (extent || 1)
c  = (box_min + box_max) / 2
qx = x − anchor[0];  qz = z − anchor[1]
θ  = yaw_deg · π/180
lx = qx·cos θ − qz·sin θ            (Umkehr von three's Ry(+θ))
lz = qx·sin θ + qz·cos θ
u  = (lx / s + c.x − origin[0]) / step
v  = (lz / s + c.z − origin[1]) / step
außerhalb [0, cols−1] × [0, rows−1]  → null
bilinear über die vier Knoten; EIN null-Knoten → null
y  = bottom_y + lift + s · value / 100
```

Begründung der letzten Zeile: `place()` setzt
`outer.position.y = bottom_y − s·(box_min.y − c.y)` und hängt das Modell mit
`−c`; ein Punkt p landet also auf `bottom_y + s·(p.y − box_min.y)` — und genau
das sind `values`, in Zentimetern.

**`lift`.** Eine Etage-0-Platzierung (Raum-Diorama, Prop — nicht Gebäude, nicht
`level ≠ 0`) wird nach § A16.9 um `lift = groundAt(Anker_welt) − datum` auf das
Gelände unter ihrem EIGENEN Anker gehoben (`storeyGroundLift`, geteiltes Paket).
Das Raster steht, wo sein Modell steht: der Sampler nimmt `lift` als Parameter
(`surfaceHeightAt(surface, spec, x, z, lift = 0)`,
`surface_height_at(surface, spec, x, z, lift=0.0)`), der Client hält ihn am
Eintrag (`PlacedSurface.lift`) und schreibt ihn in demselben Trichter, der auch
das Modell bewegt (`reliftPlacement` — Montage, Höhen-Revision, Stufen-Tausch),
und der Server rechnet ihn selbst aus `ground_at(Anker_welt) − datum`.

`highestSurfaceAt(list, x, z)` bzw. `highest_surface_at(specs, x, z, lift_of)`
gibt die **höchste antwortende** Fläche (R3: Kiste auf Fels), jeder Eintrag mit
SEINEM `lift`. Die beiden Signaturen sind bewusst verschieden: der Client
sammelt eine Liste `PlacedSurface`, der Server bekommt die Rezept-Specs direkt
und reicht den Lift als Callable nach, weil er ihn je Spec selbst rechnet.
`PlacedSurface` trägt außerdem `level` und `roomId` — wer fragen darf, steht
unten.

Ein Wort zur Kante: der äußerste Knotenring wird 1 mm innen geschossen, aber am
nominellen Knoten gelesen. Ist die Box kein ganzes Vielfaches von `step`,
extrapoliert der letzte Ring damit nach außen über bis zu einen Schritt Boden,
den das Modell nicht bedeckt.

#### Vier Sprossen

`tileWalkY` (Browser-Szene `tiles.ts` (E3 gelöscht)) hat seit v6 eine Sprosse mehr, und
sie steht ganz oben:

| Sprosse | Quelle | Geltung |
|---|---|---|
| **0** | **das gebackene Raster** (`bakedFloorAt` → `highestSurfaceAt`) | höchstes antwortendes Raster + `WALK_CLEARANCE_M`; **keine `plateCeiling`-Kappung** — die Kopffreiheit steckt im Backen |
| 1 | die Deklaration `walk_y_world` (`declaredFloorAt`) | wo kein Raster antwortet |
| 2 | die Stockwerks-Platten (`recipeFloorAt`) | nur deklarierte Etagen, gekappt durch `plateCeiling` |
| 3 | das Terrain | `tile.center.y`, darüber der Welt-Term von `tileGroundY` |

`standY = max(Kachel-Antwort, Weltboden)` ist **unverändert** (Entscheid 5):
eine Mulde im Diorama zieht die Figur nie unter das Gelände, auf dem sie steht.

**Wer welche Raster fragen darf**, ist keine Feinheit:

* die **Boden-Leiter** (`tileWalkY` — draußen, auf passierbarer Kachel, in einer
  always-visible-Zone) nimmt nur Einträge mit `level === 0`; sonst zöge ein
  Diorama im Erdgeschoss die Figur im ersten Stock zu sich herunter;
* die **Stände eines Raums** (`deriveRoomSpots` über `roomFloorWorldY`) und der
  **Avatar im Gebäude-Raum** (`main.roomFloorY`) nehmen nur die Raster IHRES
  Raums, auf jeder Etage — ein Boden je Raum (Gesetz 2026-08-20). Der Avatar
  wird dabei an (x, z) gefragt statt an der Raummitte, sonst liefe er durch den
  Hügel, auf dem die NPCs stehen.

`bakedFloorAt(tile, lx, lz, keep)` ist die EINE Stelle, an der `tile.surfaces`
gelesen wird; `keep` ist genau dieser Filter. Die Liste wird synchron aus der
Nutzlast gefüllt, bevor ein Mesh geladen ist — die Figur steht richtig, sobald
die Szene da ist; ein Eintrag, dessen Mesh nie lädt, behält `lift: 0`, also die
komponierte Höhe, die die Nutzlast selbst nennt.

Der Mesh-Strahl von E5b ist damit **nicht zurück**: Sprosse 0 sind DATEN, die
der Server gebacken hat, keine Messung, die der Renderer nimmt.

**Ruling R1 im Klartext:** das Raster schlägt die Deklaration. `walk_y` war der
Platzhalter für die Messung, die es nicht gab; eine Kiste über dem deklarierten
Boden erzwingt die Reihenfolge ohnehin. `walk_y` bleibt das nominelle Bodenmaß
für Schwellen (`threshold_base_y`), `plateCeiling` und die Raum-Deklaration.

#### Der Server steht auf demselben Raster

`model_surface.stand_height_at(location, x, z)` =
`max(relief.ground_at(x, z), was die Szene am Punkt darüber legt)` —
dieselbe `standY`-Formel wie im Client, mit demselben Sampler.

**Drei Sprossen**, die Boden-Leiter des Clients minus der einen, die hier nicht
greifen kann:

0. **Das gebackene Raster** — `highest_surface_at` über die Etage-0-Specs mit
   `surface`; das höchste antwortende gewinnt (Ruling R3).
1. **Die Deklaration** — wo kein Raster antwortet (`null`-Zelle, Loch im Bake,
   Punkt neben jedem Modell): das `walk_y_world` eines Etage-0-Raums, geprüft
   in seinem `floor_plan`-Hull, bei Überlappung gewinnt der KLEINSTE Hull
   (`model_surface.declared_floor_of`, Python-Zwilling von `declaredFloorAt`).
   `walk_y_world` ist kachel-lokal wie `bottom_y` und bekommt denselben
   Etage-0-Lift wie seine Platzierung.
2. **Das Gelände** — `ground_at`, und zugleich Untergrenze der beiden Sprossen
   darüber (Entscheid 5).

**Die Platten (Client-Sprosse 2) fehlen mit Absicht:** seit E5a zeichnet das
Rezept nur für DEKLARIERTE Stockwerke Platten, Etage 0 hat keine, und dieses
Tor ist Etage-0-only. Es gäbe nichts zu fragen — wohl aber die Platte des
Geschosses über dem Läufer, gegen die niemand gemessen werden darf.

* Die Raster einer Location sind die Specs mit `surface` aus `compose_scene`
  (über `scene_inputs`, das dafür aus `routes/play.py` nach `scene_recipe`
  gezogen ist — eine Route darf nicht der einzige Weg zur Szene sein), **je
  Location mit 5 s TTL gecacht**: ein Leser fragt oft viele Punkte hintereinander
  (bis E4 fragte die `/play/pos`-Meldung zwei). Auch die leere Antwort einer
  Location ohne Szene wird gecacht.
* **Nur Etage 0**, genau wie die Boden-Leiter des Clients: eine Lauf-Meldung ist
  ein Punkt auf der Bodenebene. Wer im Obergeschoss steht, kam über einen Raum
  dorthin.
* Der **Lift** kommt aus `ground_at(Anker_welt) − datum`; `datum` ist die
  Bodenhöhe am **Pin** der Location — dieselbe Null, von der jede Szenenzahl
  misst (`tile.center.y` im Client). Ohne endliches Datum kein Raster, nur
  Boden: `storeyGroundLift` hebt dann auch im Client nicht, und das Datum als
  0 zu lesen hübe jedes Raster um die absolute Höhe seines eigenen Ankers.
* Keine Szene, keine Sprosse am Punkt, ein defekter Sidecar: **nacktes Gelände**,
  ein Log je Location. Eine Höhe ist eine Plausibilitätsprüfung und darf
  nie der Grund sein, warum jemand nicht laufen kann.
* **`POST /play/pos` fragt sie seit E4 nicht mehr** (§ A15 Nr. 9): Bis E4 maß
  das Schritt-Tor Δh zwischen zwei **Standhöhen**, jede an ihrer Location.
  Seit der Client-Ausführung E4 prüft die Meldung nur noch die Hangprobe am
  Punkt, und nur in der Wildnis, auf dem nackten Weltrelief; im Fußabdruck
  entscheidet das Navmesh des Clients. `stand_height_at` hat damit keinen
  Server-Aufrufer mehr; seine Checks stehen in
  `scripts/smoke_walk_gate_scene_cache.py` [S7]/[S8].

`forget_surfaces` hängt an jedem Backen: ein Raum vergisst seine Location, ein
Prop steht in vielen und vergisst deshalb alles.

#### Wann gebacken wird, und wer es auslöst

1. **Beim Landen.** Beim Prop beide Mess-Pfade (`_store_bbox` und der
   Inline-Pfad der Generierung), beim Raum `select_model` — der Trichter, durch
   den Auswahl, Upload und Generierung/Shrink alle gehen; gebacken wird das
   aktive Voll-Modell. **Nie im Request-Thread**, aber nicht überall auf
   dieselbe Weise: `_store_bbox` startet einen eigenen Hintergrund-Thread, weil
   seine Aufrufer (Upload, Auswahl, Löschen) auf dem Request-Pfad sitzen und
   ein Raster minutenlang auf einen Blender-Slot warten darf; `_generate` läuft
   ohnehin schon in seinem Job und backt dort **synchron**. Ein bereits
   gültiges Raster wird übersprungen.
2. **Bei der Fix-Drehung** (`location_model3d.request_surface`,
   `props.bake_surfaces`) sofort im Hintergrund. Bis das neue landet, ist das
   alte ungültig (`rotation` ≠) und es gilt Terrain. Ein Auftrag, der WÄHREND
   eines Backens kommt, wird nicht verworfen, sondern gemerkt — der Job hängt
   eine Runde an, damit der zuletzt gedrehte Fix der ist, der auf Platte liegt.
   Ein Backen je Galerie bzw. je Prop.
3. **Improvements-Typ `surface_bake`** („Bake walkable surfaces", Subjects
   „Room models" / „Prop models") für den Bestand. Kandidat = Modell da,
   `read_surface` antwortet `None` (fehlend, fremde Quelle und fremder Fix sind
   für ihn dasselbe). Ein belegter Blender-Slot ist **Last, kein Defekt**: der
   Schritt wartet bis zu 300 s und meldet sonst `CandidateBusy`, verbraucht also
   keinen der zwei Versuche, nach denen die Engine einen Kandidaten für immer
   überspringt. Kein Blender, unlesbares Modell, gescheitertes Skript sind
   echte Fehlschläge und sollen zählen.
4. **Der Admin-Knopf „Bake surface"** am Raum-Modell-Panel (Lageplan-Editor) und
   am Prop-Panel:

| Route | Körper | Antwort |
|---|---|---|
| `POST /world/locations/{lid}/rooms/{rid}/model3d/surface` | — | `{queued: true}` |
| `POST /world/props/{pid}/surface` | `{variant?}` — der STORE-Index EINER Variante; fehlt/leer = jede aktive; alles andere (negativ, nicht ganzzahlig, kein Zahlwort) ist ein Fehler | `{queued: true}`, sonst 400 |

Beide erzwingen (`force`) — der Admin hat gedrückt, also wird auch ein gültiges
Raster neu gebacken —, beide antworten sofort und **kennen keinen
`busy`-Zustand**: das Backen wartet im Hintergrund auf seinen eigenen Slot.
Daneben zeigen die Panels die Statuszeile aus `surface_status`
(„baked 33×33 @ 0.25 m", „missing", „stale (model or fix changed)"), am Prop je
gezeigter Variante — und der Bake-Knopf lädt den Datensatz gleich neu, weil er
den Status ungültig macht. Der Raum-Status liefert sie als
**`meta.surface_status`**, nicht als `meta.surface`: `surface` ist im
Szenen-Rezept das RASTER selbst, und zwei Felder gleichen Namens mit
verschiedenem Inhalt sind der Weg, auf dem ein Consumer ein Status-Dict
abtastet. Am Prop hängt der Block an der GEZEIGTEN Variante (`shownHasMesh`),
nicht am Prop-Flag: Status, Knopf und Route sprechen alle über die Variante,
die offen ist.

Das Tag `walkable` steht im Prop-Admin als **Hinweistext unter dem Tag-Feld**
(„Tag \"walkable\" lets figures stand on this prop; its surface is baked from
the mesh.") — die Tags sind ein freies Komma-Feld ohne Vorschlagsliste, anders
als die Kategorie mit ihrer Datalist.

**Die Admin-Vorschau (`POST /play/scene-preview`) bekommt keine Raster**:
`scene_inputs(..., with_surface=False)`. Sie zeichnet und läuft nie, und ein
Raster kostet je Raum ein paar hundert Kilobyte plus JSON-Parse — bei jedem
Tastendruck im Lageplan-Editor.

#### Fehlerfälle

| Fall | Verhalten |
|---|---|
| Blender fehlt, Skript scheitert, Modell unlesbar | `bake_surface` `None`, ein Info-Log, keine Datei — kein Raster ist heutiges Verhalten, kein Fehler |
| Kein Slot frei | dito, aber als `busy` unterscheidbar (`bake_surface_result`): die Engine lässt den Schritt offen, der Admin-Knopf wartet im Hintergrund |
| Modell ohne nach oben weisende Fläche | Datei voller `null` → kein Endlos-Neubacken, keine Wirkung |
| Quelle / Fix / Version geändert, Datei unvollständig | `read_surface` `None` → „stale" → Terrain, bis ein Auslöser neu backt |
| Riesiges Modell | `step` verdoppelt bis `max_cells` = 40 000; das Raster nennt seinen Schritt selbst |
| Client vor dem Server-Neustart (v5) | kein `surface`-Feld → die Sprosse antwortet nie |
| Raster unter Terrain | `standY = max` → Terrain (Entscheid 5) |

#### Bewusst NICHT v1

* **Gebäude-Modelle und Karten-Props** (`world_props`) bekommen kein Raster
  (Entscheid 1) — Dioramen und Raum-Props.
* **Mulden** unter dem Gelände wirken nicht; `standY = max` bleibt.
* **Kein Client-Raycast** — die E5b-Löschung bleibt gelöscht.
* **Tür-Props sind nicht begehbar**: begehbar ist, was das Tag trägt.
* **Ein NPC in einem Diorama im Obergeschoss** wird von der Boden-Leiter nicht
  getragen (sie fragt nur Etage 0).
* **Ohne endliches Datum** rechnet der Server nur mit Gelände.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Die Gründe eines Backens (`ok` / `unreadable` / `no_blender` / `busy` / `failed` / `unstorable`) | `scripts/smoke_model_surface.py` **part 0** (3 Checks) |
| Die Zellenregel Knoten für Knoten an einer rein in Python geschriebenen Mini-GLB (Sockel + Block + hoher Überhang + niedriger Sims): 80 / 20 / **20** / **90** cm und `null` neben dem Modell — 20, weil unter dem hohen Überhang 1,3 m ≥ 1,2 m Luft ist, 90, weil unter dem Sims nur 0,6 m bleiben; dazu beide Boxen, `extent_snapped` unter Fix 0 und Fix x = 90, und die Gültigkeit (Version, Quelle, Fix, unvollständige Datei) | ebenda **part 1** (36 Checks, echtes Blender; ohne Blender SKIP statt Fehler) |
| Die Sampler-Handtabelle: Knotenwert, Bilinear-Mitte, `null`-Nachbar, Punkt außerhalb, Yaw, `measure xyz`, `lift`, höchstes gewinnt | ebenda **part 2** (15 Checks) |
| **Dieselbe Handtabelle in TypeScript** — `surfaceHeightAt`/`highestSurfaceAt` Zahl für Zahl wie der Python-Zwilling | Browser-Smoke `smoke_surface_math.mjs` (E3 gelöscht) (15 Checks) |
| Rezept: `code_version` **11** (die Konstante bewegt sich mit JEDER Änderung an dem, was der Composer bei unveränderten Daten antwortet: 6 = diese Oberflächen-Raster, 7 = Marker sprechen Platz-Typen, 8 = der Prop-Marker nennt seinen `anchor`, 9 = `stairs[]` samt Plattenloch, 10 = Marker `diorama`, 11 = das umbenannte Platz-Typ-Vokabular), das Raum-Spec trägt den Block unverändert, ein Raum ohne Raster kein Feld, das ungetaggte Prop weder `walkable` noch Block, das getaggte beides (und `walkable` ohne Bake: die Flagge ohne Block) — und die Signatur bewegt sich, sobald ein Raster erscheint | `scripts/smoke_scene_recipe.py` **[7i]** (9 Checks) |
| Zwei Varianten desselben Props in einem Raum: jede Kopie bekommt das Raster IHRER Store-Variante, und ein Neubacken der „verschluckten" Variante bewegt die Signatur | ebenda **[7h]** (8 Checks) |
| Der Server-Leser: neben der Kiste blanker Boden, auf der 0,3-m-Kiste 0,3, auf dem 0,8-m-Block 0,8; Etage-0-Filter, Anker-Lift, TTL-Cache, `forget_surfaces` und der defekte Sidecar, der auf Boden zurückfällt statt zu 500 (seit E4 ohne Aufrufer in `/play/pos`) | `scripts/smoke_walk_gate_scene_cache.py` **[S7]** (13 Checks) |
| Sprosse 1 auf der Server-Seite: ein Loch im Raster (`null`-Knoten) fällt auf das `walk_y_world` des Raums in seinem `floor_plan`-Hull, außerhalb jedes Hulls antwortet das Gelände, bei Überlappung gewinnt der kleinste Hull | ebenda **[S8]** (5 Checks) |
| Improvements: nur der ausgelegte Raum ist Subject, `apply` backt unter dem bei APPLY neu gelesenen Fix, `is_done` liest frisch zurück, der gedrehte Regler macht den Kandidaten wieder zum Kandidaten, `busy` = `CandidateBusy` (kein Versuch verbraucht), ein Defekt = `RuntimeError`, und das Cache-Vergessen je Subject | `scripts/smoke_improvement_types.py` **[14]** Raum-Modelle (12 Checks), **[15]** Prop-Varianten (5 Checks) |
| Dass ein Landen den Bake auslöst — mit Attrappe statt Blender, damit die LOD-Kette ohne ihn läuft | `scripts/smoke_model_lod.py` |
| Verify-Zeile `surface_scale` je Spec mit Raster: die gemessene Skala des platzierten Objekts gegen `max_m / extent_snapped` — die einzige Stelle, an der eine Loader-Abweichung Blender ↔ three sichtbar würde („Prüfe am Verbraucher") | Browser-Szene `sceneRecipe.ts` (E3 gelöscht), `?debug3d=1` |
| Verify-Zeile `surface_box` daneben: die EXAKTE Box der Fix-Gruppe (outer → yawG → fitG → fix, in Modell-Einheiten vor Yaw und Skala) gegen `box_max − box_min` und `box_min[1]` der Datei, als größte Abweichung der vier Zahlen. `surface_scale` vergleicht nur die größte Seite — ein Mesh, dessen Box in den anderen Achsen oder in der Unterkante abweicht, kommt dort grün durch, während jede Raster-Lesung um genau diese Differenz danebenliegt | ebenda |

### Prop lights (v17)

`SCENE_RECIPE_VERSION = 17` covers prop lights and room ambience together.
A prop spec whose shown variant has a light carries:

```json
"light": {"color":"#ffb35c","intensity":2.0,"range_m":4.0,
          "flicker":"candle","when":"always","glow_m":0.12,
          "offset_m":[0,0],"height_m":2.0,
          "points":[{"offset_m":[-0.25,0],"height_m":2.0},
                    {"offset_m":[0.25,0],"height_m":2.0}]}
```

`color` is `#rrggbb`, `intensity` is candela (decay 2), `range_m` is metres,
`flicker` is `none|candle|fire`, `when` is `always|night`, and `glow_m` is the
halo radius in metres. Absent means no light. Each spec carries only the server-selected shown
variant's optional `light`. `variants` and every `model_variants` tier map
remain URL-only; light objects never appear inside them.

**Light points (v23, 2026-12-16).** A variant light stores `points` — 1 to 24
raw-box fractions `[u,v,w]`, one per flame (the candles of a chandelier); the
single `at` is gone (`prop_light_migration` moved it once, at boot and on pack
import). `room_recipe.compose_prop_marker` composes every point with the
variant's bbox, orientation fix and real dims and the placement yaw into
`points[]: {offset_m: [dx,dz], height_m}`. The light's own `offset_m` /
`height_m` are the MEAN of its points: the ONE lamp a renderer spends on the
prop (the light pool has six slots for the whole scene), with `intensity` as
the total. Every point gets its own halo of `glow_m`, flickering on its own
phase (flame *k* = the source's phase + *k* · golden angle); halos are not
limited by the pool. Unlike a marker, `height_m` is
measured from the placed object's BASE (`bottom_y`), with the placement
`offset_y` composed as 0, because the base already carries it. The renderer
adds `offset_m` (world x/z, already yawed) and `height_m` to the placed
object's position in world space AFTER relift, so the light follows the model.

Room entries `rooms[].ambience` optionally carry `{daylight, tint}` in v17:
`daylight` is clamped to 0..1; `tint` is lowercase `#rrggbb` or null. Neutral
(1, null) is omitted. Room ambience dims/tints sun, sky and fill, with point
lights and halos unaffected. Light and ambience edits invalidate the scene
fingerprint; light edits also invalidate the world-props signature.

### Prop water (v18)

A prop or room diorama spec whose drawn model has a valid `.water.json`
sidecar with enabled regions carries:

```json
"water": {"regions": [{"outline": [[0,0],[2,0],[2,1],[0,1]],
  "holes": [], "y": 1.5, "bed_y": 0,
  "tint": "#3aa7c4", "opacity": 0.55, "swim_from_m": 1.0}]}
```

Outline and holes are tile-local XZ metres; `y` and `bed_y` use the same
vertical frame as `bottom_y`, **before** the § A16.9 terrain/storey lift.
`model_water.compose_regions` inverts `surface_height_at`: box centre,
`max_m / extent_snapped` scale (`xyz` for props, `xz` for dioramas), positive
placement yaw and anchor. No enabled regions means no `water` field.
Only the shown variant's model contributes. World-props rows carry the same
block with XZ composed at their map position and Y relative to their ground
anchor (offset plus variant ground sink); the renderer adds ground height.
An eight-hex `block_sig` of each composed block joins the scene signature;
sidecar writes invalidate the scene fingerprint and the walk gate cache.

The model's fixed glTF frame owns `.water.json`, like `.surface.json`:
version 1, source size/mtime and orientation fix must match. Invalid files
read as no water. Re-detection preserves enabled/look and user-set levels
by containment of the new outline centroid; manual regions survive unchanged.
Shape basins run only for props (`measure=xyz`); room dioramas use colour
regions, so enclosing room walls do not flood an ordinary floor.

Admin-only endpoints (all under `/world`, with `require_admin`):
`GET /props/{id}/variants/{n}/water` returns `{status, water}`, where status
is `none|valid|stale`. `POST …/water/detect` returns `{started:true}` and
runs in the background; `?wait=1` waits in the request for scripts.
`PATCH …/water` accepts `{regions:[{id,enabled?,look?,level?}],
add?:{shape:"rect"|"ellipse",center:[x,z],size:[w,d],level},remove?:[id]}`.
Rooms expose the same verbs at
`/locations/{lid}/rooms/{rid}/model3d/water`. Manual ellipses have 32 points;
only manual regions may be removed. Levels are clamped between bed and the
box's top, measured above its bottom. Presets: pool `#3aa7c4`/.75,
bath `#bfe3ea`/.85, pond `#4f6a3c`/.30, hot_spring `#9fd0d8`/.45,
lake `#2d6a86`/.50; custom accepts tint and clarity 0..1.
`opacity = 1 - 0.6 * clarity`.

`water_region_at` chooses the highest containing region, excluding holes,
with the placement lift. The server's storey-0 gate uses
`max(ground, baked/declaration, water.y)`: the water surface carries the
step rule. The client uses the region even in built scope, wades below
1.0 m depth and swims at/above it, with move/idle sinks .35/1.3.
Rendering uses the shared animated transparent water material and follows
the placement's relift. Painted terrain-water behavior is unchanged.

## C4. Plätze und Marker

### Marker sprechen PLATZ-TYPEN (v7) (§ B)

**Was sich ändert.** Ein Marker sagte bisher „hier spielt Clip `sit`"; jetzt
sagt er „hier ist ein Sitzplatz". Das Vokabular ist die endliche Liste der
**Platz-Typen** des Posen-Katalogs (`pose_catalog.get_groups()` — Start-Satz
dieses Nachtrags: `seat` 0,314 / `bed` 0,631 / `floor` 0,051 / `counter` 0 /
`stand` 0 als `root_drop`; **das Vokabular wurde am 2026-09-08 abgelöst**,
siehe „Ein Platz-Typ ist eine KÖRPERFORM“ (§ C4) — die Liste
bleibt hier stehen, weil die Herleitung `root_offset =
groups[group].root_drop × 1,70` unten daran hängt und weiter gilt); welche
Pose dort gespielt wird, entscheidet der Charakter, nicht der Marker
(plan-posen-plaetze.md § 3). Jeder Marker und jede Platzierung
trägt eine **stabile ID** (8 Zeichen Base32 `a-z2-7`, vom Sanitizer
vergeben, gespeicherte IDs bleiben), damit ein gelöschter Nachbar keinen
Platz umnummeriert und ein Charakter einen Platz beim Namen halten kann.
`SCENE_RECIPE_VERSION` ist 7 — die Signatur kippt, kein Client behält Marker
mit `animation`.

**Gespeichert** (Sanitizer `world_ops._sanitize_markers` /
`props.sanitize_markers`; ein Marker ohne `group` fällt weg):

```
Raum-Marker   { id, group, at: [x, y], capacity?, spacing_m?, rotation?, offset_y?, tilt?, roll? }
Prop-Marker   { id, group, at: [u, v, w], capacity?, spacing_m?, facing? }
Platzierung   { prop_id, id, label?, at, yaw?, … }           # id neu, label optional
```

`capacity` 1..8 (nur > 1 wird geschrieben, dann mit `spacing_m` 0,2..3,0,
Vorgabe 0,6 m).

**Szenen-Payload** `markers[]` (§ B, Block „Figuren & Marker"): `{room_id,
id, group, label, capacity, at_world, slots, y_world, root_offset, facing?,
tilt?, roll?, anchor?, diorama?, source}`. Platz-ID = Raum-Marker-ID bzw.
`"<placement.id>/<marker.id>"`; `label` = Platzierungs-Label, sonst Prop-Name,
sonst Gruppen-Label. `root_offset = groups[group].root_drop × 1,70` auf
Millimeter gerundet — die Tabelle `FIGURE_ROOT_DROP` im Szenen-Rezept ist
gelöscht (ebenso ihre Schattenkopie in `@anima/scene-render`, 2026-08-28:
`figureRootY(surfaceY, rootOffset)` kennt nur noch den Payload-Wert), der
Katalog ist die EINE Quelle. Ein Marker, dessen Gruppe der
Katalog nicht kennt, ist kein Platz und fehlt im Payload.

**`anchor` — EIN Prop, EIN Boden** (Befund 2026-08-28, der Sitzende ~40 cm zu
tief auf der „Stone bench" über der Klippe). Ein Prop-Marker trägt zusätzlich
den Anker SEINER Platzierung, exakt die Zahl, die auch `models[].anchor`
führt; ein Raum-Marker hat keine Platzierung und kein Feld. Zwei Aufgaben, ein
Wert: (1) die Gelände-Hebung von § A16.9 wird DORT abgetastet — das Mesh steht
auf dem Boden unter seinem Anker, ein an seinem eigenen Punkt gehobener Sitz
weicht am Hang um genau das Relief zwischen beiden Punkten ab; (2) es ist die
EINZIGE Verbindung Marker → Mesh, denn `models[].id` ist die Prop-ID und
gehört jeder Kopie der Bank. `SCENE_RECIPE_VERSION` steht deshalb auf **8** —
der Payload ändert sich bei unveränderten Daten, also muss die Signatur sich
bewegen, sonst behielte jeder Client seine alte Szene bis zum nächsten
Speichern des Ortes. Ein Prop-Marker OHNE `anchor` (eine noch zwischen-
gespeicherte Szene von vor der Änderung) bekommt im 3D-Client den alten Ring
zurück, statt gar kein Klickziel zu haben. Handrechnung:
Browser-Smoke `smoke_place_lift.mjs` (E3 gelöscht) [1] (Anker 1,0 / Marker 1,4 / Datum
0,25 → Hebung 0,75 statt 1,15), Payload-Seite
`scripts/smoke_scene_recipe.py` [9a]/[7i], Ziel-Aufteilung
`native/tests/Derivations/places_client.md` [7]/[8].

**Nachtrag „Plätze auf Dioramen" (2026-08-29, v10) — `diorama`.** Ein Möbel in
einem Diorama-Raum ist kein Prop, sondern Teil des EINEN Raum-Meshes: der Platz
darauf ist ein Raum-Marker, hat also keine Platzierung und damit auch keinen
`anchor`, der auf ein Mesh zeigen könnte. Deshalb trägt ein Raum-Marker
`diorama: true`, sobald sein Raum ein Diorama-Modell bekommt — und die Aussage
lautet: **das Modell mit `role: "room"` und derselben `room_id` ist das
Klick-Ziel dieses Platzes.** Ohne Diorama fehlt der Schlüssel (nie `false`);
ein Prop-Marker trägt ihn nie, der nennt sein Mesh über `anchor`. Die
Entscheidung fällt im Rezept EINMAL — es ist derselbe Wert, mit dem
`_diorama_model` den Spec in `models[]` legt, hinuntergereicht statt zweitens
abgefragt, damit Marker und Mesh nicht auseinanderlaufen können. Der Client
macht daraus das punktuelle Leuchten um den Slot statt des Rings (der Ring
bleibt, solange das Diorama-Mesh noch nicht gemountet ist). Handrechnung:
`scripts/smoke_scene_recipe.py` [9a] (Raum „d" mit Meta trägt `true`, Raum „a"
ohne Meta hat den Schlüssel gar nicht, die zwei Prop-Marker desselben Raums
ebenfalls nicht).

**Slots — Geometrie nur im Rezept** (`scene_recipe.marker_slots`, rein):
die `capacity` Plätze liegen mittig um den Marker auf der Achse QUER zur
Blickrichtung (eine Bank läuft seitwärts). Blickrichtung 0 = Süd (+z),
90 = Ost (+x); die Querachse ist die um +90° gedrehte Blickrichtung
`(cos f, −sin f)`; Slot i sitzt bei `(i − (n−1)/2) × spacing_m` darauf.
Kapazität 1 ⇒ `slots == [at_world]`. Handrechnung (Smoke
`scripts/smoke_scene_recipe.py` Block [M]): Marker Welt (−2, −3), Blick Ost,
Kapazität 3, Abstand 0,6 → Querachse (0, −1) → Slots
`[[-2, -2.4], [-2, -3], [-2, -3.6]]` (Slot 0 rechts vom Sitzenden). Kein
Renderer rechnet einen Slot nach (§ B5a).

**Einmal-Migration beim Boot** (`app/core/places_migration.py`,
`world_kv`-Flag `migration.places_v1`, direkt nach der Marker-Oberflächen-
Reparatur und VOR der Prop-Feld-Migration): `animation` → `group` nach der
Regel der alten Absenk-Tabelle (`sit-ground*` → ground, sonst `sit*` → seat,
`sleep*`/`lie*`/`lay*` → lie, alles andere → stand — `group_for_kind` spricht
seit dem 2026-09-08 das neue Vokabular, denn sie läuft in jeder Welt ohne das
Flag `migration.places_v1` und erzeugte sonst tote Gruppen), IDs für jeden Marker und
jede Platzierung; betrifft `layout.markers[]`, `layout.props[]` und die
Prop-Sidecars (Datensatz-`markers` UND jede Variante). Kein Fallback-Leser
für `animation` — nirgends.

**Raum-Rezept** (§ B1): `placements[]` zusätzlich `id`, `label`, `prop_name`;
`prop_markers[]` = `{placement, id, group, capacity, spacing_m, offset_m,
height_m, facing}`. Das LLM-Einrichten (Template `tasks/furnish_needs.md`) schlägt je Möbel einen
Marker mit `group` aus dieser Liste vor, keinen Clip-Kind mehr.

### Ein Platz-Typ ist eine KÖRPERFORM (v11) (§ A4/§ B)

**Was sich ändert.** Das Vokabular der Platz-Typen (`pose_catalog.get_groups()`,
Nachtrag 2026-08-28) benannte Möbelsorten; es benennt jetzt Körperformen:

```
alt:  seat  bed  floor  counter  stand
neu:  seat  lie  ground  stand
```

`bed` und `floor` sind EINE Gruppe `lie`: Liegen ist eine Haltung, und ob die
Fläche eine Matratze, eine Couch oder der Boden ist, sagt der Marker, nicht die
Pose. (Anlass war der gespiegelte Fall: eine Figur, die auf der Couch liegen
sollte, fand keinen `floor`-Platz und lag neben dem Sofa auf dem Boden.)
`counter` entfällt ersatzlos — sein einziger Eintrag (`working`, „sitting at
desk, hands on keyboard") ist eine Sitzpose und ist heute `seat`; was die Gruppe
zu sein vorgab, „an einem Gerät stehen, ihm zugewandt", sagen Position und
`facing` des Markers längst. `ground` (bodennah: hocken, knien) ist neu.

**`root_drop` bleibt an der Gruppe**, und die Herleitung des Nachtrags
2026-08-28 gilt unverändert: `root_offset = groups[group].root_drop × 1,70`, auf
Millimeter gerundet, allein vom Server gerechnet, kein Renderer hat eine
Tabelle. Die Tabelle selbst ist neu, und seit dem Nachmittag des 2026-09-08
(Rezept-Version **12**) ist der Wert eine **Kontakt-Höhe**: der Körperteil,
der die Fläche berührt — das Gesäß des Sitzenden, der tiefste Punkt des
Liegenden — landet AUF der markierten Fläche, nicht das Hüftgelenk
(Entscheid 2026-08-29, Herleitung in `pose_catalog._load_groups`):

| Gruppe | `root_drop` | `root_offset` bei 1,70 m |
|---|---|---|
| `stand` | 0 | 0 |
| `ground` | 0 | 0 |
| `seat` | 0,234 | 0,398 |
| `lie` | 0,001 | 0,002 |

Die Clip-Absenkung ist `clipHipsDrop = 0,98013 × (1 − Median / standRef)`, und
`standRef` ist seit 2026-09-26 die **Ruhe-Hüfthöhe des Referenz-Rigs**
(`shared/models/rig/reference.fbx`, 113,032 — die Regel `standingHipsRef` in
`@anima/scene-render`, die der 3D-Client und jede Admin-Vorschau anwenden; der
Idle-Median 110,179 ist nur noch Rückfall ohne Rig): `sit` (Median 65,961)
0,98013 × (1 − 65,961 / 113,032) = 0,40816, `laying` (Median 20,368) 0,98013 ×
(1 − 20,368 / 113,032) = 0,80351. `seat`: Hüftgelenk 0,98013 − Clip-Absenkung
0,40816 − Gesäß 0,1741 unter der Hüfte = 0,39787, ÷ 1,70 = 0,23404 → 0,234.
`lie`: 0,98013 − 0,80351 − 0,1754 (tiefster Körperpunkt) = 0,00122, ÷ 1,70 =
0,00072 → 0,001 — ein Liege-Clip ist am Boden animiert, seine eigene Hüfthöhe
legt den Körper schon auf die Fläche. Damit sitzt das Gesäß bei S − 0,0001
(Hüfte S + 0,174) und liegt der Körper bei S − 0,0008 (Hüfte S + 0,175). Bis
2026-09-26 war `standRef` der Idle-Median (Absenkungen 0,39335 / 0,79894, Werte
0,243 / 0,003, `root_offset` 0,413 / 0,005); der Idle-Clip steht aber mit
gebeugten Knien, sein Median liegt 2,853 Rig-Einheiten (2,5 % der Ruhehöhe: 1 −
110,179 / 113,032 = 0,0252) unter der gestreckten Ruhehaltung, und dieser
Nenner hob jede Figur um hipsBindY × (m / 110,179 − m / 113,032) — je Clip
verschieden: idle 2,47 cm, sit 1,48 cm, laying 0,46 cm an der
1,70-m-Referenzfigur. Der Szenen-Fingerprint hasht `pose_catalog.get_groups()`,
eine gecachte Szene holt die neuen `root_offset` deshalb ohne Versionssprung.

**Flächenspezifische Clip-Korrektur (2026-10-27).** Das Clip-Sidecar und jeder
Eintrag der Clip-Liste tragen optional `height_offsets_cm: {ground?, seat?, lie?}`:
absolute Zentimeterwerte für die 1,70-m-Referenzfigur, fehlend/0 = keine Korrektur.
Zusätzlich zur obigen Platz-/Clip-Absenkung hebt der Renderer den Körper um
`height_offsets_cm[Gruppe] / 100 × Figurenhöhe_m / 1,70`, genau einmal in Welt-Y.
Die Werte gehören zur tatsächlich abgespielten Datei samt Set, auch bei
Clip-/Set-Fallbacks und Paarhälften; sie ändern weder die FBX-Keyframes noch
`root_offset`. Maßgeblich ist die tatsächliche Markergruppe; Boden, `stand`,
Bewegung und Brücken verwenden `ground`. Bibliothek, Prop-/Grundrissvorschau,
Browser- und nativer Spielclient verwenden dieselbe Korrektur.

**Horizontal clip calibration (Task 99, 2026-11-02).** The clip sidecar's
`geometry.shift_cm: [side, forward]` stores a cumulative renderer-only correction
in centimetres (+X = the clip's left, +Z = forward). Missing means `[0, 0]`.
`POST /assets/animation-clips/{library}/{rel}/orient` accepts `shift_cm` as an
increment, each component finite and within −200..200 cm per edit; the saved
sum may exceed that range. An all-zero request is rejected. The clip listing
exposes the saved sum as `orientation.shift_cm`. A shift-only edit needs no
Blender and leaves FBX tracks and measured root/anchor geometry untouched.
A pair writes its shared `<kind>.json` once; both halves use that correction,
even when either half has its own sidecar. `role_shift_cm` remains the
independent baked adjustment of each role of a pair or group.

**Finale clips follow (2026-11-03).** Every `…/orient` edit (angles, lift,
`role_shift_cm`, `shift_cm`) and every `height_offsets_cm` PATCH of a clip is
applied the same way to its finale clips — the `finale_animation` (or the
package-derived finale) of every pose whose `animation` is that clip, in the same
library and set and of the same shape (a pair's finale a pair). The answer's
`clips` lists them too. A finale that cannot be changed after the clip was
written fails the request naming both. A finale continues its pose; turned
alone, it started 90° or 180° off.

Both clients apply this exactly once to the visible body after placing its
root: with placement yaw `a`, `s = side / 100`, `f = forward / 100`, the world
correction is `(s cos(a) + f sin(a), 0, −s sin(a) + f cos(a))`. These are
absolute metres, independent of figure height (except on a pair/group half: there they are a length of the 1.70 m
arrangement and are multiplied by the figure's `height / 1.70`, § A8a "Echte Körpergrößen"), tilt, roll, baked orientation
angles, root-motion mode and surface group. Inverse root rotation converts
this horizontal world correction into body-local coordinates; it must not
become a vertical displacement on a leaned seat. The root/place anchor, pair
separation and navigation position do not move. The selected file/set owns
its correction, including fallbacks, both pair halves, bridges and the own
avatar's B1 movement. Native calibration carries the independent shift beside
surface heights through the existing per-source resolver and cache identity;
shared bound animation keys never determine it. The admin clip preview adds
the draft to the saved correction using the same maths. Shared numeric oracle:
`shared/test-vectors/clip_shift.json` (`anima-test-vectors/1`), consumed by
native Core, Godot and the browser smoke.

Die Hüftgelenk-Werte vom Vormittag des 2026-09-08 (0,320 / 0,075) steckten den
Sitzenden 0,131 m ins Polster und den Liegenden 0,122 m in die Matratze; die
Erst-Werte dieses Nachtrags (0,314 / 0,051) waren gegen die Clip-Bibliothek vor
`a605c5a7` gelesen.

`bed`s 0,631 war am 2026-08-27 gegen den Mixamo-Clip `sleep` kalibriert, der
drei Tage später (`c2eb166d`) gelöscht wurde. `sleeping`, `lying` und
`recovering` spielen heute denselben CMU-Clip `laying`; mit 0,631 steckte jede
schlafende Figur mit der Hüfte 0,93 m unter der Matratze (0,90 m gegen die
heutigen Clips und den Rig-Bezug gelesen), mit `lie` 0,001 liegt sie darauf.
Nachgerechnet aus der E5-Kette
(`posed hips = S − rootOffset − clipHipsDrop + hipsBindY`) in
`scripts/smoke_platztypen.py` **[4]**, am echten Skelett gemessen in
`scripts/smoke_prop_marker_place.mjs` **E5** (Hüft-Mediane, Kontakt-Tiefen,
Kontaktpunkt auf S ± 2 mm).

**Offener Punkt, ausdrücklich benannt:** auf Dauer gehört die Zahl an den CLIP,
nicht an den Platz-Typ — der eigene `sit`-Clip des Sets `male` (Median 60,011)
will 0,203 statt 0,234, eine Figur, die ihn spielt, sitzt unter dem
Katalogwert 5,3 cm im Polster (`pose_catalog._load_groups`). Das ist ein
geparkter eigener Strang; er braucht die
Hüft-Median-Messung als Sidecar-Feld und die Klärung des Verhältnisses zu
`clipHipsDrop`, das zur Laufzeit bereits dasselbe aus anderer Richtung misst.
Bis dahin ist die Gruppe die beste verfügbare Adresse, und `bed`s Wert war
nicht „an der falschen Stelle", sondern schlicht gegen eine gelöschte Datei
geeicht.

**Neu im Gruppen-Payload: `needs_place`** (`GET /poses/groups`, und in jedem
Schreibpfad des Katalogs normalisiert):

```
groups: { <key>: { label, root_drop, default, needs_place } }
```

`needs_place: false` heißt „Posen dieser Gruppe brauchen keinen Marker": sie
werden unter „Anywhere here" angeboten, `places.assign` vergibt keinen Platz,
der Platz wird nie benannt (`place_label`/`place_phrase` bleiben leer) und ein
Paar trifft sich auf halbem Weg statt an einem Marker. Fehlt der Schlüssel,
gilt `true` — dieselbe Vorgabe, auf die der Server normalisiert. Heute tragen
`stand` und `ground` `false`, `seat` und `lie` `true`. Damit hängen die
Sonderregeln, die bisher am Literal `"stand"` klebten, an einer EIGENSCHAFT
statt an einem Namen: ein Client, der Platz-Typen anzeigt oder Marker autoren
lässt, liest das Feld und rät nicht am Gruppennamen.

**Marker mit unbekannter Gruppe.** Unverändert gilt: ein Marker, dessen Gruppe
der Katalog nicht kennt, ist kein Platz und fehlt im Payload. Neu ist, dass das
keine STILLE Löschung mehr ist — die beiden Sanitizer
(`world_ops._sanitize_markers`, `props.sanitize_markers`) und das Szenen-Rezept
melden die unbekannte Gruppe ins Log. Korrigiert wird nichts und nichts fällt
auf eine Ersatzgruppe zurück: der gespeicherte Wert bleibt stehen, es gibt nur
eine Spur, damit ein Tippfehler oder ein altes Content-Pack nicht als „leerer
Raum" statt als Meldung erscheint.

**Einmal-Migration beim Boot** (`app/core/place_group_migration.py`,
`world_kv`-Flag `migration.place_groups_v1`, nach `migrate_prop_fields_once`):
`bed`/`floor` → `lie`, `counter` → `stand` in `locations[].rooms[]
.layout.markers[]` (das Gelände ist der Raum `__ground__` und läuft im selben
Durchgang mit) und in den Prop-Sidecars (jede Variante plus defensiv das
Legacy-Feld `markers`). Dieselbe reine Funktion `rename_place_groups(markers)`
hängt im Content-Pack-Import (`content_io._sanitize_imported_location`,
`prop_field_migration.normalize_prop_sidecar`) — ein Paket von vor dieser Runde
brächte sonst `bed`-Marker in eine längst migrierte Welt zurück. Auch
`places_migration.group_for_kind` spricht jetzt das neue Vokabular; sie läuft in
jeder Welt ohne das ältere Flag `migration.places_v1` und erzeugte sonst tote
Gruppen.

`SCENE_RECIPE_VERSION` 10 → **11**: die Gruppennamen stehen im Payload und die
Glyph-Farben der Clients hängen daran; ohne Bump behielte jeder Client seine
gecachte Szene und zeichnete graue Glyphen für Gruppen, die es nicht mehr gibt.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Die reine Umbenennung: `RENAMES` bildet genau `bed`/`floor` → `lie` und `counter` → `stand` ab, `seat`/`stand` fehlen (ein Treffer-Miss heißt „nichts zu tun"), Groß-/Kleinschreibung wird gefangen, andere Felder bleiben unberührt | `scripts/smoke_platztypen.py` **[1]** |
| Die Boot-Migration in allen vier Marker-Heimaten samt Idempotenz (zweiter Lauf → None) und dem Teil-Lauf, der das Flag NICHT setzt | ebenda **[2]/[6b]** |
| Der Couch-Fall: ein gespeicherter `bed`-Marker nimmt nach der Migration eine `lying`-Pose auf, ein `seat`-Marker nicht | ebenda **[3]** |
| Die Höhe: `sleeping` auf der Bankfläche S = 0,587 → Hüfte 0,640 (`S + 0,0531`) statt −0,346 (`S − 0,9330`); Differenz 0,986 m, clipunabhängig | ebenda **[4]** |
| `needs_place: false`: kein Platz, kein Name, „Anywhere here" im `room_offer`, und ein Paar bekommt None statt `PlaceUnavailable` | ebenda **[5]** |
| Der Einschlafende im Sessel verliert seinen Sitzplatz an den `lie`-Marker bzw. gibt ihn frei | ebenda **[6]** |
| Der Import-Pfad benennt um und sagt es, statt zu schlucken | ebenda **[7]** |
| Eine unbekannte Gruppe erzeugt eine MELDUNG (beide Sanitizer, das Szenen-Rezept einmal je Komposition, die Möblierung mit Eintrag im Bestätigungsdialog) — und wird trotzdem nicht korrigiert | ebenda **[8]** |
| `code_version` == 12 | `scripts/smoke_scene_recipe.py` **[7i]** |

## C5. Wasser und Uferrelief

### Ein Wasser-Gesetz — W1 (Server) (§ A16.3 / § A16.7 / § A16.8 / § B1)

*Etappe W1 aus `development_instructions/plan-fliessgewaesser.md`. Dieser
Nachtrag **ersetzt** die Wasser-Aussagen von § A16.3 (die drei Zahlen, die
Zonen-Wasser-Stufe), die `waters`-Liste in § A16.7, den Satz „die Fläche ist
eben" in § A16.8 und die `zone_water_basis`-Erwähnung in der
`height_sig`-Zeile (§ A1.3). W2 (Client) und W3 (Admin-UI) folgen; bis W2
zeichnet der Client weiter EINE flache Platte — dafür fährt
`water_level_effective` unverändert mit.*

**DAS GESETZ, in vier Sätzen.** Wasser ist eine **ART**, kein Name und kein
Raum: `meta.water` am Terrain-Typ macht JEDE Art zur Wasser-Art, und die Art
trägt die Vorgaben `water_depth_m` (0,2…20, Default 2,0) und `shore_ramp_m`
(0…20, Default 3,0). Wasser ist eine **FLÄCHE auf der Karte**: eine gemalte
Fläche überschreibt die beiden Zahlen, setzt ihren Spiegel und wählt ihr Bett.
Der Spiegel ist ein **PROFIL**, keine Zahl: ohne Fließrichtung eine Konstante
(der See von bisher), mit einer eine entlang der Fließachse geneigte Ebene.
Und ein **RAUM hat kein Wasser mehr** — die fünfte Backstufe ist gelöscht.

#### 1. Die Art trägt die Vorgaben, die Fläche überschreibt sie

| Feld | Wo | Typ | Bedeutung |
|---|---|---|---|
| `meta.water` | **Art** | `bool` | Diese Bodenart IST Wasser. **Das EINE Prädikat** (`terrain_types.is_water_kind`) — Layer-Tabelle, Bake, Sanitizer und Lageplan fragen dieses und kein zweites. Das frühere zweite Buch (die Material-KLASSE der Surface-Bibliothek für Raumböden) ist ersatzlos weg. |
| `meta.water_depth_m` | **Art** | 0,2…20 (2,0) | Vorgabe: wie tief das Bett unter dem Spiegel liegt, sobald die Uferrampe durch ist |
| `meta.shore_ramp_m` | **Art** | 0…20 (3,0) | Vorgabe: wie weit INNERHALB des Umrisses die volle Tiefe erreicht ist. **0 ist ein WERT** (das Becken) und überlebt einen Save, wie `edge_blend_m` |
| `meta.water_depth_m` / `meta.shore_ramp_m` | **Fläche** | dieselben Klemmen | Überschreiben die Vorgabe der Art. Fehlt der Schlüssel, antwortet die Art — deshalb wird ein unlesbarer Wert GELÖSCHT und nicht auf den Modul-Default gesetzt |
| `meta.water_level` | **Fläche** | Welt-y (m) | Der Spiegel STEHENDEN Wassers. Fehlt er, leitet der Bake ihn her (Rand-Median); `save_area` friert ihn dann ein |
| `meta.water_level_up` / `_down` | **Fläche** | Welt-y (m) | Die beiden Enden eines FLIESSENDEN Spiegels. Jedes überschreibt sein eigenes Ende; ein einfaches `water_level` setzt beide |
| `meta.flow_dir_deg` | **Fläche** | 0…360, gewrappt | Die FLIESSRICHTUNG (stromabwärts) von POLYGON-Wasser. Buchstabiert wie jeder andere Yaw des Vertrags (§ A1.1): `dir = (sin θ, cos θ)`, also 0° nach +z, 90° nach +x. Sie treibt das Profil UND (ab W2) die Ripple-Scrollrichtung. Trägt die Fläche eine Linie, die sie entlangfließt, wird sie **ignoriert** (W4a) |
| `meta.flow_along` | **Fläche** | `"forward"` / `"reverse"` / fehlt | **W4a:** Fließt eine mit dem LINIENWERKZEUG gezeichnete Fläche entlang ihrer Mittellinie (`meta.stroke.points`) — in Zeichenreihenfolge oder gegen sie; fehlt der Schlüssel, steht das Wasser. Alles andere verliert den Schlüssel. Ein Fluss macht Biegungen, und eine einzelne Gradzahl kann nicht sagen, wo ein Mäander langläuft |
| `meta.flow_speed_m_s` | **Fläche** | 0…2 m/s, geklemmt, 2 Nachkommastellen | **Befund 2026-08-23 Nr. 2:** Wie schnell genau DIESE Fläche läuft. Überschreibt den `flow_speed`-Regler ihrer SURFACE-ART (Default **0,5 m/s** seit der Nutzer-Entscheidung 2026-08-25, davor 0,15, `surface_textures`), fehlt der Schlüssel, antwortet die Art. Reine OPTIK: Bake, Spiegel und Fließachse lesen ihn nicht, deshalb steht er auch nicht in `heightfield.WaterMeta`. Die Renderer bekommen ihn NICHT als Meter pro Sekunde, sondern als VERHÄLTNIS `Fläche ÷ Art` in der LÄNGE des Vertex-Attributs `aWaterFlow` (`waterFlowFactor`, `@anima/scene-render`) — der Shader rechnet `wSpeed = uFlowSpeed · wLen`, ein Material bleibt pro Art. Ohne Schlüssel ist die Länge exakt 1 (der Einheits-Tangens seit W4a), eine authorierte 0 wird auf 1e-3 geklemmt: 0 wäre die Länge, die der Shader als STEHEND liest, und stehendes Wasser driftet mit `uSpeed` = 0,25 m/s, also SCHNELLER |
| `meta.bed_kind` | **Fläche** | Art-Id | Welche Bodenart der Layer-Bake UNTER dem Wasser malt. Default: die blanke Welt (`game.default_terrain_kind`) — genau die Ersetzung, die der Client bisher selbst vornahm |

Die Art kann den SPIEGEL nicht beantworten: zwei Seen einer Art stehen auf zwei
Höhen. Alles andere darf sie.

#### 2. Das Spiegel-PROFIL — `water_level_at(x, z)`

`app/core/heightfield.WaterProfile` ist die reine Funktion, und sie fährt
additiv im Payload mit (`meta.water_profile`, siehe Nr. 4). **Seit W4a ist die
Achse eine POLYLINIE**, das Feld `axis`: Knoten `[x, z, s, level]` in
Fließreihenfolge, `s` = Bogenlänge ab dem ersten Knoten, `level` = Welt-y dort.

```
s      = Bogenkoordinate des NÄCHSTEN Punktes auf der Polylinie
         (jedes Segment mit Klemme projiziert, kürzester Abstand gewinnt)
level  = linear zwischen den beiden Knoten, zwischen denen s liegt,
         an beiden Enden geklemmt
```

* **Beide alten Gesetze sind Sonderfälle, kein Zweig daneben.** Stehendes
  Wasser ist EIN Knoten (am Flächen-Schwerpunkt): der nächste Punkt ist dieser
  Knoten, die Klemme antwortet überall sein Niveau. Ein gerader Fluss aus
  `flow_dir_deg` ist ZWEI Knoten — die Extreme des Polygons auf der Achse mit
  `level_up`/`level_down` —, und die Projektion auf dieses eine Segment IST das
  `clamp((s − s_min)/(s_max − s_min), 0, 1)` von W1, Klemme inklusive.
* **Warum überhaupt eine Polylinie:** projiziert man eine 180°-Schleife auf eine
  Gerade, liegen Ober- und Unterlauf am selben Achsenpunkt und der Spiegel der
  Biegung kann gar nicht fallen. Entlang der eigenen Linie kann er es immer.
* **Die Knoten-Niveaus einer gezeichneten Linie**: je Knoten der **Median der
  Naturhöhe über einen QUERSCHNITT** — 9 Proben senkrecht zur lokalen Tangente,
  verteilt über `width_m`/2 + Uferrampe zu jeder Seite (der Rand-Median von oben,
  lokal statt je Drittel). Danach **stromabwärts monoton** (laufendes Minimum):
  Wasser fließt nie bergauf. Erst dann gewinnt der Autor: `water_level` macht
  alle Knoten gleich (gezeichnet, aber stehend), `water_level_up`/`_down`
  ersetzen den ersten/letzten Knoten und die inneren werden **affin** in die
  neue Spanne eingepasst — ihre Form bleibt, ihre Enden werden die autorierten.
* **Die Knoten sind NICHT die Klicks** (W5b, 2026-08-24). Vor den
  Querschnitts-Medianen wird die gezeichnete Linie **nach Bogenlänge abgetastet**
  — `heightfield.WATER_AXIS_STEP_M` = 2 m, je Teilstrecke gleichmäßig in
  `ceil(Länge/Schritt)` Teile, die geklickten Punkte bleiben Knoten. Danach
  laufen die Regeln oben unverändert (Median je Knoten, laufendes Minimum,
  autorierte Enden). Zum Schluss wird die Knotenliste wieder **vereinfacht**:
  Douglas-Peucker auf `(s, level)`, Toleranz `WATER_AXIS_SIMPLIFY_M` = 0,05 m,
  je Teilstrecke mit den Klicks als festen Ankern, Abweichung **senkrecht in
  der Höhe** gemessen (genau der Fehler, den ein Leser von `water_level_at`
  sieht). Eingefügte Knoten liegen auf der geraden Teilstrecke zwischen zwei
  Klicks, ihr Wegfall kann die Achse also nicht um einen Millimeter versetzen;
  Klick-Knoten sind Biegungen und fallen nie weg. Ein Fluss über gleichmäßigem
  Gefälle liefert damit exakt die gezeichneten Punkte, ein Fluss über eine
  3-m-Kante zwei Knoten dies- und jenseits der Kante. Obergrenze
  `WATER_AXIS_MAX_KNOTS` = 256 eingefügte Knoten (darüber wächst der Schritt).
  **Grund:** mit Knoten nur an den Klicks war der Spiegel zwischen zwei Klicks
  EINE Rampe — er sank lange vor der Kante unter den Boden (Carve schnitt eine
  Schlucht) und stand lange danach in der Luft, und `waterfallsFrom` konnte die
  Kante nicht sehen, weil kein Knoten in ihrer Nähe lag. `HEIGHT_BAKE_VERSION`
  ist deshalb auf 3.
* **Die beiden Enden von POLYGON-Wasser**, wo der Autor sie offen lässt: der
  **Rand-Median des jeweiligen DRITTELS** der Achsen-Spanne — `level_up` über die
  Randproben mit `s ≤ s_min + Spanne/3`, `level_down` über die mit
  `s ≥ s_max − Spanne/3`. Ein Drittel und nicht „die zwei Extrempunkte": ein mit
  vier Ecken gezeichneter Fluss hätte je Ende genau eine Probe und nähme sein
  Niveau von einem willkürlichen Quadratmeter Landschaft.
* **Die neun Zahlen bleiben** — für einen Leser, der die Polylinie nicht kennt,
  die beste EINE geneigte Ebene: `level_up`/`level_down` sind das Niveau des
  ERSTEN und des LETZTEN Knotens, `axis_x/axis_z` der erste Knoten (bei
  Polygon-Wasser weiter der Flächen-Schwerpunkt), `flow_dir_deg` die Peilung der
  **Sehne erster → letzter Knoten** (bei Polygon-Wasser die autorierte) und
  `s_min`/`s_max` die Spanne auf dieser Sehne. Bei stehendem Wasser bleibt
  `flow_dir_deg` `null` und `s_min == s_max == 0`.

#### 3. Der Carve rechnet gegen das LOKALE Niveau

```
h = min(h, water_level_at(x, z) − water_depth_m · smoothstep(min(d_in/shore_ramp_m, 1)))
```

> **INVARIANTE 2, jetzt PUNKTWEISE.** Für jede Probe tiefer als `shore_ramp_m`
> im Polygon gilt `h_final ≤ water_level_at(x, z) − ε`, `ε = min(depth, 0,25)` —
> nicht gegen einen Mittelwert, sondern gegen den Spiegel AN DIESER STELLE.
> Jenseits der Rampe ist `smoothstep(1) = 1` exakt, das zweite Argument des
> `min` also `level_at(x,z) − depth`: arithmetisch, nicht gesampelt.

**Die rote Gegenprobe steht im Smoke** (`scripts/smoke_height_bake.py` [8h]).
Derselbe Fluss mit EINEM Spiegel auf dem Mittelniveau 5,0 lässt den Boden
stromabwärts bei 2,35 stehen, während das lokale Niveau dort 1,025 ist — die
Invariante ist um 1,575 m verletzt, und ein flacher Spiegel schneidet stromauf
durch einen Boden, der 2,65 m über ihm liegt. Der geneigte Carve antwortet an
derselben Stelle 0,025 und hält sie.

#### 4. Payload — additiv, und `water_level_effective` bleibt

`GET /world/terrain-areas` und `GET /play/terrain` liefern je Wasser-Fläche
unverändert `meta.water_level_effective` und **zusätzlich** `meta.water_profile`:

```jsonc
"meta": {
  "flow_dir_deg": 270,
  "water_level_up": 7.4, "water_level_down": 2.6,
  "water_level_effective": 5.0,          // OUTPUT: das MITTELNIVEAU des Profils
  "water_depth_effective": 1.2,          // OUTPUT: die BETT-TIEFE des Carves
  "water_profile": {                     // OUTPUT: die neun Zahlen …
    "level_up": 7.4, "level_down": 2.6, "flow_dir_deg": 270.0,
    "axis_x": 50.0, "axis_z": -30.0, "dir_x": -1.0, "dir_z": 0.0,
    "s_min": -30.0, "s_max": 30.0,
    // … und seit W4a die WAHRHEIT daneben: die Knoten [x, z, s, level] in
    // Fließreihenfolge, auf 3 Nachkommastellen. Ein Knoten = stehend, zwei =
    // die gerade Achse oben, N = die gezeichnete Linie.
    "axis": [[80.0, -30.0, -30.0, 7.4], [20.0, -30.0, 30.0, 2.6]] } }
```

**`water_level_effective` ist ab jetzt das MITTELNIVEAU** (das Mittel der beiden
Enden = das Niveau in der Mitte der eigenen Achse). Für stehendes Wasser ist es
exakt der Spiegel, der es immer war; für einen Fluss ist es die eine Ebene, die
an beiden Enden am wenigsten danebenliegt — die ehrlichste Zahl für den
FLACHEN Client, den W2 ablöst. Wer die Wahrheit will, liest `water_profile` und
wertet die Formel aus Nr. 2 selbst aus. Beides ist **Ausgabe** und wird nie in
die Autorenfelder zurückgeschrieben (der Sanitizer wirft beide auf dem Weg
hinein weg).

**`water_depth_effective` ist dasselbe für das BETT** (W4b): die Tiefe, mit der
der Carve wirklich gerechnet hat — die Vorgabe der ART, mit der Überschreibung
der FLÄCHE und den Klemmen von Nr. 1 schon angewendet (`heightfield.water_meta`).
Sie steht neben `water_level_effective`, weil sie dieselbe Art Antwort ist: das
Ergebnis einer Auflösung, die ein Client sonst ein zweites Mal implementieren
müsste. Er braucht sie, weil die **Deckkraft** einer Wasserfläche ¾ ihrer
eigenen Tiefe ist (Browser-Szene `waterPlaneMath.waterOpaqueDepthM` (E3 gelöscht),
Vertex-Attribut `aWaterOpaque`): ein 1,2-m-Fluss ist ab 0,9 m Tiefe deckend, ein
2-m-See erst ab 1,5 m — mit EINER Konstante blieb der schmale Fluss bis zur
Mitte durchsichtig. Fehlt der Schlüssel (die Fläche hat kein gecarvtes Bett),
rechnet der Client mit dem Vorgabe-See weiter.

#### 5. Der Layer-Schnitt: Wasser trägt sein BETT

Ein Wasser-Layer bleibt ein voller Layer — die Maske muss „hier ist Wasser"
beantworten, für den Unterwuchs-Filter und für jede Punktabfrage. Was er
**malt**, ist ab W1 der Boden DARUNTER:

* `surface` des Layers = die Oberfläche der **Bett-Art** (`meta.bed_kind`,
  Default: die blanke Welt). Der Wasser-Layer malt also nie die Wasser-Textur
  auf das Gelände — der Spiegel ist eine eigene Fläche darüber, und den See
  zweimal zu malen ließ die beiden gegeneinander arbeiten.
* `edge_blend_m` = die Übergangsbreite der **Bett-Art**, sobald eine autoriert
  ist; ohne autoriertes Bett bleibt es die der Wasser-Art (heutige Zahl).
* Der Tabellen-Eintrag nennt sein Bett: **`bed_kind`** (additiv, nur auf
  Wasser-Layern). Der Schlüssel eines Layers ist damit `(kind, edge_blend_m,
  bed_kind)`: **zwei Teiche einer Art auf zwei Betten sind zwei Layer.**
* Das Feld `water` jeder Tabellenzeile — Karten-Arten wie Boden-Arten —
  kommt aus dem EINEN Prädikat.
* **Die `waters`-Liste des Index ist WEG.** Es gibt keine Zonen-Wasser mehr zu
  listen. (Der laufende Client liest sie als `index.waters ?? []` und zeichnet
  dann keine Zonen-Platten mehr — kein Fehler, nur das Ende eines Features.)

#### 6. Wasser verlässt den Lageplan — ersatzlos, ohne Kompat-Leser

**Gelöscht** (keine Alias-Felder, keine Fallback-Reader):

`heightfield.ZoneWaterInput` · `ZoneWaterStamp` · `HeightModel._build_zone_water`
· `HeightModel._carve_zone` · `HeightModel.zone_water` ·
`HeightModel.zone_water_level_by_room` · der Parameter `zone_waters` aller
Bake-Einstiege · `models.heightfield.placed_zone_waters` · `zone_water_basis`
(und ihr Eintrag in `height_sig`) · `terrain_layers.waters_payload` ·
`is_water_floor` · `floor_water_meta` · `surface_classes` · die vier
Wasser-Felder von `terrain_layers.Floor` · die drei Raum-Layout-Felder
`water_level` / `water_depth_m` / `shore_ramp_m` (E5b-Regler) · das Feld
`water_level_effective` im `floor_plan` der Szene.

**Eine Boden-Art eines Raums darf keine Wasser-Art mehr sein.** Der Sanitizer
(`world_ops._sanitize_room_layout`) wirft ein solches `surfaces.floor` mit einer
Log-Zeile weg — an dem einen Schreibpfad, an dem es entstehen kann.

**Stattdessen ein VERWEIS.** Der `floor_plan`-Eintrag eines Raums, dessen
Grundriss (mehrheitlich, nach FLÄCHE) in einer gemalten Wasser-Fläche liegt,
trägt additiv:

```jsonc
{ "room_id": "pond", "polygon_world": [...], "floor_kind": "sand",
  "closed": false,
  "map_water": { "area_id": "ta_pool", "kind": "water" } }
```

**Abgeleitet beim Komponieren, nie gespeichert** — deshalb kann er nicht
hängen: verschwindet der See, verschwindet die Zeile. Mehrheit heißt STRIKT
mehr als die Hälfte (genau halb liegt nicht darauf), gemessen auf einem festen
32 × 32-Raster über der Hülle; bei Gleichstand gewinnt die SPÄTER gemalte
Fläche — das Vorrangsgesetz des ganzen Bodens (§ A16.7), nicht ein hier
erfundener Tie-Break. Raum-Semantik (Zugehörigkeit, Wahrnehmung) ändert sich
nicht.

#### 7. Signaturen

* `height_sig` hasht `water_basis()` mit den **effektiven** Zahlen (Spiegel,
  beide Enden, Fließrichtung, aufgelöste Tiefe/Rampe): eine Welt, die ihre
  Art „river" von 2 m auf 6 m dreht, ändert jedes Flussbett, ohne dass eine
  Fläche angefasst wird — und die Signatur trägt das mit. `zone_water_basis`
  ist aus dem Basis-Objekt raus.
* `layers_sig` hasht zusätzlich das **`bed_kind` je Fläche**: das Bett malt,
  also gehört es in den Schnitt, nicht in die Höhe. `surface_classes` ist raus.

#### 8. Die Beweise (§ B5a)

| Skript | was es herleitet |
|---|---|
| `scripts/smoke_height_bake.py` **[8]** | die Fließachse (Yaw-Konvention, Wrapping), die beiden Drittel-Rand-Mediane von Hand (7,4 / 2,6 aus 31 Randproben je Ende), `level_at(x) = 0,08·x + 1,0`, der Carve gegen das lokale Niveau, Art-Vorgabe gegen Flächen-Überschreibung, die ungeflaggte Art (kein Carve), Invariante 2 punktweise über 2916 Proben (schlechtester Abstand exakt die Tiefe 1,0 m), die **roten** Gegenproben gegen den konstanten Spiegel, das Einfrieren beider Enden beim Save und die neun Payload-Zahlen |
| `scripts/smoke_height_bake.py` **[8k]** | **W4a:** die Fließachse als POLYLINIE — die drei Knoten-Niveaus 10/8/6 einer Haarnadel als Querschnitts-Mediane von Hand, das Niveau am mittleren Knoten (8,0) gegen die **rote** Gegenprobe der geraden W1-Sehne (6,0: die Biegung projiziert hinter das eigene Unterlauf-Ende), Bogenlängen 101/153 und die Mitten-Niveaus 9,0/7,0, der Carve gegen das lokale Niveau, das laufende Minimum (10/11/6 → 10/10/6, seit W5b mit dem Eckknoten dort, wo die Linie wieder auf 10 fällt: 10/10/**10**/6 bei (239,4 | 300), rückwärts gezeichnet 6/6/6), autorierte Enden 12/4 über 10/8/6 → 12/8/4, `water_level` = alle Knoten gleich, `flow_along` schlägt `flow_dir_deg`, der Sanitizer der zwei Wörter und das EINE Prädikat `is_flowing` samt Settle-Pfad |
| `scripts/smoke_height_bake.py` **[8l]** | **W5b:** die Verdichtung der Achse — eine harte 3-m-Kante bei x = 41 (Höhenfläche mit `falloff_m` 0), ein mit ZWEI Klicks gezeichneter Fluss (0,0)→(100,0), Abtastung alle 2 m ⇒ Achse `[0,3] [40,3] [42,0] [100,0]`, der ganze Abfall in EINEM 2-m-Segment (Gefälle 1,5 ⇒ genau ein Wasserfall), Spiegel 10 m vor der Kante = 3,0 und 10 m danach = 0,0, Bett-Tiefe oberhalb exakt `water_depth_m`; **rote** Gegenproben der Zwei-Knoten-Rampe: 2,07 statt 3,0 (0,93 m unter den eigenen Ufern — „Wasser fast weg", Carve gräbt bis 1,07) und 1,47 statt 0,0 (1,47 m über dem Boden — „Wasserhügel"), Gefälle 0,03 ⇒ kein Fall. Zwillinge: Browser-Smoke `smoke_water_plane.mjs` (E3 gelöscht) **[4e]**, Browser-Smoke `smoke_waterfall.mjs` (E3 gelöscht) **[9]** |
| `scripts/smoke_height_bake.py` **[9]** | die Löschung der fünften Stufe **namentlich**: 17 Symbole, die Bake-Signaturen, der `waters`-freie Index, die drei Raum-Wasserfelder und die gestrippte Wasser-Boden-Art |
| `scripts/smoke_terrain_layers.py` **[13]** | Bett-Art als Layer (Oberfläche + eigene Übergangsbreite, zwei Betten = zwei Layer), die rote Probe „nichts malt die Wasser-Textur aufs Gelände", das EINE Prädikat Zeile für Zeile, und das **Kantengesetz**: dieselben zwei Rechtecke in zwei Malreihenfolgen geben die zwei Breiten |
| `scripts/smoke_scene_recipe.py` **[4w]** | `map_water` von Hand (100 % / 75 % → Verweis; 50 % / 25 % / 0 % → keiner), Letzter-gewinnt, und dass der Eintrag sonst nichts über Wasser sagt |
| `scripts/smoke_terrain_types.py`, `scripts/smoke_nav_grid.py` | Sanitizer der Art-Vorgaben bzw. der Bett-Carve unter der Laufregel |
| `scripts/smoke_water_topmost.py` | **v11:** die oberste gemalte Fläche entscheidet — Gras über Wasser ist trocken (0 statt −2, +10-m-Höhenfläche bleibt 10), Insel-Ufer mit Bett-Rampe (−0,3125 / −1,0 / −2 bei 1/2/10 m), Ring unter der Insel (sd −2/−4, bei 4,5 m nichts), Wasser über Wasser unverändert, See auf der Insel ohne Meeres-Carve (9), Weg über Fluss = Damm, keine Phantom-Wasserlinie auf gemeinsamen Landkanten, `height_sig` und `map_water` über den echten Store |

### Ein Wasser-Gesetz — W2 (Client) (§ A16.3 / § A16.7 / § A19 Nr. 5 / § G4)

> **Der MESH-Teil dieses Nachtrags ist mit Wasser v2 K-A E5 tot**
> (`liftToWaterProfile`, die Regelfläche, der Ufer-Shader `vWaterPlane`): das
> Terrain hebt und schattiert seine eigenen Wasserpixel (Nachtrag „Das
> Wasser-Raster", 7a/9/10). Was bleibt, ist die LESUNG — `waterProfileOf`,
> `waterLevelAt` und das Verbot, `water_level_effective` zu lesen —, und die
> gilt unverändert für Spielmechanik, Wasserfall-Erkennung und die
> Raster-Quelle des Servers.

*Etappe W2 aus `development_instructions/plan-fliessgewaesser.md`, die
Lese-Seite von W1 (§ C5). Er **ersetzt** dessen Satz „bis W2 zeichnet
der Client weiter EINE flache Platte", **streicht** die Zonen-Wasser-Aussagen
von § A19 Nr. 5 ersatzlos und **präzisiert** § G4 (der Spiegel ist keine
Platte mehr). Was der Server liefert, ändert W2 nicht um eine Zahl: die neun
Zahlen von W1 werden jetzt ausgewertet statt gemittelt. W3 (Admin-UI) folgt.*

**DAS GESETZ, in vier Sätzen.** Der Spiegel ist eine **REGELFLÄCHE**: jeder
Vertex des Earcuts trägt `water_level_at` seines eigenen Ortes, ein See kommt
dabei bitgleich flach heraus wie bisher. Die **Fließrichtung treibt die
Ripple**, und zwar als **Vertex-Attribut**, weil das Material der ART gehört
und die Strömung der FLÄCHE. Es gibt **EINE Wasserquelle**: die gemalten
Flächen — der Zonen-Lookup ist gelöscht, und Schwimmen rechnet gegen das
LOKALE Niveau. Und der Client **malt kein Bett mehr selbst**: er rendert die
Oberfläche, die die Layer-Tabelle nennt.

#### 1. Der Spiegel ist eine Regelfläche, keine Platte

`scene/waterPlaneMath.ts` trägt den reinen TS-Zwilling der Server-Funktion:

* `waterProfileOf(meta)` liest `meta.water_profile` — und **das ist der ganze
  Wasser-Test**. Nur eine Fläche, die das eine Server-Prädikat
  (`terrain_types.is_water_kind`) als Wasser gezählt hat, trägt ein Profil.
  Die Material-KLASSE (`isWaterClass`) wird dafür **nicht mehr befragt**: sie
  sagt, wie Wasser AUSSIEHT, und war das zweite Buch darüber, was Wasser IST.
* `waterLevelAt(profile, x, z)` ist `heightfield.water_level_at`, Zeile für
  Zeile, samt der beiden Klemmen — an den Enden liefert sie `level_up` bzw.
  `level_down` **exakt**, nicht das Ergebnis einer Interpolation mit t = 0/1.
* `liftToWaterProfile(positions, profile)` schreibt dieses Niveau in das `y`
  jedes `(x, y, z)`-Tripels. Die Masche steht danach im Ursprung; ihre Höhe
  ist absolut und darf nicht noch einmal verschoben werden.

**KEINE UNTERTEILUNG, und das ist Arithmetik, kein Geschmack.** Das Profil ist
in der Ebene linear, solange die Klemme nicht greift — und die greift nur
AUSSERHALB von `[s_min, s_max]`, das sind die Extreme des Polygons selbst.
Kein innerer Punkt erreicht den Knick, also gibt eine Regelfläche durch den
Umriss die Funktion exakt wieder. Ein 60 m langer Fluss ist eine Handvoll
Dreiecke.

**DER UFER-SHADER BLIEB UNVERÄNDERT** — das ist der Befund von W2, nicht ein
Versäumnis. `wsDepth = vWaterPlane.y − tlodHeight(vWaterPlane.xz)` liest die
Höhe seit E4 aus der GEOMETRIE, nie aus einer Uniform; die Interpolation einer
linearen Funktion über ein Dreieck IST diese Funktion, also misst er ohne eine
Zeile Änderung gegen das lokale Niveau. Genau dieselbe Eigenschaft trug schon
zwei Seen auf zwei Höhen auf EINEM Material.

#### 2. Die Fließrichtung als Vertex-Attribut

`aWaterFlow` (vec2) trägt die stromabwärtige Einheitsrichtung
(`dir_x`/`dir_z`, für stehendes Wasser `(0, 0)`) und liegt auf der Spiegel-
Geometrie, nicht in einer Uniform. **Der Grund ist die Materialbindung:**
`ground.rebuildAreas` hält genau EIN Material je Wasser-ART für die ganze
Welt; eine Uniform hätte also ein Material je FLÄCHE erzwungen, um zwei Floats
zu sagen. Auf einer Masche von einem Dutzend Vertices sind zwei Floats nichts.

Der Ripple-Patch (`@anima/scene-render` `materials.ts`) baut daraus einen
Rahmen — `wAx` stromabwärts, `wAy` quer — und legt die beiden Scroll-Vektoren
hinein. **Ohne Strömung ist der Rahmen der der Welt**, und die beiden Vektoren
sind buchstäblich die Konstanten von vorher: `A = (1, 0.6)`,
`B = −(0.8, 1.3)`. Mit Strömung laufen **beide Lagen stromabwärts**
(`A = wAx + wAy·0.6`, `B = wAx·0.8 − wAy·1.3`) und nur ihre Querkomponenten
sind gegenläufig — eine zweite Lage, die stromauf liefe, läse sich als zwei
Flüsse. Die Beträge (`√1.36`, `√2.33`) sind rotationsinvariant, `uSpeed` bleibt
also dieselben Meter pro Sekunde.

**Eine Geometrie ohne das Attribut liest `(0, 0)`** — WebGL lässt ein
ungebundenes Attribut auf seinem generischen Wert `(0, 0, 0, 1)`, den three nie
schreibt. Jede Wasserfläche, die keine Spiegelmasche der (in E3 gelöschten) Browser-Szene war (allen voran
die Böden der Admin-Vorschau), behält damit exakt ihr Aussehen.

#### 3. Eine Wasserquelle — der Zonen-Lookup ist gelöscht

**Gelöscht** (keine Alias-Felder, keine Fallback-Leser):
`waterPlaneMath.zoneWaterAt` · `zoneWaterMirrors` · `ZoneMirror` ·
`waterLevelOf` · der Zustand `ground.zoneWaters` · das Lesen von
`index.waters` · die Zonen-Schleife in `rebuildAreas` · das **Borgen** eines
beliebigen wasser-geflaggten Katalog-Eintrags für einen Raum-Bodenart-Namen ·
`@anima/scene-render` `TerrainLayerWater` und das Feld `waters` von
`TerrainLayerIndex`.

`typeAt` liest den Spiegel damit aus genau einer Schleife: die letzte
enthaltende gemalte Fläche gewinnt Art UND Niveau, und das Niveau ist
`waterLevelAt(profile, x, z)` — **das lokale**, nicht `water_level_effective`.
`floatRootY(groundY, levelAt, sink)` ist in seinem Gesetz unverändert; was sich
geändert hat, ist was hineingereicht wird. Das ist der Unterschied zwischen
einer Figur, die überall 0,6 m unter ihrer eigenen Wasserlinie hängt, und
einer, die stromab 1,92 m ÜBER dem sichtbaren Wasser schwimmt und stromauf in
1 m tiefem Wasser watet (die rote Gegenprobe im Smoke, von Hand gerechnet).

`water_level_effective` fährt weiter mit und wird vom Client **nicht mehr
gelesen**: es ist die eine Ebene für einen FLACHEN Konsumenten, und diesen
Konsumenten gibt es hier nicht mehr.

#### 4. Der Bett-Hack ist tot

`layerGround.setLayerTable` ersetzte für jede Wasser-Zeile das Bild von Layer 0
(`layer.water ? bare : layer`). Das war ein Renderer, der Boden erfindet: eine
autorierte Kies-Sohle wurde auf die Default-Art der Welt zurückgeflacht. Seit
W1 IST `surface` einer Wasser-Zeile schon die des Bettes und `bed_kind` nennt
die Art dazu, also entfällt die Ersetzung ersatzlos. Wo der Client die ART
statt der Oberfläche braucht (Farb-Fallback, Meter je Kachel), fragt er
`layer.bed_kind || layer.kind`. `bed_kind` ist zusätzlich Teil des `layerKey`,
denn zwei Teiche einer Art auf zwei Betten sind zwei Zeilen mit zwei Bildern —
ohne das im Schlüssel bliebe das Slice-Array der alten Welt stehen.

#### 5. Der Lageplan sagt nur noch Bescheid

Ein `floor_plan`-Eintrag kann `map_water {area_id, kind}` tragen (W1 § 6). Der
3D-Client liest es **absichtlich für nichts**: Raum-Semantik (Zugehörigkeit,
Mitte, Stände, Pulk) kommt weiter aus `polygon_world`, Boden und Spiegel malt
die KARTE. Eine Fläche zu unterdrücken gibt es nicht, weil Stockwerk 0 seit E5a
ohnehin keine eigene malt. Das Feld `water_level_effective` von `SceneFloor`
ist **ersatzlos gestrichen** — der Server sendet es seit W1 nicht mehr, W3 hat
den letzten Leser (die Admin-Lageplan-Vorschau) entfernt, und der Typ nennt es
seitdem nicht mehr.

#### 6. Die Beweise (§ B5a)

| Skript | was es herleitet |
|---|---|
| Browser-Smoke `smoke_water_plane.mjs` (E3 gelöscht) **[1]** | dass das PROFIL die einzige Wasserfrage ist: Mittelniveau allein ist keines, autoriertes Niveau keines, eine Zahl kaputt = kein Profil |
| **[4]** | der Fixture-Fluss von Hand: Achse durch den Schwerpunkt (50, −30), `dir = (−1, 0)` aus 270°, `s_min/s_max = ∓30`, `level(x) = 0,08·x + 1,0` an sechs Stellen, beide Klemmen **exakt**, der See als entartete Spanne, der Flow-Vektor |
| **[5]** | die geneigte Masche: vier Ecken auf 2,6 / 7,4 / 7,4 / 2,6 (4,8 m Gefälle auf 60 m), die Linearität an Hälfte, Viertel und ⅞ der Kante, und der See **bitgleich** flach (`Object.is`) samt `level + 0 == 0 + level` |
| **[6]** | Schwimmen am lokalen Niveau: Bett `0,08·x`, Tiefe überall 1,0 m, Wurzel/Körper bei x = 26/50/74 — und die **roten** Gegenproben des flachen Mittelniveaus (1,92 m über dem sichtbaren Wasser stromab, Waten stromauf, ein Watet/Schwimmt-Umschlag bei genau x = 55, den es in Wahrheit nirgends gibt) |
| **[7]** | der Ufer-Shader auf der Schräge: Alpha 20/27 an jedem x — und **rot**, dass die flache Platte oberhalb x = 62,5 negative Tiefe hätte und ganz weggeworfen würde |
| **[8]** | die Löschung **namentlich**: acht Symbole dürfen in den Quellen der Browser-Szene (E3 gelöscht) und `packages/scene-render/src` in keiner Nicht-Kommentar-Zeile mehr stehen, `SceneFloor.water_level_effective` eingeschlossen — und `map_water` steht an seiner Stelle |
| **[9]** | die Ripple-Richtung: der stehende Fall ergibt exakt die alten Konstanten, 0°/90°/270° geben beide Lagen stromabwärts mit gegenläufiger Querkomponente, und die Beträge bleiben rotationsinvariant |
| `native/tests/Derivations/layer_cut.md` **[7b]** | der Bett-Fall: die Ersetzung ist weg, das Slice kommt aus `layer.surface`, Farbe und Kachelmaß fragen `bed_kind`, und `bed_kind` steht im `layerKey` |
| Browser-Smoke `smoke_surface_patch.mjs` (E3 gelöscht) | **rot**: keine Bibliotheksfrage entscheidet mehr über Wasser |

### Kein Relief am Wasserrand, und der Spiegel folgt seiner Achse überall — W5d (§ A16.3 / § G4)

> **ÜBERHOLT — beide Hälften.** Der Client-Teil (Abschnitt 2,
> `subdivideRibbonByAxis`) ist mit Wasser v2 K-A E5 gelöscht: es gibt kein
> Spiegel-Mesh mehr, das man in Streifen schneiden könnte; das Terrain tastet
> den Pegel pro Vertex aus dem Raster ab. Der SERVER-Teil (Abschnitt 1, das
> reliefreie Band am Wasserrand) ist mit **K-A E6** zurückgebaut
> (`HEIGHT_BAKE_VERSION` 8, Nachtrag „Der Rückbau der Ufer-Wächter" am Ende
> dieses Dokuments): das Relief läuft wieder bis an die Wasserlinie, und die
> Rand-Hälfte von § G4 ist dort neu geschrieben. Was hier steht, ist der
> BEFUND, der zum Kragen führte — er gilt als Beschreibung des alten Defekts
> weiter, die Regel nicht mehr.

*Befund des Users nach Bake v4 + W5c: „Es sind noch immer Löcher zwischen
Wasser und Land." Zwei getrennte Ursachen, beide numerisch überführt, beide an
ihrer eigenen Stelle behoben. Screenshot-frei gemessen (§ B5a).*

#### 1. Server: das Mikro-Relief endet am Wasser (`HEIGHT_BAKE_VERSION` 4 → 5)

Der Spiegel einer Fläche ohne autorierten Pegel ist der **Median der
Naturhöhen am eigenen Umriss**. Ein Umriss, der um ±1 m Mikro-Relief
schwankt, hat damit die HÄLFTE seines Umfangs ÜBER dem eigenen Wasser — und
die Bankklemme (v4) kann das nicht reparieren, weil sie nur hebt. Gemessen auf
der Fixture von `scripts/smoke_height_bake.py` **[11]**: 1,344 m Spannweite
über einen einzigen See, der höchste Randpunkt **0,466 m über seinem eigenen
Spiegel**, und das gezeichnete Gelände stand schon auf dem **feinsten** Gitter
(2 m) 0,389 m über dem Spiegel INNERHALB des Polygons.

Neu (`HeightModel._relief_weight`): das Mikro-Relief wird mit einem Gewicht
multipliziert, das **0 innerhalb des Polygons und auf dem Umriss** ist und über
das `shore_ramp_m`-Band nach außen per `smoothstep` auf 1 zurückkommt — dieselbe
Kurve und dieselbe Breite, die das Bett INNEN benutzt. Bei überlappenden Bändern
gewinnt das kleinste Gewicht; `shore_ramp_m = 0` (das Becken) verblasst außerhalb
nichts.

> **DIE RAND-SCHRANKE, konstruktiv.** Eine Probe im Polygon wird aus den vier
> Ecken IHRER Gitterzelle gezeichnet, die höchstens `step` Meter entfernt
> liegen. Für `step ≤ shore_ramp_m` liegt jede dieser Ecken damit entweder im
> Polygon (Carve: `h ≤` Spiegel) oder im reliefreien Band, wo der Boden die
> Flächenhöhe plus Klemme ist — das gezeichnete Bild ist eine Konvexkombination
> davon und steht also höchstens um `WATER_BANK_LIP_M` (0,1 m) über dem
> Spiegel. Das ist die Rand-Hälfte von § G4; Invariante 2 oben bleibt die
> Tiefen-Hälfte.

**Die Bankklemme bleibt** — sie fängt jetzt genau das, was das Relief nicht
mehr macht: HÖHENFLÄCHEN, die den Spiegel unterlaufen (Fixture [10]: Ufer bei
−0,4 unter einem Spiegel bei 1,0, Hub 1,5 m). Ohne Relief am Rand ist sie kein
zweites Buch mehr, sondern der einzige.

#### 2. Client: die Streifen des Spiegel-Meshes sind eine ARRANGEMENT, kein Rest

W5c teilte die Maske mit einem laufenden REST: der stromaufwärtige Teil jeder
Querlinie war ein fertiger Streifen, nur der stromabwärtige wurde weiter
geschnitten. Eine Halbebene ist UNENDLICH — bei jeder Maske, die sich zurück
biegt (jeder Fluss mit einer Kurve), enthält der „stromauf"-Teil einer frühen
Querlinie deshalb auch die Scheibe des fernen Arms, die zufällig auf dieser
Seite liegt, und die Regelfläche darüber trägt ein Niveau vom falschen Ende des
Flusses hinein. Dieselbe Asymmetrie erzeugte **T-Vertices**: eine spätere
Querlinie teilt nur noch die Reste, während der schon fertige Streifen dieselbe
Sehne ganz behält — eine Seite zeichnet die Sehne, die andere den Teilungspunkt.

Neu (`waterPlaneMath.subdivideRibbonByAxis`): jede Querlinie wird JEDEM Stück
angeboten; ein Stück, das sie sauber schneidet, wird durch seine beiden Hälften
ersetzt, ein Stück, das sie verfehlt oder nur streift, bleibt ganz. Die Stücke
kacheln die Maske weiterhin exakt, es geht keines verloren, und es gibt keinen
T-Vertex mehr, weil jede Linie beide Seiten jeder Sehne teilt.

Gemessen (Browser-Smoke `smoke_water_plane.mjs` (E3 gelöscht) **[5d]**, 8-m-Fluss mit
90°-Knick, 61 Knoten, 15 360 Proben; Metrik ist triangulierungs-UNABHÄNGIG: die
Ebene durch drei gehobene Ecken eines Stücks gegen `waterLevelAt`):

| Regel | Ecke von der eigenen Ebene | Fläche gegen `waterLevelAt` |
|---|---|---|
| laufender Rest (W5c) | 0,1168 m | **0,3229 m** bei (56, 20) |
| Arrangement (W5d) | 0,0322 m | **0,0322 m** bei (54, 2) |

Der Rest von 0,0322 m ist nicht das Mesh: (54, 2) ist die INNENSEITE der Kurve,
wo `waterLevelAt` selbst springt (eine Haaresbreite links projiziert auf den
Ost-Schenkel, rechts auf den Nord-Schenkel, und deren Bogenkoordinaten liegen
zwei halbe Bandbreiten auseinander). Der Schnitt landet AUF dem Sprung — mehr
kann eine Fläche nicht, und es ist derselbe Sprung, mit dem die Bake das Bett
gegraben hat. Kosten: ein Stück je Knoten (255 Stücke für einen 256-Knoten-
Mäander, 15 ms), Deckel `WATER_STRIP_MAX` = 1024.

### Das reliefreie Band bekommt sein eigenes Maß — W5e (Server) (§ A16.3 / § G4)

> **ÜBERHOLT durch Wasser v2 K-A E6** (`HEIGHT_BAKE_VERSION` 8, Nachtrag „Der
> Rückbau der Ufer-Wächter" am Ende dieses Dokuments): das reliefreie Band UND
> die Bankklemme sind gelöscht, weil der Terrain-Vertex auf `max(h, w_level)`
> gehoben wird und beide Defekte damit im Renderer beantwortet sind. Die Zahlen
> unten bleiben als Beleg dafür lesbar, warum ein 1-m-Band nichts ausrichtete;
> die Regel und die Konstante gibt es nicht mehr.

*Befund des Users nach Bake v5: „die Wellen des angrenzenden Geländes am Rand
des Wassers" sind KOMPLETT unverändert. Der Nachtrag **ersetzt** die Breiten-
Aussage von W5d Nr. 1 (die Regel selbst bleibt); der Client ändert sich nicht.
`HEIGHT_BAKE_VERSION` **5 → 6**.*

#### Die Zahl, die es überführt

W5d hat das Mikro-Relief am Wasser ausgeblendet und dafür das **`shore_ramp_m`**
der Fläche als Bandbreite genommen — mit der Begründung, die zwei Hälften eines
Ufers sollten eine Zahl teilen. Genau das war der Fehler: die beiden Zahlen
beschreiben verschiedene DINGE. Der Rampenwert sagt, wie schnell das BETT fällt;
das Band muss sagen, wie weit eine WELLE des Nachbargeländes niedergehalten
wird. Die Saat-Art `river` deklariert 1,0 m Rampe (`shared/terrain/types.json`),
`water` nimmt die 3,0 m Vorgabe — die autorierte Welle einer Wiese ist typisch
**16 m** lang. Ein 1–4-m-Band liegt damit INNERHALB einer einzigen Flanke.

Gemessen auf der Fixture von `scripts/smoke_height_bake.py` **[11h]** (See
(0,0)–(40,40), Wiese Amplitude 1,0 / Welle 16, Probe 8 m östlich des Umrisses):

| Bandbreite | Gewicht 1 m vom Umriss | Kamm 8 m draußen | Schlimmstes im 4-m-Kragen |
|---|---|---|---|
| 1 m (Saat `river`) | **1,0** | **0,968 m** | 0,772 m |
| 3 m (Vorgabe `water`) | 1,0 | **0,968 m** | — |
| 4 m (Fixture W5d) | 1,0 | **0,968 m** | — |
| **16 m (v6)** | **0,0112** | **0,484 m** | **0,121 m** |

Dreimal dieselbe Zahl: das Band hat den Kamm nie berührt, es hat nur den letzten
Meter der Flanke umgeformt. Vom Wasser aus ist das exakt „nichts hat sich
geändert".

#### Die Regel (eine, `HeightModel._relief_weight`)

    Band = max(shore_ramp_m, RELIEF_SHORE_FADE_M)      RELIEF_SHORE_FADE_M = 16 m

`RELIEF_SHORE_FADE_M` ist **eine Flanke der Standardwelle**
(`models.terrain.DEFAULT_RELIEF_WAVE_M` 32 / 2, im Smoke gegen diese Konstante
geprüft, damit die beiden nicht auseinanderlaufen). Eine Welle steigt über eine
Flanke und fällt über die nächste; ein Band, das kürzer als eine Flanke ist,
kann eine Flanke nur eindellen. Das `max` sorgt dafür, dass das relieffreie Band
nie INNERHALB des Bankklemmen-Bandes endet.

**Bewusst NICHT die Welle der Nachbarfläche selbst.** Erstens spränge die
Bandbreite an jeder Grenze zwischen zwei Reliefflächen, und ein Sprung im
Gewicht ist eine Stufe im Boden — ein Uferdefekt gegen einen Naht-Riss getauscht.
Zweitens geht `relief_wave_m` bis 200 m: ein Fluss durch eine hügelige Welt
planierte dann einen 100-m-Korridor an beiden Ufern. Drittens braucht eine lange
Welle gar kein breites Band — über 16 m einer 200-m-Welle steigt der Boden nur um
etwa `Amplitude · 16/100`, das Band entlässt sie also von selbst sanft.

**Kein Ausschalter mehr.** `shore_ramp_m = 0` heißt weiterhin „Becken mit einer
Stufe als Ufer" und betrifft nur das BETT (Carve unverändert geprüft, [11e]);
für das Relief der Nachbarfläche sagt diese Null nichts. Die Regel des Users ist
ohne Ausnahme formuliert.

**Wer das Relief autoriert, ist egal** ([11i]): das Gewicht ist Geometrie gegen
den WASSER-Umriss und wird in `natural()` auf das fertige Rauschen angewandt —
die Wiese nebenan, der Wald jenseits des Flusses und eine zweite Fläche über dem
Wasser selbst werden vom selben Band verblasst.

#### § G4, Rand-Hälfte: die Schranke wird nur besser

Eine Probe im Polygon wird aus den vier Ecken ihrer Gitterzelle gezeichnet; eine
Ecke AUSSERHALB liegt höchstens `step·√2` vom Umriss. Damit gilt (Fixture ohne
Höhenfläche):

    gezeichnet − Spiegel ≤ max(WATER_BANK_LIP_M, Amplitude · smoothstep(step·√2 / Band))

Der zweite Term fällt monoton in `Band` — ein breiteres Band kann die Schranke
nur senken. Auf dem 2-m-Gitter: `1,0 · smoothstep(2,83/16) = 0,083 m`, unter der
Lippe (0,1 m) und damit **konstruktiv**, wo das 4-m-Band von v5 rechnerisch
0,786 m zuließ und nur die Messung es rettete. Gemessen (**[11g]**):

| Gitter | v6 gezeichnet über dem Spiegel | ohne Verblassen (rot) |
|---|---|---|
| 2 m | 0,0828 m (≤ Lippe, konstruktiv) | 0,3892 m |
| 4 m | 0,0918 m (≤ Lippe) | 0,4260 m |
| 8 m | 0,0979 m (≤ Lippe) | 0,4463 m |
| 16 m | 0,2069 m (jenseits der Konstruktion) | 0,3571 m |

#### Erreicht die Änderung eine laufende Welt?

Ja, und das ist geprüft statt angenommen (**[11j]**): `height_sig()` hasht
`code_version` = `HEIGHT_BAKE_VERSION`, die Signatur bewegt sich also allein
durch den Versionssprung; `get_field()` nimmt die gespeicherte Rasterzeile aus
`world_heightfield` NUR bei `stored.sig == sig`; die Kacheln, die der Client
zeichnet, werden per Konstruktion nie persistiert (`get_tile`), und der Client
holt Übersicht wie Kacheln neu, sobald `height_sig` im Worldmap-Payload springt.
Es gibt kein zwischengespeichertes Artefakt, das den Neustart überlebt.

---

### Das Wasser-Raster — Wasser v2, K-A E1/E2 (§ A16.5 / § G2 / § G4)

**Entschieden (User 2026-08-24):** `recherche-wasser-v2.md` § 4 **K-A** —
„Wasser wird eine Bodenart". Der Umbau läuft in sechs Etappen
(`plan-wasser-v2-ka.md`); **hier stehen E1 (Server) und E2 (Client)**. Der
Wasserspiegel wird damit vom **gebauten Mesh** zum **abgetasteten Feld**. Was in
diesem Nachtrag steht, ist additiv: die Polygon-Meshes von § A16.8 zeichnen
unverändert weiter, der Terrain-Shader ist nicht angefasst, und `h_final`
bewegt sich um keinen Millimeter.

`HEIGHT_BAKE_VERSION` **6 → 7**. Nicht weil die Höhen anders herauskämen — der
Spiegel war immer schon Eingabe des Carve und wird jetzt zusätzlich
ausgeliefert — sondern weil die Kachel-NUTZLAST eine Funktion des Codes ist und
eine v6-Kachel gar kein Wasserfeld hat. Der Sprung ist das Einzige, was eine
laufende Welt zum Nachladen bringt (§ „Erreicht die Änderung eine laufende
Welt?").

#### 1. Die Auslieferung — zweites Feld derselben Kachel

Kachelindex, Signatur, Cache, Stapelgröße und die Statistik-Persistenz sind
**unverändert wiederverwendet**. Eine Kachel trägt zusätzlich:

```jsonc
"water": {
  "level":  [[float|null, …], …],   // 129 × 129, Weltmeter; null = trocken
  "flow_x": [[float, …], …],        // optional, siehe unten
  "flow_z": [[float, …], …]
}
```

- **Der Schlüssel FEHLT**, wenn die Kachel keinen Tropfen Wasser trägt — was
  die meisten Kacheln der meisten Welten sind. Kein leeres Raster, keine Zeile
  Nullen: dieselbe Aussage, die eine nicht indizierte Kachel über die Höhe
  macht.
- **`null` ist die einzige Maske.** `level[j][i]` ist der lokale Spiegel am
  selben Stützpunkt, den `heights[j][i]` beschreibt — oder `null`, wenn dort
  kein Wasser steht. Es ist NICHT der Umriss (siehe Dilatation).
- **`flow_x`/`flow_z` fehlen GEMEINSAM**, wenn die ganze Kachel keinen Fluss
  hat. Ein stehendes Gewässer hat eine Ein-Knoten-Achse und damit exakt (0, 0)
  überall; zwei Gitter Nullen würden die Kachel verdoppeln, um nichts zu sagen.
  Abwesenheit liest sich als „(0, 0) überall".
- Rundung: `level` auf 3 Nachkommastellen wie `heights`, die Fließkomponenten
  auf 6 wie `dir_x`/`dir_z` des Profils.

#### 2. Die drei Regeln des Rasters (`HeightModel.water_at`)

```
level(p) = water_level_at(profile, p)     des OBERSTEN Wassers über p
flow(p)  = water_flow_at(profile, p) · Faktor            desselben Wassers
bedeckt  = INNERHALB des Umrisses ODER innerhalb WATER_RASTER_DILATION_M
```

**„Oberstes" ist die Regel des Bodens** — die zuletzt gemalte Fläche gewinnt,
dieselbe, mit der `_kind_at` die Bodenart auflöst. Seit v11 gilt sie auch gegen
LAND: ist die oberste Fläche über `p` eine Nicht-Wasser-Art, ist `p` trocken;
„innerhalb des Umrisses" heißt dann „im offenen Teil", und `sd` wie die
Dilatation messen gegen die Wasserlinie (siehe den v11-Kasten beim Carve). **Innen schlägt dilatiert**,
in zwei Durchgängen: der Ring außerhalb eines Flusses ist eine Filter-Reparatur
und keine Autorenschaft, also muss ein Punkt, der wirklich in einem See liegt,
den See lesen, auch wenn ein später gemalter Fluss dorthin reicht.

**Der Wert im Ring ist die FORTGESETZTE Funktion**, nicht der nach außen
getragene Randwert. `water_level_at` ist überall definiert (Projektion auf eine
Polylinie plus Klemme), also bekommt ein Ringpunkt den Spiegel, den das Profil
dort hätte — und genau das macht die bilineare Mischung INNERHALB des Umrisses
exakt. Bewusst NICHT die Regel der Bankklemme (die liest den Pegel am NÄCHSTEN
UMRISSPUNKT): die Klemme ist eine Aussage über den BODEN neben dem Wasser und
darf kein Endniveau seitwärts über die Landschaft tragen, dies ist die
analytische Fortsetzung eines Feldes.

#### 3. Die Dilatationsregel — zwei Gitterschritte, und die Zahl ist eine Diagonale

`WATER_RASTER_DILATION_STEPS = 2`, also **4 m** bei `TILE_STEP_M` = 2 m.

Sei `P` ein Punkt INNERHALB eines Umrisses. Ein bilinearer Lookup bei `P` mischt
die vier Ecken der Gitterzelle, in der `P` liegt. Liegt eine Ecke `C` außerhalb
des Umrisses, dann schneidet die Strecke `P→C` den Umriss in einem `Q`, also

```
d(C, Umriss) ≤ |CQ| ≤ |CP| ≤ eine Zelldiagonale = √2 Schritte = 2,8284 m
```

**Ein Schritt deckt das nicht** (eine diagonale Ecke kann 2,83 m draußen
liegen), **zwei decken es strikt**. Damit gilt konstruktiv: *jeder Punkt
innerhalb jeder Wasserfläche liest vier definierte Ecken auf dem Basisgitter.*
Ein `NaN`/`null` bedeutet **trockener Boden**, nie eine Lücke in den Daten.

**Die Garantie gilt dem Basisgitter allein**, und das ist bewusst so. Die
Mip-Pyramide des Clients dezimiert das Raster, der Ring ist also 2 Texel breit
auf Stufe 0, eines auf Stufe 1 und darüber keines mehr — während dasselbe
Diagonalargument auf jeder Stufe √2 **Texel** verlangt, d. h. 46 Basisschritte
(92 m) auf der 64-m-Stufe. Einen Spiegel 92 m ins Land zu malen würde „das
oberste Wasser über diesem Punkt" zu einer Aussage über Boden machen, den
niemand Ufer nennt — für eine Stufe, auf der ein 6-m-Fluss ohnehin keine eigene
Stützstelle mehr hat. Was eine grobe Stufe am Ufer falsch macht, deckt die
Fragment-MASKE (E4), nie ein Loch im Boden.

#### 4. Die Fließregel — der Server ist jetzt die Quelle

`water_flow_at(profile, x, z, faktor)` ist die Zeile-für-Zeile-Übernahme von
Browser-Szene `waterPlaneMath.waterFlowAt` (E3 gelöscht): Achsentangente, an jedem Knoten
über ein Fenster `min(halbe Vorstrecke, halbe Folgestrecke, 4 m)` kosinus-
geblendet, am Knoten selbst exakt die normierte Winkelhalbierende. Die Regel
wandert mit dem Mesh, das sie pro Vertex auswertete; die Zahlen bleiben
identisch (Zwillingsprüfung: `scripts/smoke_height_bake.py` [12c] — der Client
hat mit K-A E5 keinen zweiten Leser mehr, die Handrechnung steht seither
vollständig in dessen Docstring).

**Die LÄNGE ist der Fließ-Faktor** — die eigene Geschwindigkeit der Fläche geteilt
durch den `flow_speed`-Regler ihrer ART (`heightfield.water_flow_factor`, der
Zwilling von `@anima/scene-render waterFlowFactor`). Eine Fläche ohne eigenen
Wert antwortet exakt 1, das Raster trägt dann die reine Einheitstangente.
Warum ein Verhältnis und nicht die absolute Geschwindigkeit: der Regler der ART
ist eine MATERIAL-Zahl, und eine Fläche darf nur skalieren, was das Material
schon trägt.

#### 5. Signatur und Statistik

- **`height_sig` deckte die Wasser-Eingaben bereits** (`water_basis`: Polygon,
  Pegel, Endniveaus, Bearing, `flow_along`, Linie, Breite, Tiefe, Uferrampe) —
  **mit zwei Lücken, die dieser Umbau geschlossen hat**: `meta.flow_speed_m_s`
  der Fläche und der `flow_speed`-Regler ihrer Art waren bis hierher reine
  Optik, von niemandem gehasht. Jetzt SCHIFFT die Kachel den Fließvektor, also
  sind beide Bake-Eingaben und stehen in `water_basis`. Sie sind die einzigen
  Einträge dieser Signatur, die `h_final` um keinen Millimeter bewegen.
- **`world_height_tile_stats` bleibt gültig.** `min`/`max`/`err` werden
  ausschließlich von `heights` abgelesen (`tile_stats_from`), und der Pegel
  ändert `h` nicht — die Zeilen bleiben also wahre Aussagen über ihr Raster.
  Sie werden trotzdem neu berechnet, weil die Signatur (ihr Schlüssel) sich mit
  `HEIGHT_BAKE_VERSION` bewegt; das ist der normale Weg und keine Migration.

#### 6. Die gemessene Zahl: muss das Wasser-Raster feiner als 2 m sein?

**Nein.** Gemessen auf der Haarnadel-Fixture (`smoke_height_bake.py` [8k]/[12d];
drei Klicks A(150,300) → B(249,280) → C(201,260), 6 m breit, Maske
(140,250)-(300,315)), bilinear gelesen gegen `water_level_at` an 321 × 321
Proben innerhalb der Maske:

| Gitter | größte Abweichung | davon auf „glatten" Zellen |
|---|---|---|
| **2 m** | **3,4347 m** | **0,0177 m** |
| 1 m | 3,3638 m | 0,0088 m |
| 0,5 m | 3,5273 m | 0,0015 m |

„Glatt" heißt: alle vier Zellecken UND die Probe projizieren auf dasselbe
Achsensegment, es läuft also keine Mittelachse durch die Zelle.

**Die Lesart, und sie ist eindeutig:**

1. Auf ihrem eigenen Gitter ist das Raster nicht „nah an" der Funktion, es IST
   sie — Abweichung exakt 0 an jedem Stützpunkt.
2. Die 3,4 m sind ein **Sprung von `water_level_at` selbst**. An der Innenseite
   einer Haarnadel projiziert ein Punkt eine Haaresbreite links auf Schenkel 1
   und rechts auf Schenkel 2; die Bogenkoordinaten unterscheiden sich um fast
   die ganze Kehre. Gemessen fällt der Pegel bei z = 277,727 zwischen
   x = 225,80 und x = 225,90 von 8,4414 auf 7,1463 — **1,2951 m über zehn
   Zentimeter**. Halbieren und Vierteln des Gitters ändert die Zahl nicht
   (3,36 / 3,53): *keine Auflösung löst einen Sprung auf.*
3. Fern der Mittelachse ist das 2-m-Raster **auf 1,8 cm genau** und verhält
   sich wie eine bilineare Lesung muss — zweiter Ordnung im Schritt
   (0,0177 → 0,0088 → 0,0015).

Ein feineres Wasser-Raster kauft also nichts. Der Rest ist eine Unstetigkeit
des autorierten Spiegels und Sache der Fragment-Maske (E4), nicht der
Payload-Auflösung. (Der W5d-Wert 0,0322 m stammt von der Bogen-Fixture von
`smoke_water_plane.mjs` [5d] und beschreibt dieselbe Klasse: die Kante landet
AUF dem Sprung, was das Beste ist, was eine Fläche kann.)

#### 7. Client (E2) — Pyramide, Zwilling, Dezimierung

- Browser-Szene `waterRaster.ts` (E3 gelöscht) hält das Feld je Kachel
  (`WaterRaster`), wandelt `null` an der Wire-Grenze EINMAL in `NaN` und liefert
  `rasterLevelAt` / `rasterFlowAt`. Die Leiter hat **keine Übersichts-Sprosse**:
  das Übersichtsgitter trägt kein Wasser, also ist ein Punkt außerhalb der
  geladenen Kacheln „hier ist kein Wasser bekannt".
- **Die maskierte Mischung** (`waterBilinear`): eine Ecke mit Gewicht 0 wird
  NICHT gelesen. Reines Fließkomma würde ihr `NaN` über `NaN · 0 = NaN`
  weitertragen — und das ist kein Rundungsdetail: die Pyramide wird AN den
  Gitterpunkten gefüllt (`tx = 0`), der Ring verlöre also sein äußerstes Texel,
  die Dilatation fiele von 2 auf 1 Schritt und damit unter das √2, das die
  Garantie oben braucht. Ergebnis: Löcher im Wasser entlang eines Gitters von
  Linien.
- **Die Wasser-Pyramide ist `buildPyramid`**, ohne eigene Regel:
  - **Dezimierung = TEILMENGE, kein Mittelwert.** Der Spiegel ist stückweise
    LINEAR, also IST jeder zweite Stützpunkt der Spiegel auf dem groben Gitter
    — dasselbe Argument, das § G2 für die Höhen führt. Ein Boxfilter erzeugte
    eine Fläche, die kein Profil beschreibt, und verschmierte das Ufer (er
    mischte am Randtexel den Pegel mit seinem dilatierten Nachbarn). `min` wäre
    ebenso eine andere Fläche und ist unnötig: unter K-A wird der Boden auf
    `max(h, level)` gehoben, der Spiegel muss nicht pessimistisch sein.
  - **Ein grobes Texel ist genau dann Wasser, wenn sein eigenes Basistexel es
    ist.** Die Maske dezimiert MIT dem Pegel, weil sie der Pegel IST (`NaN`).
    Jede andere Regel („Wasser, wenn EINES der vier", „…wenn ALLE vier") wäre
    ein zweites Buch darüber, wo das Wasser steht.
- `wlevelAt(pyr, x, z, k)` ist der CPU-Zwilling des GLSL, das E3 neben
  `tlodHeight` gestellt hat (`tlodWaterAt`); die Uniformen `uTlodWater`,
  `uTlodWaterGeom`, `uTlodWaterLevel` sind gebunden und aktuell und werden seit
  E3 **von der Wasser-Variante des Terrain-Programms gelesen** (Punkt 7a). Es
  gibt **keinen FERN-Zwilling** (Punkt 7 oben).

#### 7a. Client (E3) — der Vertex-Hub, als ZWEITE Materialvariante

Der Terrain-Vertex landet auf `y = max(h, w_level)`, wo das Raster einen Pegel
hat. Vier Entscheidungen, alle in Browser-Szene `terrainLod.ts` (E3 gelöscht):

- **Zwei Programme, nicht eines.** Die Risiko-Regel aus `recherche-wasser-v2.md`
  § 4 K-A ist bindend: trockener Boden darf für das Wasser nichts zahlen. Der
  Besitzer baut deshalb ZWEI Materialien durch dieselbe Kette
  (`ground.rebuildBase`), `patchTerrainLod(mat, water)` hängt den Hub nur an
  eines davon, und der `customProgramCacheKey` des trockenen bleibt Zeichen für
  Zeichen `…+terrain-lod` — three gibt ihm damit dasselbe `WebGLProgram` wie
  vorher. Gezeichnet wird als zweiter Draw-Call aus einem zweiten
  Instanz-Puffer, dessen Mesh KIND des trockenen ist (Sichtbarkeit und Lebens-
  dauer bleiben „das Terrain", ganz).
- **Das Tor ist die Kachelliste des Wasser-Rasters** (`nodeHasWater`): ein Stück
  bekommt die Hub-Variante, wenn sein GESCHLOSSENES Rechteck eine Kachel mit
  `water`-Feld berührt — `floor((x + size) / tile_m)`, ohne das `− 1e-6` von
  `nodeBounds`. Damit gehört ein von zwei Stücken geteilter Vertex zu BEIDEN
  Kachelspannen, beide laufen durch dasselbe Programm, und ein Riss an der Naht
  ist konstruktiv unmöglich. (Der Server garantiert die andere Hälfte: eine
  Kachel ohne `water`-Schlüssel hat in ihrem ganzen Fenster inklusive Rändern
  keinen nassen Stützpunkt — `water_raster` antwortet sonst nicht None.)
- **Der max wird PRO STUFE genommen, der Morph über das Paar**:
  `y = mix( max(h₁,w₁), max(h₂,w₂), f )`, jede Lesung an ihrem eigenen
  `nodeStep · 2^k`. Die andere Reihenfolge (erst die Spiegel mischen, dann ein
  max) springt am Ufer um `level − h`, sobald `f` die 0 verlässt, weil die
  maskierte Mischung eines nassen mit einem trockenen Texel für jedes Gewicht
  > 0 trocken ist — gemessen 0,25 m auf der Ufer-Fixture.
- **λ wird NIE gehoben.** `tlodMorphAt` misst weiter gegen `tlodHeight(p, 0.0)`,
  also lesen beide Varianten dieselbe Morph-Koordinate und setzen einen
  geteilten Vertex auf denselben Punkt.
- **Trockentest ist `( w > h ) ? w : h`, nie `max()`**: das Sentinel ist das
  `NaN` aus der Textur, und GLSL legt nicht fest, welchen Operanden `max` bei
  einem NaN liefert.
- **Statistik unangetastet.** `min`/`max`/`err` bleiben höhenrein (Punkt 5). Der
  gehobene Spiegel kann über die Box eines Knotens ragen (höchstens um die
  Wassertiefe dort) — das kostet nur LOD-DISTANZ, seit der Frustum-Cull weg ist,
  und `|max(a,b) − max(c,d)| ≤ max(|a−c|,|b−d|)` hält den Stufenfehler unter
  `max(err_h, err_w)`; der Carve schreibt die Spiegel-Variation ohnehin in das
  Bett, ein gehobener Spiegel ist also FLACHER als das Bett, das er deckt.
- **Die Wasser-Schattierung kam in E4** (siehe Abschnitt 9): in E3 wurde ein
  gehobenes Pixel noch als der Boden gemalt, den es ersetzt. Die Polygon-Spiegel
  zeichnen bis E5 weiter. Isolationsschalter **22** (`uTlodNoWater`, Uniform
  statt Define) nimmt den Hub live heraus — und seit E4 die Schattierung mit
  ihm, über dasselbe Uniform.

#### 8. Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Raster = `water_level_at` auf dem Gitter, Dilatation, Diagonale | `scripts/smoke_height_bake.py` [12a]/[12b] |
| Fließvektor = die Zahlen, die der Client vor K-A trug, Faktor | [12c] (Handrechnung dort; der Client-Zwilling ist mit E5 gelöscht) |
| Kurveninnenseite: 2 m gegen 1 m gegen 0,5 m | [12d] |
| Payload additiv, Flussfelder optional | [12e] |
| Statistik ist höhenrein | [12f] |
| Client liest die Server-Tabellen zurück, maskierte Mischung | Browser-Smoke `smoke_world_height.mjs` (E3 gelöscht) [W1]–[W4] |
| Pyramide: Teilmenge, Sentinel, Ringverlust je Stufe, Uniformen | `native/tests/Derivations/terrain_lod.md` [15] |
| Hub `max(h, w)`, Ring-Sonden, Reihenfolge des Morphs, Tor | `native/tests/Derivations/terrain_lod.md` [16] |
| Zweite Variante: GLSL-Pins, Cache-Key, `uTlodNoWater` | `native/tests/Derivations/terrain_lod.md` [17] |

#### 9. Die Wasser-Schattierung im Terrain-Fragment (K-A E4)

**Kein Payload ändert sich.** E4 ist reine Client-Darstellung: derselbe Bake,
dieselben Kacheln, dieselbe zweite Materialvariante. Was dazukommt, ist die
Antwort auf „wie sieht ein gehobenes Pixel aus" — bisher: wie der Boden, den es
ersetzt.

**Single-Layer-Water (Recherche § 3.3).** Ein Wasserpixel wird nicht mehr
gemischt, sondern **im selben opaken Durchgang** schattiert: der Shader, der das
Bett gerade texturiert hat, mischt das Wasser selbst dazu. Die Reihenfolge im
Fragment, in Shader-Reihenfolge:

1. nach `#include <metalnessmap_fragment>` — `tlodWaterSurface()`: Absorption
   über die Tiefe auf die **Albedo** (nicht auf das fertige Licht: sonst wäre
   tiefes Wasser ein flacher, unbeleuchteter Fleck, der nachts hell bliebe),
   dazu Rauheit und Metallizität des Wassers, alles über **einen** Faktor `twA`;
2. in `#include <normal_fragment_begin>` — `tlodWaterNormal()`: die
   Ripple-Normale statt der Bodennormale, über denselben Faktor geblendet;
3. vor `#include <opaque_fragment>` — `tlodWaterOut()`: Fresnel-Himmelsanteil
   und Schaumband, die beiden Dinge, die keine Albedo sind.

**Die Tiefe ist ein Varying, keine Textur-Lesung.** Der Vertex kennt Bett und
Spiegel bereits (`h1/h2` gegen `l1/l2`), also fährt
`vTlodWet = mix(l1 − h1, l2 − h2, f)` mit. Das ist exakt die Differenz der
beiden linearen Interpolanten, die das Dreieck wirklich zeichnet — die
Uferlinie liegt also genau dort, wo der gezeichnete Spiegel das gezeichnete
Bett verlässt, und die 4 `texelFetch`, die der Mesh-Shader je Pixel für
`tlodHeight` ausgab, entfallen ersatzlos.

**Die Kurven sind die des Spiegels**, Konstante für Konstante:
`waterShoreAlpha` (¾ der eigenen Bettiefe, W4b) ist jetzt die Absorption,
`waterFoam`/`WATER_FOAM_BAND_M`/`_STRENGTH` das Schaumband,
`waterEdgeFade` die Randrampe (ohne sie stünde der weiße Schaum als Stufe an
der Wasserlinie, weil `waterFoam(0) = 1` ist). Ripple, Anisotropie, die zwei
Geschwindigkeiten und die Wellen-Normalmap kommen unverändert aus
`@anima/scene-render materials.ts` — die Textur wird **geteilt**, nicht
nachgebaut.

**Welche Wasserart ein Pixel ist**, beantwortet die **id-Maske des
Layer-Compositors**: sie nennt je Texel das Paar (oben, darunter) und sagt
nichts darüber, auf welcher Seite man steht — was hier reicht, weil ein Pixel,
das gehoben wurde, definitionsgemäß im Wasser steht: die **Wasserhälfte** des
Paars ist seine Art. Je Layer-Index liegt eine Zeile in einer kleinen
`3 × n`-RGBA32F-Tabelle (Tint/`sky_mix`, `wave_m`/`speed`/`flow_speed`/
Deckkraft-Tiefe, Rauheit/Metallizität/`is_water`). Zeilen, die kein Wasser sind,
tragen den Look des **ersten** Wassers der Welt, damit ein Randpixel Wasser
zeichnet und nicht den Ton einer Wiese.

**Die Deckkraft-Tiefe ist damit pro ART und nicht mehr pro FLÄCHE** — eine echte
Verengung gegenüber W4b, weil die Maske Arten kennt und keine Flächen. Die
zuletzt gemalte Fläche einer Art gewinnt (die Regel, die der Server bei
überlappenden Gewässern selbst benutzt). **E6 hat entschieden, dass das so
bleibt** (Begründung im Nachtrag „Der Rückbau der Ufer-Wächter": der Look ist
ein Art-Datensatz, ein billiger Rasterkanal mischte am Ufer gegen 0 und deckte
die Wasserlinie zu, und der Gewinn wäre eine Art, die zweimal mit
verschiedenen Tiefen gemalt wurde) — wer eine andere Deckkraft braucht, malt
eine eigene ART.

**Der Fließvektor** fährt als zweites Datenfeld neben dem Pegel mit
(`uTlodFlow`, RG32F, **nur Stufe 0** derselben Lattice) und wird **im Fragment**
gelesen (`waterShade.twFlowAt`, am eigenen XZ des Pixels, 4 `texelFetch`
bilinear auf Stufe 0). Seine LÄNGE ist der Geschwindigkeitsfaktor der Fläche,
`(0,0)` ist stilles Wasser.

**Warum nicht im Vertex** (Nachtrag 2026-08-27, vorher stand hier genau das):
Die Richtung ist glatt, ein Varying lag also nahe — nur ist das Feld es nicht.
Der Server schreibt den Fluss ausschließlich ins Gewässer plus die 4 m
Dilatation des Bakes, und die Vertices eines Terrain-Stücks stehen
`baseStep · 2^level` Meter auseinander: 2 m auf Stufe 0, 16 m auf Stufe 3,
64 m auf Stufe 5. Ein 6 m breiter Fluss ist mit Dilatation ein 14 m schmales
Band — aus 16 m Abstand können **alle vier** Ecken einer Zelle daneben liegen,
das Varying ist dann exakt `(0,0)`, und `twRipple` nimmt seinen STILL-Zweig:
gezeichnetes stehendes Wasser, während die Punkt-Messung der Debug-Zeile am
selben Ort 2 m/s meldet. Das ist kein Randfall, sondern die Mehrheit der
Ausrichtungen ab Stufe 4. Der Fragment-Tap kennt die Stufe gar nicht und kann
deshalb nicht kollabieren. `tlodFlowAt` und `vTlodFlow` sind ersatzlos
gelöscht; der TS-Zwilling der GPU-Lesung heißt `terrainLod.gpuWaterFlowAt`.

**Der Admin-Grundriss ist davon nicht betroffen.** Die Vorschau rendert das
Wasser weiter als Spiegel-Mesh aus `packages/scene-render/materials.ts`, mit
einem konstanten `aWaterFlow` je Fläche und ohne LOD — es gibt dort weder
Lattice noch Stufen, an denen etwas ausfallen könnte.

**Was das trockene Programm kostet: nichts.** Die dry-Variante bekommt weder
Chunk noch Uniform noch Anker dazu; ihr Fragment ist Zeichen für Zeichen das
von vorher (Beweis: `smoke_terrain_lod.mjs` [18]). **Was das nasse Programm
kostet:** ein trockenes Pixel innerhalb der nassen Variante zahlt zwei
Ableitungen und einen Vergleich; ein Wasserpixel zahlt seit dem Umzug **+4
`texelFetch` im Fragment**, dafür fallen im Vertex **−4** weg (das wet-Vertex-
Programm sinkt von 20 auf 16 Fetches, das dry bleibt unberührt).

**Zurückgegebene Arbeit:** wo `twA == 1` (ab der Deckkraft-Tiefe) ist die
Bodennormale unsichtbar und wird **nicht berechnet** — `tlodNormalAt` sind 16
`texelFetch`, die dort entfallen. Die zweite Hälfte der Recherche-Erwartung
(ein Slice statt vier in `lcSurface`) ist **nicht** umgesetzt: sie säße in
`@anima/scene-render layerCut.ts`, also im geteilten Compositor, und würde das
trockene Programm mitverändern.

| Was | Wo |
|---|---|
| Absorption, Schaumband, Randrampe, Tint-Mix (Handtabellen) | `native/tests/Derivations/water_shade.md` [1]–[3] |
| Look-Tabelle = die Defaults des Spiegels, Packung | ebenda [4] |
| Flow-Frame: Identität bei Stille, 3:1 stromauf | ebenda [5] |
| GLSL-Pins: Reihenfolge, Konstanten, `textureGrad`, Maskenpaar | ebenda [6] |
| Fließvektor im Fragment: `twFlowAt` = Punktmessung auf jeder Stufe, das zurückgebaute Vertex-Blend geht ab Stufe 3 still | Browser-Smoke `smoke_flow_lod.mjs` (E3 gelöscht) |
| Trockenes Programm unverändert, drei Einfügepunkte, Uniformen | `native/tests/Derivations/terrain_lod.md` [18] |
| Tiefen-Varying, `liftedDepth`, und dass es KEIN Flow-Varying mehr gibt | ebenda [17] |

#### 10. Der Rückbau des Spiegels (K-A E5)

**Es gibt kein Wasser-Mesh mehr.** E3 hebt den Terrain-Vertex auf
`max(h, w_level)`, E4 schattiert dasselbe Pixel als Wasser — die zweite,
transparente Fläche darüber war seither ein Doppel, und E5 löscht sie samt
allem, was nur sie gebraucht hat:

| Was | Wo es stand |
|---|---|
| `buildWaterPlane`, `earcutStrips`, `patchWaterShore`, `WATER_SHORE_CACHE_KEY` | Browser-Szene `waterPlane.ts` (E3 gelöscht) (Datei gelöscht) |
| `addMirror`, die Material-Karte je Wasser-Art, die Wasser-Mesh-Liste, der Textur-Preload der Flächen-Stufe, `materialFor` | Browser-Szene `ground.ts` (E3 gelöscht) |
| `liftToWaterProfile`, `subdivideRibbonByAxis` (+ `crossNormalAt`, `clipHalfPlane`, `ringSignedArea`, `WATER_STRIP_MAX`, `WaterPoint2`), `waterFlowAt` (+ Blend-Fenster), `waterShoreGlsl`, `waterShoreBody`, `waterAlpha`, `WATER_SHORE_BAND_M`, `WATER_FOAM_ALPHA` | Browser-Szene `waterPlaneMath.ts` (E3 gelöscht) |
| `isWaterClass` — die Ausnahme, mit der Natur-Boden und Schleier dem Wasser-Material auswichen | Browser-Szene `naturalGroundMath.ts` (E3 gelöscht) |
| Attribute `aWaterFlow` / `aWaterOpaque`, der Ufer-`discard`, `depthWrite: false` und die Transparenz-Sortierung des Wassers | ebenda, mit den Meshes |

**Was bleibt und WARUM:** `waterProfileOf` / `waterLevelAt` (Spielmechanik:
`floatRootY`, `typeAt`, Waten/Schwimmen — dort muss der Pegel exakt sein, nicht
gerastert; dazu die Wasserfall-Erkennung und die Look-Tabelle), die Uferkurven
`waterOpaqueDepthM` / `waterShoreAlpha` / `waterFoam` / `waterEdgeFade` samt
ihren Konstanten (das Terrain-Fragment schattiert mit genau diesen Zahlen), und
der Fließ-FAKTOR `waterFlowFactor` im geteilten Paket — er ist jetzt die
Kodierung, die der Server in das Raster bäckt und die der Terrain-Shader als
Länge zurückliest.

**Der Wasserfall bleibt, und hängt jetzt am Raster-Material statt am Spiegel.**
`waterfallsFrom(profile, strokeWidthM(meta))` liest weiter die Achse aus der
Nutzlast — die Erkennung ist unberührt. Neu ist nur die Herkunft der
Wellennormalen des Vorhangs: `buildWaterfall(fall, sink)` holt sie mit
`surfaceWaveNormal(THREE)` direkt aus `@anima/scene-render materials.ts`, also
genau die Textur, die auch das Terrain-Fragment scrollt (Punkt 9), statt sie vom
Material des Spiegels abzulesen. Die Vorhänge und Schaumscheiben sind damit die
EINZIGEN Meshes, die eine gemalte Wasserfläche noch erzeugt — ein Blatt in der
Luft ist das eine, was ein Höhenfeld nicht sein kann. Sie leben und sterben mit
den Flächen (`ground.clearAreas`).

**Isolationsschalter 11** heißt darum nicht mehr „Water planes hidden", sondern
„Waterfalls hidden": die Wasser-OBERFLÄCHE ist Teil des Terrains und wird mit
Schalter 22 (`noWater`) abgeschaltet.

**Die Beweise (§ B5a):** `smoke_water_plane.mjs` behält die Abschnitte mit
Lesern — Profil [1], Uferkurven [2]/[2a]/[2b]/[2d], Carve-Invariante [3], die
Fixtures [4]/[4b]/[4d]/[4e], Waten/Schwimmen [6], Uferneigung [7] — und zählt
in [8] die gelöschten Namen als ROTE Proben mit. Gestrichen sind die
Mesh-Abschnitte [2c] (Ufer-GLSL), [4c]/[4d-flow]/[4e-flow]/[4f] (der
Per-Vertex-Fließvektor; der Server prüft die Regel jetzt in
`scripts/smoke_height_bake.py` [12c]), [5]/[5b] (der Lift) und [5c]/[5d] (die
Streifen). `smoke_waterfall.mjs` prüft die neue Herkunft der Wellennormalen,
`smoke_layer_cut.mjs`, `smoke_natural_ground.mjs`, `smoke_surface_patch.mjs` und
`smoke_fog_veil.mjs` prüfen die eine verbliebene Material-Kette.

---

### Das Wasser-Raster nennt seine ART pro Texel — die zweite Hälfte von F-A (§ A16.5)

*Ein Server-Umbau (`HEIGHT_BAKE_VERSION` **9 → 10**, additive Kachel-Nutzlast)
und ein Client-Schnitt. v9 gab dem Renderer ein Feld, das sagt, **OB** ein Pixel
in gemaltem Wasser steht (`sd`). **WELCHES** Wasser es ist, blieb bei der
ID-Maske des Boden-Kompositors — und die beantwortet eine andere Frage.*

#### 1. Der Befund

Nutzer-Beleg vom 2026-08-25: „See UND Fluss zeigen Flecken, die wie
**Waldboden** aussehen, teils durchscheinend, teils nicht; beim Fluss stimmt die
**Fließrichtung** nicht; die gewünschte Rand-Transparenz funktioniert an
**manchen** Seestellen."

Alles davon steht in EINER Zeile des Fragments, die es bis v9 gab:

```glsl
layer = twIsWater( a ) ? a : b;     // (a, b) = das ID-Paar der Material-Maske
```

Das Paar nennt die **oberste GEMALTE Art** und die darunter. Das ist eine
Aussage über den BODEN. Überall dort, wo das Wasser nicht die oberste gemalte
Art ist — ein Fluss unter einer darüber gemalten Waldfläche, ein See mit
`bed_kind`, jede Z-Order-Änderung — nennt das Paar **gar kein Wasser**, beide
Hälften fallen durch `twIsWater`, und die Wahl landet auf einer
Platzhalter-Zeile: dem **primären Wasser der Welt**.

Gemessen auf der Fixture „Fluss durch darüber gemalten Wald"
(`scripts/smoke_height_bake.py` **[12j]**, `terrain_layers.LayerModel`):

| Größe | gemessen |
|---|---|
| ID-Paar in der Flussmitte (60, 40) | **(1, 1) = (g, g)** — der Wald |
| dessen Ebene `water` | **false** — beide Hälften fallen durch |
| eigene Ebene des Flusses | **2**, `water: true` — die Maske nennt sie hier nie |
| Anteil der nassen Texel des Fensters mit falschem Paar | **alle** (Menge der Ebenen über alle nassen Texel = `{1}`) |

Und was die falsche Zeile kostet, in Zahlen
(`native/tests/Derivations/water_shade.md` **[11]**; tiefer See 4 m Bett →
`opaque` 3,0 m, `flow_speed` 0; Fluss 1,2 m Bett → `opaque` 0,9 m,
`flow_speed` 1,0 m/s):

| bei 0,60 m Wassertiefe | richtige Zeile (Fluss) | gewählte Zeile (See) |
|---|---|---|
| Absorption `3t²−2t³` | `t = 2/3` → **20/27 = 0,740741** | `t = 0,2` → **0,104** |
| Rest des BETTS im Bild | **7/27 = 0,259259** | **0,896** |
| — Faktor | | **3,456× so viel Waldboden** |
| Drift der Kämme (`flow_speed · |flow|`) | **1,0 m/s** | **0 m/s — nichts bewegt sich** |
| Ripple-Wellenlänge | **1,2 m** | **2,0 m** |

Das ist die ganze Beobachtung: „wie Waldboden" ist `1 − Absorption` mit der
falschen `opaque`-Tiefe, „teils durchscheinend, teils nicht" ist derselbe Pixel
bei anderer Tiefe, „Fließrichtung stimmt nicht" ist ein Muster, das gar nicht
wandert (der RAHMEN kam immer aus dem Raster und war nie falsch), und „an
manchen Seestellen richtig" sind genau die Stellen, an denen das Wasser zufällig
doch die oberste gemalte Art ist.

#### 2. Server (Bake v10): Palette + Index-Gitter

```jsonc
"water": {
  "level":    [[float|null, …], …],   // unverändert
  "sd":       [[float|null, …], …],   // unverändert (v9)
  "kinds":    ["water", "river"],      // NEU: die Palette DIESES Fensters
  "kind_idx": [[int, …], …],           // NEU: Index hinein, pro Texel
  "flow_x":   [[float, …], …],         // unverändert, weiterhin optional
  "flow_z":   [[float, …], …]
}
```

- **`kind_idx[j][i]` nennt die Art des OBERSTEN Wassers** an diesem Texel —
  dieselbe Entscheidung, die schon `level` und `sd` wählt. „Zuletzt gemaltes
  Wasser gewinnt" ist EINE Entscheidung, und alle fünf Kanäle eines Texels
  stammen aus demselben Wasser. `HeightModel.water_at` gibt die Art als fünften
  Rückgabewert.
- **Eine PALETTE statt eines Namens pro Texel.** Eine Kachel trägt ein oder zwei
  Wasser; 129 × 129 Wiederholungen derselben Handvoll Wörter wären hunderte
  Kilobyte. Und ein INDEX ist ohnehin genau das, was eine Look-Tabelle
  indiziert. Die Reihenfolge ist „zuerst angetroffen" beim zeilenweisen Lauf
  über das BESCHNITTENE Fenster; die Palette ist nie leer, solange die Kachel
  existiert.
- **`kind_idx` ist 0, wo `level` `null` ist, und bedeutet dort NICHTS.** Kein
  zweites Sentinel: `level` IST die Maske dieses Rasters, und ein zweites würde
  nur wiederholen, was das erste sagt — und jeden Leser zwingen, eine nullable
  Ganzzahl durch eine Textur zu tragen, die keinen Platz dafür hat.
- **Nichts wird geglättet oder gemischt.** Eine Art ist ein NAME; der Mittelwert
  zweier Namen ist keiner. Das Gitter wird beschnitten wie `level` und `sd`.
- `h_final` bewegt sich um keinen Millimeter. Der Zähler dreht sich, weil eine
  v9-Kachel keine Palette trägt und der Renderer dann nichts hat, womit er seine
  Look-Tabelle indizieren könnte.

#### 3. Client: die Look-Tabelle ist nach ART geschlüsselt, die ID-Maske ist raus

- **`WaterLook`-Tabelle: eine Zeile pro WASSERART** statt einer pro Ebene. Damit
  fallen die Platzhalter-Zeilen weg (jede Bodenebene trug das primäre Wasser als
  Attrappe) und mit ihnen das `is_water`-Flag im dritten Slot von Texel 2 — es
  war nur dazu da, diese Attrappen wieder auszusortieren. Der Slot ist jetzt
  Reserve. **Zeile 0 ist das primäre Wasser** und das, was eine unbekannte Art
  liest (und jede v9-Kachel): schlimmster Fall „das falsche Wasser", nie ein
  bodenfarbener See.
- **`uTlodWaterKind`** — R32F auf dem BASIS-Gitter der Wasser-Pyramide, neben
  `uTlodFlow` und `uTlodWaterSd` und ohne eigene Geometrie (das Gitter IST
  `uTlodWaterLevel[0]` über `uTlodWaterGeom.xy`). Der Client löst den NAMEN aus
  dem Raster über die aktuelle `rowOfKind`-Abbildung in eine ZEILE auf
  (`terrainLod.buildKindRows`), damit die Tabelle jederzeit neu geordnet werden
  darf, ohne dass der Bake je eine Zeilennummer eines Renderers kennt.
- **NEAREST, nie bilinear** (`waterRaster.nearestIndex` / `rasterKindAt`, GLSL
  `twKindRow`): eine Look-Zeile ist ein Name. Wo zwei Wasserarten INNERHALB
  einer zusammenhängenden Fläche aneinanderstoßen, wechselt die Zeile an der
  Texelkante statt zu blenden — **angenommen und hier notiert**: es ist ein
  Meter-Sprung im Farbton zwischen zwei Wassern, die der Autor als zwei Wasser
  gezeichnet hat.
- **Was gestorben ist:** `bindLayerIdUniforms` (ganz, samt der zweiten
  Sampler-Bindung), `uTlodWaterMask` / `uTlodWaterMaskGeom` im Wasser-Programm,
  `twIsWater`, `WaterLook.isWater` und die Attrappen-Zeilen. Der Boden-Kompositor
  behält seine Maske unverändert für den BODEN; geborgt wird nichts mehr.
- **Die H2-Oberflächenterme reiten dieselbe Zeile**: Rauheit, Metalness,
  Himmelsanteil und Ripple lesen `look1`/`look2` derselben Zeile — sie werden
  mit demselben Schnitt richtig, ohne eigene Änderung.

#### 4. Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Palette + `kind_idx` von Hand auf einer Zwei-Arten-Fixture (Überlappung, Ring, trockene Texel, Ein-Eintrag-Fenster) | `scripts/smoke_height_bake.py` **[12i]** |
| Verurteilung „Fluss durch Wald": ID-Paar `(g, g)`, Ebene nicht Wasser, alle nassen Texel betroffen; Raster nennt `river` | ebenda **[12j]** |
| Client-Zwilling: Draht → Palette/Gitter, `nearestIndex`-Regel, Wechsel an der Texelkante, v9-Kachel, Index außerhalb der Palette | Browser-Smoke `smoke_world_height.mjs` (E3 gelöscht) **[W4b]** |
| Die Zahlen der falschen Zeile (3,456× Bett, 0 statt 1 m/s, 2,0 statt 1,2 m) | `native/tests/Derivations/water_shade.md` **[11]** |
| GLSL: Zeile aus `twKindRow`, kein `twIsWater`, kein `uTlodWaterMask` | ebenda **[6]**, **[7]** |
| Uniform-Bindung: `uTlodWaterKind` am Wasser-Programm, Maske an keinem | `native/tests/Derivations/terrain_lod.md` **[18]** ("the water shading lives in the water program only") |

---

### Der Rückbau der Ufer-Wächter — Wasser v2, K-A E6 (Server) (§ A16.3 / § G4)

*Letzte Etappe des K-A-Umbaus. `HEIGHT_BAKE_VERSION` **7 → 8**: die Höhen
kommen für unveränderte Daten anders heraus, jede laufende Welt bäckt neu.*

#### Was gelöscht ist

Zwei Bake-Stempel haben zwischen v4 und v7 den Rand jedes Gewässers geformt.
Beide waren gegen **ein** Symptom der Mesh-Ära geschrieben — der Spiegel war
eine eigene, durchsichtige FLÄCHE, und der Boden daneben wusste nichts von ihr:

| Weg | Was er tat | Warum er sterben kann |
|---|---|---|
| **Bankklemme** (v4): `_bank_clamp`, `WATER_BANK_LIP_M`, `water_bank_box`, `_ring_nearest_point` | hielt den Boden im `shore_ramp_m`-Band AUSSERHALB des Umrisses auf mindestens `water_level_at(nächster Umrisspunkt) + 0,1 m`, mit linear ausblendendem Minimum | Boden unter dem Spiegel ist kein Loch mehr, sondern **Bett**: der Terrain-Vertex wird auf `max(h, w_level)` gehoben (E3), der Spiegel steht also nirgends mehr in der Luft |
| **Relief-Fade** (v5/v6): `_relief_weight`, `_relief_fade_width`, `RELIEF_SHORE_FADE_M` | nahm das Mikro-Relief über einen Kragen von `max(shore_ramp_m, 16 m)` auf 0 zurück, innerhalb des Polygons ganz | Boden ÜBER dem Spiegel am Rand ist kein Loch mehr, sondern ein **Fels im See** — es gibt keine Platte, in die er ein Loch schneiden könnte |

`h_final` hat damit wieder **drei** Stufen (`natural → carve → plateaus`), und
ein Gewässer schreibt nur noch INNERHALB seines eigenen Umrisses. Kein
Rückfall-Leser, kein Alias, keine Konfiguration: die Namen sind weg und werden
namentlich als ROTE Proben geführt (`scripts/smoke_height_bake.py` **[10a]**).

**Die Box, die eine Wasserfläche noch beansprucht** (`shaped_boxes`, Kachel-
Index, Gitterwachstum), ist der Umriss **plus `WATER_RASTER_DILATION_M` = 4 m**
statt plus `shore_ramp_m`. Das ist keine Kosmetik: was ein Gewässer außerhalb
seines Umrisses noch schreibt, ist der **Dilatationsring** des Rasters, und eine
Kachel, in die der Ring hineinreicht, muss indiziert sein — sonst endet der Ring
an einer Kachelgrenze, also genau der bilineare Defekt, gegen den die Dilatation
existiert. Die alte, mit `shore_ramp_m` gewachsene Box deckte ihn nie (ein
legales `shore_ramp_m = 0` wuchs gar nicht).

#### § G4, Rand-Hälfte — neu, und konstruktiv statt gemessen

> **Die Rand-Hälfte von § G4 ist keine Schranke mehr, sondern eine Aussage über
> den Vertexshader.** Was ein Renderer über Wasser zeichnet, ist
> `y = max(h, w_level)` pro Morph-Abgriff (K-A E3) — **auf jeder gezeichneten
> Stufe ist die Oberfläche eines Wasser-Texels also der Spiegel**, und der
> existiert überall dort, wo die Basismaske Wasser sagt: die Wasser-Pyramide
> DEZIMIERT als **Teilmenge** eines stückweise linearen Feldes und ein grobes
> Texel ist genau dann Wasser, wenn sein eigenes Basis-Texel es ist (K-A E2,
> `buildWaterPyramid`) — kein Mittelwert, kein `min`, keine zweite Maske. Daraus
> folgt beides ohne Messung: Boden UNTER dem Spiegel kann nicht gezeichnet
> werden (der `max` gibt den Spiegel zurück, es entsteht keine Lücke zwischen
> Wasser und Land), und Boden ÜBER dem Spiegel wird als das gezeichnet, was er
> ist — Fels im Wasser, kein Loch in einer Platte. Der Preis dieser Aussage ist
> benannt: der Ring ist auf Stufe 0 zwei Texel breit, auf Stufe 1 eines und
> darüber keines, die Garantie gilt also auf dem BASIS-Gitter; was eine grobe
> Stufe am Ufer verfehlt, deckt die Fragment-MASKE (K-A E4), nie das Gelände.
>
> **Die Tiefen-Hälfte (Invariante 2) bleibt wörtlich stehen:** jenseits der
> Ufer-Rampe liegt der Boden punktweise mindestens `ε` unter
> `water_level_at(x, z)`, in JEDEM Raster. Sie ist die Aussage über den CARVE
> und der Carve ist unverändert.
>
> **Die Dilatationsregel** (unverändert seit E1, hier als Teil von § G4
> festgeschrieben): Pegel- und Fließraster müssen mindestens
> `WATER_RASTER_DILATION_STEPS` = 2 Gitterschritte über jeden Umriss hinaus
> fortgeschrieben sein, weil eine Zellecke eines nassen Punktes höchstens eine
> Zell-DIAGONALE (√2 Schritte) außerhalb liegt; ein Schritt deckt das nicht,
> zwei decken es strikt.

Geprüft in `scripts/smoke_height_bake.py` **[10e]**: das 4-/8-/16-m-Gitter des
Wasserrasters ist Texel für Texel jedes 2./4./8. Basis-Texel (Pegel wie
Trocken-Sentinel), und über 7 857 nasse Proben ist `min(max(h, w) − w)` exakt
**0,0** — nichts wird unter seinem eigenen Spiegel gezeichnet, obwohl 7 497
dieser Proben im BAKE darunter liegen.

#### Was zurückkommt — und was es kostet

**Das Relief läuft wieder bis an die Wasserlinie** ([11a]–[11d], Fixture See
(0,0)–(40,40) + Wiese Amplitude 1,0 / Welle 16):

| | v6 (Kragen) | v8 (Rückbau) |
|---|---|---|
| Boden 1 m außerhalb des Umrisses | 1,1 % der Welle | **100 %** |
| Schlimmste Welle im 4-m-Kragen | 0,1206 m | **0,772 m** |
| Abgeleiteter Spiegel (Rand-Median) | exakt 0,0 (relieffreier Rand) | **0,1504 m**, Spannweite des Randes **1,344 m** |
| Höchster Randpunkt über seinem Spiegel | 0,0 m | **0,466 m** — und das ist jetzt ein Fels, kein Loch |

**Der Preis, als Zahl statt als Überraschung** ([10g]): ein Ufer, das unter dem
Spiegel liegt, wird als Wasser gezeichnet, solange das Raster dort einen Pegel
hat — also **bis zu 4 m über den autorierten Umriss hinaus**, und dort hört die
Wasserfläche mit einer Stufe in Höhe der getragenen Tiefe auf (Fixture: 1,4 m).
Die Bankklemme hat das nie verhindert (ihr Band ist `shore_ramp_m`, in der
Vorgabe 3 m < 4 m, und darf 0 sein); sie hat nur den Boden, den sie deckte, hoch
genug gemacht, dass er nicht hob. Wer die Wasserlinie exakt am gezeichneten
Umriss haben will, malt das Ufer nicht unter den Spiegel — das ist eine
Autoren-Aussage und keine Bake-Regel mehr.

**Der Unterwasser-Geist stellt dieselbe Frage wie das Wasser** (Befund
2026-08-27, Nachtrag zu diesem Preis): Ein Ding steht genau dann im Wasser, wenn
Pegel UND `waterInside(sd)` es sagen — dasselbe Paar, aus dem `liftedHeight` den
Wasser-Lift bildet (`ground.waterGhostAt` → `walk.ghostWaterLevel` +
`walk.ghostCutY`, geprüft in `smoke_walk_math.mjs`). Ein für sich gelesener
Pegel ist NIE eine Maske: er ist 4 m über jeden Umriss hinaus dilatiert, und der
Boden in diesem Kragen liegt seit dem Rückbau bis zu 0,772 m darunter — also
weit über den 0,05 m des Geist-Gates, weshalb ein Diorama auf dem trockenen Ufer
halbtransparent geisterte, während die Figur daneben (sie liest den
Polygon-Test `ground.typeAt`) fest blieb.

#### Begehung und Navigation

`world_height` liefert am Ufer jetzt Boden, der unter dem Spiegel liegen darf.
Das ist für die Gates folgenlos und geprüft: **Waten/Schwimmen** liest das
PROFIL (`water_level_at`, exakt, nicht das Raster) und nicht `h`, **Steigung
und Stufe** lesen `h` — und `h` ist am Ufer jetzt glatter als vorher, weil die
0,1-m-Lippe entlang jeder Uferlinie weg ist. Gemessen in
`scripts/smoke_nav_grid.py`: der 30-m-Weg ins Seedorf kostet wieder
**53,0 s** = 20 s Gras + 25 s Waten + 4 s/m · 2,0 m Abstieg ins Bett (v4–v7:
53,664 s, weil die Lippe 0,166 m Auf und Ab dazugab). `smoke_slope_gate.py`
ist unberührt — es misst Plateau-Rampen.

#### Die Deckkraft-Tiefe bleibt PRO ART — Entscheidung, nicht Vertagung

E4 hatte vorgemerkt, `water_depth_effective` pro FLÄCHE im Wasserraster
mitzuliefern, weil die id-Maske nur Arten kennt. **Entschieden: sie bleibt pro
Art**, und das ist ab hier die stehende Regel, kein offener Punkt.

Gründe, in dieser Reihenfolge:

1. **Der Wasser-Look IST ein Art-Datensatz.** Tint, `sky_mix`, `wave_m`,
   `speed`, `flow_speed`, Rauheit und Metallizität kommen alle aus der
   Surface-Bibliothek und können gar nicht pro Fläche sein. Ein Texel-Kanal für
   das achte Feld machte EINEN Wert flächenscharf, während der Farbton, in den
   er hineinblendet, artscharf bleibt.
2. **Der billige Kanal wäre falsch.** Der Fließvektor fährt plain-bilinear
   (der Server schreibt (0, 0) auf trockenen Punkten); eine Tiefe, die an
   trockenen Ecken gegen 0 mischt, ergäbe `opaque_depth → 0` und damit
   Absorption **1** genau an der Wasserlinie — ein deckender Saum am Ufer, also
   die Defektklasse, gegen die die Stufe angetreten ist. Korrekt getragen
   bräuchte sie die MASKIERTE Mischung des Pegels: entweder einen vierten Kanal
   auf der R32F-Pegelpyramide (4× Texturspeicher auf JEDER Stufe) oder vier
   zusätzliche `texelFetch` je Vertex. Beides ist nicht „billig".
3. **Nutzlast.** Ein viertes Feld je nassem Texel ist rund +33 % auf jede nasse
   Kachel, dauerhaft, für eine Zahl, die je Fläche konstant ist.
4. **Der Gewinn ist eine Art, die ZWEIMAL mit verschiedenen Tiefen gemalt
   wurde.** Dann gewinnt die zuletzt gemalte Fläche (die Regel, die der Server
   bei überlappenden Gewässern selbst benutzt), und der Unterschied ist, wie
   schnell das Bett verschwindet — nicht, wo Wasser ist und wie tief man watet
   (beides liest das exakte Profil).

Wer eine erkennbar andere Deckkraft braucht, malt eine eigene ART — das ist im
Autorenmodell der vorgesehene Weg und kostet nichts.

#### Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| Namen weg, `final` dreistufig, Version 8 | `scripts/smoke_height_bake.py` **[10a]**, **[10c]** |
| Band außerhalb des Umrisses = autorierter Boden, Bett unverändert | ebenda **[10b]**, **[10d]** |
| § G4-Rand-Hälfte: Teilmengen-Dezimierung + `min(max(h,w) − w) = 0` | ebenda **[10e]** |
| Ring-Box, Dilatationsbreite, der 4-m-Preis mit seiner Stufe | ebenda **[10f]**, **[10g]** |
| Relief bis an die Wasserlinie, wobbelnder Rand-Median, Kragen zurück | ebenda **[11a]**–**[11d]** |
| 0-Rampen-Becken unverändert, Signatur erreicht die laufende Welt | ebenda **[11e]**, **[11f]** |
| Wegkosten am See: 53,0 s statt 53,664 s, von Hand hergeleitet | `scripts/smoke_nav_grid.py` |

---

### Zwei Sichtbefunde am K-A-Wasser — Schaum-Deckung und Vorhang-Verdeckung (Client) (§ B5a)

*Reine Renderer-Korrekturen. Keine Nutzlast, kein Bake, keine Signatur ändert
sich; `HEIGHT_BAKE_VERSION` bleibt **8**.*

#### 1. „Weiße Ränder und Ecken am Wasserrand" — der Schaum hat seine Deckung verloren

Der Spiegel war eine DURCHSICHTIGE Fläche: er weißte sein eigenes Licht mit
`foam · WATER_FOAM_STRENGTH` und wurde danach mit
`alpha = clamp(shoreAlpha + foam · 0,15, 0, 1) · rim` über den Grund geblendet.
Auf den Schirm kam also das **Produkt aller drei** Faktoren — am Rand drei
kleine Zahlen, also eine Spitze. K-A E4 hat die ersten beiden übernommen und
den dritten fallen gelassen, weil der Boden, den es schattiert, undurchsichtig
ist und es kein Alpha mehr gibt, in das er fallen könnte.

Gemessen auf der Seefixture (Deckungstiefe 1,5 m, Randrampe gesättigt):

| Tiefe | Schaumband | Deckung | weiß VORHER | weiß NACHHER | Faktor |
|---|---|---|---|---|---|
| 0,15 m | 0,84375 | 0,1545625 | 0,50625 | 0,0782473 | 6,47× |
| 0,30 m | 0,5 | 0,179 | 0,30 | 0,0537 | 5,59× |
| 0,45 m | 0,15625 | 0,2394375 | 0,09375 | 0,0224473 | 4,18× |

Am lautesten ist das genau dort, wo am wenigsten Wasser steht: auf der
überfluteten Bank im Dilatationsring (E6 hat die Bankklemme absichtlich
zurückgebaut, „der Lift deckt es ab") und an der Gitter-Treppe, auf der dieser
Ring endet — die gemeldeten weißen Ränder UND Ecken. Auf einer gemäanderten
6-m-Fixture mit 1,2-m-Mikrorelief ist das Schaumband quer gemessen **11,5 m**
breit statt der ~3 m, die ein 3-m-Uferrampen-Fluss vorsieht, und **696 von 1968**
Ringpunkten 3,5–7 m ausserhalb des Umrisses werden gehoben.

**Regel jetzt** (Browser-Szene `waterShade.ts` (E3 gelöscht), `waterFoamAt` und ihr
GLSL-Zwilling): `foam · min(shoreAlpha + foam · WATER_FOAM_MIN_COVER, 1) · rim`.
`WATER_FOAM_MIN_COVER` = 0,15 ist die Randzahl des Spiegels, wörtlich; die
Deckung benutzt dieselbe Uferkurve, die die Absorption schon reitet — keine
zweite Kurve. Nachweis: `smoke_water_shade.mjs` [2] (Handtabelle + die drei
ROTEN Proben mit den kaputten Zahlen) und [6] (GLSL-Zeile, plus ROTE Probe,
dass das nackte Band nicht mehr vorkommt).

#### 2. „Der Wasserfall hat nur oben die Wasserfall-Textur" — der Vorhang stand in seiner eigenen Wand

Unter K-A ist der Spiegel zwischen Lippe und Gumpen der BODEN: das Terrain wird
auf `max(h, w_level)` gehoben, der Fall steht also als steile, **undurchsichtige,
nasse Wand** über die Sehne des Laufs. Der Vorhang hing aber am Bogen-MITTELPUNKT
über einen Lauf von `WATERFALL_LEAN · h` — steiler als diese Wand, sobald die
Sehne länger als `0,3 h` ist, also bei jedem Fall flacher als 73°.

Auf der Plan-Fixture (Fallhöhe 5,8 m, Sehne 3 m) mit `r` = Laufkoordinate ab dem
Fallpunkt und `u` = Höhenanteil (0 = Gumpen, 1 = Lippe):

```
r_Wand(u) = 1,5 · (1 − 2u)        r_alt(u) = 0,87 · (1 − 2u)
r_alt − r_Wand = −0,63 · (1 − 2u)   ->  −0,63 m am Fuß, < 0 für jedes u < 0,5
```

Genau die untere **Hälfte** stand hinter dem eigenen Wasser — deshalb war der
Vorhang mit Isolationsschalter 22 („Water lift off") vollständig sichtbar. Die
Wrap-Mode-Verdächtigung war falsch: `materials.makeWaveNormal` setzt
`wrapS = wrapT = RepeatWrapping`, bevor sie irgendjemand sieht (im Smoke
angenagelt).

**Regel jetzt:** `Waterfall` trägt zusätzlich `chordM` (die Sehne des Laufs,
in `runToFall` ohnehin berechnet). Der Vorhang hängt an der **Lippe** und
bekommt den Lauf der Wand plus den Lean am Fuß:

```
top = (x, z) − dir · chordM/2                bot = (x, z) + dir · (chordM/2 + 0,3 h)
r_neu(u) − r_Wand(u) = 0,3 h · (1 − u)   ->  1,74 / 0,87 / 0 m bei u = 0 / 0,5 / 1
```

Der obere Rand fällt damit exakt auf die Lippe (auf der Fixture Knoten B
(20, 0)), der Fuß 1,74 m hinter den Wandfuß (Knoten C), und die Naht an der
Lippe deckt der Vorhang-Shader mit seiner eigenen 6-%-Ausblendung ab. Nachweis:
`smoke_waterfall.mjs` [9] — vier Ecken, drei Abstände, 101 Höhen ohne
Verdeckung, plus die ROTEN Proben des alten Zustands.

#### 3. Offen und NICHT gefixt: der Fluss zerfällt ab Mip 2

Der dritte Befund („nur jeder zweite Abschnitt fließendes Wasser") ist gemessen,
aber nicht behoben — er ist keine Panne in einer der drei verdächtigten Stellen,
sondern die Auflösungsgrenze von K-A selbst. Auf derselben Mäander-Fixture:

| Gitter | gehobene Flusspunkte | kleinstes interpoliertes \|flow\| |
|---|---|---|
| 2 m (Level 0) | 123 / 123 | 1,0000 |
| 4 m (Level 1) | 123 / 123 | 0,9997 |
| 8 m (Level 2) | **44 / 123** | 0,9996 |
| 16 m (Level 3) | **0 / 123** | — |

Der Fließvektor ist also überall in Ordnung (Server: 150 von 150 Gitterpunkten
eines 700-m-Flusses über drei Kacheln tragen `|flow| = 1`, alle drei Kacheln
liefern die Arrays; Client: der Varying fällt nirgends unter 0,9996, wo Wasser
gehoben wird). Was verschwindet, ist der GEHOBENE Punkt: ein 6 m breites Bett
mit ±3 m Carve hat auf einem 8-m-Gitter meist keinen Stützpunkt mehr im Bett,
also ist `h_k ≥ w_k` und der Lift greift nicht. Das Mesh-Mirror hatte dieses
Problem nicht — er war ein Polygon in voller Auflösung. Die drei ehrlichen
Optionen (Level-Deckel für wasserführende Knoten, feineres Wasserraster, oder
akzeptieren) sind eine Entscheidung, keine Fehlerbehebung.

---

### Die vier Befunde am K-A-Wasser — der `sd`-Kanal, das gehobene Ringband und der Fließ-Rahmen (§ A16.5 / § B5a)

*Ein Server-Umbau (`HEIGHT_BAKE_VERSION` **8 → 9**, additive Kachel-Nutzlast)
und drei Client-Korrekturen, die alle vier auf dieselbe Wurzel zurückgehen:
**der Renderer hatte kein Feld, das sagt, wo der Autor das Wasser gemalt hat.**
Der Pegel ist DILATIERT (4 m über jeden Umriss hinaus), also ist er keine Maske;
die Material-Maske des Boden-Kompositors nennt die OBERSTE GEMALTE ART, also ist
sie es auch nicht. Der Bake liefert die Antwort jetzt selbst.*

#### 1. Die Befunde und ihre Zahlen

| Befund | Ursache, gemessen |
|---|---|
| **F-A** „der See ist nur noch eine Sandfläche" | Das Tor von `95ea0ca0` las das ID-Paar der Material-Maske. Fixture (lake + gemalter Sand-Bett-Fläche, `app/core/terrain_layers.py`): das Paar in der Seemitte ist **(1, 1) = (sand, sand)** — keine Hälfte ist Wasser, also gab `twInside` **0** über die ganze Seefläche zurück und der gehobene Spiegel wurde als sein eigenes Bett gemalt. (Ein `bed_kind` OHNE gemalte Fläche allein tut das nicht: die Wasser-Ebene trägt weiter `water: true` und nur die SURFACE des Betts — auch gemessen.) |
| **F-B** graue Randflecken, Treppen-Silhouette, „Avatar steht im Boden" | Das Dilatationsband wurde GEOMETRISCH gehoben. Fixture (flacher Boden 0, Spiegel 1,0, Umriss bei x = 10): jeder Vertex des 4-m-Bandes stieg **1,00 m** auf den Spiegel, gezeichnet als Boden, mit dem echten Boden 1 m darunter — dort steht die Figur (`waterPlaneMath.waterLevelAt` kennt die Dilatation nicht). Der äußere Rand des Bandes ist eine Gitter-Treppe. |
| **F-C** „fließt nicht, alle paar Meter anders strukturiert" | Der Ripple-Rahmen ist die Achsentangente pro Vertex, und die springt an der MITTELACHSE — dieselbe Unstetigkeit, die § A16.5 Punkt 6 am Pegel mit 1,2951 m auf 10 cm gemessen hat. Hairpin-Fixture: **145,96°** zwischen zwei Gitterpunkten 2 m auseinander. |
| **F1-Deckel** | Der Deckel maß die UNGETORTE Hebung, also die Breite von Körper **plus Ring**. Fixture (6-m-Fluss, Bank unter dem Spiegel): Deckel **2** statt **1** — für einen Fluss, dessen eigener Körper auf Stufe 2 schon zerfallen ist. |

#### 2. Server (Bake v9): der vierte Kanal und der geglättete Fluss

```jsonc
"water": {
  "level":  [[float|null, …], …],   // unverändert
  "sd":     [[float|null, …], …],   // NEU: Meter, + innen, − im Ring, gleiche Maske
  "flow_x": [[float, …], …],        // jetzt GEGLÄTTET
  "flow_z": [[float, …], …]
}
```

- **`sd` ist die vorzeichenbehaftete Distanz zum Umriss DESSELBEN Wassers**, aus
  dem `level` stammt — die Nullmenge IST der gemalte Umriss. Ein Punkt innerhalb
  zweier überlappender Seen liest die Distanz des OBERSTEN zu SEINEM Umriss;
  „zuletzt gemalt gewinnt" ist EINE Entscheidung für alle vier Kanäle. Maske und
  Rundung wie `level` (Millimeter, `null` auf genau denselben Texeln).
  Kosten: ein zusätzlicher Ring-Durchlauf auf dem Innen-Zweig (der Ring-Zweig
  misst die Distanz ohnehin, um sich zu entscheiden).
- **`flow` läuft durch eine separable Box vom Radius
  `WATER_FLOW_BLUR_M`** — und das ist `WATER_RASTER_DILATION_M`, nicht aus
  Geschmack: das Raster ist genau so weit über jeden Umriss hinaus geschrieben,
  also liegt die Box um jeden Punkt INNERHALB eines Umrisses noch ganz im
  geschriebenen Bereich. Die Glättung mischt damit nie einen autorierten
  Fließvektor mit dem (0, 0) echten Trockenbodens. Bei `TILE_STEP_M` = 2 m sind
  das 2 Texel Radius, also eine 5 × 5-Box über 8 m.
- **NICHT re-normalisiert.** Wo zwei Richtungen wirklich uneins sind, ist der
  Mittelwert KÜRZER, und die Länge ist der Geschwindigkeits-Faktor: eine
  anmutige Verlangsamung genau dort, wo das Feld mehrdeutig ist. Der
  Stillwasser-Boden (1e-4) wird nie erreicht (kürzester gemessener Vektor
  0,2952).
- **Das Fenster wird mit RAND abgetastet und danach beschnitten** (`(129 + 2r)²`
  statt `129²`, +6,3 %). Eine an der eigenen Kante geklemmte Box hinge davon ab,
  aus welcher Kachel man einen Punkt liest — § G1 sagt, dass sie das nicht darf.
  Geprüft: derselbe Punkt aus zwei Fenstern gibt bitgleich denselben Vektor.
- **Pegel und `sd` werden NICHT geglättet.** Beide werden gegen eine SCHWELLE
  gelesen; eine Glättung verschöbe die Wasserlinie vom autorierten Umriss weg.

#### 3. Client: EIN Feld, ZWEI Stufen, dasselbe Sampler-Textstück

`waterShade.waterSdGlsl()` ist ein einziger GLSL-Text, den beide Stufen der
Wasser-Variante einbinden — Vertex und Fragment können keine Funktion teilen,
also teilen sie diesen String. Das Gitter ist `uTlodWaterLevel[0]` über
`uTlodWaterGeom.xy`, die Ausdehnung ist per `textureSize` das Nahfenster; außen
antwortet er `TW_SD_DRY` (−10 000 m) statt ein Randtexel nach außen zu klemmen.
Das Trocken-Sentinel ist eine ZAHL und nicht das `NaN` des Pegels: `sd` wird auf
ein VORZEICHEN gelesen, also zieht eine trockene Ecke die einfache bilineare
Mischung ins Negative — die richtige Richtung — und kann keine Mischung
vergiften. Innerhalb eines Umrisses kann sie das nie tun (Dilatationsargument,
§ A16.5 Punkt 3; nachgemessen an 6561 bzw. 1681 Proben).

- **Der LIFT tort auf `sd ≥ 0`** (`tlodLift(h, p, nodeStep, sd)`). Die Distanz
  wird EINMAL pro Vertex genommen, vor beiden Taps des Morph-Paares: sie ist
  eine Funktion der Position allein, also tragen beide Terme dieselbe Zahl und
  das Paar bleibt in `f` stetig — und zwei Stücke verschiedener Stufen, die sich
  einen Vertex teilen, heben ihn beide oder keines.
- **Der Ring behält seine Werte** und muss es: sie sind es, die die bilineare
  Mischung INNERHALB des Umrisses das Profil reproduzieren lassen. Er ist
  bilineare STÜTZE, nie eine Fläche.
- **Das Fragment-Tor liest dasselbe `sd`**, mit einem weichen Band von
  `max(ein Bildschirmpixel, 0,5 m)`. Die ID-Maske behält genau eine Aufgabe:
  zu sagen, WELCHE Wasserart hier steht (`layer = twIsWater(a) ? a : b`). Die
  `sd`-Hälfte von `bindLayerIdUniforms` ist wieder gelöscht — kein totes
  Mechanismus-Paar.
  **ÜBERHOLT am 2026-08-25 (Bake v10, siehe letzter Nachtrag):** auch diese
  letzte Aufgabe war falsch besetzt — die Maske nennt die oberste GEMALTE Art,
  nicht die Wasserart. Das Raster nennt seine Art seit v10 selbst
  (`kinds` + `kind_idx`), und `bindLayerIdUniforms` ist ganz gelöscht.
- **Der F1-Deckel misst die GETORTE Hebung**: `waterTileCaps` nimmt das
  `sd`-Feld und zählt ein Texel nur, wenn es wirklich steigt. Sonst beschriebe
  die Zahl nichts.

#### 4. Der Fließ-Rahmen (F-C) — was die Glättung kauft, und was NICHT

Gemessen als größter Winkel zwischen den Fließvektoren zweier BENACHBARTER
Gitterpunkte innerhalb des Umrisses (`smoke_height_bake.py` [12h]):

| Fixture | roh | ausgeliefert (Box r = 2) |
|---|---|---|
| **Mäander** — Fluss als Band um seine eigene Linie, 8 m breit | **1,80°** (p99 1,71, Mittel 0,52) | **1,49°** |
| **Haarnadel** — Achse kehrt INNERHALB eines 160 × 65 m-Polygons um | **145,96°** | **66,32°** |

**Die Lesart, und sie entscheidet gegen ein zusätzliches gröberes Abtasten:**
ein autorierter Fluss hat den Sprung gar nicht — die Mittelachse seiner Linie
liegt für jede Biegung sanfter als die halbe Breite AUSSERHALB des Bandes. Die
146° gehören der Fixture, in der ein 6-m-Strich in einer seeförmigen Fläche
umkehrt. Ein gröberes Rahmen-Sampling brächte dort 66° → 41° und kostete jedem
schmalen Fluss die Fließrichtung an seinen Ufern; die Box ist die richtige,
billige Versicherung, und mehr ist an dieser Stelle nicht zu holen.

**Was danach übrig bleibt und NICHT behoben ist** (Messung, keine Vermutung):
`twFrame` staucht die WELTKOORDINATE um die Fließachse, also verstärkt sich
jede Rahmen-Änderung mit dem Abstand vom Weltursprung. Für eine Rahmen-Drehung
`dθ` ist die zusätzliche uv-Verzerrung ≈ `(1 − 1/aniso) · |p| · dθ / λ`
Wellenlängen. Auf der Mäander-Fixture (|p| ≈ 150 m, λ = 1,6 m, aniso = 3):
Mittel 0,52°/2 m → Faktor 0,45, schlimmster Punkt 1,49°/2 m → 1,30 — also eine
lokale Stauchung von 1,5× bis 2,3×, die `textureGrad` nicht kennt. Dazu kommt
der DRIFT-Term: er wächst mit `uTlodTime` (Wrap bei 3600 s), und bei
`sp` = 0,15 m/s sind das am Ende der Stunde 337 Wellenlängen Versatz — zwei
Nachbarvertizes 0,52° auseinander liegen dann **3,06 Wellenlängen** auseinander,
d. h. das Muster dekorreliert im Lauf von Minuten. Das ist die verbleibende
Hälfte von „alle paar Meter anders strukturiert", und es ist ein
Entwurfs-Thema (Flow-Map-Advektion mit periodischem Reset, oder die Anisotropie
fallen lassen), keine Panne — deshalb steht es hier und nicht im Code.

#### 5. Die Beweise (§ B5a)

| Was | Wo |
|---|---|
| `sd` innen/auf dem Umriss/im Ring, bed_kind unberührt, 6561 Innen-Proben ≥ 0 | `scripts/smoke_height_bake.py` **[12g]** |
| Nutzlast: gleiche Maske wie `level`, Rundung, Lattice | ebenda **[12g]** |
| Blur-Radius = Dilatation, Winkel-Tabelle roh/ausgeliefert, keine Re-Normierung, Stillwasser bleibt still, Fenster-Naht | ebenda **[12h]** |
| Client-Zwilling `rasterSdAt`: bilinear, Sentinel, 1681 Innen-Proben ≥ 0 | Browser-Smoke `smoke_world_height.mjs` (E3 gelöscht) **[W4a]** |
| Lift-Tor: Ring hebt nicht mehr, „Figur neben dem Wasser", GLSL-Pins | `native/tests/Derivations/terrain_lod.md` **[16]**, **[17]** |
| Deckel misst die getorte Hebung (2 → 1) | ebenda **[18] (e)** |
| Fragment-Tor: eine Smoothstep, Band, ID-Maske nur noch für den Look | `native/tests/Derivations/water_shade.md` **[7]** |

---

---


### Extension rig contract (P1)

A valid humanoid GLB contains every one of the 52 canonical base joint names
in `shared/models/rig/joints.json`. Base names use the same normalization as
`clipRetarget.normBoneName`: strip the leading `mixamorig` prefix and optional
colon, remove colons, then lowercase. Counting 52 arbitrary names is
insufficient. Duplicate normalized joint names are rejected. All skins are
inspected; a shared joint across skins counts once, while repeated entries
within a skin are invalid.

Additional skin joints are permitted only through the applicable package
`rigs` declarations. Extension full names match exactly; each declared group
must be present in full or absent, and each present link must have exactly
one node parent in the skin rig matching its declaration. A base parent uses normalized
identity; an extension parent uses its full declared name. Valid extended
models still report `rig="mixamo"`. Upload, normalization, texture refinement
and LOD validation all receive the character's declaration context. Generic
and static model contracts are unchanged.

Worldmap character rows carry these fields independently of scene recipes:

```json
{
  "model_sig": "<selected outfit mesh signature>",
  "model_rev": "<revision of selected full mesh and tier stat records>",
  "motion": {
    "rev": "<stable hash of resolved groups>",
    "groups": {
      "example_group": {
        "bones": ["ExampleBone1", "ExampleBone2"],
        "freq_hz": 2.2, "zeta": 0.15, "gravity": 0.35, "gravity_scale": 1.0, "spill": 0.0, "flatten": 0.0, "stretch": 0.0, "spread": 0.5, "flatten_floor": 0.6, "length": 1.0, "girth": 1.0, "translate": 0.0, "gain": 1.0, "axis_gain": [1, 1, 1],
        "max_deg": 25, "sag_max_deg": 25, "spill_max_deg": 25, "head_sag": 1.0, "squash": [0.6, 1.4],
        "rest_deg": 0, "rest_max_deg": 90, "straighten_deg": 0, "freetext_clothing_gain": 1
      }
    }
  }
}
```

`model_rev` is an empty string without a selected mesh. It is calculated from
small ordered stat records on each poll, outside the model-selection cache:
tier name, presence, `st_size`, `st_mtime_ns`, and `st_ino`. Mesh bytes are never
read for this revision. A tier appearing, disappearing, being rewritten in
place (mtime changes), or being atomically replaced (inode changes) invalidates
it even when the outfit signature is fixed. Upload and LOD publish complete
files using a temporary file in the destination directory and `os.replace`.
The selection cache watches candidate meshes and their model/reference sidecars
with the same stat fields, and caches the selected path and signature together.
The 3D client reloads on a change to either `model_sig` or `model_rev` and
takes content-versioned mesh URLs unchanged from the server,
and retains `motion` on each figure independently of mesh changes. P2 consumes
motion through the shared secondary-motion solver. Admin `/model/meta`
returns the same `motion` and `model_rev`; `/model3d` exposes `motion` at the
root and `model_rev` in its model entry.

Sidecars store `extension_rig: {fingerprint, groups, status, reason,
attempted, attempted_at, has_applied, metrics, per_tier}`. Reserved metadata has
`attempted=false`; it never suppresses the first real attempt. `has_applied`
tracks whether rigged bytes remain after a failed later attempt, so disabling
groups still restores the clean source. `groups` contains applicable group IDs. The fingerprint
is a versioned hash of applicable operation IDs, chains and parameters plus
`model3d_opts.extension_rig` overrides, including enabled and flip flags. Physics
fields and attribute profiles are excluded.
Statuses are `none_applicable`, `not_found`, `failed`, and `applied`. Reasons
explain skipped or failed operations. Metrics report weighted vertices per
group, edge-stretch percentiles at the declared test pose and the connectivity
leak flag. Chain metrics additionally report `leak_reason` (empty when bounded
segmentation is plausible), `measured_half_width`, `segment_radius` (metres),
`segment_axis_base`/`segment_axis_tip` (the final refined segmentation axis),
`segment_radius_max`, `segment_t_max`, and `part_vertex_count` (captured original
vertices, including vertices with zero extension weight). `segment_pass_history`
contains pass 0 and every accepted refinement pass, with `pass`, `radius` (metres),
`vertices` (original component vertices), `axis_base`, `axis_tip`, and `axis_shift`
(metres from the initial attachment station); refinement entries additionally have
`vertex_change_fraction`. `segment_passes` counts accepted refinement passes,
`segment_stop_reason` explains convergence, budget or a rejected pass, and
`segment_axis_shift` is the final shift. `segment_axis_length` is the fixed initial
axial length and `segment_cut_t` the declared dimensionless cut.
`uncaptured_in_part` counts original vertices within 0.9 times the final radius
and the inclusive axial interval [`segment_cut_t`, `segment_t_max`] that have no
positive final extension weight after four-joint reduction; this should be near
zero. `captured_beyond_radius` counts captured original vertices farther than
1.05 times the final radius, and must be zero for bounded segmentation (front-only
fallback is explicitly marked by `leak`). `thigh_weight_in_part`
counts captured vertices whose summed remaining `reweight_from` weight exceeds
0.1 after four-joint reduction; successful full transfer yields zero. In metrics-only runs (derived distance tiers),
this count covers vertices retaining positive chain weights; geometric segmentation
fields are unavailable because the existing rig is measured without re-segmentation. This name
is a diagnostic contract; the operation accepts arbitrary declared source joints.
`verts_per_group` counts positive final weights per link, and
`edge_stretch_p01_p50_p99_max` reports posed/rest edge-length ratios at the declared
test pose. `per_tier` records full/low outcomes for the admin model panel.
Legacy sidecars receive the reserved shape in model-meta responses without a
read-path disk write.

Generation, upload and job retrieval normalize humanoid GLBs before extension
operations. The clean normalized full source is `prerig/<signature>.glb`;
like `raw/`, it is never a model-selection candidate. Changed fingerprints
rebuild from this source to avoid repeated weight attenuation; matching
fingerprints are a no-op only after a completed attempt (`attempted=true`,
status `applied`, `not_found` or `none_applicable`). Requests are all-or-nothing: a failed group leaves
model bytes unchanged with a reason for each group. Gates allow larger output,
validate extension names and parents, preserve the 52 base-joint frames and
check normalized weights. Existing weights are scaled by `1-w`. The whole
export keeps the four largest deform weights (ties by skin joint index), then
renormalizes; reported metrics use this final representation.
Low is derived again from the rigged full and inherits its joints; manually
uploaded low tiers run independently. Generation, retrofit and LOD publication
process all expensive work in hidden `.process-*` directories on the same
filesystem, including low preparation. Such directories, `prerig/` and
`low/prerig/` are never selection/serving candidates. Only publication holds
`keyed_lock("model3d", "<character>:<signature>")` and
`keyed_lock("model3d_publication", "<model directory>")`; a snapshot token
(including deletion epoch) rejects stale results. Files replace via `os.replace`:
meshes/textures/backups first, tier sidecars next, full sidecar last. Model
metadata, revision and byte-route readers use the directory publication lock;
byte routes capture bytes before releasing it instead of opening paths later.
The stat-based `model_rev` changes only for final published mesh/tier changes.
Unchanged files retain inode/mtime. Separate HTTP requests may span revisions;
clients continue to reload when the published revision changes.

Uploads run persistence in `asyncio.to_thread`, so waiting for publication
cannot block the event loop. Every rebuild validates a base-only source and
requires normalization before creating prerig, even when automatic normalization
is disabled. Each backup records its own normalization evidence in its sidecar.
Preparation failure keeps published mesh bytes and reports its reason. With no
enabled groups and no applied rig to remove, the operation returns before mesh
reads or copies. Signature deletion and GC include both prerig directories.

Operations require meters, front `-Y`, up `+Z`, and an identity armature;
unmet prerequisites yield a skip reason. Admin-only rebuild routes and the
extension-bones Improvements queue expose retrofit. The character model panel
shows status, reason, metrics and per-group enabled/flip controls.

No motion field belongs to the scene-recipe payload or its fingerprint.
Motion currently uses package defaults and fixes `rest_deg` at zero. World settings,
equipment damping and motion overrides are resolved below; state poses remain P4.

### Collision capsules (`collision`)

One capsule set per humanoid (`rig "mixamo"`) GLB model, computed by the server (`app/core/collision.py`,
spec `docs/superpowers/specs/2026-11-08-collision-capsules-design.md`) and applied by both renderers through
`@anima/scene-render`: garment/hair vertices and extension-bone tips are kept outside them. Stored in the model
sidecar (`collision`) and delivered as `model.collision` by `GET /characters/{name}/model3d` and as `collision`
by `/characters/{name}/model/meta`, next to `extension_rig` (not in the worldmap poll — a client fetches the
model meta when `model_sig` changes). `null` for a model that gets none.

```
{"version": 7,
 "capsules": [{"id", "a", "b", "r", "region", "a_pos"?, "b_pos"?}],
 "skipped":  [{"id", "a", "b", "reason"}],
 "scales": {"leg", "arm", "torso", "head", "shoulder_hair", "chest", "chest_hair", "attached_part", "appendage",
            "outer_trunk"},
 "channels": [ChannelRecord],               // version 7, "Channels (version 7)" below; [] = none
 "channels_skipped": [{"id", "reason"}],    // version 7
 "channels_sig": "<sha256>",                // version 7, the server's currency
 "source": "own" | "base" | "body",
 "base_signature"?, "sha256", "computed_at", "error"?}
```

- `a`/`b` — joint names as in the model (compare with `normBoneName`); `r` — metres of the bind space;
  `region` — `leg` / `arm` / `torso` / `head` / `shoulder_hair` / `outer_trunk` (the fixed table, 17 capsules) or
  an extension region.
- **Extension capsules (version 2).** After the table, one capsule per chain bone of every APPLIED extension
  group (`extension_rig.status "applied"`) whose op is in `EXTENSION_CAPSULES` (`app/core/collision.py`):
  `pair_protrusion` → region `chest` (radius = p50 of the bone's dominant-weighted vertex distances, margin 0),
  `attached_part` → region `attached_part` (p75, margin 0) — both stay inside the skin (numbers in
  `EXTENSION_MEASURED`). `id` = `"<group>:<normalised bone>"`; a link with a next link ends at that joint, the
  last link is `a == b` = the bone with `b_pos` so the cap ends at its tip (the mean of its outermost 1 % of
  vertices). No such group → no extension capsule; a missing joint or too few vertices → `skipped`. A renderer
  that does not know the version binds nothing (`bindCollision` returns `null` for an unknown version).
- **Hair-only chest capsules (version 3).** `pair_protrusion` gets a second set, region `chest_hair`, id
  `"<group>:<bone>:chest_hair"`: radius = p95 + the hair fit's clearance (6 mm, `garment_fit.HAIR_CLEAR_M`), the
  last link's cap ending at the tip plus that clearance — out to the skin plus the gap the hair fit leaves. Its own
  scale (`chest_hair`, "Chest (hair)"). Only hair uses it (`HAIR_ONLY_REGIONS`): cloth keeps the inside-skin
  `chest` set, the extension-bone contact ignores it.
- **Hair-only shoulder capsules (version 4).** The table's `left_shoulder_hair` / `right_shoulder_hair`, region
  `shoulder_hair`: the clavicle (`LeftShoulder`/`RightShoulder`) to the upper-arm joint, radius p95 + 6 mm of the
  clavicle's dominant-weighted vertices — the shoulder top between the thin `chest` capsule and the upper arm.
  Own scale (`shoulder_hair`, "Shoulders (hair)"); hair-only like `chest_hair` (`HAIR_ONLY_REGIONS`). Numbers:
  `SHOULDER_MEASURED` in `app/core/collision.py`.
- **Appendage capsules (version 5).** `appendage_chain` → region `appendage` (p50, margin 0, own scale
  "Appendage"): one capsule per chain bone of a chain the generator drew into the body mesh, fitted like the other
  extension sets (`attached_part` stays the region of a part built onto the body). Cloth and the extension-bone
  contact use it, hair does not (`EXTENSION_REGIONS`; `HAIR_REGIONS`). A drawn part is sparse in the mesh, so a link
  under 16 own vertices is `skipped`; numbers in `EXTENSION_MEASURED`. `COLLISION_VERSION` (`collision.ts`) is THE
  version every reader compares against; a strand-hair record's frozen capsule list is bound under it, never under
  the record's own `capsules.version` (a payload bump would drop the colliders of every record fitted before it).
- **Outer trunk capsules (version 6, partners only).** The table's `outer_hips` / `outer_waist` / `outer_spine` /
  `outer_chest`, region `outer_trunk` (own scale "Outer trunk (partners)"), cover the torso set's three segments
  (Hips → Spine1 in two halves, Spine1 → Spine2, Spine2 → Neck) but follow the trunk's cross-section: per segment
  `a→b`, axis `e` = unit(b − a), front `f` = the two feet's summed foot → toe direction across `e`; over every body
  vertex, the axis runs through the middle of the front-to-back profile at the capsule's two ends, and the radius is
  the 0.25-quantile of the half-depth (front or back, whichever is farther) of the midline profile around that axis
  (× scale). Both endpoints carry positions fixed to the start joint (`a_pos` / `b_pos`, endpoint rule); the chest's
  `b_pos` lies r below Neck so its cap ends at the Neck joint. Without a foot or toe joint all four are `skipped`
  ("joint … missing"). Only ANOTHER figure's contact reads them (`PARTNER_ONLY_REGIONS` in `collision.ts`): the
  figure's own hair, cloth and extension-bone contact never do — the inside-skin `torso` set stays theirs. The rule
  and numbers: `CAPSULES` and `OUTER_MEASURED` in `app/core/collision.py`.
- **Endpoint rule.** An endpoint WITHOUT `a_pos`/`b_pos` is the joint's position. An endpoint WITH one is a
  bind-space point (the space of the body's POSITION accessor) fixed to that joint: it moves like a body vertex
  skinned 100 % to the joint, `p_now = boneWorld · inverse(boneBindWorld) · p_bind`. The head capsule uses it
  (`a` = `b` = Head, `b_pos` above the Head joint so the cap ends at the crown — the rig contract has no crown
  joint). `a == b` positions are a sphere.
- A capsule that could not be fitted (missing joint, too few vertices) is listed in `skipped`, never in
  `capsules`; `error` = the fit failed, `capsules` is empty.
- An outfit model on the base-body pipeline carries the set of the base body it was built on (`source "base"`);
  one on a meshed shape (an outfit body) carries that body's set (`source "body"`).
- Renderers read the capsules in the current frame through `bindCollision` / `capsuleNow` of
  `packages/scene-render/src/collision.ts` — the endpoint rule exists once (check:
  `scripts/smoke_collision_endpoints.mjs`); the admin viewer's "Collision capsules" toggle draws them with
  `createCollisionOverlay`.
- Region scales (`scales`, 0.5–1.5 per region) are a per-character override, `model3d_opts.collision_scales`, set
  admin-only by `POST /characters/{name}/model3d/collision/scales` (`{"scales": {region: factor}}`), which
  recomputes every stored model's set — the base body's first, then the outfits' inherited sets.
- **Garment push** (`createGarmentCollision`, `packages/scene-render/src/garmentCollision.ts`; both the 3D
  client's figures and the admin viewer). Every SKINNED mesh inside a garment subtree (§ A3a) gets its vertex
  shader patched: after skinning, the position is pushed radially out of each capsule it lies inside (closest
  axis point → radius), capsules in payload order, two passes, at most 16 per mesh (the first in payload order).
  The optional glTF vertex attribute `_COLLIDE` (0..1) scales a vertex's whole push; absent = 1. Which capsules
  push which garment is decided per garment `kind` (node extras `garment.kind`, § A3a): `hair` the `torso`, `arm`,
  `head`, `shoulder_hair` and `chest_hair` regions, `footwear` none (a fitted shoe is rigid and never pushed), every other kind all
  regions except `arm` (an arm passes through cloth; pushed out of the
  arm capsule the cloth goes into the body) and the hair-only `shoulder_hair` / `chest_hair`. Every garment is pushed under the BIND RULE: per vertex and capsule
  the radius is capped at the vertex's distance to that capsule in the bind pose (unskinned `position` against the
  capsule's bind-pose endpoints), so hair rooted into the scalp or lying on the shoulders is never lifted and cloth
  never puffs out to the capsule radii at rest — the push moves nothing in the bind pose, only what a pose drives
  deeper. The body is never pushed. Shadows use patched
  depth/distance materials with the same capsules. Without a garment mesh or capsules nothing is patched. The shader and the TypeScript `pushOutOfCapsules` are one rule
  (`scripts/smoke_garment_collision.mjs` executes the shader text); `scripts/check_garment_collision.mjs`
  measures with the SERVED capsule set (the `collision` record of the sidecar `MODEL.json` beside the GLB; a GLB-only
  fit only behind `--fitted`, printed as not the client's set — `scripts/smoke_check_collision_payload.mjs`) the penetration of a garment through the body on the real clips before/after the push, and with
  `--motion` (the `motion` payload) every clip also with the secondary motion running plus the SHOW-THROUGH of
  the moving tissue through the garment (share of the bind-covered tissue vertices in front of every fabric layer
  along their torso-fixed line of sight). The capsules never reach a chest under a jacket (the `chest` capsule
  around Spine2 → Neck, r ≈ 6 cm, lies far behind the fabric): what keeps the chest inside is the garment's own
  extension-bone weights (§ A3a). Kira's Black Blazer, run clip: 18.6 % mean / 44.4 % worst sample shown through
  with contract-only weights, 0.86 % / 1.51 % with them (plain pose without the motion 0.28 % / 0.09 %).
- **Extension-bone contact** (`SecondaryMotion.setCollision(payload)`, `packages/scene-render/src/secondaryMotion.ts`;
  both the 3D client's figures and the admin viewer — toggle "Extension collision", on by default). Every driven
  link with a swing budget (`max_deg` or `sag_max_deg` > 0) has a TIP in its bone frame: the next joint of its
  chain, else its most protruding own vertex (of the bind vertices skinned > 50 % to it, the one reaching farthest
  along its centroid lever). After the link's dynamics, the tip is tested with `pushOutOfCapsules`; inside, the
  link turns about its own joint, in the plane of its lever and the way out, by the SMALLEST angle that puts the tip
  outside — at most the link's swing budget (max(`max_deg`, `sag_max_deg`) × its motion share), else to the
  shallowest angle. The lever length is kept, children ride the corrected frame, the spring state is untouched.
  ANCESTOR CAPSULES are excluded per chain: a capsule whose start joint `a` is an ancestor of the chain root (or a
  bone of its `anchor_blend`) — a chest chain hanging from Spine2 collides with the arms, legs and head only, never
  with the Hips/Spine/chest capsules that carry it. Likewise the chain's OWN capsules: `a` on the chain root or any
  bone below it (its links and child groups) never pushes that chain; the capsules of OTHER chains do (read in
  the current frame, so they lag one frame behind those chains' own update). HAIR CHAINS are the exception: a group
  with `hair: true` (HairDeck's spring chains under Head, `app/core/hair_motion.py`) collides with every capsule
  of the hair regions (`HAIR_REGIONS` — head, torso, arms, `shoulder_hair`, `chest_hair`; `hairChainCapsules`), its ancestors'
  included; the joints that lie inside the head capsule at rest are not in the group (the server's `rigid`). The BIND RULE holds as for garments (radius capped at the tip's
  bind-pose distance). TODAY'S SKIN UNDER THE SWING (Ruling H11): a hair group's `anchor_blend` is
  `{bone: {body joint: share}}` — per chain joint (the rigid ones included; a chain whose every joint is rigid
  sends a group with `bones: []` and only these rows) the Head / Neck / Spine2 row that reproduces today's hair skin
  (`garment_hairdeck._anchor_blend`, bounded least squares over the chain's vertices) — and `anchor_from` the bone the
  chains hang from (Head). Each joint is placed at that blend of the body joints' motions since bind (linear, as
  skinning blends) times its bind frame, times its own swing scaled to the row's `anchor_from` share; at zero swing
  the hair is exactly where today's skin puts it. The hair contact runs on that final frame (the tip turned about
  the joint). Swing itself is a FIT input (profile `hair_swing`, default ON since Ruling H-R1 — explicitly off stays off; a HairDeck fit made on the default before that, with Swing off, is refitted on the CPU from its stored seeds at the next start under the new fsig, `garment_refit.swing_default_fits`, Ruling H-R9 — no hub job): with Swing off the fit is today's
  skin byte for byte and the payload has no hair group. Checks: `scripts/smoke_hair_today_skin.mjs` (hand-derived),
  `scripts/check_garment_collision.mjs --motion` (penetration on the real clips). Far LOD, no driven link or no payload → nothing is bound, no per-frame work. Checks:
  `scripts/smoke_extension_collision.mjs` (hand-derived), `scripts/check_extension_collision.mjs` (tip depth and
  tip offset from rest on the real clips, contact off/on).

#### Partner contact (cross-person)

Stage 1 of the cross-person collision (spec `docs/superpowers/specs/2026-11-13-cross-person-collision-design.md`
Parts 1–3, plan `docs/superpowers/plans/2026-11-14-cross-person-collision.md`): a figure's hair and extension chains
are also kept out of OTHER figures' capsules. Stage 1 changes no payload field (the partner-only `outer_trunk` set
of version 6 above is its only server part; version 7 belongs to stage 2, "Channels (version 7)" below); the rules live once in `packages/scene-render/src/partnerContact.ts`
and both renderers apply them (the 3D client to the figures on the map, the admin viewer to its probe,
`partnerProbe.ts`).

- **Selection** (per reader, per frame). A READER is a figure posed this frame, not in the far tier, with a driven
  link or a GPU hair push. A pair first passes the ROOT prefilter (`packages/scene-render/src/partnerFrame.ts`):
  |root_r − root_p| ≤ bindRadius_r + lever_r + bindRadius_p + `PARTNER_PREFILTER_SLACK_M`; only then are the
  spheres read. BODY SPHERE = the mean of all capsule endpoints in the current frame, radius = the largest endpoint
  distance plus that capsule's r; the reader's REACH SPHERE = its body sphere grown by its longest driven lever and
  by the hair meshes' bounding spheres. Candidates are the figures whose body sphere touches the reach sphere
  (gap ≤ 0); members of the reader's running pair interaction first, then the smallest gap, at most `PARTNER_MAX`
  (`selectPartners`).
- **Two-phase frame.** Phase A poses every figure (`Figure.update` in the 3D client, a bare mixer in the admin) and
  ends in `FigureRuntime.poseStep`; then `runFigureFrame` (`packages/scene-render/src/frameLoop.ts`, called by
  `NpcManager.tickSecondary` and by the Game-Admin's Library `PlacePreview`) selects the partners (`planPartnerFrame`),
  snapshots each selected partner ONCE (`snapshotPartner`) and runs phase B — each reader's strand hair and secondary
  motion against its partners' snapshots (`FigureRuntime.updateSecondary`, wrapped by `Figure.updateSecondary`) — so
  the result does not depend on the order the figures are visited in. The per-figure part (secondary motion, garment
  push, strand hair, partner binding, channel openings) is ONE runtime, `packages/scene-render/src/figureRuntime.ts`
  (Ruling A110); the browser scene's `Figure` (deleted in E3) wrapped it with the game's own phase A (bridges, travel, lift, first person). A partner's body capsules are exact in the frame;
  its extension capsules carry that partner's swing of the previous frame. The GPU hair push re-reads the partners on
  their final pose (`setGpuPartners`, after phase B). No partner (`partners` absent or `[]`) is today's frame bit for
  bit and allocates nothing.
- **Consumers** (`partnerCapsules`, payload order kept):

  | Consumer | Reads | Partner capsules it takes | Mechanism |
  |---|---|---|---|
  | hair chains (`hair: true` groups) | `SecondaryMotion.update(dt, {partners})` | every region, the hair-only ones included | link turn, Part 3 rules |
  | extension chains (every other driven group) | `SecondaryMotion.update(dt, {partners})` | every region except `HAIR_ONLY_REGIONS` | link turn, Part 3 rules |
  | hair meshes (GPU push, garment kind `hair`) | `GarmentCollision.setPartners` | as hair chains; the `PARTNER_COLLIDE_MAX` nearest to the mesh's bounding sphere | second uniform block `#ifdef COLLIDE_PARTNER` |
  | strand hair | `StrandHair.setPartners` | as hair chains; at most `PARTNER_COLLIDE_MAX` and the free slots under `COLLIDE_MAX` | partner slots ahead of the own capsules |
  | cloth, footwear | — | none | — |

  Every consumer drops `torso` when the partner's set has `outer_trunk` (the outer set encloses it). The figure's
  OWN `outer_trunk` capsules push nothing of its own (`PARTNER_ONLY_REGIONS`).
- **Part 3 rules** (link turn). Per chain a broad phase keeps the partner capsules within the chain's lever
  (+ `PARTNER_HYST_M`) of its root joint (`broadPhase`), at most `COLLIDE_MAX`, the farthest dropped. The work
  that does not depend on the chain runs ONCE (the shared cull, plan Task 9b): the consumer filter once per partner
  snapshot (shared by every reader and by the strand hair and the GPU push), the reader's pool once per frame, and
  for a consumer with three chains or more one cull per frame against a sphere about its chain roots (their mean;
  radius = the largest root distance + chain lever + `PARTNER_HYST_M`, plus 0.1 m). A chain whose root joint and
  lever lie inside that sphere reads the culled list, any other the whole pool; each keeps exactly the capsules of
  `broadPhase` + `nearestCapsules` over the whole pool (`chainPartners`, bit for bit). NO BIND RULE —
  a partner capsule applies at full radius. ONE search over the own and the partner depths (`contactAnglePair`),
  capped by the link's swing budget: the smallest turn outside both; when none within the budget is, the turn with
  the smallest OWN depth, the partner depth breaking ties — the own body always wins. HYSTERESIS: a partner capsule
  that pushed the tip last frame tests with r + `PARTNER_HYST_M`; the applied partner turn falls by at most
  `PARTNER_RELEASE_DEG_S` (`releasedAngle`, engaging is immediate). The spring state is never touched.
- **GPU hair push.** No bind rule; push only, faded per vertex: depth = r − d (d = the vertex's distance from the
  axis where the push starts), f = clamp((1.5·M − depth) / (0.5·M), 0, 1) with M = `PARTNER_PUSH_MAX_M`, radius
  r' = d + depth·f — a partner more than 1.5·M deep leaves the vertex inside rather than flipping it across. In
  every pass the partner capsules come FIRST, the own ones after (the own body has the last word).
- **The squeeze.** A hair vertex resolves the capsules it lies in TOGETHER (exit along the combined normal,
  `SQUEEZE_ROUNDS` / `SQUEEZE_STEPS`); the squeeze sets hold the partner capsules with f > 0 along with the own ones
  (`COLLIDE_GLSL_FUNCTION_SQUEEZE_PARTNER`), so hair squeezed between two figures ends on the partner's surface,
  never inside its own body.
- **Constants (measured 2026-11-15, `scripts/check_partner_collision.mjs`)**: `PARTNER_MAX` 4 (every other role of a
  group clip), `PARTNER_COLLIDE_MAX` 8, `PARTNER_PUSH_MAX_M` 0.04, `PARTNER_HYST_M` 0.0015,
  `PARTNER_RELEASE_DEG_S` 90 (1.5° a frame at 60 fps), `PARTNER_PREFILTER_SLACK_M` 1.0. Inputs: a pair clip of
  4.03 s (both halves, two loops, the second measured), model A with HairDeck hair (11 hair chain groups, Swing on)
  and an extension group, model B with an extension group, both collision v6; mm inside the PARTNER, off → on:

  | Reading | Off | On |
  |---|---|---|
  | A hair vertices, chains + GPU push (max / p90 / share > 1 mm) | 48.2 / 29.6 / 1.82 % | 8.3 / 6.6 / 0.01 % |
  | A hair vertices, GPU push alone (Swing off) | 40.0 / 17.7 / 1.80 % | 0 / 0 / 0 % |
  | A hair vertices, strand hair | 52.8 / 28.8 / 1.70 % | 14.5 / 5.7 / 0.73 % |
  | A hair chain tips (max / share) | 25.6 / 5.4 % | 17.4 / 2.5 % |
  | A extension tips (max / share) | 45.8 / 31.0 % | 0 / 0 % |

  `PARTNER_PUSH_MAX_M`: the smallest value that leaves no vertex inside with the GPU push alone (0.035 leaves
  11.4 mm, 0.03 19.6 mm). `PARTNER_HYST_M`: the smallest exit radius without flapping at the contact edge of a
  0.5 m/s probe sweep (0 and 1 mm leave single frame-to-frame jumps of 17–25 mm; from 1.5 mm none above 2.2 mm; a
  larger one only adds its own step to every onset). Back-and-forth (a delta reversing between frames) stays
  ≤ 0.1 mm p95 at every tested setting; what remains is the onset of contact itself — a tip at rest that the probe
  starts carrying jumps by the probe's speed, 4–8 mm a frame at 0.5 m/s, which no constant removes.
  `PARTNER_RELEASE_DEG_S`: the slowest rate no sweep reading of which is worse than at 240°/s (60°/s turns more
  often). Cost per reader and frame (node, `performance.now`, a loaded 28-core host): `snapshotMs` ≈ 0.02;
  a lone figure 0.00 added. Four partners add to the secondary motion, with the shared cull (six runs alternating
  with the code before it, median, min–max): 0.075 (0.071–0.111) ms to a figure with eleven hair chain groups on the
  GPU path (before: 0.166, 0.150–0.188), 0.063 (0.026–0.080) ms to it with strand hair (before: 0.079,
  0.062–0.097), 0.015 (0.012–0.035) ms to a figure with one extension group (before: 0.038, 0.025–0.045). What
  remains is the contact search itself (the tips the probes actually reach). Every depth and jitter number above is
  unchanged by the cull, bit for bit (halving `PARTNER_COLLIDE_MAX` changes nothing).
  Checks: `scripts/smoke_partner_rules.mjs`, `scripts/smoke_partner_contact.mjs`, `scripts/smoke_partner_frame.mjs`,
  `scripts/smoke_partner_probe.mjs`, `scripts/smoke_partner_hair_push.mjs` (hand-derived);
  `scripts/smoke_partner_cull_parity.mjs` (the shared cull against the code before it, bit for bit);
  `scripts/check_partner_collision.mjs` (the numbers above, on read-only copies of two models and a pair clip).

#### Channels (version 7)

Stage 2 of the cross-person collision (spec `docs/superpowers/specs/2026-11-13-cross-person-collision-design.md`
Part 4, plan Tasks 10–15). A package may declare `channel` regions on a body slot (`docs/plugins.md` "Optional
`regions` declaration (channels)"). A channel is an inside capsule of a RECEIVING body that another figure's accepted
chain may enter during a running pair interaction, instead of being pushed out of the body. The server resolves each
applicable channel per model into the bind space of the collision record (`app/core/collision_channels.py`). The
guidance rule exists once, in `packages/scene-render/src/channels.ts`. The 3D client applies it to the figures on
the map (`secondaryMotion.ts`, phase B). The admin viewer draws it and drives a test rod through it. No package in
this repository declares a region; the one channel the core itself declares is the mouth (below).

**The built mouth (Ruling A203).** Humanoids only — an animal or any other non-humanoid character has no mouth
group and no mouth channel. Every humanoid model carries the core's extension group `mouth_channel`
(`app/core/mouth_channel.py`, Blender op `mouth_part`): the skin is cut along the measured lip line, a closed pouch
runs from it toward the top of the throat, the extension bone `Jaw` (a child of Head at the jaw's hinge, weights
computed) opens it and the morph target `mouth_open` adds the upper lip's lift. Its channel record has the id
`mouth` — the renderers' mouth channel id, so a figure that carries it gets no head-bone mouth beside it — with
`placement: "rig"`, `a_pos` / `b_pos` / `r` of the BUILT geometry, `applied` = the override the build used, and
`open_height` (metres): the opening's height with the mouth fully open. A renderer opens the mouth with ONE number
0…1 (`packages/scene-render/src/mouthOpen.ts`): the jaw turns about the model's side axis by value × the bone's
`mouth_open_deg` (node `extras`), the morph target's influence is the value; contact asks for
`(2 · radius + 4 mm) / open_height`. A part the mouth channel accepts opens it as it comes at it, before it engages
(owner 2026-11-24, `mouthApproach`): with s, ρ the tip of its front link in channel coordinates, the factor is 0 at
s ≤ −(F + 0.04 m), rising linearly to 1 at s = −F, provided ρ ≤ R + max(0, −s) · tan(cone + 15°) and the front link's
lever is within cone + 15° of u; the mouth opens by max(the engaged value, factor × the whole part's value). Only the
jaw and the morph follow it, never the surface opening (`scripts/smoke_mouth_approach.mjs`). A model whose face shows no lip line has no such record
(`channels_skipped` gives the reason) and keeps the measured `mouth` of version 9. The reduced tier carries the
bone and its weights but no morph target.

**The mouth's default tilt (owner decision 2026-11-19).** Every mouth channel is tilted by −20° unless the character
stores another tilt: its axis turns 20° about the head's side axis away from the throat, toward the top of the head
(the channels' tilt rule: u turned by −tilt about the side axis, + = toward the back). One number in three places,
checked to agree by `scripts/smoke_mouth_channel.py` [1]: `app/core/mouth_channel.TILT_DEFAULT_DEG`, the Blender
build's `DEFAULTS.override.tilt_deg` (`mouth_part.py`, build 6 — every humanoid's extension step is due once, local,
0 hub jobs) and the renderers' `MOUTH.tiltDeg` (`contactTarget.ts`, for the measured mouth of version 9 and the
head-bone formula of a model without the built one). For a head with up +Y and face +Z the axis (0, 0, −1) becomes
(0, 0.342020, −0.939693) (`scripts/smoke_mouth_opening.mjs` [6]). `channel_declarations[].tilt_deg` carries −20 for
the mouth (0 for a package's channel): the Channels panel's neutral value, a draft equal to it is not saved. A
STORED override keeps its absolute tilt: tilt 0 stays 0 (20° below the new default), −20 equals the default and is
dropped at the next save; an override saved before the tilt existed reads 0.

**The teeth (Ruling A206).** The same build puts teeth, gums and a tongue into the pouch (Blender `mouth_teeth.py`,
step 7 of `mouth_part`, build 5 — 6 since the default tilt; the jaw's full angle is 30°). Per character `model3d_opts.mouth_teeth` switches
teeth and tongue and sets the shade and size (Channels panel, tab `mouth`; Save stores, the Build applies).
- Geometry: the upper row and gum weighted 1.0 to `Head`, the lower row and gum 1.0 to `Jaw` (rigid); the tongue
  copies the lower pouch wall's weights. Materials `mouth_teeth` (teeth and gums, colour in `COLOR_0`, present on
  that primitive only) and `mouth_tongue` (flat colour). At rest nothing of them is seen from the front, ±45° or
  30° below and every vertex keeps 1.5 mm to the outer skin; a build that cannot keep this publishes the mouth
  without teeth.
- The channel record adds `teeth_gap` (metres): the free height between the upper and lower front teeth with the
  mouth fully open. CONTACT uses it instead of `open_height` when present: `(2 · radius + 4 mm) / teeth_gap`
  (`mouthPassHeight`). `teeth` {status `applied`/`off`/`failed`, reason, left_out} says how the step went (for the
  admin; renderers ignore it).
- The opening pass (below) moves a mesh whose material is `mouth_teeth` with the SAME radial map as the skin, vertex
  by vertex (A211; the tongue likewise). The jaw opens by at most `teeth_gap` (17–29 mm on the stored mouths) while an
  entering part is 24–74 mm thick, so the teeth must give way. Because f is monotone along each radial ray from the
  nearest segment's axis, a tooth vertex behind the skin stays behind it; because f(d) ≥ T = r + 2 mm, no tooth vertex
  stays inside the part where the axial weight is 1 — straight, tilted or off the axis. The crowns bend smoothly (f is
  C1). The lower row keeps following the jaw (the map acts on the skinned positions of the frame). History: skipping
  the teeth let the part run through both rows; one rigid translation per row (aca0d0d27) pushed the rows' far
  vertices out through the upper lip and the chin; capping that translation by the skin left the rows inside the
  part. Numbers: `scripts/smoke_mouth_open.mjs` [6], `scripts/smoke_mouth_teeth_cap.mjs`.
- The reduced tier carries no teeth and no tongue (`lod.py` drops their faces before reducing).

**The record** (`ChannelRecord` / `ChannelOverride` in `packages/scene-render/src/collision.ts`):

```
"channels": [{"id": "<package>:<region id>", "kind": "channel",
              "a": "<owning joint>", "b": "<owning joint>", "a_pos": [x, y, z], "b_pos": [x, y, z],
              "r", "cone_deg", "funnel", "accepts": ["<op>", …], "min_length", "compress_min",
              "interaction_kinds"?: ["<kind>", …], "suppress": ["<capsule id>", …],
              "frame": {"side": [x, y, z], "up": [x, y, z], "front": [x, y, z]},
              "placement": "declared" | "rig",
              "applied": {"offset_mm": [side, up, front], "radius_scale", "depth_scale", "cone_deg"} | null}],
"channels_skipped": [{"id": "<package>:<region id>", "reason"}],
"channels_sig": "<sha256 of the wanted channels>"
```

- `a` = `b` = the owning joint (the region's `bone`, named as in the model). `a_pos` is the opening centre O.
  `b_pos` is the bottom, O + axis · depth. Both are bind-space points fixed to the owning joint (the endpoint rule
  above). The depth D and the axis u follow from the two points.
- `r` is the radius R in metres. `cone_deg` is the funnel half-angle α. `funnel` is the funnel length F in front of
  the opening, in metres.
- `accepts` lists the core ops whose chains may enter. `min_length` is the least state `length` of the entering
  chain. `compress_min` is the least depth scale. `interaction_kinds` is absent when any running pair interaction
  counts.
- **`frame`** is the body frame the offsets are read in, from the bind joints (names compared after
  `norm_bone_name`):
  - `up` = unit(Head − Hips);
  - `side` = unit(LeftArm − RightArm, without its component along `up`);
  - `front` = side × up, negated when its dot with LeftToeBase − LeftFoot is negative.
- **`placement`:**
  - `declared`: O = the owning joint + `offset` · [side, up, front], and u = `axis` in that frame, normalised.
  - `rig`: O and u are the `opening` that the region's `from_rig` op reports in its build metrics
    (`extension_rig.metrics[<rig id>].opening` = `{centre, axis}`, bind space; today only `inset_part`, since build 7).
  - A `from_rig` region gets NO channel when its rig is not built on the model or reports no opening. It never falls
    back to the declared offset. The reason goes into `channels_skipped`.
- **`applied`** is the per-character override used (null without one), stored in
  `model3d_opts.collision_channels[<channel id>]`. All four keys are required:
  - `offset_mm`: added to O along [side, up, front], each value within ±50 mm;
  - `radius_scale` and `depth_scale`: multiply R and D, each within [0.5, 2];
  - `cone_deg`: replaces α, within (0, 60].

  An id that no declaration names any more is kept. An invalid stored map counts as no overrides.
- **`suppress`** lists, in payload order, the capsules of the same set that an engaged link tip inside C skips:
  - every capsule whose bind-pose segment comes within its own r + R of the channel segment `a_pos → b_pos`;
  - every capsule whose start joint is the owning joint. A Hips channel therefore lists `hips`, `outer_hips` and
    `outer_waist`.
- **`channels_skipped`** lists every wanted channel that the model does not carry, with one of these reasons:
  - "Covered by the worn outfit";
  - "joint <bone> missing";
  - "No body frame: …";
  - "Rig <id> is not built on this model";
  - "Rig <id> reports no opening (an older build, or no pocket left after levelling)".
- **Exposure.** A channel with `exposed_only` (the default) exists only on a model whose worn pieces leave its slot
  uncovered (`extension_rig.hides_exposed_detail`). A piece with `outfit_piece.exposed_detail: true` shows it through.
  The item editor offers that switch for slots with an `exposed_only` rig or region. A base model is exposed, and so
  is a model without worn pieces. Exposure is identity: it is applied at every fit, relabel and apply, and it is NOT
  part of `channels_sig`.
- **Currency.**
  - `channels_sig` is the sha256 of the wanted channels: the applicable declarations with their resolved attribute
    values, the override, and for `from_rig` the reported opening (or the reason there is none).
  - A record's capsules are current when `version`, `sha256` and `scales` match. Its channels are current when
    `channels_sig` matches as well (`collision.channels_current`).
  - Every capsule refit resolves the channels too.
  - An inherited record (an outfit model, `source "base"` / `"body"`) re-filters the base's channels by THIS model's
    exposure and keeps only the `suppress` ids of its own capsules.
  - A renderer binds only `COLLISION_VERSION` 7. An older record is ignored until the server refits it on its next
    read (CPU only, 0 hub jobs).

**Save ≠ execute (ruling R4).**
- `POST /characters/{name}/model3d/collision/channels` (admin) takes exactly `{"channels": {<channel id>: override}}`,
  the whole map (`{}` clears it). It stores `model3d_opts.collision_channels` ONLY and returns `{channels, due}`. An
  invalid body gives 400. It never fits.
- A record whose capsules are current but whose `channels_sig` differs is served UNCHANGED. Its model's collision
  step shows the status `due`: "Channel settings changed — recompute to apply".
- Four actions apply the overrides, all local, CPU only and 0 hub jobs:
  - the explicit `POST /characters/{name}/model3d/collision` (`apply_channels`);
  - the Improvements type `collision_capsules` (done = capsules AND channels current);
  - the Figure tab's Build step `collision`, which runs when `collision.channels_due` is true;
  - the Base body tab's Run all kind `collision`.
- What the panels read:
  - `GET /characters/{name}/figure?plain=1` → `plain_body` carries `collision_channels` (the stored overrides) and
    `channel_declarations`;
  - `GET /characters/{name}/model3d` carries `model.channel_declarations` (beside `model.collision`), and the overrides in
    `options.collision_channels`.
  - `channel_declarations` = `[{id, bone, offset, axis, depth, radius, cone_deg, funnel, accepts, min_length,
    compress_min, exposed_only, from_rig, built, tilt_deg, placement, reason}]` (`tilt_deg` = the tilt without an
    override: the mouth's −20, otherwise 0; not part of `channels_sig`). `placement` is `declared` / `rig` from the stored
    record, or null with the reason ("Not computed" before the record has channels). Without a base model, the
    reason of every entry is "No base model yet".

**The guidance rule** (`channels.ts`; numbers in metres, angles as named).
- **Frame and zones.** A point P has the axial coordinate s = (P − O)·u and the radial distance ρ = |P − O − s·u|
  (`channelCoords`).
  - Cylinder C: 0 ≤ s ≤ D and ρ ≤ R.
  - Funnel Φ: −F ≤ s < 0 and ρ ≤ R + (−s)·tan α.
- **Binding.** `bindChannels` follows the endpoint rule of `collision.ts`. R and F scale with the owning joint's
  bind→world matrix, as a capsule radius does. A figure reads channels only from its partners' snapshots
  (`PartnerSnapshot.channels`, taken in the same two-phase frame as the capsules). A figure's own chains never enter
  its own channels.
- **The interaction condition** (`channelGate`), per entering chain and partner channel. All of the following must
  hold:
  - the chain's `MotionGroup.op` is in `accepts`. This is the effective op of the motion payload, so a mesh part
    that is switched on turns `appendage_chain` into `attached_part`;
  - its state `length` is at least `min_length`;
  - the reader and the partner are in the SAME running pair interaction: both have an `interaction`, with equal `id`
    (§ A8a);
  - when the channel names `interaction_kinds`, the interaction's `kind` is among them.

  A passer-by, or a figure in another interaction, is pushed out normally (Parts 1–3 above).
- **Engagement** (`stepEngagement`). It is evaluated once per update, before the solve, on the zone of the chain's
  link tips as rendered at the end of the previous update.
  - A chain ENGAGES when the gate passes, a link tip lies in Φ ∪ C, and that link's lever is within α of u.
  - It RELEASES when the gate fails, or when no link tip lies in the grown zone `CHANNEL_GROW`: F + h, R + h and
    α + δ, with h = `CHANNEL_HYST_M` 0.005 and δ = `CHANNEL_HYST_DEG` 10.
  - D is not grown. But while the chain is engaged, a tip PAST the bottom (s > D, ρ ≤ R + h) counts as inside the
    grown zone (`pastBottom`). The depth scale already compresses it, and releasing there would drop the guidance
    exactly where it is deepest.
  - The weight w ramps 0 → 1 on engagement and 1 → 0 on release over `CHANNEL_BLEND_S` 0.2 s. Guidance never snaps.
- **Radial guidance** runs per link, root to tip, after the link's dynamics and before the contact turn
  (`radialGuidanceAngle`, `allowedRadius`).
  - r_c = the link's own extension capsule radius (region `chest` / `attached_part` / `appendage`, start joint = the
    link) × the linear scale of the body joint its chain hangs from × the state girth.
  - The allowed radius is R' = max(0, R − r_c) for s ≥ 0, including past the bottom, and
    R'(s) = max(0, R + (−s)·tan α − r_c) in the funnel.
  - A tip with ρ > R' turns about its joint by the smallest angle that gives ρ = R'. The turn lies in the plane of
    the lever and the radial direction.
  - When no turn within a half turn reaches R', the turn of the closest approach is used.
  - A tip in front of the funnel (s < −F) is not guided.
  - The turn is multiplied by w and capped by the link's swing budget. That cap is applied on its own, separately
    from the contact turn's cap. Over the cap, the link stays where the cap leaves it.
- **Suppression** (`suppressedIds`). Where the guided tip lies in C, the partner's `suppress` capsules keep
  radius × (1 − w) in THAT partner's list, and they are dropped at w = 1.
  - Outside C, the funnel included, every capsule pushes.
  - Suppression acts on the engaged entering chain only. The receiving body's own garments and chains never change.
  - The receiving body is never deformed.
- **Depth** (`depthJoint`, `depthScale`), after the chain's last link.
  - s_tip is the axial position of the last tip.
  - s_e is the link joint nearest the opening: the first one at s ≥ 0. When no joint lies inside, it is the one
    closest before the opening (the largest s < 0, so s_e < 0). This way a one-link chain hanging from outside the
    opening is still shortened about its joint.
  - When s_tip > D − r_c, k = max(`compress_min`, (D − r_c − s_e)/(s_tip − s_e)); otherwise k = 1. k is blended
    1 → k by w.
  - The levers of the links from s_e on are scaled by k along their tips, about that joint. The tip lands at
    s_e + k·(s_tip − s_e). Whatever k cannot absorb stays past the bottom: no folding, no push.
  - A chain that grows (its state `length`) reaches deeper until the depth rule takes over.
- Everything acts on the RENDERED frame only. The spring state never sees it, so a released chain is exactly where
  the free one would be.
- `contactTips()` rows of a guided chain carry `channel: {id, w, k}`.
- With no channel on any partner, nothing of this runs and nothing allocates. The frame is bit-identical to the
  frame without channels (`scripts/smoke_channel_engagement.mjs` [7]).

**Admin viewer.** The toggles "Channels" and "Test rod" appear only in the Base body tab's viewer (Model3DViewer prop
`channelTools`, Ruling A102 — every other 3D preview shows neither, and the 3D tab has no Channels panel) and only
when the payload carries channels; both start off.
- "Channels" draws one wireframe per channel through the body (`channelWireframe`, colour
  `CAPSULE_REGION_COLORS.channel`), with a 20 cm grid of 1 cm cells in the chosen channel's opening plane.
- "Test rod" runs `guideRod` (w = 1, swing budget 30°) every frame. The rod passes through the opening centre; tilt
  pivots there (A102c), insertion is measured along the rod. Sliders and readout show cm (stored in metres). The rod's controls are length, radius, links,
  insertion along the axis (negative = in front of the opening) and tilt. The readout shows the turn per link, k,
  the distance past the bottom, the skipped capsules and w.
  The rod also OPENS the body (below): the readout adds the largest widening (mm) and the number of moved vertices;
  rod off restores the model exactly.
- The Channels panel sits beside "Collision scales" in the Base body tab's collision sub-tab. It has six sliders
  (side / up / front ±50 mm, radius × and depth × 0.5–2, cone).
  - Its live preview (`previewChannel`) is the same mapping as the server's resolution.
  - Save stores only. The panel then shows the step as Due, with a link to "Recompute collision capsules".

**The opening (Ruling A102).** While something occupies a channel the receiving body's surface opens around it; the
rule exists once, in `packages/scene-render/src/channelOpening.ts` (numbers: `scripts/smoke_channel_opening.mjs`).
- The occupant is a list of world segments a → b with radius r: a guided chain's links (`channelOccupants()` of
  `secondaryMotion.ts`, r = the link's capsule radius r_c × the engagement weight w, so the opening ramps with w), or
  the test rod's links.
- A body vertex P (skinned, this frame) at distance d from the axis of its nearest segment (nearest by surface, d − r)
  moves radially away from that axis to f(d) = d + T·(1 − d/b)² (d < b; identity from b). T = r + m (skin margin
  m = `OPENING_MARGIN_M` = 2 mm), band B = max(`OPENING_BAND_M` = 15 mm, `OPENING_BAND_K`·max(r, R)) with K = 1.5 and
  R the channel's radius, b = T + B (A102c: the band grows with the occupant, so the modelled region around the
  opening is carried outward with it). f(0) = T, f ≥ d, f ≥ T; B ≥ T always, so f' ≥ 0 (monotone, no fold-over) and
  f'(b) = 1 (C1, a rounded lip).
- Along the axis: z = 1 for −F ≤ s ≤ D, then 1 − smoothstep(e / f) for the distance e before −F or past D,
  f = `OPENING_FALLOFF_M` = 20 mm. Across the axis only the radial map bounds the opening, so an occupant wider than
  the channel opens a smooth rim, not a ragged one. The displacement is z · (f(d) − d). Moves under 1 µm count as none.
- Candidates: −F − f ≤ s ≤ D + f and ρ ≤ R + f + `OPENING_SLACK_M` (80 mm), taken ONCE per channel when it is first
  occupied; only skinned body meshes (never a garment's). Per frame they are narrowed by the occupant's reach
  (bind-time s, ρ against the segments' extent + b + `OPENING_POSE_SLACK_M`).
- The world displacement goes into a CLONE of the mesh's geometry, in bind space through the inverse of each vertex's
  blended skin matrix. The normals of the triangles touching a moved vertex are recomputed (bind space, seam-split
  vertices accumulated together). `restore()` swaps the original geometry back (positions and normals bit-identical).
- Cost (headless Chromium, SwiftShader host under load 20): 4–6 ms per apply on 12–21 k visited vertices of the two
  stored base models (r 20 / 50 mm). That is above the 1.5 ms target: the vertices really move (9–20 k), see the
  A102 report.
- Skipping and budget (A102b): the client recomputes an occupied opening only when `changed()` reports that its segments,
  the channel or a bone its region is skinned to moved more than `OPENING_SKIP_M` (1 mm) or turned more than
  `OPENING_SKIP_DEG` (0.5°) since its last apply; otherwise the last result stays. At most ONE recompute (or first
  bind) runs per frame across all figures (`OPENING_BUDGET` in `packages/scene-render/src/frameLoop.ts`), and the receivers are visited from a
  rotating start, so with n changed receivers each waits at most n − 1 frames. Measured by
  `scripts/bench_channel_opening.mjs` (node, 20 480-vertex synthetic region): held pose 0.006 ms/frame, walk about
  4.3 ms/frame for 1 or 3 receivers (3 receivers without the budget: about 13.8 ms).
- 3D client (and the admin's figure preview): after every figure's phase B and the caller's `afterSecondary` hook (the
  pair bends, so the zone and the opening read the bent part — `scripts/smoke_bend_engagement.mjs`), `runFigureFrame` collects each figure's
  `channelOccupants()` by partner and calls `applyChannelOpenings` on the receiving figure (`FigureRuntime`). No occupant → nothing to do; an empty
  channel restores; a model swap or dispose drops the openings.

**Channel sizes (2026-11-19).** The declared pelvis channel of the private packs (`inset_channel`) is D = 0.20 m and
R = 0.0303 m (cone 30°, funnel 0.05, compress_min 0.8, min_length 1.0):
- D = 20 cm is the owner's length. The longest stored entering part (0.1264 m, core r_c 0.0356) fully in gives
  k = 1 (D − r_c = 0.1644 ≥ 0.1264): nothing is compressed and nothing passes the bottom up to state length 1.30;
  compress_min 0.8 holds it in front of the bottom up to a tip at 0.1644 / 0.8 = 0.2055 m.
- R = r_mean + c. r_mean = 25.25 mm: the SURFACE radius (`r_surface`, the radius the opening widens to) of the
  entering links of the seven stored entering parts, equal per link within a part and equal per part (25.2 to the
  0.1 mm: 27.20, 27.16, 22.73, 18.12, 26.76, 30.20, 24.60 mm).
- c = the tolerance at which an average part widens the channel by NOTHING, the largest of what each rule needs:
  the readout's stretch is 0 for r ≤ R (c ≥ 0); the opening holds the wall at r + `OPENING_MARGIN_M`, so a rest
  wall at R ≥ r + 2 mm is not moved by it (c ≥ 2 mm); the guidance grows the channel to r_c + `CHANNEL_PART_MARGIN_M`
  whenever R − r_c < 5 mm (Ruling A161), and r_c ≤ r_surface, so R ≥ r + 5 mm never grows it (c ≥ 5 mm). The
  hysteresis h acts on release only. c = 5 mm, R = 30.25 mm, rounded up to 30.3 mm.
- With it the channel grows (A161) for a part whose thickest CORE link exceeds 25.3 mm (five of the seven stored
  parts: 27.6–35.6 mm) and keeps R for the two thinner ones; the readout's stretch is r_surface − R wherever a link is
  thicker (up to 6.7 mm for the thickest stored link).
- The mouth keeps its head-relative size: the formula mouth D = 0.5 · L, R = 0.1 · L (10 cm / 2 cm for the usual
  L = 0.2 m), the built mouth its build depth and radius (8 cm / 2 cm). It is meant to stretch: an average part
  (25.25 mm) stretches it by 5.25 mm (26 %).

**The channel readout** (`packages/scene-render/src/channelReadout.ts`, one pure function for both renderers). Per
receiving figure, channel and entering figure and per frame, null when not engaged, raw (nothing smoothed). Inputs:
the channel as bound this frame (O, u, D and the REST radius R — never the radius a part grew it to), the entering
chain's links as world segments a → b with r = the link's surface radius × girth × w (the radius the opening uses),
and the depth scale k its guidance applied. s(P) = (P − O)·u.
- `insertionM` = max over the links of (max(s(a), s(b)) + r), at least 0 — how far the part's surface front is past
  the opening plane; `insertionOfDepth` = insertionM / D (above 1 = past the bottom); `insertionOfLength` = the share
  of the chain's current length (after compression) at s ≥ 0, per link linear in s; `compressK` = k.
- `stretchM` = max over the links that reach s ≥ 0 of max(0, r − R); `stretchAtM` = max(0, the smaller s of the
  first link with that maximum); `stretchOpeningM` = the same over the links crossing s = 0; `stretchDiameterM` =
  2 · stretchM; `stretchRatio` = stretchM / R. The skin margin of the opening is not part of it.
- Engagements of the frame: `FigureRuntime.channelReadouts()` (receiver '' — the owner names it) and
  `inspect().readouts`; `inspectFrame` attaches each one to its engagement (`readout`, receiver filled in). The admin
  Poses preview prints it under "Channels" with its maxima over the last whole clip loop. The browser scene (deleted in E3) collected them after
  every phase B (`NpcManager.channelReadouts()`, raw) and publishes them on the HUD bus (`setChannelReadouts`,
  `channelReadoutFor`): at most 10 Hz, only while something is engaged, a final null on release (`game/channelReadouts.ts`).
  Nothing is sent to the server. Checks: `scripts/smoke_channel_grows.mjs` [6]–[7], `scripts/smoke_mouth_opening.mjs`
  [7], `scripts/smoke_mouth_open.mjs` [3b].

**Measured** (`scripts/check_partner_collision.mjs --channels`, read-only copies of two models, a pair clip and one
SYNTHETIC channel on a one-link chain; no real model declares one yet):

| Reading | Value |
|---|---|
| Engaged / w = 1 | 76.9 % / 67.8 % of the frames |
| ρ excess p95 / max | 0 / 26.81 mm (the max comes from frames where the needed turn exceeds the swing budget) |
| Past the bottom, max | 0.13 mm (11.94 mm with s_e limited to joints inside) |
| k_min | 0.8835 |
| Added time | +0.002 ms per frame |

Checks:
- `scripts/smoke_region_declarations.py` (manifest);
- `scripts/smoke_collision_channels.py` (resolution, suppress, sig);
- `scripts/smoke_collision_scales_route.py` [5]–[6] (route);
- `scripts/smoke_channel_guidance.mjs` (the rule, hand-derived);
- `scripts/smoke_channel_engagement.mjs` (solver, parity);
- `scripts/smoke_partner_frame.mjs` [7] (snapshots);
- `scripts/smoke_channels_flow.py` (Build, Run all, outfit rows);
- `scripts/check_base_body_ui.mjs` [15] (panel).

### Hair strands (`hair_strands`)

The per-strand hair simulation (strand-hair spec `docs/superpowers/specs/2026-11-13-strand-hair-design.md`
§ 6.2) runs in both renderers on data the server computes once per hair fit (`app/core/hair_strands.py`). A client
detects no cards, rows, pins, colliders or face boxes itself.

**Record v3** — compact JSON, cached as `<fit stem>.strands.json` beside the fit (plus `<fit stem>.strands.npz`
with the per-vertex binding), keyed by the fit GLB's sha256 and the character's collision scales:

```
{"version": 3, "item_id", "fsig", "mode": "hairdeck" | "haar", "fit_sha256",
 "frame": "head_bind", "head_bone": "mixamorig:Head", "rows": 17, "cards": S,
 "rest":      [S*17*3 floats, m],      // per card 17 centreline rows, root first
 "pins":      [S ints >= 1],           // the leading pinned rows of each card
 "free_arc":  [S*17 floats, m],        // arc from the last pin, 0 on pins
 "free_frac": [S*17 floats 0..1],      // 0 at the last pin, 1 at the tip
 "follow": {"bones": [Head, Neck, Spine2], "w": [S*17*len(bones) floats]},   // rows sum to 1
 "ear_y", "face_box": [x0, x1, y0, y1, z0], "eye_box": [x0, x1, y0, y1, z0], "landmarks": "profile" | "fallback",
 "sdf": {"dims": [nx, ny, nz], "lo": [x, y, z], "vox", "order": "x_fastest", "unit": "mm_int8", "data": base64},
 "capsules": {"version": V, "capsules": [CollisionCapsule], "scales": {…}},   // V = collision version at fit time
 "params": {"damping", "stiffness", "bend", "iterations", "root_deg", "root_frac", "fly_soft", "fly_arc",
            "tether", "tether_r0", "tether_r1", "tether_head", "head_clr", "face_box"},
 "vertex_attributes": {"card": "_STRAND_CARD", "u": "_STRAND_U"}}
```

- **Frame.** Every position (`rest`, `sdf.lo`, the boxes, the capsules' `a_pos`/`b_pos`) is in the bind space of
  the served GLB (the space of the body's POSITION accessor; the fit's body is the body the figure stands on,
  § A3a). The SDF and the boxes ride the head bone rigidly: `world = Head_now · Head_bind⁻¹ · p`.
- **Rows.** HairDeck cards are square tubes, 4 vertices per true row; the true row centres are resampled by arc
  length to 17 rows. **Pins** (rule `scalp_free`): row 0, every row within 2 cm of arc, and the leading rows that
  stay within 6 mm of the body up to 4 cm of arc; `pins[k]` counts the leading run.
- **Follow.** The animated target of a row is where today's skin puts it: `Σ_b w_b · (bone_b now · bone_b bind⁻¹)
  · p_bind` with the row's Head / Neck / Spine2 blend (`garment_fit.hair_weights` at the row). Pinned rows are
  `{Head: 1}`. A skin without a Neck lists two bones.
- **SDF.** `garment_fit.body_sdf` of the fit body, cropped to `x cx ± 0.15`, `y chin − 0.05 … top + 0.06`,
  `z cz ± 0.16` m (the grid the pins are counted on), sent from the CHIN up with the NECK cut away (Ruling H-R8,
  record v2, `hair_strands.SDF_FLOOR` / `SDF_NECK`): the payload's lowest row is the last one of its grid at or
  below the chin (`lo` is that row), and every voxel below `ear_y` AND behind the head's centre plane `cz` reads
  +127 (outside). The SDF rides the head rigidly; the neck below 5 cm under the chin, and the neck between chin and
  ear behind the jaw, turned with the head and held hair that rightly follows Neck / Spine2 35–50 mm "inside" (a
  card resting there was pushed along it: Kira, sit, 1.77× its length). Measured on Kira and Lirien with the game's
  turns and snaps: the chin floor alone left 13.9 / 21.1 mm (celebrating, snap), the ear-line floor let hair
  35–47 mm into the jaw, chin + neck cut ≤ 1.04 mm. The neck is the capsules'. Every second
  voxel of `VOX_M` (6.8 mm); int8 millimetres clamped to ±127, x fastest: byte
  `(ix, iy, iz)` at `ix + nx·(iy + ny·iz)`. Outside the grid it reads +0.127 m. Exact within 6 voxels outside the
  body (`SDF_EXACT_BAND_VOX`); inside, the voxel EDT reads up to about one voxel shallow.
- **Boxes.** Face keep-out (used by the sim): `|x − cx| < 6 cm`, `chin < y < brow + 1 cm`, `z > cz + 0.25·head_d`;
  eye box (the checks only): `|x − cx| < 4 cm`, `nose + 1 cm < y < brow + 0.5 cm`, same plane. The landmarks are
  `garment_hairdeck.head_landmarks` (`landmarks "profile"`); a head whose profile shows no face uses
  `brow = top − 0.09`, `nose = chin + 0.06` (`"fallback"`).
- **Capsules.** `collision.fit_capsules` of the fit GLB with the character's region scales, bind space; the client
  keeps the hair regions (`HAIR_REGIONS`) under the bind rule (`tipBindFactors`). The extension capsules of the
  body the fit was made on (`collision.extension_chains` of `model3d/<body_id>.json`, e.g. `chest_hair`) follow the
  table's — a chain bone the fit GLB lacks is skipped (Ruling H-R4).
- **Files.** `<item>_<fsig>.strands.json` / `.strands.npz` belong to their fit's group
  (`garment_store.parse_name`): the artefact GC keeps and deletes them with the fit (Ruling H-R3).
- **Params.** The mode's set (`hair_strands.PARAMS`): HairDeck `root_deg 10`, HAAR `root_deg 0`; the Stiffness
  slider multiplies `stiffness` on the client.

**Per-vertex binding.** The hair primitive of the served FULL-tier assembly carries two custom attributes, written
from the npz (`garment_assembly._attach_strands`) only when the record was made of the very fit bytes grafted and
has one entry per vertex:

- `_STRAND_CARD` — `UNSIGNED_SHORT` SCALAR, card + 1; 0 = rigid (the scalp cap);
- `_STRAND_U` — `FLOAT` SCALAR, the vertex's place along the 17 rows, in [0, 16].

three's GLTFLoader exposes them as `geometry.attributes._strand_card` / `_strand_u`. The Hairstyles preview GLB
(`GET /characters/{name}/garments/{item_id}/model`, a HairDeck fit) carries the same two on its hair primitive
(`hair_strands.preview_glb`, Ruling H-R5), versioned `<content version>.s<record version>` (`.s2`;
`hair_strands.preview_version`, also
the `v` of the hair GET's `preview_url`). The distance tier (`low_url`) carries neither. The assembly's hair state carries `strands` = the record's sha256, so a new record
re-assembles on the CPU. A record whose `cards` or vertex binding does not match the served primitive leaves the
hair on its skin — never scrambled.

**Routes.**

- `GET /characters/{name}/model3d` → `model.hair_strands = {"url", "sha256"}` or `null`; the same in
  `/characters/{name}/model/meta` (`hair_strands`). `null` with Swing off for the worn hairstyle, without an
  assembly with grafted hair, or without a record.
- `GET /characters/{name}/model/hair-strands` (public segment `model`): the record whose sha256 the CURRENT served
  full assembly carries. `ETag: "<sha256>"`, compared with `http_files.etag_matches`; a match is a 304 that reads
  and builds nothing; 404 is the normal "no strands" state.
- `GET /characters/{name}/garments/{item_id}/hair-strands` (admin): the record of the Hairstyles preview's fit
  (`garments.preview_path`), built when missing, regardless of Swing; same ETag rule. The hair GET names it as
  `preview_strands_url` (`null` without a preview fit).

**The sim (pure).** `packages/scene-render/src/hairSimMath.ts` (no `three`): `bindStrands` turns the record and the
two attributes into rest frames + per-vertex offsets (`StrandMismatch` when they do not belong together),
`strandTargets` puts every row where today's skin puts it (`Σ_b w_b · bone_b now · bone_b bind⁻¹ · rest`),
`StrandSim.step` runs spec § 6.2.1 (Verlet + pendulum pull, length/bend passes, angle limit against the TARGET
segment, head SDF + capsules under the bind rule + face box in head-bind space, tether) and `rebuild` writes the
vertices in head-bind space. At rest every term is zero: the rebuilt mesh equals the bind mesh bit for bit.
Ruling T-U3 (tilted hair falls): the pull, the angle limit and the tether aim at `StrandSim.hang`, the target
shifted by `free arc below the scalp / stiffness × (world down − the row's bind down now)` — the follow bones' −Y by
the row's weights (`StrandFrame.follow`, the head when absent), ramped in between 20° and 45° of tilt (below, the
spike's tuned drape stands), kept on the row's side of the head and the capsules (one share per card, out of the
face box). Upright it is the target bit for bit; a figure lying face down lets its
hair hang towards the floor instead of keeping it level behind the head.
Ruling H-R10 (the stray card and the flyaways of the game's turns): the Verlet step runs in the TARGET's frame —
damping on the velocity relative to the target's, the pull towards the target of the row's own step (damped in
world, a walk at 3.4 m/s was 8.2 m/s² of drag); the head SDF has the last word over a capsule or the face box
that pushed a row back into the head; the head tether holds only the leading run of head-resting rows after the
last pin (a row resting on the head again after free rows, held alone, pinned the middle of a swinging card:
3.6×); a final length clamp shortens every free segment to `STRAND_STRETCH_MAX` (1.05) × its target length, root
to tip, each moved row out of the colliders again. `RootInertia` (per handle) lets the sim feel the figure root's
motion only up to `STRAND_ROOT_LIMITS` (the spike's tuning motions: 2.47 m/s², 2.58 rad/s²) and carries the rest
rigidly (`StrandSim.carry`, rows, previous rows and previous targets): a yaw snap or the 10/s turn ease turns the
hair with the body. The clients read records of ONE version only — `STRAND_RECORD_VERSION` (scene-render) and `StrandSim.RecordVersion`
(native), both equal to the server's `hair_strands.RECORD_VERSION` (3; `scripts/smoke_strand_record_version.py`
keeps the three together: from 2026-12-12 to 2026-12-16 the server wrote 3 while both clients read 2, and every
strand hair stood still). A SAFE-Hair fit's record says mode `"haar"` (its cards are HAAR's).

**Proofs (§ B5a).** `scripts/smoke_hair_strands_record.py` (the record on a hand-built head and two cards: pins,
rest, free arc, `u`, follow rows, SDF decoding, boxes, cache), `scripts/smoke_hair_strands_graft.py` (the
attributes' round trip, the full tier only, a mismatch refused, the assembly state),
`scripts/smoke_hair_strands_route.py` (ETag/304/404, admin-only preview, `model.hair_strands`, the preview GLB's
binding), and `scripts/smoke_hair_sim.mjs` (the sim on a quantized sphere head: exact rest, angle limit, tether,
SDF depth and eye box under sway/walk, scalp exposure, HAAR without limit, follow rows under a pitched spine with
the torso capsule; H-R10: length clamp, leading-run head tether, relative damping at walk speed, the head's last
word, `RootInertia`; T-U3: a card of a head turned 90° hangs straight down). `scripts/check_hair_sim.mjs --tilt`
tilts the figure forward, back and sideways by 90° and reports the free chords' world-down component per phase;
`--game [--snap]` drives the real hair with the client's own turn
ease and walk speed (Browser-Szene `npcWalk.ts` (E3 gelöscht)) and reports the longest card against its target (stretch) and
the near-horizontal flyaways.

**The handle and the budget (3D client).** `hairSim.ts::createStrandHair(three, root, record)` binds a record to the
figure's hair mesh (`null` without the two attributes or on `StrandMismatch`) and keeps its colliders: the record's
capsules WITHOUT the head capsule (Ruling H-R7 — the head is the SDF's), taken into the hair mesh's bind space per
frame. `update(realDelta, {frozen})` runs after the mixer and `updateMatrixWorld`, before the secondary motion:
fixed `STRAND_DT` steps at any frame rate (Ruling H-R11: the steps that fit into the delta plus the carried remainder,
at most `STRAND_MAX_STEPS`; each step at the pose of its own time between the last frame's and this one's — follow
matrices and head slerped by `lerpFrame`, capsule ends linear; a longer frame takes its last 4/60 s and carries the
head's motion before them rigidly), a reset to the targets after a delta over
`STRAND_RESET_DELTA_S` or a head jump over `STRAND_RESET_JUMP_M` (teleport, model swap, unfreeze), none while
frozen, the rebuild once per frame with a step, through the head of its last step; `costMs` is the measured whole
`update` of a stepping frame, every step included (EMA), so a slow client admits fewer figures. While a
figure runs per strand its hair mesh leaves the garment push (`GarmentCollision.excludeMesh`) and its hair groups
leave the spring chains (`secondaryMotion.withoutHairGroups`); off, both come back. `pickStrandFigures` admits per
frame, nearest first, at most `STRAND_LIMITS.maxFigures` (2) figures within `enterM` (8 m; a running one leaves
past `leaveM`, 9 m) whose summed `costMs` stays within `budgetMs` (8 ms); the first-person body never runs. The
client (`packages/scene-render/src/strandBudget.ts`, `NpcManager.tickStrandHair`) fetches `model.hair_strands` only for
full-tier figures within `leaveM` and caches records by sha256. A record named for a model whose hair carries no
`_STRAND_*` attributes is refused once with a console warning; that figure stays on the spring chains. Proofs:
`scripts/smoke_strand_hair_handle.mjs`, `scripts/smoke_client_strand_wiring.mjs`; real hair:
`scripts/hair_strands_export.py` + `scripts/check_hair_sim.mjs` (eye rows, SDF depth, scalp exposure against the
bind rest and against today's skin, ms per frame on the library clips).

### Footwear (`foot_pose`, garment kind `footwear`)

A fitted SHOE is a rigid garment, meshed once per item from the item image and fitted per character × body on
the CPU (spec `docs/superpowers/specs/2026-11-10-footwear-rigid-shoes-design.md`). The server decides everything
geometric — scale, placement, the foot's extension, the lift, the body cut — and delivers it in the served model;
both renderers apply the one record through `@anima/scene-render` and add nothing of their own.

**Kind.** An `outfit_piece` in mode `own_mesh` (`outfit_piece.mesh_mode`) whose slots are exactly `feet` is garment kind `footwear`,
method `shoe` (`garment_set.garment_kind_of`); every other own-mesh piece stays `clothing`, a multi-slot piece
(tights) included. The clothing edit chain never runs for it. Footwear is never part of the body texture, whatever
its mode: without an accepted fit on the current body it is missing (bare foot) with the warning
`MESH_ITEM_NOT_READY` (`base_body.py`) until its fit is accepted.

**In the served GLB** (the assembly, § A3a; `garment_assembly.py`):
- two shoe nodes `garment_footwear_<item_id>_<side>` (`side` `left` / `right`), extras
  `garment = {kind: "footwear", item_id, fsig, side, part: "foot"}`, opaque, skinned on Skin 0 to Foot/ToeBase
  ONLY — no leg bone ever carries weight (a boot adds a shaft node per side on the Leg: Boots, below). In the bind pose the shoe sits rotated back by the extension (its heel tip points under
  the floor): a bind measurement must never read it (below).
- the body CUT under the shoe: the fit record's geometric `cut` (Foot/ToeBase bone space — no vertex indices) is
  applied per tier to every body primitive (`footwear_cut.apply_cut`, `glb_mesh.rewrite_body_primitives`):
  forefoot slimmed, faces inside the shoe's footprint and below its cap removed, crossing faces bisected along the
  topline, throat conformed. Renderers hide nothing; the stored bare `{sig}.glb` stays whole.
- at most ONE footwear piece per outfit (slot `feet` is single occupancy): the piece worn in the feet slot per the
  bare sidecar's `pieces`, else the first by item id; another one is left off with `FOOTWEAR_SECOND` in the
  assembly sidecar's `garment_warnings` only.
- no collision capsules (`garmentCapsules("footwear")` → `[]`, "Collision capsules" above: a rigid shoe is never
  pushed) and no layering of its own (a boot's shaft is the inner piece of trousers worn over it — Boots, below).

**Boots** (spec `docs/superpowers/specs/2026-11-11-footwear-boots-mens-design.md` § 6–§ 8, § 11). A shoe whose
wall top stands more than `SPLIT_MARGIN_M` (1 cm) above the wearer's ankle is SPLIT in the fit, at that wearer's
ankle (`y_split` = the Foot joint's height in the shod stand; per fit, never per item):
- **Parts and nodes.** Per side the foot part (`garment_footwear_<item_id>_<side>`, extras `part: "foot"`) and the
  shaft (`garment_footwear_<item_id>_<side>_shaft`, `part: "shaft"`, double-sided material) — FOUR nodes, both
  tiers. The shaft node's extras carry `collar_bind_m`: the bind-space height of the COLLAR, the closed rim of the
  opening (`footwear_fit` step 9, fit version 9 — the shoe analysis' highest closed slab ring, placed by the fit;
  since fit version 10 a knee-high shaft whose collar stands above the Leg joint (knee) − `KNEE_MARGIN_M` (4 cm) is
  CLIPPED there by a horizontal plane in bind space and `collar_bind_m` is that plane — at most `SHAFT_CLIP_MAX_M`
  (5 cm) is clipped off, more refuses the fit, gate `shaft_clip_m`; `knee_margin_m` ≥ 4 cm after the clip).
  It is the shaft's top for every reader — `shaft_poke`, the tucked hem, `check_footwear.mjs`; the node's highest
  vertex is not: a pull tab, a loop or a tongue stands above the rim (the P2 Work Shoes' back tab, 2.9 cm). The index buffer is split at `y_split` by face centroid; the faces of the band (`y_split ± SPLIT_BAND_M`
  = 2 cm) straddle the node boundary and their vertices appear in BOTH nodes with identical bind positions and
  weights, so the two nodes never crack. Below the band the boot is the rigid shoe above (Foot/ToeBase); above
  the band the shaft carries the side's Leg / UpLeg only (the clothing transfer restricted to them,
  renormalised) — no vertex above the band has Foot or ToeBase weight; across the band a smoothstep blends the
  two. `foot_pose` is the foot part's alone and unchanged; nothing in either renderer reads `part` —
  `figureBox`, `inGarment`, `footPoseMatches` work by `kind` and `fsig`, and a figure applies the record to the
  four nodes exactly as to two.
- **The body is cut away under the boot** (`footwear_cut` version 5, boots plan Task 9 fix 4, Ruling 15e). For a
  split fit the cut removes the side's foot AND lower leg up to the COLLAR PLANE (the fit record's
  `shaft.collar_plane`: the widened rim's plane, normal up, lowered by a knee clip) and bisects cleanly on it; a body
  hidden in a boot can show nothing, so nothing of it is kept. At the collar the leg's edge is conformed into the
  boot's OPENING (`shaft.opening`: centre + inner radius per 15° bin): the leg from 5 cm under the plane to
  `COLLAR_FADE_M` 1.5 cm above it is scaled about the opening's centre to the inner radius minus 2 mm, faded out
  above the plane, and the cut edge snapped inside — the leg runs into the collar without a step. Geometric (plane +
  opening), never vertex indices: both tiers and every rebuilt body are cut alike. Gates: `shaft_poke` (≤ 0.5 %,
  the cut edge outside the opening) and `collar_conform_m` (≤ 25 mm, the largest pull); the shaft's push gates
  read only the collar band (3 cm under the plane up). A camera looking into the collar of a seated figure sees the
  leg's edge inside the shaft, never the inside of the body shell above it.
- **The hem mode is assembly state** (`outfit_options`, profile `equipped_options.boot_hem`, saved with an outfit):
  with own-mesh trousers worn over a boot, `over` (the default) layers the trousers over the two shaft nodes
  (`garment_layers`, the shaft as the inner piece), `tucked` cuts the trouser leg 3 cm under the collar (the lower
  side's `collar_bind_m`)
  (`footwear_cut.plane_cut`) and falls back to `over` when the leg is too wide (`hem.fallback "too_wide"` in the
  layer record and the assembled sidecar's `garments`). Trousers in the body are always inside the boot. The mode
  changes only which trousers mesh is grafted — a new assembly and so a new `model_rev`.
- **Payload unchanged.** No new key in `foot_pose`, `/model/meta` or the worldmap; a boot is visible to a client
  only as the two extra nodes.
- **Measured** by `node scripts/check_footwear.mjs` (proofs below): the seam gap per frame, the shaft's turn
  against the Leg, the shin poking through the shaft, the seated thigh in the shaft's top 5 cm, and the body's
  open boundary loops under the shaft (anti-goal: 0).

**Payload.** `foot_pose` sits in the ASSEMBLED sidecar only, beside `collision` and `extension_rig`, and is
delivered as `model.foot_pose` by `GET /characters/{name}/model3d`, as `foot_pose` by
`/characters/{name}/model/meta` (not in the worldmap poll — a client fetches the meta when `model_sig` changes) and
as `served_foot_pose` by `GET /characters/{name}/figure` (beside `served_url`, the Figure tab's viewer).
It is `null` whenever the served file is the bare one (no shoe fitted, or the assembly still being rebuilt — a pose
is never served without its shoe; `garment_assembly.served_foot_pose`).

```
{"version": 1,
 "source": {"item_id", "fsig", "glb_sha256"},   // glb_sha256 = the FULL tier's assembled bytes
 "bones": {"<joint name>": {"axis": [x, y, z], "deg"}},
                                               // Foot and ToeBase per side: a turn about a unit axis in the
                                               // bone's LOCAL bind frame (Foot + the extension, ToeBase back)
 "root_lift_m": 0.0526,                        // metres of the model's bind space
 "contacts": {"left":  [{"bone", "pos": [x, y, z], "role": "heel" | "ball" | "toe"}, …],
              "right": […]},                 // sole points, bind space, fixed to their bone
 "rest": {"box":   {"min": [x, y, z], "max": [x, y, z]},
                                               // the BARE body's figure box (`figureBox`: every non-garment
                                               // primitive's raw AABB through its node's world matrix), the
                                               // glTF scene frame; min.y is the floor the figure is anchored on
          "soles": {"left":  {"heel": [x, y, z], "toe": [x, y, z]},
                    "right": {…}}}}            // the BARE body's rest soles (`restSolesOf`: lowest dominant-
                                               // Foot/Toe* vertex behind the ankle / ahead of the ball, in the
                                               // ROOT BONE's rest frame); a side the body lacks is left out
```

- Joint names as in the model, compared with `normBoneName`. A record of another `version` is ignored.
- `contacts` follow the collision ENDPOINT RULE (`jointNowFrom`): a bind-space point that moves like a vertex
  skinned 100 % to its bone (`footContactsNow`).
- **Match, not hash.** A renderer cannot cheaply hash what it loaded, so it applies the record only to a figure
  that carries a node of kind `footwear` with the record's `item_id` and `fsig` (`footPoseMatches`) — the low tier
  carries the same nodes. A record that does not match is a no-op everywhere, so an outfit switch or the bare file
  served during a rebuild never extends a bare foot.
- **`rest` is measured by the SERVER on the bare file of the same body** (`app/core/footwear_rest.py`, the
  TypeScript definitions repeated in Python; the assembly measures the very bare `{sig}.glb` it builds from, the
  fit the body it fitted on) and read by `footPoseRest`. `figureBox(three, root, fp)` returns the shipped box (moved
  by `root.matrixWorld`) and `restCorrections(three, donor, target, eps, fp)` reads the shipped soles whenever the
  record matches `root`; the clip-ground anchor and the plant's floor go through `figureBox` with the record. A
  record without `rest` measures the loaded body as before; no renderer guesses anything. One vector for both
  languages: `scripts/fixtures/foot_rest_vector.json` on `foot_rest_bare.glb` / `foot_rest_cut.glb`
  (`scripts/smoke_foot_rest.py`, `scripts/smoke_foot_rest.mjs`).

**One implementation** (`packages/scene-render`, `three` injected; every function is a no-op for a null or
non-matching record):
- `footPose.ts` — `applyFootPose(three, clip, fp, rest?, clipRest?)` bakes the extension into a clip
  (`q' = q · R(axis, deg)` per key; relative to the transplanted rest when `clipRest` is given, so the sole lands
  where the fit put it whatever the retarget did to the foot), `applyFootPoseToPose` the same turns once on a figure
  shown without a clip, `footPoseLiftM(fp, group)` = `root_lift_m` for the `ground` height group (unknown groups
  included), 0 for `seat` / `lie`, `footPoseMatches`, `footContactsNow`. Both bakes mark what they did
  (`userData.footPosed = fsig`) and do nothing on marked input — the extension can never be applied twice.
- `footPlant.ts` — `plantFootPose(three, posed, bare, probe, fp, {rootY, unitsPerCm})`, the per-frame SHOD FOOT
  PLANT baked into the clip after the extension: stance decided by the BARE clip's ankle/ball joints
  (`footLock.contactWeights`), the end of each contact run decaying over `PLANT_FADE_S` = 0.15 s; the sole levelled
  about the fit's Foot axis, the forepart held rigid except an upward flex at the ball, the lowest contact put on
  the floor (`figureBox(probe).min.y − rootY`) by a two-bone leg IK — lowered by the foot's weight when it floats,
  raised in full when it pierces. Marked `userData.footPlanted = fsig`.
- `twoBoneIk.ts` (the leg IK, also used by the browser scene's former leg pin) and `footLock.ts` (the importer's contact rule)
  live in the package for that reason.
- `clipGround.ts` — for a matching record the ground is measured ON THE SOLE (the contacts) over the clip's level
  stance frames and the offset is signed (`soleGroundOffsetOf`); `rootY` = the lift the caller will add.

**The root lift is never baked into a track.** The figure adds `footPoseLiftM(fp, group)` where it already adds
`clipHeightOffsetM`, so a height-group change fades the lift exactly like the group offset. The 3D client scales
it by the instance scale (`baseScale` — `root_lift_m` is in the template's metres, not the 1.70-m listing
convention); the admin preview plays the unscaled model.

**Call-site rule — every clip path of a shod figure, once, right after the retarget / bind-relative step and
before any measurement:** extension, then plant. The browser scene (deleted in E3): `prepareShoes` (`figures.ts`) runs both on ONE probe
clone and is called by `adaptExternalClips` (the library), `retargetClips` (the borrow path, no corrections) and
`buildModel` (the model's embedded clips); `fitLibraryAsync` and `loadManifestModels` forward the pose;
`modelFootPose` keeps the record only for a template that carries its shoes. The admin viewer (`Model3DViewer`)
wraps both `bindRelativeClip` sites in `applyFootPose` and plants at both — the main clip in the ground group and the
floor-plan marker figures in the ground group only. **Every admin viewer of a shod model is handed its record**
(Ruling A52): the Wardrobe shoe preview its fit's `foot_pose`, and every viewer of the SERVED figure the served one —
the Figure tab (`served_foot_pose`, the Pose tab's own viewer went with it in Ruling A70) with `clipGroup` 'ground' when there is one
(the still figure on its heels over the floor grid, the root up by `footPoseLiftM`), the 3D model tab
(`model.foot_pose`) for its still figure and its clips. Without it the viewer shows the shoe as it is BOUND — turned
back by the extension about the ankle: on Kira's Black Stilettos (Foot +26.2°, lift 49.9 mm) the bind pose put the
heel tip 13 mm and the ball 35 mm under the floor, and the idle clip played on a bare foot (Foot −20.5°) the shoe's
toe 82 mm up with its forepart 28° up, while the 3D client stood her on heel −0.5 / ball −2.5 mm.
`scripts/smoke_heel_pose.py` keeps the call sites. A clip
baked for the ground group that plays seated keeps the plant but gets lift 0.

**Bind measurements exclude garment subtrees and, for a shod figure, come from the record** — `figureBox`,
`restSolesOf` and the clip-ground anchor skip every mesh inside a garment node, so the rotated-back bind shoe never
lowers the floor; and because the served body is CUT under the shoe (on the measured material its lowest bind point
lies 11.5 mm above the bare soles, its rest soles 25–33 mm higher at the heel, the Foot/ToeBase rest corrections
6.2° / 9.8° off), a figure whose record matches anchors on `rest.box` and transplants with `rest.soles` — the bare
body's, measured by the server (above). Measured on T17's cut assembly with the shipped rest: the bind floor 0 mm over
the bare soles, still sole 0.1 / 0.0 mm, idle −1.3, walk stance −2.2 … +13.0 with the strike / off rows of the uncut
model (`check_footwear.mjs --bare`); `model.height` and a seat's hips relate to the bare floor again.

**Seated and lying:** extension, no lift. A seat clip with planted feet sinks the heel up to about `root_lift_m`
under the floor (measured −56 … −57 mm); the knee-raise IK (`seatFootLift`, spec § 6.4) is the open P3b step.
Kneeling, floor sitting and lying are not corrected (spec § 3).

**The proofs (§ B5a).** Hand-derived smokes: `node scripts/smoke_foot_pose.mjs` (bone chain, 28° turn, lift and
group gating, idempotence, match), `node scripts/smoke_foot_plant.mjs` (level turn, run decay, planted frames, the
IK reach clamp, pierce), `node scripts/smoke_clip_ground_sole.mjs`, Browser-Smoke `smoke_foot_pose_client.mjs` (E3 gelöscht)
(the client chain: posed + planted once, lift per group, `modelFootPose`), `./.venv/bin/python
scripts/smoke_foot_pose_call_sites.py` (every call of `bindRelativeClip` / `adaptExternalClips` / `retargetClips`
sits in a listed function that forwards the pose), `./.venv/bin/python scripts/smoke_foot_rest.py` + `node
scripts/smoke_foot_rest.mjs` (the shipped rest: one hand-laid fixture and one vector for Python and TypeScript, the
cut body's box and soles taken from the record), the server side `scripts/smoke_footwear_*.py`. The measurement on
real clips: `node scripts/check_footwear.mjs MODEL.glb META.json [--bare BARE.glb]` — the client's own chain, CPU
skinned per frame: the share of shoe vertices more than 5 mm inside the body (boundary loops of the cut body capped),
the lowest sole point per stance frame against the floor, the total Foot pitch (extension plus the clip's own
plantarflexion), and for seat clips the lowest contact and the hips. On the spike shoe (Kira, Black Stilettos):
still sole 0.1 / 0.0 mm, idle −2.2 mm, walk stance −2.2 … +13.0 mm (heel strike ≥ −1.0, the lift-off frame at the
leg's reach), walk Foot pitch max 45° / 47° (still 28° / 22°). For a BOOT (four nodes) the script adds, from the GLB
alone, per frame and side: `seam_gap_mm` (the largest distance between a foot-node vertex and its shaft-node twin at
the same bind position, after skinning — 0 when the nodes agree), `shaft_leg_follow_deg` (the best-fit turn of the
shaft's ring against the side's Leg bone), `shaft_poke` (the share of the shin's Leg / UpLeg-dominant vertices
between the band's top and the shaft node's `collar_bind_m` outside the boot volume — both nodes, their boundary
loops closed by fans and a lid at the collar plane, voxelised like the body; a shaft node without `collar_bind_m`
is refused) and on seat clips `seat_thigh_in_shaft` (the UpLeg-dominant vertices inside the 5 cm under the collar,
spec ≤ 2 % per frame; a summary line and `boot.seat_thigh_in_shaft {max, reference, clips, ok}` in the JSON take the
worst frame over every seat clip per side against that reference — a check, not a fit gate); once,
`open_loops_above_split` (body boundary loops under the shaft: since cut version 5 the collar edges, one per leg
wall — reported, not judged; the shin under the collar is gone, so `shaft_poke` there reads the cut edge alone or
null); penetration counts every footwear node. Numbers in
`--json` (`boot`, `still.boot`, `clips.<kind>.boot`, `per_frame[].boot`); the fixture run is
`scripts/smoke_footwear_assembly.py` [K] (a one-key `--clip-json` clip and a control file with known answers).

**Accept anyway and Adjust shoe (2026-11-25; server only — the payload is unchanged).** A refused source step
(empty shoe, mesh, insole: `footwear_source.ACCEPTABLE_STEPS`) can be accepted by the admin
(`POST /characters/{c}/garments/{item}/footwear/steps/{step}/accept`, undone by `…/unaccept`): the refused result
becomes the step's output, the record keeps its gates and gains `user_accepted {at, ssig, gates, reasons, error}`, the
later steps are dropped and run again from it (insole and fit on the CPU, 0 hub jobs). A re-measured insole (a new
`INSOLE_VERSION`) that is refused for the same gates, none worse, keeps the acceptance (`user_accepted.carried`).
Accepting a record an older analysis made (`footwear_source.stale_record`: an insole of another `INSOLE_VERSION`)
measures the step again first (2026-11-26; a refused mesh whose stored delivery passes today's gates is re-gated,
A187): passed, nothing is accepted (answer `remeasured` true, `user_accepted` null); refused again, the acceptance
takes the fresh record. A run that starts at the fit measures an insole of an older version again too
(`garment_footwear._remeasure_stale_insole`). A persisted failure of a footwear chain records the shoe source it was
recorded on (`inputs_state` = `footwear_source.state_token`); `garments.cached_failure` lets it go once that changed
(a step run again, re-measured, accepted or un-accepted), so an acceptance never stays blocked by the failure before it.
A refused FIT keeps its attempt as before (`fit_attempts`, accepted per body). The shoe's manual adjustment
(`POST …/footwear/manual`, profile key `footwear_manual` per item: `offset_mm` [forward, up, outward] ≤ 40 mm,
`rotate_deg` [toe out, toe up, tilt in] ≤ 25°, `scale_pct` −20 … +25) is a map `T` in the fit's cut frame about the
heel end of the sole (`footwear_fit.manual_matrix`; outward and tilt in mirrored per side), applied in the fit
before the cut and the gates, so both renderers receive the adjusted shoe as ordinary fit output; it enters the
fit fingerprint only when it changes something. The Wardrobe viewer previews it with the same map
(`footwearAllowanceModel.ts` `manualMap`, proof `scripts/smoke_footwear_manual.py` [M6]).
General rules of the same day (`scripts/smoke_footwear_general_rules.py`): a class-`none` shoe is a boot only when one
wall stands above 10 cm (`footwear_insole.ONE_WALL_SHAFT_M`), the open seed is searched behind the middle of the
shoe, `deep_outside` is recorded but never refuses (`footwear_cut.REPORTED_ONLY`), `strap_push_max_mm` 50, and a
shaft cap is cut from `prepared.glb` only once the insole passes.
Since fit version 21 (2026-11-26, `scripts/smoke_footwear_toe_front.py`): a closed shoe carries the gate `toe_front`
— the insole area in front of the toe tip over (its widest width × the foot length), read on the foot reaching
furthest into the shoe (a pair is one size), limit `footwear_fit.TOE_FRONT_MAX` 0.06 (right-looking shoes 0 – 0.048,
the Sneekers 0.118 – 0.173, measured on every stored shoe on every body). A shoe refused by it gets the toe box attempt
(`fit_height`): the toes end where the forepart in front is `TOE_FRONT_TARGET` 0.048 (`footwear_fit.toe_box_size`,
heel room planned behind the foot's own toe station), the toe box is raised where it is ready (`HEIGHT_CAP`), the cut
slims the rest — instead of a longer shoe. Auto length answers a heel through the counter in either attempt with heel
room. When no attempt is accepted and the first one was refused for `toe_front` alone, that whole, long shoe is the
refused attempt kept for the preview and for "Accept anyway" (`garment_footwear.LONG_ONLY_GATES`), never a toe box
attempt that put the heel through the counter. The record's `scale.toe_front` holds both sides. The cut records `skin_seen_mm2`
(`footwear_cut.skin_seen`): the largest spot of skin enclosed by the shoe on the four horizontal views (a hole of the
mesh, a heel through the counter below the rim), per side and view under `diagnostics.<side>.cut.skin_seen_mm2`, the
worst under `gates`. Since fit version 22 the raster is 1 mm (`SKIN_SEEN_PX_M`) with a 0.25-mm depth tolerance
(`SKIN_SEEN_EPS_M`), the enclosed pixels are opened by a 2 × 2 block (`SKIN_SEEN_OPEN_PX`, a one-pixel sliver along a
topline drops out) and the value is the largest connected spot — the 2-mm raster read the visible counter spots of
the Sneekers on Lirien and Kira as one pixel, the same as edge noise. The limit `footwear_cut.SKIN_SEEN_MAX_MM2` comes
from the distribution over every stored shoe on every body through the chain (its comment). Since fit version 23 the
value is the larger of that enclosed spot and the skin lying on the outside of a wall it came through: seen skin pixels
with the shoe at most `SKIN_POKE_M` (3 mm) behind them, opened by a 4 × 4 block (`SKIN_POKE_OPEN_PX`) — a heel through
the counter whose spot reaches the topline is open to the outside and read 0 as enclosed (the Woman shoes on five of
eight bodies: 98 – 367 mm² now, every other kept closed fit 0).
Since fit version 24 the width taper of a closed shoe without a shaft is bounded (`footwear_fit.TAPER_SLOPE_MAX` 0.1
for the insole middle and the shift toward the foot, `TAPER_SHARE_SLOPE_MAX` 0.2 for the share times the shoe's reach
from that middle, a majorant that only widens): read per station, the profiles sheared the heel counter until its
lining came through the outer skin. The cut also records `inside_seen_mm2` (`footwear_cut.inside_seen`): on the same
four views and raster, the pixels whose nearest face of the outward-wound shoe is turned away from the camera — the
shoe's inside lying on the outside of its own wall — opened by a 2 × 2 block, the largest spot per side and view under
`diagnostics.<side>.cut.inside_seen_mm2`, the worst under `gates`, limit `footwear_cut.INSIDE_SEEN_MAX_MM2`; a
face turned away with nothing turned toward the camera within `SKIN_POKE_M` behind it (the far wall of a one-sheet
shoe over a low counter) does not count. Auto length answers it with heel room like `skin_seen_mm2`. A split fit (a
boot) records it with `gating` false: its shaft is judged in bind space, the exact inverse of the leg's skin.

The insole step adds the FOOTBED of a hollow platform sole (`footwear_insole.footbed_fill`, INSOLE_VERSION 12): when the
mesher left the platform an open box — the rays through the opening meet only the outsole's own skin, the analysis is
refused for `insole_cover` — a flat sheet is laid at the height of the welt shelf the upper stands on (per station the
median of the first sheet above the floor in each side's outer quarter of columns, the lower side, smoothed by a
trimmed quadratic), spanning the upper's inner walls. It is written into `prepared.glb` only when the analysis of the
filled mesh passes; insole.json records `footbed` = {`added_faces`, `stations`, `heel_h_m`, `toe_h_m`}. A shoe whose
own analysis passes is never filled.

### P2 runtime contract: secondary motion

Both Browser-Szene `figures.ts` (E3 gelöscht) and the admin `Model3DViewer.tsx` use
`createSecondaryMotion` from `@anima/scene-render`, with their own injected
Three namespace and instance state. The admin receives root-level `motion` from the `/characters/{n}/model3d`
status response through `FieldModel3D`, and its English “Secondary motion” toggle defaults
on. A changed `motion.rev` reconfigures parameters without reloading the mesh;
particles on unchanged bones retain position and velocity. Missing or partial
groups, or groups without a usable weighted centroid, are silently skipped.

Units are metres and real seconds. Three's world is **Y-up**, with gravity
`g = (0, -9.81, 0)`. Setup occurs in bind pose after the automatic up-axis fix,
before mixer evaluation. It saves immutable local bind matrices and computes
one centroid per driven bone over all skinned primitives: every positive skin
weight contributes `weight * position`, mapped by `boneInverse * mesh.bindMatrix`
into that bone's anchor frame. This target follows the bone head via
`anchor = parent.matrixWorld * localBind`; joint-axis direction is never used
as a substitute for geometry. Chains are applied parent-first. Each link keeps
a pure orthonormal rotation frame independently of its directional scale.
Child gravity inherits that pure parent rotation; child positions use the full
deformed parent matrix.

`g_rest` is world gravity expressed in the bind anchor's rotational frame.
For `omega = 2*pi*freq_hz`, static acceleration is
`a_g=gravity*(m*g-R_anchor*R_rest*g_rest)`, with character `m=motion_gravity_scale`
transported as `gravity_scale`, independently of group `gravity`.
Upright with zero rest and m=1 gives zero; m=2 gives `gravity*g/omega²` sag; m=.5 gives lift.

`flatten`, `stretch`, `spill` and `translate` are finite in [0,1], default 0.
`flatten_floor` is finite in [0,1]; omission inherits effective `squash_min`
server-side, before attribute multipliers (an absolute character floor overrides them).
For unit world gravity `g_hat`, current rest lever `u` and immutable bind lever
`u_bind` under upright gravity, define
`f_in=clamp(-g_hat.dot(u)-max(0,-g_hat.dot(u_bind)),0,1)` and
`f_out=clamp(g_hat.dot(u)-max(0,g_hat.dot(u_bind)),0,1)`.
Upright in the bind posture gives exactly zero for either target, including
an upward 15-degree bind lever. Static length is the direct target
`s=1-flatten*(1-flatten_floor)*f_in+stretch*(squash_max-1)*f_out`,
independent of gravity, character gravity scale and frequency (including zero).
Outward stretch narrows both perpendicular axes by `1/sqrt(s)`; stretch=1,
squash_max=1.45 and f_out=1 give length 1.45 and transverse .8304547985.
Flatten=1, floor=.15 and f_in=1 give length .15 even with squash_min=.6.
Zero floor uses a positive numerical epsilon to keep transforms finite. Paired spill is the direct
outward rotation `spill*spill_max_deg*f_in` degrees along the projected lateral
`L`; single chains have no spill. For paired groups, define `L_bind` once
from this chain-root head minus the mean of the group's chain-root heads
in the bind pose: remove its bind-pose body-up component and normalize.
At runtime rotate `L_bind` with the anchor rotation, then project it
perpendicular to the current lever `u` and normalize (Gram-Schmidt).
Use this outward `L` for the spill rotation. Paired FLATTENING does not act
along the oblique lever: it presses along the BODY FRONT (bind-pose body front,
rotated with the anchor; where gravity presses when lying) and widens along the
body lateral axis, both expressed in the frame the bone scale acts in. The frame
(front, L ⟂ front, front × L) is orthonormal, so the scale has no shear; the
third axis keeps factor 1. Width = min(1.6, 1 + spread·(1/s − 1)). (An outward-
pointing lever would otherwise tilt the width axis into the height: measured on
a real rig the lying height grew with a lower floor.) Single chains keep the
symmetric lever-frame compensation. Degenerate L uses the symmetric fallback.
Remaining inward axial force is removed.
Non-axial static sag still uses `gravity*(m*g-R_anchor*R_rest*g_rest)/omega²`
and the static angle limit; upright m=1 has no additional sag, m=2 sags and
m=.5 lifts. The force-based static angle is capped by `sag_max_deg`; for chains it bounds the whole chain's static droop; the subsequent spill target uses its independent limit.
`spread` is finite in [0,1], default 0.5. For shortening (`s<1`), paired
transverse compensation along L is `c=min(spread_cap,1+spread*(1/s-1))`;
the third axis stays 1. Single chains use symmetric transverse compensation
`c=min(spread_cap,1+spread*(1/sqrt(s)-1))`. The documented constant
`spread_cap=1.6` bounds mesh widening, deliberately relaxing volume conservation.
At spread=.5, s=.15 gives c=1.6 and s=.8 gives paired c=1.125.
The scale is diagonal in the orthonormal bone frame `(u,L,u cross L)`;
L is projected perpendicular to u and normalized, so it introduces no shear.

`translate` applies that fraction of the perpendicular static and dynamic
rendered displacement to the bone head; the remainder supplies rotation.
Both components are projected perpendicular to the original rest lever, so
uncapped translate=1 leaves its direction unchanged even with combined sag
and bounce. Longitudinal behaviour means the rendered length scalar is preserved.
Dynamic axis gains, soft angle limits and gain are applied before this split.
Each translated component is capped before multiplying by `translate`:
static <= rest lever length * sin(sag_max_deg), dynamic <= static lever length
* sin(max_deg), with angles in radians for sine. Longitudinal displacement and
length scaling are unchanged by the split. Weighted borders blend into the
anchor. Supported layers are package defaults/attribute profiles, world overrides
and absolute character overrides; a declared state pose has no translate multiplier.
The mesh fingerprint excludes all physics fields. Preview category is `tilt`
for flatten/stretch/spread/flatten_floor/spill/translate: Tilt exposes posture targets and static translation;
play a clip for translate's bounce. Flatten/spill hints explicitly state that
these targets are independent of gravity and frequency.

The bounded static direction and direct length define `T'`. The spring runs WITHOUT gravity:
`a=omega²*(T'-p)-2*zeta*omega*(v-v_T')`. Target velocity uses consecutive final
static targets. Substeps <=1/240 s interpolate T' linearly; exact propagation
handles critical and overdamped cases. Gaps >.25 s reset `p=T',v=0`.

`axis_gain=[lateral,vertical,longitudinal]` is three finite numbers in [0,1],
default [1,1,1]. Only package, world and absolute character physics may set it;
`attribute_profiles` multipliers and declared state poses do not accept this field.
Decompose ONLY dynamic `d=p-T'` each step in the rest lever frame:
`u=unit(T'-head)`, body up = bind-pose up rotated with the current anchor;
`v=unit(body_up-u*(body_up·u))`. For a vertical lever use the projection of
bind body front instead (if geometry has no horizontal front, use bind world
+Z). Store body directions in the bind anchor frame, so imported joint roll
and current anchor rotations do not alter the gain semantics.
`d_long=(d·u)*u`, `d_vertical=(d·v)*v`, `d_lateral=d-d_long-d_vertical`;
`d_filtered=axis_gain[0]*d_lateral+axis_gain[1]*d_vertical+axis_gain[2]*d_long`.
Static sag/flatten/spill/rest are never filtered. Apply the existing soft angle
and gain to the filtered dynamic direction. Dynamic length before squash is
`|T'-head|+gain*axis_gain[2]*(d·u)` (positive epsilon floor); transverse motion
changes rotation only, including after gain interpolation. Thus a unit lever
with axial critical-spring d=-.065778376882 has length changes -.065778376882
and -.0131556753764 at longitudinal gains 1 and .2. A transverse displacement
of the same magnitude gives identical atan(d) rotation for those two gains.

Limit dynamic deflection around T' separately: raw angle `alpha` is linear up
to `h=max_deg/2`, then `alpha_soft=h+h*tanh((alpha-h)/h)`, or zero when the
limit is zero. This C1 saturation is monotonic and bounded; it avoids a stuck
hard boundary during normal anchor motion. Extreme anchor turns additionally
cap particle deviation and velocity as documented below.
Apply gain AFTER this saturation: render `T'+gain*d_soft`. Static sag remains
at gain zero and far LOD; it does not consume the dynamic angle range.

Front is derived generically from the bind pose: take the horizontal component
of (mean chain-root head minus mean declared-parent joint head). If that vector
is meaningfully zero, use the horizontal component of (mean target centroid
minus mean chain-root head). Up is bind-pose world/model up. Only for groups
with exactly one root, inspect the root parent's direct Bone children, excluding
the root and every Bone declared in any extension group of the payload. Choose
the pair with the widest horizontal separation. Use it only when its separation
is greater than 1e-4 bind world units and at least 0.25 times the largest
horizontal distance from the parent head to any candidate head. Set front to
normalize(up cross normalize(horizontal(head_a - head_b))), choosing its sign
to have a positive dot product with the original front. If the absolute dot
product is below 1e-6, or no pair qualifies, retain the original front. The root
may sit off the midline, so this pair supplies front independently of its lateral
offset. Paired and multi-root groups retain the original front. All group front
consumers use this corrected direction. For groups with exactly one root, define
the body lateral axis X as
normalize(front cross up), signed to match the existing lever cross projected
front for a sagittal lever. The root lever L points to the child head, or to
its weighted centroid when there is no child. Project L into the sagittal
plane: L_s = L - dot(L, X) X. Let C rotate unit(L) onto unit(L_s), or be
identity when L_s is effectively zero. Store X and C in the root bone-local
frame using the inverse bind world rotation. Each frame uses
restQ = R(X_local, rest) * slerp(identity, C_local, f), where f is the root's
existing blended smoothstep straightening fraction (zero when straighten_deg
is zero). Centering acts first: rest zero preserves the natural hanging lean;
straightening fades that lean proportionally, while disabled straightening
preserves its lateral component through the raise. Paired and multi-root
groups retain their existing per-root axis: project front perpendicular to
the lever u, then normalize(u cross projected_front); use up for a lever
parallel to front. Store that axis in the root anchor frame.
The rest angle rotates the chain at its ROOT link. Children inherit that
rotation; optional `straighten_deg` removes their relative bind bends as
described below. With its default 0, the chain rotates rigidly. Compute T' and static sag around
this rotated rest. max_deg and soft saturation limit ONLY dynamic deviation
from T'; rest is limited only by the effective rest_max_deg. Paired groups
rotate each chain root about its own derived axis. Negative angles move in the
opposite direction. Changes blend over 1.5 real seconds with smoothstep.

Dynamic length is bounded by `squash`, while a shorter static target
from flatten_floor or the post-limit static pull is preserved. For paired groups at
`s<1`, bounded compensation acts only along L: scale `c=min(1.6,1+spread*(1/s-1))` along L, 1 along
the third axis. In the bind lever basis this is
`S=I+(s-1)*u*u^T+(c-1)*L*L^T` with orthonormal u,L.
For single chains, stretches `s>=1`, or degenerate L, transverse scale stays
symmetric: `S=c*I+(s-c)*u*u^T`, `c=min(1.6,1+spread*(1/sqrt(s)-1))` for shortening; outward stretch uses `c=1/sqrt(s)`. Bounded shortening need not have determinant one.
The bone keeps its full local matrix with
`matrixAutoUpdate=false`: decomposing it into TRS would lose the off-diagonal
terms for imported joint axes. Both skinning and child transforms therefore
receive the same directional deformation. Both consumers install the shared
`installSkinnedNormalCorrection(THREE)` before material compilation: WebGL2
uses `normalize(inverse(transpose(mat3(skinMatrix))) * objectNormal)` and
forward-transforms and normalizes tangents. Rigid/uniform transforms retain
the same normalized directions as stock. Empty/unmatched payloads skip setup;
immutable centroids are weakly cached per template, while particle and scratch
state belong to each instance. Disposal restores the captured
matrix and update flag and releases CPU state; it frees no shared geometry,
material, texture or skeleton resources.

The client updates the solver **after** mixer evaluation and all root travel,
turn and lift, then updates matrices. Its dynamics clock uses real elapsed
time, including gaps hidden by the engine's animation-delta clamp. World-map
`game_rate` transports the authoritative game seconds per real second from
`game_speed_factor()`; zero freezes dynamics globally, and pair playback also
honours its own zero rate. Rest-angle blending remains real time. Frozen
particles retain their displacement while anchor placement changes.

`Figure.resetSecondaryMotion()` resets teleport placement; the NPC placement
paths call it on hard snaps, with a >2 m jump guard for direct placements.
Model/tier swaps create a new solver. The low distance tier applies rest pose
without dynamics; entering or leaving far LOD resets particles. The shared
`reset()` API is also available to other owners for LOD/teleport changes.
The admin uses its own frame delta and applies the solver after its mixer.

Numeric acceptance: `native/tests/Derivations/secondary_motion.md`
(hand-derived equilibrium, length, volume, independent clamps, gain zero,
frame partitions, freeze, gaps, resets, live rest blend, response-root motion
extraction, toggle behavior, numeric consumer parity, oblique stretched chains,
multi-mesh non-identity binds and analytic normal/tangent perpendicularity).

HAIR GROUPS (HairDeck spring chains, `app/core/hair_motion.py`, plan 2026-11-12-hairdeck-spring-chains): a group
with `hair: true` (id `hair_c<NN>`, one per chain, hanging from Head) is served only when the character's Swing is
on, and the client binds it on the near LOD only; with Swing off the fit is today's skin and the payload carries no
hair group. `bones` are
the chain joints that carry weight and do not lie inside the head capsule at rest (the rigid ones ride their
`anchor_blend` row without swing); `freq_hz` = `HAIR_FREQ_PER_STIFFNESS` × HairDeck's per-chain stiffness × the
character's Stiffness factor (clamped, rounded to 3 decimals). Collision runs against the `HAIR_REGIONS` capsules,
the placement on today's skin through `anchor_blend` / `anchor_from` (see the hair-chain paragraph above). Admin
surface: Game-Admin → Characters → Hairstyles, the selected hairstyle → Hair motion (`HairDeckPlacement.tsx`): the
chain count (or "No spring chains in this hairstyle — hair moves with the head"), Swing (a checkbox, default on since Ruling H-R1 —
`POST /characters/{n}/hair/motion {swing, stiffness, item_id}` only saves it; the changed Swing makes the fit stale
and the tab's Run all / Re-fit re-fits the hair on the CPU) and Stiffness (0.5–2.0, motion only, no refit).


# Anhang — Änderungsverlauf

Diese Tabelle ersetzt die Datums-Überschriften, die früher über den
einzelnen Abschnitten standen. Sie ist die Auflösung für jede Verweisung
der Form „Nachtrag <Datum>“ — im Code, in den Smokes und in diesem
Dokument. **Sie ist Historie, kein Vertrag**: was gilt, steht in Teil A, B
und C.

| Datum | Abschnitt | präzisiert |
|---|---|---|
| 2026-07-24 | B5a. Verifikation: Arithmetik statt Screenshots | B5a. |
| 2026-07-24 | B6. Divergenz-Fixliste (aus der Analyse von 2026-07-24) | B6. |
| 2026-07-27 | Eine Wand, ein Besitzer (Kontur vs. Raumhülle) | § C1 |
| 2026-08-05 | A12. Fog of War im Worldmap-Payload | A12. |
| 2026-08-05 | A13. Die Grundfläche ist ein Raum | A13. |
| 2026-08-06 | A14. Der Sperr-Zustand kommt vom Server | A14. |
| 2026-08-07 | A1. Freie Weltkarte (Meter) | A1. |
| 2026-08-09 | A11. Reise-Payload — Meter-Polyline (E3) | A11. |
| 2026-08-14 | A17. Die Fernkulisse — `backdrop` im Worldmap-Payload | A17. |
| 2026-08-16 | Der Schleier hat ein Gedächtnis | A12. |
| 2026-08-19 | Ein Prop, mehrere Modell-Varianten | § B2 |
| 2026-08-20 | A13a. Die Grundfläche trägt einen REDUZIERTEN Grundriss | A13a. |
| 2026-08-20 | A8a. Paar-Interaktionen | A8a. |
| 2026-08-20 | Dach-Modelle (`roof_only`) | § B1/B2 |
| 2026-08-20 | Das Quellbild gehört der Variante | § C3 |
| 2026-08-20 | Ein Prop steht überall gleich tief — `ground_offset_m` | § B2/§ A9/§ A9a |
| 2026-08-21 | Ein Wasser-Gesetz — W1 (Server) | § A16.3 / § A16.7 / § A16.8 / § B1 |
| 2026-08-21 | Ein Wasser-Gesetz — W2 (Client) | § A16.3 / § A16.7 / § A19 Nr. 5 / § G4 |
| 2026-08-21 | Woher das Bild stammt (`origin`) — gestrichen | Anhang |
| 2026-08-23 | A9b. Prop-Boxen | A9b. |
| 2026-08-23 | Ein Prop steht auf einem Prop, und ein Prop darf halb sein | § B2 |
| 2026-08-24 | Das Wasser-Raster — Wasser v2, K-A E1/E2 | § A16.5 / § G2 / § G4 |
| 2026-08-24 | Das reliefreie Band bekommt sein eigenes Maß — W5e (Server) | § A16.3 / § G4 |
| 2026-08-24 | Der Rückbau der Ufer-Wächter — Wasser v2, K-A E6 (Server) | § A16.3 / § G4 |
| 2026-08-24 | Kein Relief am Wasserrand, und der Spiegel folgt seiner Achse überall — W5d | § A16.3 / § G4 |
| 2026-08-24 | Zwei Sichtbefunde am K-A-Wasser — Schaum-Deckung und Vorhang-Verdeckung (Client) | § B5a |
| 2026-08-25 | Das TÜRBLATT — eine Tür ist von außen SICHTBAR | § B1 |
| 2026-08-25 | Das Wasser-Raster nennt seine ART pro Texel — die zweite Hälfte von F-A | § A16.5 |
| 2026-08-25 | Die vier Befunde am K-A-Wasser — der `sd`-Kanal, das gehobene Ringband und der Fließ-Rahmen | § A16.5 / § B5a |
| 2026-08-25 | Eine Tür ist ein LOCH, kein Schlitz — der Sturz | § B1 |
| 2026-08-25 | Maß, Motiv, Einsinken und Marker gehören der VARIANTE — die Nutzlast bleibt Zeichen für Zeichen gleich | § B2/§ A9/§ A9a |
| 2026-08-25 | TREPPEN — man geht in den ersten Stock | § A6/B1 |
| 2026-08-27 | Bild-Props (v5) — das Bild reitet auf der VARIANTE | § B2 |
| 2026-08-27 | Oberflächen-Raster (v6) | § B2 |
| 2026-08-27 | Tür-Props + Slots (v5) | § B1/B2 |
| 2026-08-28 | Bild-Props v2 — Flächen, Türblatt und Orientierung gehören zur MODELLDATEI | § B2 |
| 2026-08-28 | Marker sprechen PLATZ-TYPEN (v7) | § B |
| 2026-08-28 | Türblatt = Durchstich-Prisma, Restzahl, `adopt` | § C3 |
| 2026-08-29 | TREPPEN v2 — der Lauf ist DATEN, der Boden bekommt ein Loch | § A6/B1 |
| 2026-09-08 | Ein Platz-Typ ist eine KÖRPERFORM (v11) | § A4/§ B |
| 2026-09-09 | A13b. Der Flur einer Etage ist ein Raum | A13b. |
| 2026-09-09 | A13c. Hüllentüren | A13c. |
| 2026-09-09 | TEXTUREN für Treppe und Fahrstuhl, die Treppe ist eine TREPPE (v13) | § A6/B1 |
| 2026-09-21 | A11a. `model_sig` — die Modell-Signatur reist im Worldmap-Poll | A11a. |
| 2026-09-21 | B1a. Der Poll: `ETag`/`304` und der Eingabe-Cache | B1a. |

Die Vertrags-Stände v4 (2026-07-24), v5 (2026-07-28) und v6 (2026-08-19)
stehen als Präambeln am Anfang des Dokuments, weil ihre Listen die
späteren Abschnitte ausdrücklich überschreiben, wo sie sich widersprechen.

## Ersatzlos gestrichene Abschnitte

Was hier steht, gilt NICHT mehr; die Einträge bleiben, weil älterer Code
und ältere Dokumente darauf verweisen.

### GLB leases (P4 A) — entfällt mit der Browser-Szene (Plan E3)

Der Abschnitt „Near loading (P4 A)“ beschrieb auch die GLB-Leases der
Browser-3D-Szene: GPU-Ressourcen wurden bei null Haltern freigegeben, die
CPU-Vorlagen in einem begrenzten LRU gehalten, Figurenvorlagen außerhalb dieses
Pools. Mit der Browser-Szene ist auch diese Regel gelöscht; der native Client
hat kein Gegenstück.

### Woher das Bild stammt (`origin`) — entfällt seit 2026-08-21

Die Szenenkontext-Pipeline, die als einzige ein `origin` schrieb, ist ersatzlos
entfernt. `GET /world/props/{id}/variants` liefert je Variante nur noch die vier
Herkunftsfelder des Bildes (`backend`, `prompt`, `negative`, `generated_at`);
`origin` / `origin_location` / `origin_location_id` / `origin_ts` gibt es nicht mehr.

### EIN Boden, Teile 1–3 (2026-08-20) — ersetzt durch § A16

Die drei Teile („der Anker des Gebäudemodells und die Steh-Höhe", „EIN Datum —
der gezeichnete Boden der Etage", „die Natur zeichnet KEINE Platte") haben eine
Welt beschrieben, in der es auf Etage 0 eine Etagenplatte (0,08 / 0,14 dick),
Raumplatten (0,10), Zonenflächen (0,09 / 0,01), einen Kachel-Sockel
(`SOCLE_Y_M` 0,045), einen Backstop (`tiles.tilePlateY`, −0,05 / −0,13 / 0,04)
und ein Payload-Flag `natural_floor` gab. **Nichts davon existiert mehr** — die
Etage-0-Höhe ist `h_final`, das Etage-0-Material ist der Layer-Bake.

Was aus diesen Nachträgen WEITERGILT, steht in **§ A16.9**: der Anker eines
Gebäudemodells ist seine BEGEHBARE Fläche und nicht seine Unterkante
(`walk_y_world`, auf Etage 0 also schlicht `offset_y`); die Deklaration eines
Raums (`walk_y_world` eines Dioramas) wird ZUERST gefragt und schlägt jede
andere Sprosse; bei zwei Ansagen gewinnt die KLEINERE Hülle (v6 Nr. 6). Die
übrigen Zahlen und Tabellen von damals stehen in der Git-Historie (`8672c756`,
`47abc26b`, `8a44c891`).

### Ein Boden, E1 / E3 / E4 / E5a / E5b (2026-08-21) — zusammengezogen in § A16

Die fünf Etappen-Nachträge — E1 die reine Höhenfunktion, E3 der Layer-Schnitt,
E4 der Wasserspiegel, E5a das Ende der Etage-0-Platten, E5b die Renderer aus
Daten — sind in Etappe E6 zu EINEM Kapitel zusammengezogen: **§ A16 „Ein
Boden"**. Dort steht der Stand als Gesetz statt als Etappen-Diff, samt der
Beweiskarte (§ A16.11), die sagt, welcher Smoke welche Zahl herleitet.

Die Etappen-Texte mit ihren Vorher/Nachher-Tabellen, ihren Zwischenzuständen
(„bis E4 zeichnet Wasser noch seine Drape", „bis E5 rendern Zonenplatten
weiter") und ihren Löschlisten stehen in der Git-Historie: `81a9bb3c` (E1),
`2f501d0e` (E2), `9062dbf9` (E3), `9e85bb18` (E4), `c9874527` (E5a),
`9b7a424d` (E5b), `67f776d0` (Zonen-Wasser im Schwimmen).


### Effective extension motion (P3–P4)

The admin `GET /characters/{name}/model3d` accepts optional `preview_states`:
a comma-separated list of filter ids replaces the active states for this response;
`none` removes all state contributions. Supplying the parameter requires admin access,
including an empty value. It never changes stored conditions or model identity.
Without the parameter, the visible admin preview refreshes motion every five seconds
through live reconfiguration, without reloading the mesh. Preview-only Tilt controls
rotate the figure root before the solver step; +90 forward/back means lying on the back.
Since Ruling A66 the 3D tab shows that picker only off the base-body pipeline (an animal, a
temporary NPC) and only for a model with extension groups. On the pipeline the state preview
sits beside the Base body tab's viewer: `GET /characters/{name}/figure?plain=1` lists the
offered states as `plain_body.extension.states` (`[{id, label}]`, the states whose
`bone_pose` names one of the base model's groups, by name), and the admin
`GET /characters/{name}/base-body/state-motion?state=<id>` answers `{state, motion}`: the
base model's motion without clothing (like `plain_body.extension.motion`) with only that
state applied. It stores nothing; a state without `bone_pose` or an unknown one is 404.


Worldmap character `motion` and `/characters/{name}/model3d` metadata return the
same effective physics: package defaults → per-group world override → slot
attribute-profile multipliers → absolute character override → clothing product
and lift → state bone pose. For two distinct covering pieces with
`motion_damping` 0.5 and 0.8 the clothing product is 0.4: gain, `max_deg`,
`translate` and `spill` are the package/world values × 0.4, `freq_hz` and
`zeta` × 1/sqrt(0.4) ≈ 1.581. Partial 0.6 contributes 0.8. Lift (0..1, the
strongest covering piece's `outfit_piece.lift`, else the group's
`clothing_lift_default` for the covered slot, half for a partial cover)
multiplies `gravity` and `sag_max_deg` by (1 − lift) and adds lift ×
`rest_max_deg` to `rest_deg` before its ± `rest_max_deg` clamp; e.g. lift 0.25
with `rest_max_deg` 30 gives `rest_deg` 7.5. Both renderers read these
effective values as they are — neither applies clothing itself. Character scale m=2 doubles current gravity before subtracting baked gravity;
it stays separate from group gravity and does not change frequency.

`motion.rev` hashes declarations, world overrides, raw equipment assignments, worn
item damping/lift/coverage definitions, slot values/profiles, absolute character overrides and sliders,
slot coverage and character scale, active state IDs and their sparse bone poses, plus the
effective groups. Repeated reads are stable; changes remain visible even when
the effective result is masked by another multiplier. `model_sig`/`model_rev` remain mesh identities: both renderers
reconfigure the secondary solver on motion revision changes without reloading
mesh geometry. No motion input enters the scene recipe fingerprint.

Package `rigs[].attribute_profiles: {attribute_key: {value: {field: multiplier}}}`
allows frequency, damping, gravity, gain, dynamic/static/spill angle limits, head_sag,
flatten, stretch, spread, flatten_floor, spill and translate multipliers. Keys must name attributes of the same slot; scalar string
values select by exact match. Unknown/missing values contribute nothing. Values
are finite and nonnegative; frequency is strictly positive. Unit-interval fields
cap at 1 and angles at 180 after profiles. Profile physics is excluded from the
extension mesh fingerprint, which contains only operation identity and parameters.

Manual character values live in `model3d_opts.extension_motion` as absolute
per-group physics overrides. The admin-only
`POST /characters/{name}/model3d/extension-motion` accepts
`{"extension_motion":{"example_group":{"freq_hz":3,"flatten":0.5}}}`;
`{"extension_motion":{}}` resets all character overrides. Writes validate the
same ranges as world physics and hold `keyed_lock("character_profile", name)`
around profile read and save. `/characters/{name}/model3d` adds `motion_defaults`
(resolved package/world/attribute groups before character overrides, sliders, clothing and state), used by numeric inputs in the
Extension bones box. Saving physics reconfigures motion without a mesh reload.

Hand-derived v2 acceptance is in `smoke_secondary_motion.mjs` and the P0/P3
Python smokes: f_in=1, flatten=1 and squash_min=.5 give length .5 at
1.5 and 4 Hz; f_in=.5 gives .75. Spill=.5, sag_max=5 and spill_max=30 give outward
15 degrees with opposite side signs. Width is min(1.6,1+spread*(1/s-1)) only along L. Upright m=2
has unit-lever sag direction (0,-d,1), d=9.81/(4*pi)^2; translate=1 moves
its head by -d/sqrt(1+d²) without rotating it. A bent-forward body impulse
has identical swing for gravity 0 and 3. Soft limits are monotonic/bounded, profile selection
and override order are checked, and revisions change without mesh identity changes.


P4 state values belong to the package (since 2026-11-20): a rig group declares named poses
`rigs[].poses: {pose_id: {rest_deg?, gravity?, freq?, zeta?, gain?, flatten?, spill?, length?, girth?, rigid?}}`
and a state stores only `prompt_filters.bone_pose` = `{group_id: pose_id}` (an unknown group or an undeclared
pose is refused on save/import; `docs/plugins.md` "State bone pose"). The values below are a declared pose's.
Angles are absolute signed degrees in `[-180,180]`, independent of package
limits. Runtime clamps both signs to the effective per-character `rest_max_deg`
(package → world → attribute profile → character override), carried in the
payload; scalar fields
are finite nonnegative multipliers. `freq` multiplies frequency, not omega².
Multiple enabled states triggered by an id-tag or evaluated expression compose
by maximum present rest angle, product of present multipliers and the largest `rigid`; absent is
not zero. Gain/flatten/spill clamp to [0,1] after state composition. Unknown
groups are ignored. Tag/condition changes and expiry are evaluated on every
motion poll, including states whose changes are masked in effective output.
The payload carries resolved absolute physics values and composed length/girth products.
Both renderers interpolate rest angles and scalar changes with smoothstep over
1.5 real seconds. At frequency zero the static offset is zero and the spring
propagates ballistically, avoiding division by zero.

T-poses (front/back/side, all tiers, animals) and meshes always use neutral
outfit signatures and exclude state image modifiers. Existing `-s<fp>` mesh
and T-pose forks are unreachable and removed by outfit-cache GC, including
derivatives. Exact, nearest and tier serving never select a fork; a fork-only
cache returns no model. Ordinary pose refs (`-p<fp>`) and expression variants
retain state identity and image modifiers. State transitions change only
`motion.rev`, never mesh identity or the scene-recipe fingerprint.

Effective motion values are clamped after all layers: `freq_hz` in [0,20],
`zeta` in [0,10], `gravity` in [0,10], and `gain`/`flatten`/`stretch`/`spread`/`flatten_floor`/`spill`/`translate` in [0,1].
The static solver treats omega squared below 1e-12 as zero frequency.
Entering or leaving zero frequency blends the bounded static angle and length
over 1.5 seconds with smoothstep, rather than dividing by a vanishing frequency.


### Extension motion calibration: spill, static pull and character sliders

`spill_max_deg` is finite in [0,180], defaulting server-side to the group's
`sag_max_deg` when omitted; every resolved payload carries a number. Lying paired
spill is `spill*spill_max_deg*f_in` degrees, independent of the force sag limit.
For sag 5, spill maximum 30, spill .5 and f_in=1, the outward target is 15 degrees.
`head_sag` is finite in [0,1], default 1: **vertical static pull when not upright**.
After force sag limits, let d be the static force displacement and U the anchor's
bind-pose body up in the current world frame. Replace only that displacement by
`d + (head_sag-1)*(d·U)*U`. Flatten and spill are applied subsequently;
front/back and lateral force components, rest pose and dynamics remain unchanged.
Final length rendering preserves this post-limit static target even with squash [1,1].

Per-character `model3d_opts.extension_motion[group]` stores `bounce` and `weight`
next to raw overrides. Both are finite in [.5,1.5], default 1. Resolution order:
package → world → attribute profile → raw character overrides → bounce/weight →
clothing → state. The provisional mapping is a **calibration point**:
bounce b multiplies gain (clamp 1) and max_deg by b, and freq_hz and zeta by
`b^-0.5`; weight w multiplies gravity, sag_max_deg, spill_max_deg, flatten and stretch (both clamp 1)
and translate (clamp 1) by w. Angle limits remain capped at 180 degrees.
For raw gain .6, max 20, frequency 4, zeta .5, gravity 2, sag 5, spill maximum 30,
flatten .5 and translate .6, b=1.25/w=.8 yield .75, 25, 3.577708764,
.4472135955, 1.6, 4, 24, .4 and .48 respectively before clothing/state.
The client consumes these effective numbers without applying the sliders again.

The character Extension bones editor shows Bounce and Weight sliders with
range .5..1.5, step .05 and value labels. Raw fields are under collapsed Advanced;
Save/Revert/Reset retain draft semantics. Bounce uses the motion preview hint;
Weight, spill_max_deg, head_sag, stretch, spread and flatten_floor use Tilt. World overrides expose the raw
fields but do not accept character sliders. Motion changes leave mesh fingerprints
unchanged. Editor defaults precede raw character overrides and sliders.

### Bind-relative calibration and state extent

Setup and character Advanced expose `stretch`, `spread` and `flatten_floor` with Tilt
hints. Attribute profiles may multiply both fields. Weight additionally maps
`stretch -> min(1,stretch*w)` (and `flatten -> min(1,flatten*w)`).
The admin Tilt follows its sliders at at most 120 degrees per real second,
including simultaneous forward/sideways movement.

For anchor turns faster than 360 degrees/s, every spring substep bounds both
the dynamic deviation increment and its magnitude. With static lever length r,
`B=r*sin(min(pi/2,max_deg*pi/180))`: increment <= `B*min(1,120*h)`,
magnitude <= B. On a cap hit velocity follows the target; non-finite spring
results reset to the current substep target. The existing soft angular limit
still bounds rendered deviation around the static target. A one-frame 90-degree
jump stays within `max_deg*1.05`; normal motion retains exact propagation.
Gaps, reset and LOD transitions clear anchor history with particle history.

Scale is never inherited between driven bones: a child link (same or another
group) takes its frame from the parent's frame WITHOUT the parent's extension
scale, while its head position follows the fully deformed parent. So girth,
length, flatten/stretch and dynamic squash act once per link — a lengthened
parent carries the child outward, but the child is not widened twice.
A declared state pose (`rigs[].poses.<id>`, named by a state's `bone_pose[group]`) additionally accepts optional `length` and `girth`,
each finite in [.5,2], default multiplier 1. Active states multiply these fields
(e.g. length 1.5*.5=.75, girth .8*1.5=1.2), preserving sparse storage and
ZIP import/export. Effective products blend with smoothstep over 1.5 real
seconds, including interrupted transitions and far LOD, like `rest_deg`.
They scale the immutable lever and both perpendicular directions respectively
on top of the static/dynamic deformation; they do not change volume compensation.
State editor hints are `live`. Resolved payloads always include numeric
`stretch`, `spread`, `flatten_floor`, `length` and `girth`; all five affect only motion
revision, leaving mesh fingerprints unchanged.

### Rigid shaft (`rigid`, 2026-11-20)

Every resolved package group carries `rigid` ∈ [0,1]: the largest `rigid` of the poses the
active states name for it (a declared pose sets 0 or 1), 0 without one; it is part of
`motion.rev`, never of the mesh fingerprint. Hair groups carry none (= 0). Both renderers
(`packages/scene-render/src/secondaryMotion.ts`, RIGID SHAFT; the native client follows) blend it
over 1.5 real seconds with smoothstep like the other state fields and apply, per chain of at least
two simulated links, with r the blended value and own = 1 − r for a link past the root (1 for the
root):

- static sag: an inner link's droop weight (torque × span) × own before normalisation — the total
  droop is unchanged, at r = 1 the root carries all of it;
- swing budget: an inner link's bind share × own, the root's share + r × (1 − share) (the shares
  still sum to 1); the dynamic limit and the contact/guidance caps use it;
- an inner link's `gain`, `translate` and lying spill × own (its spring keeps running), its length
  ratio s → 1 + (s − 1) × own (no squash/stretch at r = 1; state length/girth and `straighten_deg`
  unchanged);
- partner/own contact and the channel's radial guidance: an inner link's cap × own; the root keeps
  outside and guides lerp(own tip, shaft tip, r), the shaft tip being the chain's last tip in the
  root's bone frame as rendered at the end of the previous update (before the depth scale; at bind
  before the first), with the own capsules' bind rule taken at that point. The depth scale is unchanged.

r = 0 is the free chain bit for bit. Numeric acceptance: `scripts/smoke_rigid_shaft.mjs` (three
unit links, total droop atan(e/1.5) = 1.18628° split 4.5 : 2 : .5 at r = 0, 4.5 : 1 : .25 at
r = .5, all at the root at r = 1; a partner capsule at the shaft's end turned away by the root alone,
θ = 0.4584°).

### Independent rig templates and rest-angle straightening

A slot's `rigs[].templates` optionally selects templates independently of package
`apply_to`: a non-empty name list, `"*"`, or `{feature: humanoid}` uses the same
selector semantics. When present, it replaces the slot/package applicability
for this rig only. `rigs[].applies_to` remains the condition map and still filters
profile fields and stored slot attributes (case-insensitive AND conditions).
Without `rigs[].templates`, existing package and slot applicability remains.
This never activates the owning slot's prompt fragments, attribute editor,
coverage, silhouette or clothing topology on additional templates. Motion
attribute profiles and item coverage are taken only from active slots.
`rigs[].apply_to` is rejected to keep template selectors and conditions unambiguous.

```yaml
rigs:
  - # Add these keys to an existing declaration with id/op/chains/params.
    templates: [example-template]
    applies_to: {gender: [female]}
    straighten_deg: 60
    freetext_clothing_gain: 0.25
```

`straighten_deg` is finite in [0,180], default 0 (off). For each non-root
chain link, reduce the bind relative bend by `smoothstep(clamp(abs(rest_effective)
/ straighten_deg,0,1))`, using the same 1.5-second rest transition. At zero rest,
bends remain unchanged. At or above the threshold every link points along its
parent. With two 20-degree joints, rest 90/threshold 60 leaves 0 degrees; rest
30 leaves 10 degrees per joint; threshold 0 leaves 20 degrees. Negative rest
uses the same absolute fraction. Changing the threshold (including enabling,
disabling and interrupted transitions) blends the derived straightening amount
over 1.5 seconds, so a threshold passing through zero cannot cause a snap. Rest rotation is still root-only; bind front
and pureWorld scale isolation remain unchanged. Paired one-link groups have
no non-root links and are unaffected. Straightening is geometric, independent
of imported bone axes, and uses the next head or terminal weighted centroid.

Both `straighten_deg` and `freetext_clothing_gain` are package physics defaults,
world `extension_motion.groups` overrides and character Advanced overrides
in `model3d_opts.extension_motion`. Both are included in effective motion payloads
and `motion.rev`, excluded from mesh fingerprints and declared state poses. Preview
hints are `live` for straightening and `motion` for free-text clothing gain.
Non-empty free text without resolved item pieces supplies clothing factor k
from `freetext_clothing_gain`; blank text supplies k=1. Item pieces override
this fallback. Temporary NPCs use the same normalize → extension → LOD pipeline,
rebuild route and Improvements batch; the 3D panel shows Extension bones whenever
resolved groups exist, independently of inventory/outfit-system features.

### Pair tip groups and declared length

Body slots declare `rigs` lists. First links may reference exact link names of
another rig on the same slot; the loader derives `depends_on`, prunes missing or
cyclic dependencies, and propagates applicability and model enable switches.
Fingerprint version 14 covers the pair tip operation. See `docs/plugins.md` for
its required parameters and quadric fill, subdivision and source-weight transfer.
A detection skip is `groups[id].status = "not_found"`; other groups still apply.
Metrics-only inspection also accepts absent groups. Each present group must be
complete, with exact non-base parent names in the skin.

Package `length` (default 1, range [0.5,3]) survives world and character overrides,
then multiplies state factors and clamps to [0.25,4]. Both setup and character
advanced inputs expose it with a live preview hint. Runtime particles are ordered
by driven ancestor count independently of payload order.

### Clip library revision and push (MotionBricks D7)

`GET /assets/animation-clips` includes `revision`, an opaque SHA1 derived
from sorted `(library, rel, mtime_ns, size)` file identities in both clip
libraries (clips and JSON sidecars), the shared `clip_transitions.json`
mtime_ns and the rows of `clip_transitions_world`. Own in-place
writes invalidate the directory-fingerprint cache through `reload_clip_caches`.
After that reload, and after `save_transitions`, the server sends the
`clips` topic via `/events/sync` to `Everyone`: libraries are public world
structure. Frames carry topics only; clients refetch the authenticated listing.
Tasks 10/11 add client reload handling. Existing browser and native clients
ignore unmatched topics; a resync keeps its existing full-refresh behavior.
