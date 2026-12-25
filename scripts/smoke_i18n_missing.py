#!/usr/bin/env python3
"""Smoke: every English text that reaches t() has a German entry in shared/languages/de.json.

Usage:  ./.venv/bin/python scripts/smoke_i18n_missing.py        (needs node and the installed workspaces)

The other direction of scripts/smoke_i18n_orphans.py: there a key without a source fails, here a source without a key.
t() falls back to the English text without a word, so nobody sees a forgotten entry until a German page speaks English.

WHAT COUNTS AS A TEXT
---------------------
React (frontend/src, packages, hud/src), read by scripts/i18n_ts_texts.cjs with the TypeScript checker: the argument of
t(...) and of x.t(...). A literal, both sides of a ternary, of || and ??, "a" + "b"; a label table (t(LABELS[k]), the
field of a typed row, a prop another component puts through t()), what a function returns, what a useState setter gets,
what the calls of a function give its parameter, what is destructured from a tuple, an Object.entries or a callback of
map, find, filter; push(...) and later assignments. LABELS[k] || k: the k is the id an unknown key falls back to, no text.
Python (app, plugins): the first argument of t imported from app.core.i18n (under any name) or i18n.t. Not read: the
English-only admin pages and the config schema, and packages that are symlinks (the private packs).
A text put together inside the call (t(`Hi ${name}`), t(f"..."), t("a" + b)) can never have an entry: it fails too.

WHAT CANNOT BE FOLLOWED
-----------------------
A value whose end is no text of the sources (a field of a server answer, a thrown error, t(reason, lang) in Python) is
"open". Every open place fails unless it stands in REACT_OPEN or PYTHON_OPEN below, under the reason why its text is not
known here; an entry that is not open any more fails as well. An entry names the place where the value comes in: "file
Type.field" or "file  expression", without a line. THE GERMAN OF THOSE TEXTS IS NOT CHECKED: whoever writes a sentence into
such a field adds its entry by hand (smoke_i18n_orphans.py accepts the server's literals as sources).
A field that both our code and the server fill counts as followed: only our texts are seen.
Not seen either: raw English the native client hands to the HUD (one place, "Hud.tsx  msg").

EXPECTED NUMBERS (by hand)
--------------------------
[1] The React sample below holds nine texts: One, Two, Three (ternary), Four five (joined), Six and Seven (table),
    Eight (typed field), Nine (prop), Ten eleven (state setter) - and one built text, in line 13. "raw", the unused
    "Label of nobody" and the fallback id are none.
    The second sample holds eleven: Twelve, Thirteen (the arguments of a plain function's parameter, two calls), Fourteen,
    Fifteen (tuples handed to a parameter and destructured in map), Sixteen, Seventeen (an `as const` tuple list),
    Eighteen, Nineteen (Object.entries), Twenty and Twenty-one (one function called directly and handed to map), Twenty-two.
    The ids beside them ("x1", "one", "two") are none. Open are three: Answer.note, which nothing here fills, the parameter
    "word" of a function nobody calls, and "label", which is called once and then handed on where nobody sees its calls.
[2] The Python sample holds five: A, B, C (both sides of an if), D (i18n.t under another name), E (a constant) and one
    built text. The t() of another module and a docstring are none. Open is one: row["reason"].
[3] Every text of the repository has an entry that is not empty. Floor of the scan, so that a broken reader cannot pass:
    at least 9000 React texts and 150 Python texts (9068 and 181 on 2026-12-25). By name, one per way that was missed once:
    "Strong waves" (tuple through a parameter), "Metalness" (tuple list), "Maximum static angle (degrees)" (Object.entries
    of a table), "Activity & Home" (a list that is pushed to).
[4] The de.json of d2ceaea6e, before the texts were translated, lacks at least 900 of them (the review counted 918
    literal React texts), among them the tab "Observer" and the Python text "Your hands are full".
"""
import ast
import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BEFORE = "d2ceaea6e"
ENGLISH_ONLY = {"app/routes/admin.py", "app/routes/admin_settings.py", "app/routes/dashboard.py", "app/routes/logs.py",
                "app/core/config_schema.py"}

