"""A best-effort pass that masks sensitive values in text before it is stored.

Every value it finds is replaced with ``[REDACTED:<kind>]``, never with part of the value, and reported as a
:class:`Finding`: its kind and where it was in the text. The rules come in two sets:

- **Credentials and card numbers** (``DEFAULT_KINDS``): fixed key shapes (an ``sk-`` key, an AWS access key id, a PEM
  private key block, a ``Bearer`` token, a password in a URL, ``api_key = ...`` with a key-like value), a password or
  PIN after its label ("password: ...", "the wifi password is ...", "PIN is 1234"), a one-time code after its label
  ("OTP 482913", "your verification code is 482913") and a card number that passes the Luhn check and starts like
  one. Each needs a label, a fixed prefix or a checksum, so ordinary text rarely matches.
- **Personal identifiers** (``PERSONAL_KINDS``): a US Social Security number, an Indian Aadhaar number (written in
  fours with its Verhoeff check, or after the word Aadhaar), PAN and GSTIN (with its check character, or after the
  word GSTIN), an IBAN (with its mod-97 check), an IFSC bank code, a SWIFT/BIC code after its label, a UPI payment
  handle on a known bank's handle and a labelled bank account number. And ``long-number``, any run of nine or more
  digits. These are what an assistant may be asked to remember, and their shapes are shared with phone numbers,
  order numbers and product codes, so they are masked only when asked for.

It cannot know every format, and it can't recognise a secret that looks like ordinary text, so it lowers the risk of
storing one; it does not remove it. Every pattern takes time linear in the text (``tests/test_security_dos.py``).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from typing import (
    AbstractSet,
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Match,
    NamedTuple,
    Optional,
    Pattern,
    Tuple,
)

_TOKEN = r"[A-Za-z0-9_\-]"

Span = Tuple[int, int]
# Which part of a match is the value to replace (a span in the text matched), or None when it is not one after all.
_Find = Callable[[Match[str]], Optional[Span]]


@dataclass(frozen=True)
class Finding:
    """One sensitive value found in a text: its kind and where it was, never the value itself.

    ``start`` and ``end`` are character positions in the text as it was given, so ``text[start:end]`` is the value
    on the caller's own copy. A finding holds no part of the value and can be logged.
    """

    kind: str
    start: int
    end: int

    def to_dict(self) -> Dict[str, Any]:
        """The finding as JSON-ready data."""
        return {"kind": self.kind, "start": self.start, "end": self.end}


def _mark(kind: str) -> str:
    return f"[REDACTED:{kind}]"


def _whole(found: Match[str]) -> Optional[Span]:
    return found.span()


def _group(number: int) -> _Find:
    """The value is one group of the match: its label (before) and what follows stay."""

    def find(found: Match[str]) -> Optional[Span]:
        return found.span(number)

    return find


def _openai_key(found: Match[str]) -> Optional[Span]:
    # The characters after "sk-" must include a digit. The pattern takes the whole run of key characters and this
    # checks it, instead of a lookahead that read the run again from every "sk-" inside it (quadratic in a run such as
    # "sk-sk-sk-...").
    return found.span() if re.search(r"[0-9]", found.group(0)[3:]) else None


def _jwt(found: Match[str]) -> Optional[Span]:
    # A header is a token only with a payload and a signature after it (group 1). The pattern takes the header's whole
    # run without them too, so the run is read once, not again from every "eyJ" inside it.
    return found.span() if found.group(1) else None


def _assignment(found: Match[str]) -> Optional[Span]:
    value = found.group(2)
    # A value that looks like a key: letters and digits mixed, not a word, a call or a placeholder.
    if not (re.search(r"\d", value) and re.search(r"[A-Za-z]", value)) or value.startswith(
        "[REDACTED"
    ):
        return None
    return found.span(2)


# --------------------------------------------------------------------------- passwords and PINs

# What follows "password is" or "password:" when it is not the password: a word that describes it ("the password
# is wrong", "password: required"), a type or a literal in code ("password: str", "password = None").
_NOT_A_PASSWORD = frozenset(
    """a an the this that these those it its my your his her our their same different another other new old
    current previous default empty blank none null nil undefined true false yes no not never still also just only
    now too very so quite really already always again here there below above attached enclosed included shown
    hidden visible stored saved kept set reset changed updated expired expiring rotated required optional mandatory
    needed missing wrong right correct incorrect invalid valid weak strong secure insecure safe unsafe long short
    simple complex easy hard random generated temporary unique sensitive case-sensitive protected encrypted hashed
    salted masked redacted unknown known forgotten lost fine ok okay good bad great working broken disabled enabled
    on off in at for to of from with without by as via and or but if when what which who where why how is are was
    were be been being has have had do does did will would should could can may might must shall don't doesn't
    isn't wasn't won't can't i i'm it's that's same-as something anything nothing everything like str string int
    integer bytes bool boolean text varchar char secretstr securestring any field input value type length
    characters chars letters digits numbers symbols password passwords passwd passphrase passcode pwd pin secret
    see ask check use tbd todo n/a na unchanged both each either neither please public private common gone back
    up down out over under about around between important secretbytes given taken stolen chosen written sent
    found seen made done left put held told read""".split()
)
# A reference to a password, not the password: a variable, a template or format placeholder, a bind parameter.
_PASSWORD_REFERENCE = re.compile(
    r"\$\{.*\}|\$\(.*|\$[A-Za-z_][A-Za-z0-9_]*|%[A-Za-z_][A-Za-z0-9_]*%|%(?:\([A-Za-z_]\w*\))?[sdr]"
    r"|\{\{.*\}\}|\{[^{}]*\}|<[^<>]+>|[:@?][A-Za-z_][A-Za-z0-9_]*|\?"
)
_IDENTIFIER = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+"  # self.password, settings.DB_PASSWORD
    r"|[A-Za-z]+(?:_[A-Za-z]+)+"  # DB_PASSWORD, your_password
    r"|[A-Za-z][a-z]*(?:[A-Z][a-z]+)+"  # passwordInput, ChallengePassword (checked for "pass" below)
)
_TRAILING = ".,;:)]}>\"'"
# A word, or words joined by hyphens: it may be the password ("sunshine", "kite-ember") or a word about it
# ("leaked", "user-defined"), so it needs more than its place after the label.
_PLAIN_WORD = re.compile(r"[A-Za-z][a-z]*(?:-[a-z]+)*")
# Endings of words that describe: "leaked", "expiring", "guessable", "obviously".
_DESCRIBING = ("ed", "ing", "able", "ible", "ful", "less", "ous", "ive", "ly")
# After a plain word that is the password: the end of the sentence or line, or the start of another clause.
_SENTENCE_GOES_ON = re.compile(
    r"[ \t]*(?:\Z|[.,;!?)\n\r]|(?:and|if|but|so|when|btw)\b)", re.IGNORECASE
)
# A version, as a package named "password" has in a list of dependencies: "^4.0.23", "1.2", ">=2.0.1".
_A_VERSION = re.compile(r"[\^~<>=]{0,2}v?[0-9]+(?:\.[0-9x*]+){1,3}(?:[-+][0-9A-Za-z.]+)?")
# "password is 12 characters", "passcode: 6 digits": a length, not the value.
_A_LENGTH = re.compile(r"[0-9]+(?:[-+][0-9]*)?")
_UNIT_FOLLOWS = re.compile(
    r"[ \t]+(?:or[ \t]+more[ \t]+)?(?:characters?|chars?|digits?|letters?|numbers?|symbols?|bits?|bytes?|words?"
    r"|days?|weeks?|months?|years?|hours?|minutes?|times|long)\b",
    re.IGNORECASE,
)


def _plain_word_is_the_password(found: Match[str], value: str, end: int) -> bool:
    """Whether a plain word after a password label is the password, as far as its place in the sentence tells."""
    last = value.rsplit("-", 1)[-1].lower()
    if len(value) < 4 or last in _NOT_A_PASSWORD or last.endswith(_DESCRIBING):
        return False
    text = found.string
    if found.group("sep") in ("=", "=>"):
        # "password = args" is code naming a variable. A literal is quoted there, or sits in an environment line or a
        # command-line flag: "DB_PASSWORD=sunshine", "--password=sunshine".
        tight = text[found.end("label") : found.start("value")] == "="
        flag = text[max(0, found.start() - 1) : found.start()] == "-"
        return tight and (found.group("label").isupper() or flag)
    # "password: sunshine", "the password is sunshine." A word with more after it describes: "is case sensitive".
    return _SENTENCE_GOES_ON.match(text, end) is not None


def _password(found: Match[str]) -> Optional[Span]:
    """The value after a password label when it looks like a password: not a word that describes it, not code that
    refers to it."""
    raw, start = found.group("value"), found.start("value")
    quoted = raw[0] in "\"'`" and len(raw) >= 2 and raw[-1] == raw[0]
    if quoted:
        value, end = raw[1:-1], found.end("value")
    else:
        value = raw.rstrip(_TRAILING)
        end = start + len(value)
    if not value or not any(ch.isalnum() for ch in value) or value.startswith("[REDACTED"):
        return None
    if any(_PASSWORD_REFERENCE.fullmatch(form) for form in (value, raw, raw.rstrip(".,;:"))):
        return None
    lowered = value.lower()
    if lowered in _NOT_A_PASSWORD or _A_VERSION.fullmatch(value):
        return None
    # A name, not a value, quoted or not: "challengePassword", settings.DB_PASSWORD, your_password.
    named = "pass" in lowered or "pwd" in lowered or "secret" in lowered
    if _IDENTIFIER.fullmatch(value) and (named or (not quoted and ("." in value or "_" in value))):
        return None
    if not quoted:
        if value.isdigit() and len(value) < 4:
            return None
        if "(" in value or "[" in value:  # a call or a lookup: getpass(), os.environ["DB_PASSWORD"]
            return None
        if _A_LENGTH.fullmatch(value) and _UNIT_FOLLOWS.match(found.string, end):
            return None
        if _PLAIN_WORD.fullmatch(value) and not _plain_word_is_the_password(found, value, end):
            return None
    return start, end


# A label, optionally "for <what it opens>", then ":", "=", "=>" or "is", and the value on the same line. Spaces and
# the words between them are matched by different quantifiers, and every run of spaces by one at a time, so a long
# run can't be split two ways (quadratic backtracking).
_PASSWORD_RULE = re.compile(
    r"(?i)((?<![A-Za-z0-9])(?P<label>pass(?:word|wd|phrase|code)|pwd)\b[\"']?"
    r"(?:[ \t]+(?:for|to|of|on|at|in)(?:[ \t]+[^\s:=]{1,30}){1,5}?)?"
    r"(?:[ \t]*(?P<sep>=>|:(?!=)|=(?!=))[ \t]*"
    r"|[ \t]+(?:is|was)\b(?:[ \t]+(?:now|still))?(?:[ \t]+(?:set|changed|reset|updated)[ \t]+to\b)?"
    r"(?:[ \t]*:)?[ \t]+"
    r"|[ \t]+(?:changed|set|reset|updated)[ \t]+to[ \t]+))"
    r"(?P<value>\"[^\"\n]{1,200}\"|'[^'\n]{1,200}'|`[^`\n]{1,200}`|[^\s\"'`][^\s\"`]*)"
)


def _pin(found: Match[str]) -> Optional[Span]:
    # Without a qualifier ("ATM PIN", "UPI PIN"), only four digits: a six-digit "PIN" is often an Indian postal code.
    if found.group(2) is None and len(found.group(3)) != 4:
        return None
    return found.span(3)


_PIN_RULE = re.compile(
    r"(?i)((?<![A-Za-z0-9])(?:(atm|card|debit|credit|upi|sim|phone|bank|account|security|secret|login|app)[ \t]+)?"
    r"pin\b(?:[ \t]+(?:number|no\.?))?[\"']?"
    r"(?:[ \t]*[:=][ \t]*|[ \t]+(?:is|was)\b(?:[ \t]*:)?[ \t]+))"
    r"([0-9]{4,8})(?![\w-])"
)

# --------------------------------------------------------------------------- one-time codes

_OTP_LABEL = (
    r"(?:otp|one[- ]time[ \t]+(?:password|passcode|pin|code)"
    r"|(?:verification|security|login|sign[- ]?in|auth(?:entication|orization)?|2fa|mfa|two[- ]factor"
    r"|confirmation|access|sms|one[- ]time)[ \t]+code)"
)
# Before a bare "code is 482913", the words that make it a one-time code; "error code", "zip code" and "PIN code"
# are not.
_CODE_BEFORE = frozenset("the your my this that a new sms secret".split())
_WORD_BEFORE = re.compile(r"([A-Za-z]+)[^A-Za-z\n]*\Z")


def _otp(found: Match[str]) -> Optional[Span]:
    if (
        found.group("code") is not None
    ):  # a bare "code": "is" or ":", six digits, after "the", "your", ...
        digits = re.sub(r"[^0-9]", "", found.group("value"))
        before = _WORD_BEFORE.search(found.string, max(0, found.start() - 24), found.start())
        if (
            (found.group("said") or found.group("is")) is None
            or len(digits) != 6
            or (before is not None and before.group(1).lower() not in _CODE_BEFORE)
        ):
            return None
    return found.span("value")


_OTP_RULE = re.compile(
    r"(?i)((?<![A-Za-z0-9])(?:" + _OTP_LABEL + r"|(?P<code>code))s?\b"
    r"(?:[ \t]+(?:for|to)(?:[ \t]+[^\s:=]{1,30}){1,4}?)?"
    r"(?:[ \t]*(?P<said>[:=])[ \t]*|[ \t]+(?P<is>is|was)\b(?:[ \t]*:)?[ \t]+|[ \t]+))"
    r"(?P<value>[0-9]{3}[ -][0-9]{3}|[0-9]{4,8})(?![\w-])"
)
# "482913 is your OTP", as a text message puts it.
_OTP_FIRST_RULE = re.compile(
    r"(?i)(?<![\w.+-])([0-9]{4,8})([ \t]+is[ \t]+(?:your|the)[ \t]+(?:" + _OTP_LABEL + r"|code)\b)"
)

# --------------------------------------------------------------------------- card numbers


def _named_before(found: Match[str], names: Pattern[str]) -> bool:
    """Whether one of ``names`` is on the same line within the 48 characters before the match: "my Aadhaar again,
    8473 ..."."""
    lead = found.string[max(0, found.start() - 48) : found.start()]
    return names.search(lead.rsplit("\n", 1)[-1]) is not None


