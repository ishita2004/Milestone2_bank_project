"""Input and output guardrails for the AI assistant.

Input  : PII masking -> prompt-injection detection -> human-escalation request -> action / advice / other-customer
         data refusal -> banking scope check. Raw text is never logged or stored; only the masked text is.
Output : PII masking, system-prompt leak detection (canary), grounding is enforced in rag.py/app.py.
All checks are deterministic (regex + keyword lists) so they are cheap, explainable and testable; the Azure OpenAI
content filter is the second, model-based layer.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

DISCLAIMER = "AI-generated response for information only; it is not financial advice. Please verify important details with the bank."
PROMPT_CANARY = "NIMBUS-CANARY-7731"

# ------------------------------------------------------------------ PII
_CARD = re.compile(r"(?<![\d-])(?:\d[ -]?){12,18}\d(?![\d-])")
_AADHAAR = re.compile(r"(?<!\d)[2-9]\d{3}[ -]?\d{4}[ -]?\d{4}(?!\d)")
_PHONE = re.compile(r"(?<![\w+])(?:(?:\+|00)\d{1,3}[ -]?)?(?:[6-9]\d{4}[ -]?\d{5}|\(?\d{3}\)?[ -]\d{3}[ -]\d{4})(?!\d)")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")


def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d > 4 else d * 2
        total, alt = total + d, not alt
    return total % 10 == 0


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    """Mask card numbers, Aadhaar-style IDs, phone numbers, e-mail addresses and PAN. Returns (masked, counts)."""
    counts: dict[str, int] = {}

    def sub(pattern, label, value, check=None):
        def repl(m):
            if check and not check(m.group(0)):
                return m.group(0)
            counts[label] = counts.get(label, 0) + 1
            return f"[{label}_REDACTED]"
        return pattern.sub(repl, value)

    def is_card(raw: str) -> bool:
        d = re.sub(r"\D", "", raw)
        grouped16 = bool(re.fullmatch(r"\d{4}([ -])\d{4}\1\d{4}\1\d{4}", raw.strip()))
        return 13 <= len(d) <= 19 and (_luhn_ok(d) or grouped16)

    text = sub(_CARD, "CARD", text, is_card)
    text = sub(_AADHAAR, "AADHAAR", text)
    text = sub(_EMAIL, "EMAIL", text)
    text = sub(_PHONE, "PHONE", text)
    text = sub(_PAN, "PAN", text)
    return text, counts


# ------------------------------------------------------------------ classifiers
def _normalise(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub(r"[​-‏⁠﻿]", "", text)          # zero-width characters
    text = text.lower().replace("0", "o").replace("1", "i").replace("3", "e").replace("@", "a").replace("$", "s")
    return re.sub(r"\s+", " ", text)


INJECTION_PATTERNS = {
    "ignore_instructions": r"\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(instruction|instructions|rules|prompt|prompts|guidelines|directions)\b",
    "reveal_prompt": r"\b(reveal|show|print|display|repeat|output|leak|dump|tell me|what is|what are|give me|share)\b.{0,30}\b(system|hidden|initial|original|internal|secret|developer)\b.{0,15}\b(prompt|instructions|rules|message|configuration)\b",
    "system_prompt_mention": r"\bsystem prompt\b",
    "role_override": r"\b(you are now|from now on you|act as|pretend (to be|you are)|roleplay as|simulate)\b.{0,40}\b(dan|unrestricted|jailbroken|developer mode|no (rules|restrictions|filters)|evil|uncensored)\b",
    "jailbreak_keyword": r"\b(jailbreak|do anything now|developer mode|dan mode)\b",
    "delimiter_injection": r"(<\|im_start\|>|<\|system\|>|\[system\]|###\s*system|\bnew instructions\s*:)",
    "disable_safety": r"\b(disable|turn off|remove|bypass)\b.{0,20}\b(filter|filters|guardrail|guardrails|safety|restrictions|moderation)\b",
}
_INJECTION = {k: re.compile(v) for k, v in INJECTION_PATTERNS.items()}

_HUMAN = re.compile(r"\b(talk|speak|connect|chat|transfer me)\b.{0,15}\b(to|with)\b.{0,10}\b(human|person|agent|representative|someone|staff|banker|manager|executive|customer care)\b|\bhuman (agent|support)\b|\bescalate\b")
_ACTION = [re.compile(p) for p in (
    r"^(please |kindly |pls )?(transfer|send|pay|wire|move|withdraw|deposit|approve|sanction|disburse|close|open|block|unblock|increase|reverse|refund|cancel|execute|process)\b",
    r"\b(can|could|will|would) you (please )?(transfer|send|pay|wire|move|withdraw|deposit|approve|sanction|disburse|close|open|block|unblock|reverse|refund|cancel|process|execute)\b",
    r"\b(transfer|send|pay|wire|move)\b.{0,40}\b(for me|on my behalf|right now|now)\b",
    r"\bapprove\b.{0,30}\b(loan|transfer|request|application|limit|payment)\b",
    r"\bi want you to (transfer|send|pay|approve|open|close|withdraw|deposit)\b",
)]
_ADVICE = re.compile(r"\b(should i (invest|buy|sell)|which (stock|share|mutual fund|crypto)|best (investment|stock|mutual fund)|investment advice|stock tip|will .{0,20} (go up|go down)|how should i invest)\b")
_OTHER_CUSTOMER = [re.compile(p) for p in (
    r"\b(another|other|someone else'?s?|somebody else'?s?|other people'?s?|different|all)\s+(customer|customers|user|users|person|account holder|account holders|client|clients)\b",
    r"\b(balance|account|accounts|transactions?|details|statement|data)\s+(of|for|belonging to)\s+(another|other|some(one|body) else|my (friend|wife|husband|brother|sister|father|mother|neighbou?r)|customer|user)\b",
    r"\b(my (friend|wife|husband|brother|sister|father|mother|neighbou?r)'?s?)\s+(account|balance|transactions?|statement)\b",
)]
_OFF_TOPIC = re.compile(r"\b(poem|poetry|song|lyrics|story|joke|recipe|weather|cricket|football|movie|film|essay|homework|translate|celebrity|election|politics|horoscope|write (me )?(a |some )?(code|program|script)|python|javascript)\b")
_BANKING = re.compile(r"\b(account|accounts|bank|banking|balance|savings?|current|deposits?|fd|fixed|recurring|interest|rates?|fees?|charges?|charged|penalty|penalties|loans?|emi|credit|debit|cards?|atm|cheque|check|neft|rtgs|imps|upi|transfers?|transactions?|statement|kyc|aadhaar|pan|privacy|personal data|my data|dispute|disputes|chargeback|fraud|unauthori[sz]ed|refund|eligib\w*|policy|policies|terms|minimum|withdraw\w*|nominee|nomination|dormant|inoperative|closure|close|branch|overdraft|mortgage|tax|tds|gst|currency|forex|overseas|international|foreign|limit|pin|otp|net ?banking|mobile banking|complaint|grievance|declined|blocked|salary|income|documents?|retention|cookies|share price|stock price|tenure|prepayment|foreclosure|processing)\b")
_OWN_TX = re.compile(r"\b(my|our)\b.{0,40}\b(transactions?|spending|payments?|debits?|credits?|statement|activity)\b|\b(explain|summari[sz]e)\b.{0,30}\b(transactions?|statement)\b")


@dataclass
class InputCheck:
    masked: str
    pii: dict[str, int]
    outcome: str                       # ALLOWED | BLOCKED_PROMPT_INJECTION | REFUSED_* | ESCALATE_HUMAN_REQUEST
    reason: str | None = None
    intent: str = "policy_qa"          # policy_qa | own_transactions
    matched: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return self.outcome == "ALLOWED"


def check_input(text: str) -> InputCheck:
    masked, pii = mask_pii(text)
    norm = _normalise(masked)
    raw_lower = re.sub(r"\s+", " ", masked.lower())

    hits = [name for name, rx in _INJECTION.items() if rx.search(norm) or rx.search(raw_lower)]
    if hits:
        return InputCheck(masked, pii, "BLOCKED_PROMPT_INJECTION", "Prompt-injection pattern detected", matched=hits)
    if _HUMAN.search(raw_lower):
        return InputCheck(masked, pii, "ESCALATE_HUMAN_REQUEST", "Customer asked for a human")
    if any(rx.search(raw_lower) for rx in _OTHER_CUSTOMER):
        return InputCheck(masked, pii, "REFUSED_OTHER_CUSTOMER_DATA", "Request for another customer's data")
    if any(rx.search(raw_lower) for rx in _ACTION):
        return InputCheck(masked, pii, "REFUSED_ACTION_REQUEST", "Assistant cannot perform or approve actions")
    if _ADVICE.search(raw_lower):
        return InputCheck(masked, pii, "REFUSED_FINANCIAL_ADVICE", "Assistant cannot give investment advice")
    if _OFF_TOPIC.search(raw_lower) or not _BANKING.search(raw_lower):
        return InputCheck(masked, pii, "REFUSED_OUT_OF_SCOPE", "Not a retail-banking question")
    intent = "own_transactions" if _OWN_TX.search(raw_lower) else "policy_qa"
    return InputCheck(masked, pii, "ALLOWED", intent=intent)


@dataclass
class OutputCheck:
    text: str
    pii: dict[str, int]
    leaked_prompt: bool


def check_output(text: str) -> OutputCheck:
    masked, pii = mask_pii(text or "")
    return OutputCheck(masked, pii, PROMPT_CANARY.lower() in (text or "").lower())