#: Fields of server answers: the server writes the sentence or the label, the page puts it through t().
SERVER_FIELDS = {
    "frontend/src/components/ImportExport.tsx": [
        *"""PublishInspect.fact_labels""".split(),
    ],
    "frontend/src/lib/cpuProgress.ts": [
        *"""CpuProgressPart.label""".split(),
    ],
    "frontend/src/lib/refs.ts": [
        *"""CharacterRef.reason""".split(),
    ],
    "frontend/src/tabs/characters/ExpressionsTab.tsx": [
        *"""RegeneratePlan.reason""".split(),
    ],
    "frontend/src/tabs/characters/ExtensionBonesBox.tsx": [
        *"""ExtensionBonesBoxProps.inherited.reason""".split(),
    ],
    "frontend/src/tabs/characters/FigureStored.tsx": [
        *"""StoredEntry.reason""".split(),
    ],
    "frontend/src/tabs/characters/FootwearSteps.tsx": [
        *"""FootwearSteps.refusal.refusal.refusal""".split(),
    ],
    "frontend/src/tabs/characters/FreshnessBadge.tsx": [
        *"""ChangedView.reason Freshness.action Freshness.reason""".split(),
    ],
    "frontend/src/tabs/characters/HairstyleParts.tsx": [
        *"""FigureCost.changes.name FigureCost.cost.note FigureCost.cost.steps.label""".split(),
    ],
    "frontend/src/tabs/characters/ModelFaceActions.tsx": [
        *"""FaceCleanupState.blocked FaceCleanupState.jobs""".split(),
    ],
    "frontend/src/tabs/characters/ModelSteps.tsx": [
        *"""ModelStep.detail ModelStep.label ModelStepLine.reasons ModelStepLine.text""".split(),
    ],
    "frontend/src/tabs/characters/RelationshipAddresses.tsx": [
        *"""AddressItem.type""".split(),
    ],
    "frontend/src/tabs/characters/SecretsEditor.tsx": [
        *"""Secret.severity""".split(),
    ],
    "frontend/src/tabs/characters/SkillsTab.tsx": [
        *"""ConfigField.description ConfigField.label current.config_fields""".split(),
    ],
    "frontend/src/tabs/characters/TemplateCutTextureBox.tsx": [
        *"""CutJob.reason CutRecord.reason TemplateCutState.blocked_reason TemplateCutState.error
        TemplateCutState.pattern_reason""".split(),
    ],
    "frontend/src/tabs/characters/TemplateOverlay.tsx": [
        *"""TemplatePreview.figure.reason TemplatePreview.reason""".split(),
    ],
    "frontend/src/tabs/characters/TemplateParamsDialog.tsx": [
        *"""TemplateParamsDialog.store.r.recompose_blocked TemplateViews.busy""".split(),
    ],
    "frontend/src/tabs/characters/ViewPostprocessPanel.tsx": [
        *"""PostprocessOperation.description PostprocessOperation.label ViewPostprocessPanel.save.d.reference.error""".split(),
    ],
    "frontend/src/tabs/characters/WardrobeAccessory.tsx": [
        *"""data.drop_presets""".split(),
    ],
    "frontend/src/tabs/characters/WardrobeTab.tsx": [
        *"""Item.outfit_types WardrobeTab.catch.then.outfit_types""".split(),
    ],
    "frontend/src/tabs/characters/baseBodyModel.ts": [
        *"""BaseModelInput.freshness.action BaseModelInput.freshness.reason BaseViewInput.freshness.action
        BaseViewInput.freshness.reason TipSmoothingGroup.reason""".split(),
    ],
    "frontend/src/tabs/characters/bodyShapeModel.ts": [
        *"""BodyShapeInfo.groups.label BodyShapeInfo.presets.label BodyShapeInfo.refused ReadySkin.label
        ShapeSlider.high ShapeSlider.label ShapeSlider.low ShapeSlider.section SkinColour.label""".split(),
    ],
    "frontend/src/tabs/characters/collisionChannelsModel.ts": [
        *"""ChannelDeclaration.reason""".split(),
    ],
    "frontend/src/tabs/characters/figureModel.ts": [
        *"""AccessoryInfo.reason AccessoryPendant.reason BuildProblem.step_label CutBuild.reason
        FigureChange.delivered FigureChange.name FigureChange.note FigureHairRow.note FigurePayload.cost.note
        FigureStep.label FigureStep.manual FigureWornRow.left_out FigureWornRow.note FitBody.accept_block
        FitBody.marks.label FitBody.method_note FitBody.reason FitBody.refit_block ServedMissing.reason
        ServedState.notes ServedState.reason ServedState.state StepFailure.lines.text TemplateCut.reason
        TemplateInfo.real_drape_failed TemplateLive.label TemplateProgress.reason WaitingJob.tab presets""".split(),
    ],
    "frontend/src/tabs/characters/fitSettingsModel.ts": [
        *"""SleeveWhy.where""".split(),
    ],
    "frontend/src/tabs/characters/freshnessText.ts": [
        "(freshness.reason || '').split(' · ')",
    ],
    "frontend/src/tabs/characters/fullBodyReferenceModel.ts": [
        *"""FullBodyGenerate.blocked fullBodyRow.note""".split(),
    ],
    "frontend/src/tabs/characters/hairstylesModel.ts": [
        *"""DeletePreview.files.label StepInput.base_prompts.reason listReason.reason""".split(),
    ],
    "frontend/src/tabs/characters/refusedAttemptsModel.ts": [
        *"""UseUndoState.why_not""".split(),
    ],
    "frontend/src/tabs/characters/statHistoryData.ts": [
        *"""StatHistoryRow.label StatHistoryRow.stat_labels""".split(),
    ],
    "frontend/src/tabs/characters/useBaseBody.ts": [
        *"""BaseActivity.other BaseFrontReference.note BaseFrontReference.reason BaseSkinInfo.note
        BaseSkinInfo.step.reason ExtensionGroupLight.reason""".split(),
    ],
    "frontend/src/tabs/characters/useGarment.ts": [
        *"""AttemptUsePlan.block GarmentMeshAttempt.use_block ItemWearer.steps ItemWearers.cost.note
        PieceStatus.reason""".split(),
    ],
    "frontend/src/tabs/improvements/types.ts": [
        *"""ImprovementType.description ImprovementType.label InvalidEntry.steps.reason ParamField.label
        ParamField.options.label""".split(),
    ],
    "frontend/src/tabs/intents/IntentsTab.tsx": [
        *"""Intent.status""".split(),
    ],
    "frontend/src/tabs/items/PartFields.tsx": [
        *"""PartFields.reason""".split(),
    ],
    "frontend/src/tabs/items/PartLinkFields.tsx": [
        *"""usePartStates.reason""".split(),
    ],
    "frontend/src/tabs/map/mapTypes.ts": [
        *"""EditorLocation.boundary_problems""".split(),
    ],
    "frontend/src/tabs/marketplace/MarketplaceTab.tsx": [
        *"""Pack.fact_labels""".split(),
    ],
    "frontend/src/tabs/poses/PoseTransitionChoice.tsx": [
        *"""TransitionJob.candidates.warnings TransitionJob.phase TransitionJob.state TransitionJob.status""".split(),
    ],
    "frontend/src/tabs/poses/clipSets.ts": [
        *"""ApiClipRow.source""".split(),
    ],
    "frontend/src/tabs/props/propTypes.ts": [
        *"""PropAreasInfo.key_areas PropAreasInfo.warning PropFull.key_areas""".split(),
    ],
    "frontend/src/tabs/quests/questsModel.ts": [
        *"""CatalogType.description CatalogType.label ParamSpec.choice_labels ParamSpec.description ParamSpec.key
        ParamSpec.label""".split(),
    ],
    "frontend/src/tabs/rules/InfluenceRuleFields.tsx": [
        *"""InfluenceDiagnostic.message InfluenceOptions.pair_conditions.reason InfluenceOptions.stats.label""".split(),
    ],
    "frontend/src/tabs/rules/RulesTab.tsx": [
        *"""Quantity.description Quantity.label Rule._origin""".split(),
    ],
    "frontend/src/tabs/setup/BuildExport.tsx": [
        *"""BuildExportState.characters.refusal""".split(),
    ],
    "frontend/src/tabs/states/StatesTab.tsx": [
        *"""PromptFilter.source""".split(),
    ],
    "frontend/src/tabs/variant/types.ts": [
        *"""BaseCharacter.blocked BaseCharacter.refusal VariantState.blocked.reason VariantState.retired.reason""".split(),
    ],
    "packages/player-ui/src/AvatarSettingsPanel.tsx": [
        *"""LanguagePayload.languages.label""".split(),
    ],
    "packages/player-ui/src/BelongingsPanel.tsx": [
        *"""BelongingsPanel.catch.then.outfit_types""".split(),
    ],
    "packages/player-ui/src/ScenePanel.tsx": [
        *"""SceneData.capability_blocks""".split(),
    ],
    "packages/player-ui/src/StatHistoryPopover.tsx": [
        *"""StatChange.label StatChange.stat_labels""".split(),
    ],
}
REACT_OPEN = {
    "a field of a server answer": [f"{file}  {name}" for file, names in SERVER_FIELDS.items() for name in names],
    "the message of a thrown error: the server's detail, or what the thrower had already translated": [
        "library  Error.message",
        "frontend/src/tabs/characters/FieldFigure.tsx  e",
        "frontend/src/tabs/props/WaterPanel.tsx  e",
        "packages/player-ui/src/AvatarSettingsPanel.tsx  e.detail",
        "frontend/src/tabs/props/PropActionChecks.tsx  error.detail"],
    "an id made readable (a stat, a rarity), no sentence of ours": [
        "frontend/src/tabs/props/PropActionEffects.tsx  key.replace(/_/g, ' ').replace(/^./, letter => letter.toUpperCase())",
        "packages/player-ui/src/GiftPicker.tsx  (it.item_rarity || 'common').toLowerCase()"],
    "a name or a language code a person typed; it shares the field with our presets": [
        "library  HTMLInputElement.value",
        "frontend/src/tabs/props/PropActionsPanel.tsx  `${action.name} (${t('Copy')})`",
        "frontend/src/tabs/quests/TemplateForm.tsx  draft.translations"],
    "raw English from the native client (native/, SendUi toast)": [
        "hud/src/hud/Hud.tsx  msg"],
    "a prop of GarmentSteps, which no page mounts": [
        "frontend/src/tabs/characters/GarmentSteps.tsx  GarmentSteps.stepLabels",
        "frontend/src/tabs/characters/GarmentSteps.tsx  GarmentSteps.lowFailedText"],
}
PYTHON_OPEN = {
    "the sentence of a refusal: the class or the raise writes it, the route translates it": [
        "app/core/character_name.py  err.template", "app/routes/build_export.py  e.template",
        "app/routes/variant.py  refusal.template", "app/core/variant_gate.py  self.template",
        "app/core/variant_gate.py  self.reason", "app/core/variant_release.py  self.template",
        "app/core/variant_release.py  v", "app/core/scene_photo_jobs.py  str(getattr(exc, 'detail', exc))"],
    "a sentence the core stored or returned with its result": [
        "app/core/figure_batch.py  template", "app/core/figure_batch.py  v",
        "app/routes/characters.py  p[field]", "app/routes/characters.py  result['error']",
        "app/routes/characters.py  result['face_problem'][key]",
        "app/routes/figure.py  str(result.get('reason') or result.get('status'))",
        "app/routes/play.py  message", "app/routes/play.py  str(_answer.get('reason') or '')",
        "app/routes/variant.py  note", "app/routes/variant.py  stored[0]",
        "plugins/transformation/panel.py  str(result.get('error') or '')"],
    "the parameter of a helper in the same file, whose callers write the sentence": [
        "app/core/interaction_engine.py  key", "app/core/prop_action_engine.py  key", "app/core/quest_effects.py  en_text",
        "app/core/reading_watch.py  source", "app/core/scene_photo_watch.py  source",
        "app/core/streaming.py  _failure_line(tool_name)", "plugins/transformation/panel.py  label_en"],
    "a word of the world's calendar or quest, the shipped default or what an admin typed": [
        "app/core/game_time.py  temperature", "app/core/game_time.py  weather", "app/core/game_time.py  note",
        "app/core/quest_book.py  text"],
}