_CARD_NAME = re.compile(
    r"(?i)(?<![A-Za-z])(?:cards?|visa|mastercard|maestro|amex|rupay|unionpay|debit|credit)(?![A-Za-z])"
)


def _luhn(digits: str) -> bool:
    total = 0
    for position, char in enumerate(reversed(digits)):
        number = ord(char) - 48
        if position % 2:
            number = number * 2 - 9 if number > 4 else number * 2
        total += number
    return total % 10 == 0


def _card_issuer(digits: str) -> bool:
    """Whether ``digits`` starts and is as long as a payment card's number: Visa, Mastercard, American Express,
    Diners, Discover, JCB, UnionPay, RuPay, Maestro."""
    size, first, two, four = len(digits), digits[0], int(digits[:2]), int(digits[:4])
    if first == "4":
        return size in (13, 16, 19)
    if 2221 <= four <= 2720 or 51 <= two <= 55:
        return size == 16
    if two in (34, 37):
        return size == 15
    if two in (30, 36, 38, 39):
        return 14 <= size <= 19
    if first in "56" or two == 35:
        return 16 <= size <= 19
    return two in (81, 82) and size == 16


def _is_card(digits: str) -> bool:
    return 13 <= len(digits) <= 19 and _card_issuer(digits) and _luhn(digits)


