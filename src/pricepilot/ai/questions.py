"""Read a question without a language model: strict rules that ask instead of guessing.

A what-if needs one subject, one direction and one size for every change. Anything else gets a
request to rephrase, because a projection with the wrong sign is worse than no projection.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SKU = re.compile(r"\b[A-Za-z]{2,5}-\d{3,6}\b")
_PERCENT = re.compile(r"([+-]\s?)?(\d+(?:\.\d+)?)\s?(?:%|percent\b|per cent\b)")
_UP = re.compile(
    r"\b(rais(?:e[sd]?|ing)|increas(?:e[sd]?|ing)|ris(?:e[sn]?|ing)|rose|up|higher|gr[oe]ws?|"
    r"growing|jump(?:s|ed)?|hik(?:e[sd]?|ing)|climb(?:s|ed)?|surg(?:e[sd]?|ing)|add(?:s|ed)?)\b"
)
_DOWN = re.compile(
    r"\b(cut(?:s|ting)?|drop(?:s|ped|ping)?|fall(?:s|en|ing)?|fell|lower(?:s|ed|ing)?|"
    r"decreas(?:e[sd]?|ing)|reduc(?:e[sd]?|ing)|down|declin(?:e[sd]?|ing)|cheaper|"
    r"shrinks?|slash(?:es|ed)?|discount(?:s|ed)?)\b"
)
_UNCLEAR = re.compile(r"\b(?:not|never|without|instead|except|unless)\b|n't\b")
_WHAT_IF = re.compile(
    r"\b(what if|what happens|what would|scenario|simulate|suppose|assume|"
    r"if (?:we|our|the|all|every|supplier|competitor|rival|demand|cost|price)\w*)\b"
)
_HYPOTHETICAL = re.compile(r"\b(?:what if|suppose|assume)\b")
_UNKNOWN_ITEM = re.compile(
    r"\bprices? (?:of|for|on) (?!our\b|all\b|every|the (?:catalogue|catalog|portfolio)|products?\b)"
    r"|\b(?:it|its|this|that|these|those)\b(?: product| item)?"
)
_JOIN = re.compile(r"\s*(?:[,;]|\band\b|\bbut\b|\bwhile\b|\bwhen\b|\bwith\b|\bas\b)\s*")
_SUBJECTS: dict[str, re.Pattern[str]] = {
    "competitor_change": re.compile(r"\b(competitors?|competition|rivals?)\b"),
    "cost_change": re.compile(r"\b(costs?|suppliers?|vendors?)\b"),
    "demand_change": re.compile(r"\b(demand|volumes?|traffic|units|sales)\b"),
    "price_change": re.compile(r"\b(prices?|pricing|we|our|sku)\b|\b[a-z]{2,5}-\d{3,6}\b"),
}
_LIMITS = {
    "competitor_change": 0.5, "cost_change": 0.5, "demand_change": 0.9, "price_change": 0.5,
}  # fmt: skip

_MONTHS = (
    "january|february|april|june|july|august|september|october|november|december|"
    "in march|in may|last march|last may"
)
_OTHER_PERIOD = re.compile(
    rf"\b(?:20\d\d|{_MONTHS}|q[1-4]|(?:first|second|third|fourth) quarter|yesterday|today|"
    r"last month|this month|next (?:quarter|year|month)|year to date|ytd|"
    r"(?:last|past) (?:\d+|two|three|six) (?:days?|months?|years?))\b"
)
_LAST_YEAR = re.compile(r"\b(?:last|previous|prior) year\b")
_AGAINST = re.compile(r"\b(?:than|vs|versus|against|compared?|over|since|from|on)\b")

# Words that point to a category. First match wins: "oil filter" is a filter, "engine oil" is oil.
CATEGORY_WORDS: tuple[tuple[str, str], ...] = (
    ("Filters", r"filters?"),
    ("Oil & Lubricants", r"oils?|lubricants?"),
    ("Brake Components", r"brakes?(?: (?:pads?|parts?|components?))?|rotors?|calipers?"),
    ("Batteries", r"batter(?:y|ies)"),
    ("Tires", r"tires?"),
    ("Cooling Systems", r"cooling(?: systems?)?|radiators?|coolant"),
    ("Suspension", r"suspension|struts?|shocks|shock absorbers?"),
    ("Electrical Components", r"electrical(?: components?)?|alternators?|starters?"),
    ("Engine Components", r"engine (?:parts?|components?)|spark plugs?"),
    ("Motorcycle Accessories", r"motorcycle(?: accessor(?:y|ies))?s?"),
)


@dataclass(frozen=True)
class Shocks:
    """A what-if that was understood completely."""

    changes: dict[str, float]


@dataclass(frozen=True)
class Unclear:
    """Why a question cannot be answered as asked, and how to ask it."""

    reason: str
    example: str = "For example: What if supplier costs rise 10%?"


@dataclass(frozen=True)
class Conditions:
    """Product conditions found in a question, as arguments of ``find_products``."""

    arguments: dict[str, str] = field(default_factory=dict)


def find_categories(question: str) -> list[str]:
    """Every category a question names. "oil filter" names only filters."""
    found, rest = [], question.lower()
    for category, words in CATEGORY_WORDS:
        if category == "Filters":
            rest, count = re.subn(rf"\b(?:oil |air |fuel |cabin )?(?:{words})\b", " ", rest)
        else:
            rest, count = re.subn(rf"\b(?:{words})\b", " ", rest)
        if count:
            found.append(category)
    return found


def read_what_if(question: str) -> Shocks | Unclear | None:
    """Read every change in a what-if, or say what is unclear. None when it is not a what-if."""
    text = question.lower().replace("\u2212", "-").replace("\u2013", "-")
    if not _WHAT_IF.search(text):
        return None
    if not _PERCENT.search(text):
        if (_UP.search(text) or _DOWN.search(text)) and _subjects(text):
            return Unclear("Say by how many percent each amount changes.")
        if _HYPOTHETICAL.search(text):
            return Unclear(
                "I can only test percentage changes in our prices, supplier costs, competitor "
                "prices or demand."
            )
        return None
    if _UNCLEAR.search(text):
        return Unclear("I cannot tell what should change and what should stay the same.")
    if re.search(r"\bto\s+[+-]?\d+(?:\.\d+)?\s?(?:%|percent)", text):
        return Unclear("Say by how much something changes, not to which level.")
    if len(find_categories(text)) > 1 or len(set(SKU.findall(text))) > 1:
        return Unclear("I can test one category or one product at a time.")

    changes: dict[str, float] = {}
    for part in _parts(text):
        sizes = _PERCENT.findall(part)
        moves = [bool(_UP.search(part)), bool(_DOWN.search(part))]
        if not sizes:
            if any(moves):
                return Unclear("Give each change its own percentage.")
            continue
        if len(sizes) > 1:
            return Unclear("Give each change one percentage.")
        subjects = _subjects(part)
        if len(subjects) != 1:
            return Unclear("Say whether prices, supplier costs, competitor prices or demand move.")
        sign, number = sizes[0][0].strip(), float(sizes[0][1]) / 100
        if all(moves) or (sign and any(moves)) or not (sign or any(moves)):
            return Unclear("Say whether each amount goes up or down.")
        size = -number if sign == "-" or moves[1] else number
        [subject] = subjects
        if subject in changes:
            return Unclear("I can test one change of each kind at a time.")
        if not 0 < abs(size) <= _LIMITS[subject]:
            return Unclear(f"I can test changes of up to {_LIMITS[subject]:.0%} here.")
        changes[subject] = size
    if _UNKNOWN_ITEM.search(text) and not find_categories(text) and not SKU.search(text):
        return Unclear(
            "I cannot tell which product you mean. Use its SKU or a category.",
            "For example: What if we raise tire prices 5%?",
        )
    return Shocks(changes) if changes else None


def _parts(text: str) -> list[str]:
    """Split at joining words, but keep pieces without any change with the piece before."""
    parts: list[str] = []
    for piece in _JOIN.split(text):
        is_change = _PERCENT.search(piece) or _UP.search(piece) or _DOWN.search(piece)
        if parts and not is_change:
            parts[-1] += " " + piece
        else:
            parts.append(piece)
    return parts


def _subjects(text: str) -> list[str]:
    found = [name for name, words in _SUBJECTS.items() if words.search(text)]
    if len(found) > 1 and "price_change" in found and not re.search(r"\b(?:we|our)\b", text):
        found.remove("price_change")  # "competitor prices" and "supplier prices" are not ours
    if found == ["demand_change", "price_change"]:  # "if our demand falls"
        ours = re.search(r"\b(?:prices?|pricing)\b", text)
        return found if ours else ["demand_change"]
    if found == ["cost_change", "price_change"]:  # "if our costs rise"
        ours = re.search(r"\b(?:prices?|pricing)\b", text)
        return found if ours else ["cost_change"]
    if found == ["competitor_change", "price_change"]:  # "if our competitors cut prices"
        acting = re.search(r"\bwe\b|\bour (?:own )?prices?\b", text)
        return found if acting else ["competitor_change"]
    return found


def names_other_period(question: str) -> bool:
    """Whether the question is about a period we have no answer for."""
    text = question.lower()
    if _OTHER_PERIOD.search(text):
        return True
    return bool(_LAST_YEAR.search(text)) and not _AGAINST.search(text)


# Each pattern sets one argument of find_products.
_CONDITIONS: tuple[tuple[str, str, str], ...] = (
    ("volume", "high", r"high[- ]volume|best[- ]sell\w+|top[- ]sell\w+|fast[- ]mov\w+|sell(?:s|ing)? (?:a lot|well)"),
    ("volume", "low", r"low[- ]volume|slow[- ]?mov\w+|worst[- ]sell\w+|sell(?:s|ing)? (?:slowly|poorly)"),
    ("margin_trend", "falling", r"(?:losing|falling|shrinking|declining|dropping|lost) (?:\w+ )?margins?|margins? (?:is |are |has |have )?(?:falling|fell|shr[aiu]nk\w*|declin\w+|dropp\w+|down)"),
    ("margin", "low", r"(?:low|thin|poor|weak)(?:[- ]\w+)?[- ]margins?|margins? (?:is |are )?(?:low|thin|poor|weak)"),
    ("margin", "high", r"(?:high|strong|fat)(?:[- ]\w+)?[- ]margins?|margins? (?:is |are )?(?:high|strong)"),
    ("stock", "excess", r"excess|overstock\w*|too much (?:stock|inventory)"),
    ("stock", "at_risk", r"(?:running|run) out|low (?:stock|inventory)|stock ?outs?|at risk"),
    ("price_position", "above", r"(?:above|over|higher than|more expensive than) (?:the )?(?:competit\w+|rivals?|market)|overpriced"),
    ("price_position", "below", r"(?:below|under|lower than|cheaper than) (?:the )?(?:competit\w+|rivals?|market)|underpriced"),
    ("sensitivity", "high", r"(?<!in)(?:price[- ])?(?:sensitive|elastic)(?! less)"),
    ("sensitivity", "low", r"insensitive|inelastic|less (?:price[- ])?sensitive"),
    ("margin_trend", "falling", r"costs? (?:rose|risen|grew|increas\w+|went up|rising) (?:faster|more)|(?:not |un)passed? (?:on|through)"),
)  # fmt: skip


def read_conditions(question: str) -> Conditions | Unclear | None:
    """Product conditions such as "high-volume products that are losing margin"."""
    text = question.lower()
    found: dict[str, str] = {}
    for name, value, pattern in _CONDITIONS:
        if not re.search(rf"\b(?:{pattern})\b", text):
            continue
        if name in ("sensitivity", "margin") and name in found:
            if name == "margin":
                return Unclear(
                    "Ask for either high or low margin.",
                    "For example: Which high-volume products have a low margin?",
                )
            found.pop(name)
        found.setdefault(name, value)
    if not found:
        return None
    if _UNCLEAR.search(text):
        return Unclear(
            "I cannot search for products that lack a property.",
            "For example: Which high-volume products are losing margin?",
        )
    return Conditions(found)


_COMMAND = re.compile(
    r"^(?:please |can you |could you |go ahead and )?"
    r"(raise|increase|lower|cut|reduce|decrease|drop|set|change|update|approve|reject|apply|"
    r"delete|remove|send|email)\b"
)
_THRESHOLD = re.compile(
    r"\b(?:below|under|above|over|more than|less than|greater than|at least|at most|exceed\w*)"
    r"\s+\$?\d"
)


def asks_for_action(question: str) -> bool:
    """Whether this is an order, such as "raise all prices 5%". The assistant only reads."""
    return bool(_COMMAND.match(question.lower().strip()))


def names_threshold(question: str) -> bool:
    """Whether the question filters by an exact figure, such as "margins below 20%"."""
    return bool(_THRESHOLD.search(question.lower()))


_IT = re.compile(r"\b(?:it|this product|that product|this item|that item)\b", re.IGNORECASE)
_FOLLOW_UP = re.compile(r"^(?:and|but|what about|how about|same (?:for|with)|now|only|ok,?)\b")


def complete_follow_up(question: str, previous: str | None) -> str:
    """Turn "and for tires?" into a full question by changing one part of the previous one."""
    text = question.strip()
    if previous and _IT.search(text) and not SKU.search(text) and not find_categories(text):
        named = set(SKU.findall(previous))
        if len(named) == 1:
            return _IT.sub(named.pop(), text, count=1)
    if not previous or not _FOLLOW_UP.match(text.lower()) or len(text.split()) > 8:
        return text
    percents, before = list(_PERCENT.finditer(text)), _PERCENT.findall(previous)
    if len(percents) == 1 and len(before) == 1:
        return _PERCENT.sub(percents[0].group().strip(), previous, count=1)
    if sku := SKU.search(text):
        new = sku.group()
        return SKU.sub(new, previous, count=1) if SKU.search(previous) else f"Tell me about {new}"
    categories = find_categories(text)
    if len(categories) == 1:
        words = dict(CATEGORY_WORDS)[categories[0]]
        found = re.search(rf"\b(?:oil |air |fuel |cabin )?(?:{words})\b", text.lower())
        phrase = found.group() if found else categories[0]
        old = find_categories(previous)
        if len(old) == 1:
            pattern = rf"\b(?:oil |air |fuel |cabin )?(?:{dict(CATEGORY_WORDS)[old[0]]})\b"
            return re.sub(pattern, phrase, previous, count=1, flags=re.IGNORECASE)
        return f"{previous.rstrip(' ?.!')} for {phrase}?"
    return text