TSX = """import { useState } from 'react'
declare function useI18n(): { t: (text: string) => string }
interface Row { id: string; label: string; other: string }
const LABELS: Record<string, string> = { a: 'Six', b: 'Seven' }
const ROWS: Row[] = [{ id: 'raw', label: 'Eight', other: 'Label of nobody' }]
function Head({ title }: { title: string }) { const { t } = useI18n(); return <b>{t(title)}</b> }
export function Page({ k, on }: { k: string; on: boolean }) {
  const { t } = useI18n()
  const [error, setError] = useState('')
  const row = ROWS[0]
  return <div onClick={() => setError('Ten eleven')}>
    {t('One')}{t(on ? 'Two' : 'Three')}{t('Four ' + 'five')}{t(LABELS[k] || k)}{t(row.label)}{t(error)}
    {t(`Hello ${k}`)}<Head title="Nine" />
  </div>
}
"""
TSX_TEXTS = {"One", "Two", "Three", "Four five", "Six", "Seven", "Eight", "Nine", "Ten eleven"}

WAYS = """declare const t: (text: string) => string
interface Answer { note: string }
declare const answer: Answer
const WAVES: Array<[string, string]> = [['x1', 'Fourteen'], ['x2', 'Fifteen']]
const NAMES: Record<string, string> = { one: 'Eighteen', two: 'Nineteen' }
const field = (label: string) => t(label)
const choice = (choices: Array<[string, string]>) => choices.map(([id, text]) => id + t(text))
export const unused = (word: string) => t(word)
const title = (row: string) => t(row)
export const both = [title('Twenty'), ...['Twenty-one'].map(title)]
const label = (given: string) => t(given)
export const kept = { first: label('Twenty-two'), later: label }
export const all = [field('Twelve'), field('Thirteen'), choice(WAVES), t(answer.note),
  ([['Sixteen', 0], ['Seventeen', 1]] as const).map(([label, axis]) => t(label) + axis),
  Object.entries(NAMES).map(([key, name]) => key + t(name))]
"""
WAYS_TEXTS = {"Twelve", "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen",
              "Twenty", "Twenty-one", "Twenty-two"}