def _card(found: Match[str]) -> Optional[Span]:
    digits = re.sub(r"[^0-9]", "", found.group(0))
    # Fourteen to sixteen digits is what nearly every card has. A number of thirteen, or seventeen to nineteen, is
    # far more often an id or a random seed that happens to pass the check, so it needs a word that says card.
    if _is_card(digits) and (14 <= len(digits) <= 16 or _named_before(found, _CARD_NAME)):
        return found.span()
    # Four groups of four and a shorter one after them: sixteen digits and a security code, "4111 ... 1111 123".
    if found.group("tail") and _is_card(re.sub(r"[^0-9]", "", found.group("fours"))):
        return found.span("fours")
    return None


# Not one stretch of a longer row of digit groups (a table of numbers): no group before it, no group of four after.
_CARD_RULE = re.compile(
    r"(?<![\w.+-])(?<![0-9][ -])"
    r"(?:(?P<fours>[0-9]{4}([ -])[0-9]{4}\2[0-9]{4}\2[0-9]{4})(?P<tail>\2[0-9]{1,3})?"  # in fours
    r"|[0-9]{4}([ -])[0-9]{6}\4[0-9]{4,5}"  # 4-6-5 (American Express) and 4-6-4 (Diners)
    r"|[0-9]{13,19})(?![\w-]|[.,][0-9]|[ -][0-9]{4})"
)

