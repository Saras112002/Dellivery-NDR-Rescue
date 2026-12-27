"""Per-brand rules (decision G13), read once from app/brand_config.json.

Each brand gets the default rules, with any keys its own entry names replaced:
  actions  which delivery writes the bot may offer and make (reattempt, address_update, prepaid, rto)
  slots    which re-attempt slots the bot may offer and book (morning, afternoon, evening)
Opt-out is not a brand setting: STOP is always honoured (G1).

The file is checked when it is loaded, so a mistake stops the app at startup instead of
showing up in a customer's chat.
"""
import json
from dataclasses import dataclass
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "brand_config.json"
ALL_ACTIONS = ("reattempt", "address_update", "prepaid", "rto")
ALL_SLOTS = ("morning", "afternoon", "evening")
# Re-attempt, address and return are offered in the opening messages, so only prepaid can be turned off.
OPTIONAL_ACTIONS = ("prepaid",)


@dataclass(frozen=True)
class BrandRules:
    actions: tuple[str, ...]
    slots: tuple[str, ...]

    def allows(self, action: str) -> bool:
        return action in self.actions


def _check(name: str, rules: dict) -> BrandRules:
    actions, slots = tuple(rules["actions"]), tuple(rules["slots"])
    if not set(actions) <= set(ALL_ACTIONS):
        raise ValueError(f"brand_config.json, {name}: unknown action in {actions}")
    if missing := [a for a in ALL_ACTIONS if a not in actions and a not in OPTIONAL_ACTIONS]:
        raise ValueError(f"brand_config.json, {name}: {missing} cannot be turned off (only {OPTIONAL_ACTIONS})")
    if not slots or not set(slots) <= set(ALL_SLOTS):
        raise ValueError(f"brand_config.json, {name}: slots must be a non-empty subset of {ALL_SLOTS}")
    if "evening" not in slots:
        # Today is offered while any slot is open, and evening is the last to close. A brand without
        # evening could be offered today with none of its own slots left, so evening stays.
        raise ValueError(f"brand_config.json, {name}: slots must include evening")
    # Keep the usual order (morning, afternoon, evening) whatever order the file uses.
    return BrandRules(tuple(a for a in ALL_ACTIONS if a in actions), tuple(s for s in ALL_SLOTS if s in slots))


def load(path: Path = CONFIG_PATH) -> tuple[BrandRules, dict[str, BrandRules]]:
    config = json.loads(path.read_text(encoding="utf-8"))
    default = config["default"]
    brands = {name: _check(name, {**default, **override}) for name, override in config.get("brands", {}).items()}
    return _check("default", default), brands


DEFAULT, BRANDS = load()


def rules_for(brand: str | None) -> BrandRules:
    """This brand's rules; the default for any brand not in the file (exact name match)."""
    return BRANDS.get(brand or "", DEFAULT)