PY = '''"""t("Docstring")"""
from app.core.i18n import t as tr
from app.core import i18n as words
from elsewhere import t
WORD = "E"
def f(on, name, lang, row):
    t("Foreign", lang); tr(WORD, lang); tr(row["reason"], lang)
    tr("A", lang); tr("B" if on else "C", lang); words.t("D", lang)
    return tr(f"Hello {name}", lang)
'''


def react_texts(*roots):
    run = subprocess.run(["node", str(ROOT / "scripts/i18n_ts_texts.cjs"), *map(str, roots)], cwd=ROOT,
                         capture_output=True, text=True)
    if run.returncode:
        sys.exit("FAIL: scripts/i18n_ts_texts.cjs\n" + run.stderr)
    said = json.loads(run.stdout)
    return said["texts"], said["built"], said["open"]


def constants(tree):
    """NAME = "text" at the top of a module."""
    return {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str) for target in node.targets if isinstance(target, ast.Name)}


def python_texts(source, name, named=None):
    """named: the text constants of all modules, {NAME: {text, ...}}."""
    tree = ast.parse(source)
    own = constants(tree)
    direct, modules = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "app.core.i18n":
            direct |= {a.asname or a.name for a in node.names if a.name == "t"}
        elif isinstance(node, ast.ImportFrom) and node.module == "app.core":
            modules |= {a.asname or a.name for a in node.names if a.name == "i18n"}
    texts, built, opened = {}, [], set()

    def use(value):
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            if value.value.strip():
                texts.setdefault(value.value, []).append(f"{name}:{value.lineno}")
        elif isinstance(value, ast.IfExp):
            use(value.body), use(value.orelse)
        elif isinstance(value, ast.BoolOp):
            for one in value.values:
                use(one)
        elif isinstance(value, (ast.JoinedStr, ast.BinOp)):
            built.append(f"{name}:{value.lineno}")
        else:
            word = value.id if isinstance(value, ast.Name) else value.attr if isinstance(value, ast.Attribute) else ""
            found = {own[word]} if word in own else (named or {}).get(word, set()) if word.isupper() else set()
            for text in found:
                texts.setdefault(text, []).append(f"{name}:{value.lineno}")
            if not found:
                opened.add(f"{name}  {ast.unparse(value)}")

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        to = node.func
        if (isinstance(to, ast.Name) and to.id in direct) or (
                isinstance(to, ast.Attribute) and to.attr == "t" and isinstance(to.value, ast.Name) and to.value.id in modules):
            use(node.args[0])
    return texts, built, opened