# --------------------------------------------------------------------------- personal identifiers (opt-in)

_VERHOEFF_D = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 2, 3, 4, 0, 6, 7, 8, 9, 5),
    (2, 3, 4, 0, 1, 7, 8, 9, 5, 6),
    (3, 4, 0, 1, 2, 8, 9, 5, 6, 7),
    (4, 0, 1, 2, 3, 9, 5, 6, 7, 8),
    (5, 9, 8, 7, 6, 0, 4, 3, 2, 1),
    (6, 5, 9, 8, 7, 1, 0, 4, 3, 2),
    (7, 6, 5, 9, 8, 2, 1, 0, 4, 3),
    (8, 7, 6, 5, 9, 3, 2, 1, 0, 4),
    (9, 8, 7, 6, 5, 4, 3, 2, 1, 0),
)
_VERHOEFF_P = (
    (0, 1, 2, 3, 4, 5, 6, 7, 8, 9),
    (1, 5, 7, 6, 2, 8, 3, 0, 9, 4),
    (5, 8, 0, 3, 7, 9, 6, 1, 4, 2),
    (8, 9, 1, 6, 0, 4, 3, 5, 2, 7),
    (9, 4, 5, 3, 1, 2, 6, 8, 7, 0),
    (4, 2, 8, 6, 5, 7, 3, 9, 0, 1),
    (2, 7, 9, 3, 8, 0, 6, 4, 1, 5),
    (7, 0, 4, 6, 9, 1, 3, 2, 5, 8),
)


