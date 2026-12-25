"""Base class and string-compatible result contracts for skills."""
import json
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Literal, Optional

from app.core.log import get_logger
from app.core.tool_formats import format_example

logger = get_logger("skill_base")

from app.models.character import get_character_skill_config, save_character_skill_config


@dataclass(frozen=True)
class TurnFacts:
    """Exact room participants and context for a single tool decision."""
    character: str
    mode: Literal['thought', 'respond', 'act']
    present: tuple[str, ...]
    partner: str = ''


@dataclass
class ToolSpec:
    """Lightweight tool descriptor."""
    name: str
    description: str
    func: Callable
    run_before: tuple[str, ...] = ()


class ToolRefusal(str):
    """An action refused, optionally correctable once.

    The text remains compatible with existing string consumers. Nonempty
    correction targets require a call without side effects; terminal refusals
    may retain failure bookkeeping. Targets are explicit tool names supplied
    by the producing skill, never inferred from the message.
    """

    def __new__(cls, reason: str, *, correction_tools: tuple[str, ...] = ()):
        text = str(reason)
        if not text.startswith("Error"):
            text = f"Error: {text}"
        result = super().__new__(cls, text)
        result.correction_tools = tuple(correction_tools)
        return result


class BaseSkill(ABC):
    """Shared skill contract.

    Each skill defines SKILL_ID, its name/description and configuration
    defaults. Per-character overrides are stored in the world database.
    """

    SKILL_ID = ""  # subclass must define
    TURN_KINDS: tuple = ()  # Empty means every turn; otherwise explicit turn kinds only.
    ALWAYS_LOAD = False  # True = skill always loaded, activation per character
    DEFERRED = False  # True = tool intent detected but executed after the chat reply
    CONTENT_TOOL = False  # True = result must flow into the RP (retry in rp_first mode)
    # Declarative tool metadata (F7) — read generically by the core, never
    # by skill name. Packages set them via plugin.yaml, built-ins as class
    # attributes / from their skills/<id>.md frontmatter:
    POSE_SETTER = False         # pose belongs to state extraction in rp_first
    SINGLETON = False           # state-setting tool: only the LAST call per stream sticks
    SUPPRESS_IN_PERSON = False  # hidden while the conversation partners share a room
    CASCADE_BRAKE = False       # reply_only_to gate for messaging cascades
    SEARCH_INTENT = False       # search-forcing hint targets this tool
    USER_NOTIFICATION = False   # tool result becomes a user notification
    REMOTE_COMM = False         # verb reaches characters NOT present (world-setup checklist)
    PROGRESS_TYPE = ""          # generic progress type ('image', 'search', ...) for
                                # count-based intents/assignments — replaces TOOL_NAME_MAP
    LABEL = ""                  # what an admin page calls the verb ("" = its tool name in words)
    STORYTELLER: dict = {}      # its row in the storyteller's skill list: {hint, enabled (on in a new world)}
    # Declarative intents (F6): [INTENT: <type>] markers the skill executes.
    # The intent engine collects these from loaded skills — no intent type
    # is hardcoded in the core. INTENT_PAYLOAD_KEYS lists the INTENT params
    # (checked in order) that carry the comparable content for the
    # redundancy skip (INTENT marker vs tool already executed this turn).
    INTENT_TYPES: tuple = ()
    INTENT_PAYLOAD_KEYS: tuple = ()

    def __init__(self, config: Dict[str, Any]):
        self.config = config
        self.enabled = config.get('enabled', True)
        self.name = self.__class__.__name__
        self.description = ""
        self._brief = ""
        # Short "Character does X" line for the constrained-mode tool prompt
        # (frontmatter `action_hint:` in the skill meta template).
        self.action_hint = ""
        self._defaults: Dict[str, Any] = {}

    @property
    def brief(self) -> str:
        """Short-form metadata, including built-ins that load their own description."""
        if not self._brief and self.SKILL_ID:
            from app.core.prompt_templates import load_skill_meta, template_exists
            if template_exists(f"skills/{self.SKILL_ID}.md"):
                self._brief = load_skill_meta(self.SKILL_ID).get("brief", "")
        return self._brief or re.split(r"(?<=[.!?])\s+", self.description.strip(), maxsplit=1)[0]

    @brief.setter
    def brief(self, value: str) -> None:
        self._brief = value

    def available_now(self, facts: TurnFacts) -> str | None:
        """None offers this tool; a short reason hides it for this turn only."""
        return None

    @abstractmethod
    def execute(self, *args, **kwargs) -> str:
        pass

    def _parse_base_input(self, raw_input: str) -> Dict[str, Any]:
        """Extracts the standardized context from the tool input (JSON with character_name)."""
        data: Dict[str, Any] = {"input": raw_input, "agent_name": "", "user_id": ""}

        if isinstance(raw_input, str) and raw_input.strip().startswith("{"):
            try:
                parsed = json.loads(raw_input)
                if isinstance(parsed, dict):
                    data.update(parsed)
            except Exception:
                # Salvage: LLM tool inputs sometimes carry trailing garbage
                # after the JSON object (e.g. fallback-marker lines). Parse
                # the first balanced object instead of dropping all fields.
                try:
                    parsed, _ = json.JSONDecoder().raw_decode(raw_input.strip())
                    if isinstance(parsed, dict):
                        data.update(parsed)
                except Exception:
                    pass

        return data

    def _get_effective_config(self, character_name: str) -> Dict[str, Any]:
        """Merge defaults with per-character overrides, casting by default type."""
        result = dict(self._defaults)

        if not character_name or not self.SKILL_ID:
            return result

        agent_config = get_character_skill_config(character_name, self.SKILL_ID)
        if agent_config:
            for key, default_val in result.items():
                if key in agent_config:
                    val = agent_config[key]
                    # Check bool before int: bool is an int subclass.
                    if isinstance(default_val, bool):
                        result[key] = bool(val)
                    elif isinstance(default_val, float):
                        result[key] = float(val)
                    elif isinstance(default_val, int):
                        result[key] = int(val)
                    elif isinstance(default_val, list):
                        result[key] = val if isinstance(val, list) else []
                    else:
                        result[key] = str(val).strip()
        else:
            # Initialize per-character configuration on first use.
            save_character_skill_config(character_name, self.SKILL_ID, dict(self._defaults))
            logger.info("[%s] Initialized skill config for %s: %s",
                        self.name, character_name, self.SKILL_ID)

        return result

    def get_config_fields(self) -> Dict[str, Dict[str, Any]]:
        """Return configurable fields with type metadata and defaults.

        Returns:
            Dict[field_name, {"type": ..., "default": value, "label": str}]

        Field types the generic Skills-tab renderer knows (see docs/plugins.md
        "Per-Character-Config"): ``bool``, ``int``, ``float``, ``str``,
        ``locations`` and ``choice``. A ``choice`` field adds
        ``"options_source": "<name>"``; the server resolves that name to its
        option list (``character_ops.skill_option_source``) and ships it with
        the skill list, so the skill declares WHICH list, never its contents.
        Optional ``"description"``: help text under the input.

        The derivation below covers the value types of ``_defaults``; a skill
        that wants ``locations``/``choice`` or a real label overrides this.
        """
        fields = {}
        for key, default_val in self._defaults.items():
            if key == "enabled":
                continue  # Activation has its own checkbox.
            if isinstance(default_val, bool):
                field_type = "bool"
            elif isinstance(default_val, float):
                field_type = "float"
            elif isinstance(default_val, int):
                field_type = "int"
            else:
                field_type = "str"
            fields[key] = {
                "type": field_type,
                "default": default_val,
                "label": key.replace("_", " ").title(),
            }
        return fields

    def get_usage_instructions(self, format_name: str = "", character_name: str = "") -> str:
        if 'usage_instructions' in self.config:
            return self.config['usage_instructions']
        fmt = format_name or "tag"
        return format_example(fmt, self.name, "[input]")

    def visible_for(self, character_name: str) -> bool:
        """Per-character visibility gate beyond the enabled config —
        skills hide themselves based on world state (e.g. party role).
        Checked generically by the skill manager when assembling a
        character's tools; no skill name lives in that code."""
        return True

    def defer_for_attachment(self, raw_input: str) -> bool:
        """True when this tool call must run AFTER the deferred image
        tools of the same turn (its input references an attachment that
        only exists once those ran). Default: never."""
        return False

    decision_menu_heading = ""

    def tool_decision_context(self, character_name: str) -> str:
        """Optional short state line needed by this offered verb's decision."""
        return ""

    def decision_menu(self, character_name: str) -> List[str]:
        """The names this verb takes for this character, one per entry —
        for the tool-decision prompt of a separate tool LLM, which sees the
        roleplay prose but not the character's prompt: without the menu it
        guesses a name from the prose (a German "rotes Mieder" for the item
        "Red Mieder"). Joined generically by
        ``streaming.tool_state_note``; default: none."""
        return []

    def speech_call_input(self, listener: Optional[str], words: str) -> str:
        """The input with which this DELIVERS_SPEECH verb says ``words`` to
        ``listener`` (None: to everyone in the room), as the tool LLM would
        write it; '' when the verb cannot phrase that. The speech net uses it
        for a FILLED example in its retry prompt and to deliver dropped lines
        itself — the core never names a verb's input fields (R1)."""
        return ""

    def thought_context_block(self, character_name: str) -> str:
        """Optional prompt contribution for the agent-thought context.

        Skills return a full, self-contained section (own '=== header ==='
        + content + verb instructions) or '' — the thought context joins
        the non-empty blocks of the character's active skills generically
        (skill_context_blocks). No skill content lives in the core.
        """
        return ""

    def handle_intent(self, intent_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute one of the skill's declared intents (dispatched from the
        intent engine's TaskQueue handler).

        Default: pass the payload through to execute() as JSON — skills
        with special payload shaping override this.
        """
        raw_input = json.dumps({k: v for k, v in payload.items()
                                if k != "intent_type"}, ensure_ascii=False)
        result = self.execute(raw_input)
        success = not isinstance(result, ToolRefusal) and bool(result) and "Fehler" not in str(result) \
            and "Error" not in str(result)
        return {"success": success, "result": str(result)[:500]}

    def tool_intent_payload(self, raw_input: str) -> str:
        """Comparable content blob from a tool invocation of this skill —
        used by the intent engine's redundancy skip. Default: the values of
        INTENT_PAYLOAD_KEYS (plus 'input') from a JSON input, else the raw
        text. Empty string disables matching for this call."""
        if not raw_input:
            return ""
        s = raw_input.strip()
        if s.startswith("{"):
            try:
                d = json.loads(s)
                if isinstance(d, dict):
                    for key in tuple(self.INTENT_PAYLOAD_KEYS) + ("input",):
                        val = d.get(key)
                        if val:
                            return str(val)
                    return ""
            except Exception:
                pass
        return s

    def memorize_result(self, result: str, character_name: str) -> bool:
        """Optionally store the execution result as a memory.

        The default stores nothing. Skills override this when scheduled
        results should remain available as memories.

        Returns:
            True when a memory was stored, otherwise False.
        """
        return False

    def as_tool(self, character_name: str = "") -> ToolSpec:
        return ToolSpec(
            name=self.name,
            description=self.description,
            func=self.execute)

    @classmethod
    def from_env(cls, env_prefix: str) -> 'BaseSkill':
        """Construct a skill from environment variables (legacy)."""
        config = {}
        for key, value in os.environ.items():
            if key.startswith(env_prefix):
                config_key = key[len(env_prefix):].lower()
                if value.lower() in ('true', 'false'):
                    value = value.lower() == 'true'
                config[config_key] = value
        return cls(config)