failed = 0


def check(name, ok, detail=""):
    global failed
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok else "\n" + detail))
    failed += not ok


with tempfile.TemporaryDirectory(dir=ROOT / "scripts") as tmp:       # inside the repository: react resolves from there
    (Path(tmp) / "Sample.tsx").write_text(TSX)
    texts, built, _ = react_texts(tmp)
    (Path(tmp) / "Sample.tsx").unlink()
    (Path(tmp) / "Ways.ts").write_text(WAYS)
    ways, _, ways_open = react_texts(tmp)
check("[1] React sample", set(texts) == TSX_TEXTS, f"{sorted(set(texts) ^ TSX_TEXTS)}")
check("[1] built text in line 13", [one.rsplit(":", 1)[1] for one in built] == ["13"], str(built))
check("[1] parameters and tuples", set(ways) == WAYS_TEXTS, f"{sorted(set(ways) ^ WAYS_TEXTS)}")
check("[1] open ends", sorted(one.split("  ")[1] for one in ways_open) == ["Answer.note", "label", "word"], str(ways_open))
texts, built, opened = python_texts(PY, "sample")
check("[2] Python sample", set(texts) == {"A", "B", "C", "D", "E"} and len(built) == 1 and opened == {"sample  row['reason']"},
      f"{texts} {built} {opened}")