def _verhoeff(digits: str) -> bool:
    check = 0
    for position, char in enumerate(reversed(digits)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[position % 8][ord(char) - 48]]
    return check == 0


_AADHAAR_NAME = re.compile(r"(?i)(?<![A-Za-z])(?:aadha?ar|uidai)(?![A-Za-z])")


def _aadhaar(found: Match[str]) -> Optional[Span]:
    # The word before it: a mistyped or made-up number after "Aadhaar" is still one the writer meant. Without the
    # word, the number's own check digit, and only written in fours as the card prints it: one in ten of all
    # twelve-digit numbers passes the check, and an unbroken one is more often an id or a count.
    if _named_before(found, _AADHAAR_NAME):
        return found.span()
    if found.group(1) and _verhoeff(re.sub(r"[^0-9]", "", found.group(0))):
        return found.span()
    return None


_BASE36 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_GSTIN_NAME = re.compile(r"(?i)(?<![A-Za-z])(?:gstin|gst)(?![A-Za-z])")


def _gstin_check(body: str) -> str:
    """The check character of a GSTIN's first fourteen characters."""
    total = 0
    for position, char in enumerate(body):
        product = _BASE36.index(char) * (2 if position % 2 else 1)
        total += product // 36 + product % 36
    return _BASE36[(36 - total % 36) % 36]


def _gstin(found: Match[str]) -> Optional[Span]:
    value = found.group(0)
    if _gstin_check(value[:14]) == value[14] or _named_before(found, _GSTIN_NAME):
        return found.span()
    return None


def _ssn(found: Match[str]) -> Optional[Span]:
    area, group, serial = found.group(1), found.group(3), found.group(4)
    if area in ("000", "666") or area[0] == "9" or group == "00" or serial == "0000":
        return None
    return found.span()


def _iban(found: Match[str]) -> Optional[Span]:
    compact = found.group(0).replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return None
    moved = compact[4:] + compact[:4]
    if int("".join(str(int(char, 36)) for char in moved)) % 97 != 1:
        return None
    return found.span()


# ISO 3166-1 country codes (and XK, which banks use for Kosovo): the fifth and sixth characters of a BIC.
_COUNTRIES = frozenset(
    """AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY
    BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM
    FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT
    JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN
    MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT
    PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL
    TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS XK YE YT ZA ZM ZW""".split()
)


def _bic(found: Match[str]) -> Optional[Span]:
    return found.span(2) if found.group(2)[4:6] in _COUNTRIES else None


def _bank_account(found: Match[str]) -> Optional[Span]:
    digits = re.sub(r"[^0-9]", "", found.group(2))
    return found.span(2) if 9 <= len(digits) <= 18 else None


# The UPI handles of India's large banks and payment apps. A handle on any other name (``user@host``) is far more
# often a login or a mention, so only these count.
_UPI_HANDLES = (
    "ybl ibl axl okaxis okhdfcbank okicici oksbi paytm ptyes ptaxis pthdfc ptsbi apl yapl rapl upi axisbank "
    "hdfcbank icici sbi kotak kmbl idfcbank indus federal yesbank yesbankltd freecharge jio airtel abfspay "
    "waicici wahdfcbank waaxis wasbi fam slc superyes naviaxis aubank pnb barodampay unionbank cnrb boi citi "
    "hsbc sc dbs rbl idbi uco mahb cbin timecosmos postbank axisb ikwik"
).split()


class _Rule(NamedTuple):
    kind: str
    pattern: Pattern[str]
    find: _Find


# In order: a block first (it may contain anything), then fixed prefixes, then the shapes that need context. The
# rules up to "secret" are the ones ``llmslim import`` started with; they run first and in the same order, so what
# they masked before the screen is masked the same way now. Every newer rule comes after them.
_RULES: List[_Rule] = [
    _Rule(
        "private-key",
        re.compile(
            r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----.*?"
            r"(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----|\Z)",
            re.DOTALL,
        ),
        _whole,
    ),
    _Rule("anthropic-key", re.compile(rf"\bsk-ant-{_TOKEN}{{20,}}"), _whole),
    _Rule("openai-key", re.compile(rf"\bsk-{_TOKEN}{{20,}}"), _openai_key),
    _Rule("stripe-key", re.compile(r"\b[rs]k_(?:live|test)_[0-9A-Za-z]{16,}"), _whole),
    _Rule(
        "aws-access-key",
        re.compile(r"\b(?:AKIA|ASIA|ABIA|ACCA|AGPA|AIDA|AROA|AIPA|ANPA|ANVA|APKA)[0-9A-Z]{16}\b"),
        _whole,
    ),
    _Rule(
        "aws-secret-key",
        re.compile(
            r"""(?i)(aws_?secret(?:_?access)?_?key["']?\s*[:=]\s*["']?)([A-Za-z0-9/+=]{40})(?![A-Za-z0-9/+=])"""
        ),
        _group(2),
    ),
    _Rule(
        "github-token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})"),
        _whole,
    ),
    _Rule("slack-token", re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}"), _whole),
    _Rule("google-api-key", re.compile(rf"\bAIza{_TOKEN}{{35}}"), _whole),
    _Rule(
        "jwt",
        re.compile(rf"\beyJ{_TOKEN}{{10,}}(\.eyJ{_TOKEN}{{10,}}\.{_TOKEN}{{10,}})?"),
        _jwt,
    ),
    _Rule(
        "bearer-token",
        re.compile(r"(?i)(\bbearer\s+)([A-Za-z0-9\-._~+/]{16,}=*)"),
        _group(2),
    ),
    _Rule(
        "basic-auth",
        re.compile(r"(?i)(\bauthorization\s*:\s*basic\s+)([A-Za-z0-9+/]{8,}=*)"),
        _group(2),
    ),
    _Rule(
        # A scheme is short ("postgresql+psycopg"). Capping it at 256 characters keeps a long run of scheme characters
        # with no "://" after it ("a.a.a...") from being read to its end again from every word boundary inside it.
        "url-password",
        re.compile(r"(\b[A-Za-z][A-Za-z0-9+.\-]{0,255}://[^\s:/@]+:)([^\s/@]{3,})(@)"),
        _group(2),
    ),
    _Rule(
        "secret",
        re.compile(
            r"""(?i)(\b(?:api[_-]?key|apikey|secret(?:[_-]?key)?|client[_-]?secret|access[_-]?token|auth[_-]?token|"""
            r"""token|password|passwd|pwd)["']?\s*[:=]\s*["']?)([^\s"'`,;]{12,})"""
        ),
        _assignment,
    ),
    # New in 1.0: a one-time code first (its labels include "one-time password"), then a PIN, a password, a card.
    _Rule("otp", _OTP_RULE, _otp),
    _Rule("otp", _OTP_FIRST_RULE, _group(1)),
    _Rule("pin", _PIN_RULE, _pin),
    _Rule("password", _PASSWORD_RULE, _password),
    _Rule("card", _CARD_RULE, _card),
]