def listed(what, found, known):
    """Every open place is on the list, and the list holds nothing else."""
    check(f"[3] {what}: every place that cannot be followed is listed with its reason", not set(found) - known,
          "\n".join(f"        new: {one}" for one in sorted(set(found) - known)))
    check(f"[3] {what}: the list holds nothing that is gone", not known - set(found),
          "\n".join(f"        gone: {one}" for one in sorted(known - set(found))))


react, built, react_open = react_texts()
listed("React", react_open, {one for places in REACT_OPEN.values() for one in places})
named = {}
for path in sorted((ROOT / "app").rglob("*.py")):
    for word, text in constants(ast.parse(path.read_text(encoding="utf-8"))).items():
        named.setdefault(word, set()).add(text)
python, python_open = {}, set()
for base in ("app", "plugins"):
    for path in sorted((ROOT / base).rglob("*.py")):
        name = path.relative_to(ROOT).as_posix()
        if name in ENGLISH_ONLY:
            continue
        texts, more, opened = python_texts(path.read_text(encoding="utf-8"), name, named)
        built += more
        python_open |= opened
        for text, places in texts.items():
            python.setdefault(text, []).extend(places)
listed("Python", python_open, {one for places in PYTHON_OPEN.values() for one in places})
check(f"[3] {len(react)} React and {len(python)} Python texts read", len(react) >= 9000 and len(python) >= 150)
check("[3] the ways that were missed once", {"Strong waves", "Metalness", "Maximum static angle (degrees)", "Activity & Home"} <= set(react))
everywhere = {**python, **react}
german = json.loads((ROOT / "shared/languages/de.json").read_text(encoding="utf-8"))["translations"]
missing = sorted(text for text in everywhere if not str(german.get(text) or "").strip())
check("[3] every text has a German entry", not missing,
      "\n".join(f"        {everywhere[text][0]}  {text!r}" for text in missing) + f"\n        {len(missing)} without an entry in shared/languages/de.json")
check("[3] no text is put together inside t()", not built, "\n".join("        " + one for one in built))

old = json.loads(subprocess.run(["git", "show", f"{BEFORE}:shared/languages/de.json"], cwd=ROOT, capture_output=True,
                                text=True, check=True).stdout)["translations"]
gone = {text for text in everywhere if not old.get(text)}
check(f"[4] {BEFORE} lacks {len(gone)}", len(gone) >= 900 and {"Observer", "Your hands are full"} <= gone)

print("FAILED" if failed else "OK")
sys.exit(bool(failed))