_PERSONAL_RULES: List[_Rule] = [
    _Rule(
        "us-ssn",
        re.compile(r"(?<![\w.+-])([0-9]{3})([ -])([0-9]{2})\2([0-9]{4})(?![\w-]|[.,][0-9])"),
        _ssn,
    ),
    _Rule(
        "in-aadhaar",
        re.compile(
            r"(?<![\w.+-])(?<![0-9][ -])[2-9][0-9]{3}([ -]?)[0-9]{4}\1[0-9]{4}"
            r"(?![\w-]|[.,][0-9]|[ -][0-9]{4})"
        ),
        _aadhaar,
    ),
    _Rule(
        # Two digits of state code, the holder's PAN, an entity number, "Z" and a check character.
        "in-gstin",
        re.compile(
            r"(?<![A-Za-z0-9])[0-9]{2}[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z](?![A-Za-z0-9])"
        ),
        _gstin,
    ),
    _Rule(
        # Five letters (the fourth says what kind of holder), four digits, a letter.
        "in-pan",
        re.compile(r"(?<![A-Za-z0-9])[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z](?![A-Za-z0-9])"),
        _whole,
    ),
    _Rule(
        "iban",
        re.compile(
            r"(?<![A-Za-z0-9])[A-Z]{2}[0-9]{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Za-z0-9])"
        ),
        _iban,
    ),
    _Rule(
        "in-ifsc",
        re.compile(r"(?<![A-Za-z0-9-])[A-Z]{4}0[A-Z0-9]{6}(?![A-Za-z0-9-])"),
        _whole,
    ),
    _Rule(
        # Eight or eleven capitals are also an ordinary word in a heading ("SWIFT MESSAGES"), so the label must say
        # more than its name: "SWIFT: ...", "BIC is ...", "SWIFT code ...". And the country inside must be one.
        "swift-bic",
        re.compile(
            r"((?<![A-Za-z0-9])(?i:swift|bic)\b(?i:[ \t]*/[ \t]*(?:swift|bic)\b)?"
            r"(?:(?i:[ \t]+(?:code|number|no\.?|id))"
            r"(?:[ \t]*[:=#-][ \t]*|[ \t]+(?i:is|was)\b(?:[ \t]*:)?[ \t]+|[ \t]+)"
            r"|[ \t]*[:=#-][ \t]*|[ \t]+(?i:is|was)\b(?:[ \t]*:)?[ \t]+))"
            r"([A-Z]{6}[A-Z0-9]{2}(?:[A-Z0-9]{3})?)(?![A-Za-z0-9])"
        ),
        _bic,
    ),
    _Rule(
        "upi-id",
        re.compile(
            r"(?i)(?<![\w.+-])[A-Za-z0-9][A-Za-z0-9._-]{1,62}@(?:"
            + "|".join(_UPI_HANDLES)
            + r")(?![\w-]|\.[A-Za-z0-9])"
        ),
        _whole,
    ),
    _Rule(
        "bank-account",
        re.compile(
            r"(?i)((?<![A-Za-z0-9])(?:bank[ \t]+)?(?:account|acct|a/c)\b(?:[ \t]*(?:number|num|no\.?|#))?[\"']?"
            r"(?:[ \t]*[:=#][ \t]*|[ \t]+(?:is|was)\b(?:[ \t]*:)?[ \t]+|[ \t]+))"
            r"([0-9](?:[0-9 -]{0,24}[0-9])?)(?![\w-])"
        ),
        _bank_account,
    ),
    _Rule(
        "long-number",
        re.compile(r"(?<![\w.,+/-])[0-9]{9,}(?![\w]|[.,/-][0-9])"),
        _whole,
    ),
]

#: Every kind the pass knows, in the order its rules run.
KINDS: Tuple[str, ...] = tuple(dict.fromkeys(rule.kind for rule in _RULES + _PERSONAL_RULES))
#: Credentials and card numbers: masked by default.
DEFAULT_KINDS: FrozenSet[str] = frozenset(rule.kind for rule in _RULES)
#: Personal identifiers: masked only when asked for. ``long-number`` is in neither set.
PERSONAL_KINDS: FrozenSet[str] = frozenset(
    rule.kind for rule in _PERSONAL_RULES if rule.kind != "long-number"
)


class _Mark(NamedTuple):
    """A value already replaced: where its ``[REDACTED:<kind>]`` starts in the text being worked on, and the span it
    stands for in the text as given."""

    at: int
    kind: str
    start: int
    end: int

    @property
    def stop(self) -> int:
        return self.at + len(_mark(self.kind))


def _apply(rule: _Rule, text: str, marks: List[_Mark]) -> Tuple[str, List[_Mark]]:
    """One rule over ``text``, in which ``marks`` are already in place. Returns the new text and its marks.

    The rules run one after another, each on the text the ones before it left, as they always have. Positions in the
    text as given are kept alongside: ``drift`` is how far the text being worked on has moved from it so far.
    """
    pieces: List[str] = []
    out: List[_Mark] = []
    copied = 0  # how far into ``text`` the pieces reach
    length = 0  # the length of the pieces
    index = 0  # the next earlier mark to carry over
    drift = 0  # position in the text as given, minus position in ``text``, after the marks before ``index``
    label = _mark(rule.kind)
    for found in rule.pattern.finditer(text):
        span = rule.find(found)
        if span is None or span[0] >= span[1] or span[0] < copied:
            continue
        start, end = span
        while index < len(marks) and marks[index].stop <= start:
            mark = marks[index]
            out.append(mark._replace(at=mark.at + length - copied))
            drift += (mark.end - mark.start) - (mark.stop - mark.at)
            index += 1
        # A value that holds an earlier mark (a key that is the password in a URL) replaces it and stands for both.
        if index < len(marks) and marks[index].at < start:
            start, origin = marks[index].at, marks[index].start
        else:
            origin = start + drift
        while index < len(marks) and marks[index].at < end:
            mark = marks[index]
            drift += (mark.end - mark.start) - (mark.stop - mark.at)
            end = max(end, mark.stop)
            index += 1
        pieces.append(text[copied:start])
        pieces.append(label)
        length += start - copied
        out.append(_Mark(length, rule.kind, origin, end + drift))
        length += len(label)
        copied = end
    if not pieces:
        return text, marks
    out.extend(mark._replace(at=mark.at + length - copied) for mark in marks[index:])
    pieces.append(text[copied:])
    return "".join(pieces), out


def scan(text: str, kinds: Optional[AbstractSet[str]] = None) -> Tuple[str, Tuple[Finding, ...]]:
    """``text`` with the values of ``kinds`` (by default, credentials and card numbers) replaced by
    ``[REDACTED:<kind>]``, and a :class:`Finding` for each, in the order they stood in the text."""
    wanted = DEFAULT_KINDS if kinds is None else kinds
    marks: List[_Mark] = []
    for rule in _RULES + _PERSONAL_RULES:
        if rule.kind in wanted:
            text, marks = _apply(rule, text, marks)
    return text, tuple(Finding(mark.kind, mark.start, mark.end) for mark in marks)


def redact(text: str, kinds: Optional[AbstractSet[str]] = None) -> Tuple[str, Counter]:
    """``text`` with the values of ``kinds`` replaced, as :func:`scan` does, and how many of each kind."""
    text, findings = scan(text, kinds)
    return text, Counter(finding.kind for finding in findings)
