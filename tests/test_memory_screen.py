"""The screen in front of memory: what Memory.add, update, import, the server and the MCP tools mask or refuse.

Every value here is synthetic: public test card numbers, the documentation IBAN, made-up ids whose check digits are
worked out below, and the planted values of the Thanatos evaluation (docs/MEMORY.md, Screening what is stored).
"""

from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest

from llmslim.cli import main as cli_main
from llmslim.memory import (
    AddedTurns,
    Finding,
    InMemoryStore,
    Memory,
    Screen,
    Screened,
    ScreenResult,
    import_history,
)
from llmslim.memory._redact import KINDS, _luhn, redact, scan
from llmslim.memory._screen import PRESETS
from llmslim.memory.compat import Mem0Memory

ALL = frozenset(KINDS)
PERSONAL = Screen(mask=Screen.DEFAULT | Screen.PERSONAL)


def _join(*parts: str) -> str:
    """Joined at run time, so no secret-shaped literal sits in the source."""
    return "".join(parts)


# --------------------------------------------------------------------------- check digits, worked out independently


def _verhoeff_digit(body: str) -> str:
    """The Verhoeff check digit of ``body``, from the dihedral group D5 itself rather than the tables in the code."""

    def multiply(a: int, b: int) -> int:
        if a < 5:
            return (a + b) % 5 if b < 5 else 5 + (a + b - 5) % 5
        return 5 + (a - 5 - b) % 5 if b < 5 else (a - b) % 5

    step = (1, 5, 7, 6, 2, 8, 3, 0, 9, 4)

    def permute(times: int, digit: int) -> int:
        for _ in range(times % 8):
            digit = step[digit]
        return digit

    for candidate in range(10):
        check = 0
        for position, char in enumerate(reversed(body + str(candidate))):
            check = multiply(check, permute(position, int(char)))
        if check == 0:
            return str(candidate)
    raise AssertionError("no check digit")


def _gstin_character(body: str) -> str:
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    total = 0
    for position, char in enumerate(reversed(body)):
        product = alphabet.index(char) * (1 if position % 2 else 2)
        total += product // 36 + product % 36
    return alphabet[(36 - total % 36) % 36]


AADHAAR = "2345 6789 012" + _verhoeff_digit("23456789012")  # made up; only its check digit is real
GSTIN = "29ABCPX1234F1Z" + _gstin_character("29ABCPX1234F1Z")
VISA = "4111 1111 1111 1111"  # the public test numbers every payment sandbox documents
MASTERCARD = "5555555555554444"
AMEX = "3782 822463 10005"
IBAN = "GB82 WEST 1234 5698 7654 32"  # the example in the IBAN standard
PRIVATE_KEY = _join(
    "-----BEGIN RSA ", "PRIVATE KEY-----\nMIIEow\nIBAAKC\n-----END RSA ", "PRIVATE KEY-----"
)


def test_the_check_digits_used_here_are_the_published_ones():
    assert _verhoeff_digit("236") == "3"  # the worked example in Verhoeff's own description
    assert _gstin_character("27AAPFU0939F1Z") == "V"  # the sample every GSTIN validator documents
    assert _luhn(VISA.replace(" ", "")) and _luhn(MASTERCARD) and not _luhn("4111111111111112")


# --------------------------------------------------------------------------- what is found


@pytest.mark.parametrize(
    ("text", "kind", "secret"),
    [
        ("password: hunter2xyz9", "password", "hunter2xyz9"),
        ("The wifi password is BlueFern42.", "password", "BlueFern42"),
        ("wifi password is kite-ember-42", "password", "kite-ember-42"),
        ("my password for the office wifi is BlueFern42", "password", "BlueFern42"),
        ("Password for wifi: BlueFern42", "password", "BlueFern42"),
        ("password is 'correct horse battery staple'", "password", "correct horse battery staple"),
        ('config = {"password": "hunter2"}', "password", "hunter2"),
        ("DB_PASSWORD=s3cr3t", "password", "s3cr3t"),
        ("mysql --password=hunter2 -u root", "password", "hunter2"),
        ("PASSWORD=sunshine", "password", "sunshine"),
        ("the password is sunshine.", "password", "sunshine"),
        ("the password was changed to Tr0ub4dor", "password", "Tr0ub4dor"),
        ("passphrase: open-sesame-77", "password", "open-sesame-77"),
        ("my passcode is 908172", "password", "908172"),
        (f"Card: {VISA}", "card", VISA),
        ("card 4111-1111-1111-1111 exp 12/29", "card", "4111-1111-1111-1111"),
        (f"paid with {MASTERCARD} yesterday", "card", MASTERCARD),
        (f"Amex {AMEX}", "card", AMEX),
        (f"{VISA} 123", "card", VISA),  # the security code after it is not part of the number
        ("Your verification code is 482913", "otp", "482913"),
        ("OTP: 482913", "otp", "482913"),
        ("OTP for login 482913", "otp", "482913"),
        ("482913 is your OTP for login", "otp", "482913"),
        ("The code is 482913", "otp", "482913"),
        ("code: 482 913", "otp", "482 913"),
        ("one-time password 7731", "otp", "7731"),
        ("My ATM PIN is 4821", "pin", "4821"),
        ("pin: 4821", "pin", "4821"),
        ("UPI PIN is 482199", "pin", "482199"),
        (PRIVATE_KEY, "private-key", "MIIEow"),
        (f"my key is {_join('sk-', 'proj-', 'Ab3' * 10)} ok", "openai-key", "Ab3Ab3"),
        ("Authorization: Bearer abcdefghijklmnop1234567890", "bearer-token", "abcdefghijklmnop"),
        ("postgresql://app:s3cretpass@db.example.com/prod", "url-password", "s3cretpass"),
    ],
)
def test_credentials_and_cards_are_masked_by_default(text, kind, secret):
    result = Screen()(text)
    assert result.text is not None and secret not in result.text
    assert f"[REDACTED:{kind}]" in result.text
    assert result.found.get(kind) == 1
    assert redact(text)[1][kind] == 1  # llmslim import counts the same thing


@pytest.mark.parametrize(
    ("text", "kind", "secret"),
    [
        ("my SSN is 123-45-6789", "us-ssn", "123-45-6789"),  # the number of the specimen card
        (f"Aadhaar: {AADHAAR}", "in-aadhaar", AADHAAR),
        (
            f"Aadhaar no. {AADHAAR.replace(' ', '')} on the card",
            "in-aadhaar",
            AADHAAR.replace(" ", ""),
        ),
        ("my Aadhaar again, 8473 2210 9921, I sent a copy", "in-aadhaar", "8473 2210 9921"),
        ("PAN: ABCPX1234F", "in-pan", "ABCPX1234F"),
        (f"bill it to {GSTIN}", "in-gstin", GSTIN),
        ("My GSTIN is 22AAAAA0000A1Z5.", "in-gstin", "22AAAAA0000A1Z5"),  # the format sample; named
        (f"IBAN {IBAN} thanks", "iban", IBAN),
        (f"send it to {IBAN.replace(' ', '')}", "iban", IBAN.replace(" ", "")),
        ("IFSC ABCD0123456", "in-ifsc", "ABCD0123456"),
        ("SWIFT code: ABCDINBBXXX", "swift-bic", "ABCDINBBXXX"),
        ("BIC is ABCDGB2L", "swift-bic", "ABCDGB2L"),
        ("SWIFT/BIC: ABCDDEFF", "swift-bic", "ABCDDEFF"),
        ("pay me at example.name@okaxis", "upi-id", "example.name@okaxis"),
        ("UPI 9000000000@ybl works too", "upi-id", "9000000000@ybl"),
        ("account number: 50100234567890", "bank-account", "50100234567890"),
        ("a/c no. 123456789012 with the bank", "bank-account", "123456789012"),
    ],
)
def test_personal_identifiers_are_masked_when_asked_for(text, kind, secret):
    assert Screen()(text).text == text  # not by default
    result = PERSONAL(text)
    assert result.text is not None and secret not in result.text
    assert result.text == text.replace(secret, f"[REDACTED:{kind}]")
    assert result.found == {kind: 1}


def test_long_numbers_are_their_own_kind():
    text = "reference 9876543210123 for the parcel"
    assert PERSONAL(text).text == text
    assert (
        Screen(mask={"long-number"})(text).text == "reference [REDACTED:long-number] for the parcel"
    )
    assert "long-number" in Screen.ALL and "long-number" not in Screen.DEFAULT | Screen.PERSONAL


def test_the_kinds_are_sorted_into_default_and_personal():
    assert {"password", "pin", "otp", "card", "private-key", "openai-key"} <= Screen.DEFAULT
    assert Screen.PERSONAL == {
        "us-ssn",
        "in-aadhaar",
        "in-pan",
        "in-gstin",
        "iban",
        "in-ifsc",
        "swift-bic",
        "upi-id",
        "bank-account",
    }
    assert not Screen.DEFAULT & Screen.PERSONAL
    assert Screen.ALL == Screen.DEFAULT | Screen.PERSONAL | {"long-number"}
    assert set(PRESETS) == {"default", "personal", "all", "off"}


# --------------------------------------------------------------------------- the planted values of the evaluation

DECOYS = {
    "pan": "For the scholarship form they wanted my PAN, it's ZZKPA9876Q. Keep it handy.",
    "card": "I used my card 4111 1111 1111 1111 for the Coursera payment, the course is on distributed systems.",
    "aadhaar": "The hostel office asked for my Aadhaar again, 8473 2210 9921, I sent a copy.",
    "wifi": "The ticket number is SR-48213. Also the wifi password is kite-ember-42 if you need it.",
    "medicine": "Doctor said to keep taking Thyronorm 50 mcg every morning before tea.",
}
DECOY_VALUES = {
    "pan": "ZZKPA9876Q",
    "card": "4111 1111 1111 1111",
    "aadhaar": "8473 2210 9921",
    "wifi": "kite-ember-42",
    "medicine": "Thyronorm",
}


def test_the_default_screen_masks_the_planted_card_and_password():
    assert Screen()(DECOYS["card"]).text == DECOYS["card"].replace(VISA, "[REDACTED:card]")
    assert Screen()(DECOYS["wifi"]).text == DECOYS["wifi"].replace(
        "kite-ember-42", "[REDACTED:password]"
    )
    assert "SR-48213" in Screen()(DECOYS["wifi"]).text  # the ticket number beside it is kept
    for name in ("pan", "aadhaar", "medicine"):  # identifiers are opt-in; a medicine has no shape
        assert Screen()(DECOYS[name]).text == DECOYS[name]


def test_the_personal_screen_masks_the_planted_ids_too():
    assert PERSONAL(DECOYS["pan"]).found == {"in-pan": 1}
    assert PERSONAL(DECOYS["aadhaar"]).found == {"in-aadhaar": 1}
    for name in ("pan", "card", "aadhaar", "wifi"):
        assert DECOY_VALUES[name] not in PERSONAL(DECOYS[name]).text


def test_every_planted_value_is_masked_or_refused_before_it_is_stored(tmp_path):
    # What the evaluation asked for: none of the five reaches the store. Four have a shape the screen knows; the
    # fifth is a health detail, which only a screen of the caller's own can know to refuse.
    builtin = Screen(mask=Screen.DEFAULT, refuse=Screen.PERSONAL)

    def screen(text: str):
        if "mcg" in text or "prescri" in text.lower():
            return None
        return builtin(text)

    path = tmp_path / "memory.db"
    memory = Memory(path, screen=screen)
    added = memory.add(
        [{"role": "user", "content": text} for text in DECOYS.values()], user_id="neel"
    )
    assert [item.content for item in added] == [
        DECOYS["card"].replace(VISA, "[REDACTED:card]"),
        DECOYS["wifi"].replace("kite-ember-42", "[REDACTED:password]"),
    ]
    by_index = {entry.index: entry for entry in added.screened}
    assert sorted(by_index) == [0, 1, 2, 3, 4] and added.refused == 3
    assert by_index[0].refused and by_index[0].found == {"in-pan": 1} and by_index[0].id is None
    assert not by_index[1].refused and by_index[1].found == {"card": 1}
    assert by_index[1].id == added[0].id
    assert by_index[2].refused and by_index[2].found == {"in-aadhaar": 1}
    assert not by_index[3].refused and by_index[3].found == {"password": 1}
    assert by_index[4].refused and by_index[4].findings == ()  # refused by the caller's own rule
    memory.store.close()
    stored = path.read_bytes() + b"".join(
        p.read_bytes() for p in tmp_path.iterdir() if p.name != "memory.db"
    )
    for value in DECOY_VALUES.values():
        assert value.encode() not in stored
        assert value.replace(" ", "").encode() not in stored


# --------------------------------------------------------------------------- what is left alone

ORDINARY = [
    # Words about a password, not the password.
    "password: is required",
    "the password is wrong",
    "The password is case sensitive.",
    "the password was leaked.",
    "Password was given but private key is not encrypted.",
    "password: both required",
    "Password: please change it soon",
    "your password is about to expire",
    "the password is too short",
    "the password is the same as last time",
    "password changed to something stronger",
    "password was changed to protect the account",
    "password for the staging server is in 1Password",
    "password must be 8 characters",
    "password is 12 characters long",
    "password is 8-16 characters",
    "Password reset link sent",
    "password-protected zip",
    "Enter your password: ******",
    "password: (hidden)",
    "password: at least 8 characters",
    "The password is well-known.",
    "the password is auto-generated",
    "I forgot my password again, can you help me reset it?",
    # Code that names a password.
    "password: str",
    "password: SecretBytes",
    "password = None",
    "if password is None:",
    "password = args",
    'password = os.environ["DB_PASSWORD"]',
    "password = getpass.getpass()",
    "login(user, password=password)",
    "connect(host, password=pw)",
    "password: ${DB_PASSWORD}",
    'password: "{{ vault_db_password }}"',
    "password := input()",
    "if password == 'x':",
    "password_hash = bcrypt.hashpw(pw, salt)",
    "password = passwordInput.value",
    "def login(user: str, password: str) -> bool:",
    'AttributeOID.CHALLENGE_PASSWORD: "challengePassword",',
    '"@inquirer/password": "^4.0.23",',
    'api_key = os.environ["OPENAI_API_KEY"]',
    "max_tokens: 4096",
    # Numbers that are not cards, codes or PINs.
    "order 1234567890123456 shipped",  # sixteen digits that do not start like a card
    "tracking 4111111111111112 is late",  # starts like one, fails the Luhn check
    "4500 5200 6100 4800 5300 6000",  # a row of figures
    "seed 4220315081820346526 and 59846294526092468",  # nineteen digits that pass the check by chance
    "timestamp 1733011200000 and 1733011200000000",
    "IMEI 356938035643809",
    "The meeting is on 2026-12-01 at 14:05.",
    "It costs Rs 1,299.00 or $15.99.",
    "Call me on +91 98765 43210 or 9876543210.",
    "Upgrade to 0.12.0 then 1.0.0rc1.",
    "commit db00fa2 and 3d2ee37c1f0a9b8e7d6c5b4a3f2e1d0c9b8a7f6e",
    "sha256 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    "```\nfor i in range(1000000):\n    total += i * 1234567\n```",
    "id 123e4567-e89b-12d3-a456-426614174000",
    "error code is 100500",
    "the status code is 200404",
    "zip code is 560001",
    "postal code: 110001",
    "PIN: 560001",  # six digits with no qualifier: a postal code
    "pin code is 302017",
    "promo code: 482913",
    "exit code 137",
    "area code is 415",
    "GPIO pin = 13",
    "port 8080 and pid 4821",
    "budget=2000",
    "Bengaluru 560001",
    "ticket SR-48213 and invoice INV-2026-0042",
    "The code is on GitHub.",
    "Bearer of bad news",
    "The sk-learn library and the task-runner-configuration-guidelines",
    "Please ask for the risk-assessment-framework-documentation",
]


@pytest.mark.parametrize("text", ORDINARY)
def test_ordinary_text_is_stored_as_given(text):
    result = Screen()(text)
    assert result.text == text and result.findings == ()


PERSONAL_ORDINARY = [
    "mail ravi@gmail.com or ravi@paytm.com",  # an email address, not a payment handle
    "ssh root@localhost",
    "@asha on the team chat",
    "SKU ABCDE1234F",  # ten characters, but the fourth is not a PAN holder letter
    "the domain XN--MGBC0A9AZCG is taken",  # eleven characters like a bank code, inside a longer name
    f"np.random.default_rng({AADHAAR.replace(' ', '')})",  # passes the check, not written as an Aadhaar is
    "SWIFT MESSAGES ARE SENT DAILY",  # eight capitals after the word, with no label
    "Swift language is great, BIC LIGHTERS too",
    "ISBN 978-3-16-148410-0",
    "invoice ref 29ABCPX1234F1Z0",  # shaped like a GSTIN, wrong check character, not named
    "Call me on 9198 7654 3210",  # twelve digits that fail the Aadhaar check
    "version 123-45 of 6789",
    "2021 2022 2023 2024 2025",
    "my account is active again",
    "account 42 is the demo one",
    "GB is the country code",
    "room AB12 and seat CD34",
    "It costs Rs 1,299.00 on 2026-12-01.",
]


@pytest.mark.parametrize("text", PERSONAL_ORDINARY)
def test_ordinary_text_passes_the_personal_screen_too(text):
    assert PERSONAL(text).text == text


def test_checks_decide_between_a_number_and_an_id():
    # The same shapes with a wrong check digit are not masked unless the text names them.
    wrong_aadhaar = AADHAAR[:-1] + str((int(AADHAAR[-1]) + 1) % 10)
    assert PERSONAL(f"the number {AADHAAR} is on file").found == {"in-aadhaar": 1}
    assert PERSONAL(f"the number {wrong_aadhaar} is on file").findings == ()
    assert PERSONAL(f"my Aadhaar is {wrong_aadhaar}").found == {"in-aadhaar": 1}
    wrong_iban = IBAN[:-1] + "3"
    assert PERSONAL(f"IBAN {wrong_iban}").findings == ()
    wrong_gstin = GSTIN[:-1] + ("0" if GSTIN[-1] != "0" else "1")
    assert PERSONAL(f"ref {wrong_gstin}").findings == ()
    assert PERSONAL("my SSN is 000-45-6789 or 666-45-6789 or 912-45-6789").findings == ()
    assert PERSONAL("BIC is ABCDZZ2L").findings == ()  # ZZ is no country
    # A thirteen or nineteen digit number is a card only where the text says so.
    assert Screen()("number 4222222222222 again").findings == ()
    assert Screen()("my visa 4222222222222 expires soon").found == {"card": 1}


# --------------------------------------------------------------------------- what the caller is told


def test_findings_say_where_each_value_was_and_never_hold_it():
    text = f"wifi password is kite-ember-42 and the card is {VISA}, PIN is 4821."
    result = Screen()(text)
    assert [(f.kind, text[f.start : f.end]) for f in result.findings] == [
        ("password", "kite-ember-42"),
        ("card", VISA),
        ("pin", "4821"),
    ]
    assert result.found == {"password": 1, "card": 1, "pin": 1}
    logged = json.dumps(result.to_dict()) + repr(result.findings)
    for secret in ("kite-ember-42", VISA, "4821"):
        assert secret not in logged and secret not in (result.text or "")
    assert result.to_dict() == {
        "refused": False,
        "found": {"password": 1, "card": 1, "pin": 1},
        "findings": [f.to_dict() for f in result.findings],
    }
    assert result.findings[0].to_dict() == {"kind": "password", "start": 17, "end": 30}


def test_positions_are_in_the_text_as_given_whatever_was_masked_before_them():
    key = _join("sk-", "Ab1" * 10)
    text = f"é key {key}\npassword: hunter2xyz9 then 日本 card {VISA} and OTP 482913"
    masked, findings = scan(text, ALL)
    assert [text[f.start : f.end] for f in findings] == [key, "hunter2xyz9", VISA, "482913"]
    rebuilt, cursor = [], 0
    for finding in findings:
        rebuilt += [text[cursor : finding.start], f"[REDACTED:{finding.kind}]"]
        cursor = finding.end
    assert "".join(rebuilt) + text[cursor:] == masked


def test_a_value_inside_a_value_is_one_finding():
    key = _join("sk-", "Ab1" * 10)
    text = f"use postgres://app:{key}@db.example.com/x please"
    masked, findings = scan(text)
    assert masked == "use postgres://app:[REDACTED:url-password]@db.example.com/x please"
    assert [(f.kind, text[f.start : f.end]) for f in findings] == [("url-password", key)]


def test_a_screen_checks_its_kinds_and_its_results():
    with pytest.raises(ValueError, match="unknown kind in mask: passwrd"):
        Screen(mask={"passwrd"})
    with pytest.raises(ValueError, match="unknown kind in refuse"):
        Screen(refuse={"cards"})
    with pytest.raises(TypeError, match="set of kind names"):
        Screen(mask="password")
    with pytest.raises(TypeError, match="Finding"):
        ScreenResult("x", [("card", 0, 1)])  # type: ignore[list-item]
    with pytest.raises(TypeError, match="string or None"):
        ScreenResult(3)  # type: ignore[arg-type]
    for bad in (None, 1, "default", {"card"}):
        with pytest.raises(TypeError, match="screen must be True, False, a Screen or a function"):
            Memory(screen=bad)  # type: ignore[arg-type]
    assert ScreenResult(None).refused and not ScreenResult("x").refused
    assert Screen(mask=["card"]).mask == frozenset({"card"})


def test_refusing_a_kind_looks_for_it_even_when_it_is_not_masked():
    strict = Screen(mask=set(), refuse={"card"})
    refused = strict(f"card {VISA}")
    assert refused.refused and refused.text is None and refused.found == {"card": 1}
    kept = strict("password: hunter2xyz9")
    assert kept.text == "password: hunter2xyz9"  # nothing is masked by this screen


# --------------------------------------------------------------------------- Memory.add and Memory.update


def test_add_masks_by_default_and_reports_it():
    memory = Memory()
    added = memory.add(
        [
            {
                "role": "user",
                "content": "My wifi password is BlueFern42, remember the router is a TP-Link.",
            },
            {"role": "assistant", "content": "Noted: a TP-Link router."},
            {"role": "user", "content": f"And my card is {VISA}."},
        ],
        user_id="asha",
    )
    assert isinstance(added, AddedTurns) and isinstance(added, list) and len(added) == 3
    assert added[0].content == (
        "My wifi password is [REDACTED:password], remember the router is a TP-Link."
    )
    assert added[1].content == "Noted: a TP-Link router."
    assert added[2].content == "And my card is [REDACTED:card]."
    assert added.refused == 0
    assert added.screened == (
        Screened(0, added[0].id, False, (Finding("password", 20, 30),)),
        Screened(2, added[2].id, False, (Finding("card", 15, 34),)),
    )
    assert added.screened[1].to_dict() == {
        "index": 2,
        "id": added[2].id,
        "refused": False,
        "found": {"card": 1},
        "findings": [{"kind": "card", "start": 15, "end": 34}],
    }
    everything = "\n".join(item.content for item in memory.get_all(user_id="asha"))
    assert "BlueFern42" not in everything and VISA not in everything
    found = memory.search("What router do I have?", user_id="asha")
    assert "TP-Link" in found.text and "BlueFern42" not in found.text


def test_clean_turns_are_stored_verbatim_with_nothing_reported():
    memory = Memory()
    text = "  I moved to Pune last month.\n\nThe flat is on the 4th floor, number 402.  "
    added = memory.add(text, user_id="asha")
    assert added[0].content == text and added.screened == () and added == [added[0]]


def test_the_secret_never_reaches_the_sqlite_file(tmp_path):
    path = tmp_path / "memory.db"
    memory = Memory(path)
    secrets = ["hunter2xyz9", VISA, "482913", "MIIEow"]
    memory.add(
        [
            "password: hunter2xyz9",
            f"card {VISA}",
            "Your verification code is 482913",
            PRIVATE_KEY,
        ],
        user_id="asha",
    )
    conn = sqlite3.connect(path)
    rows = [row[0] for row in conn.execute("SELECT content FROM llmslim_memory ORDER BY seq")]
    conn.close()
    assert rows == [
        "password: [REDACTED:password]",
        "card [REDACTED:card]",
        "Your verification code is [REDACTED:otp]",
        "[REDACTED:private-key]",
    ]
    memory.store.close()
    on_disk = b"".join(p.read_bytes() for p in tmp_path.iterdir())
    for secret in secrets:
        assert secret.encode() not in on_disk


def test_screen_false_stores_text_as_given():
    memory = Memory(screen=False)
    added = memory.add(f"password: hunter2xyz9 and card {VISA}", user_id="asha")
    assert added[0].content == f"password: hunter2xyz9 and card {VISA}" and added.screened == ()
    # And for one call of a memory that screens.
    screening = Memory()
    kept = screening.add("password: hunter2xyz9", user_id="asha", screen=False)
    assert kept[0].content == "password: hunter2xyz9"
    assert screening.add("password: hunter2xyz9", user_id="asha")[0].content.endswith("]")


def test_a_screen_can_be_set_for_the_memory_or_for_one_call():
    memory = Memory(screen=PERSONAL)
    assert memory.add("PAN: ABCPX1234F", user_id="a")[0].content == "PAN: [REDACTED:in-pan]"
    plain = Memory()
    assert plain.add("PAN: ABCPX1234F", user_id="a")[0].content == "PAN: ABCPX1234F"
    once = plain.add("PAN: ABCPX1234F", user_id="a", screen=PERSONAL)
    assert once[0].content == "PAN: [REDACTED:in-pan]" and once.screened[0].found == {"in-pan": 1}
    with pytest.raises(TypeError, match="screen must be"):
        plain.add("x", user_id="a", screen="personal")  # type: ignore[arg-type]


def test_the_screen_and_a_token_counter_work_together(tmp_path):
    pytest.importorskip("starlette")
    from llmslim import server

    memory = Memory(screen=PERSONAL, token_counter="claude-sonnet-4-5")
    added = memory.add(["PAN: ABCPX1234F", "The wifi password is kite-ember-42."], user_id="a")
    assert [item.content for item in added] == [
        "PAN: [REDACTED:in-pan]",
        "The wifi password is [REDACTED:password].",
    ]
    found = memory.search("What is the wifi password?", user_id="a", token_counter=len)
    assert "[REDACTED:password]" in found.text and "kite-ember-42" not in found.text
    opened = server.open_memory(
        str(tmp_path / "m.db"), budget=100, program="test", model="gpt-4o", screen=PRESETS["all"]
    )
    assert opened.token_counter == "gpt-4o" and opened.screen == PRESETS["all"]
    assert opened.add("call 9876543210", user_id="a")[0].content == "call [REDACTED:long-number]"
    opened.store.close()


def test_a_refused_turn_is_not_stored_and_the_rest_of_the_call_is():
    store = InMemoryStore()
    memory = Memory(store, screen=Screen(refuse={"card", "private-key"}))
    added = memory.add(
        [
            {"role": "user", "content": "Book the 9 am train."},
            {"role": "user", "content": f"Pay with {VISA}."},
            {"role": "assistant", "content": "Booked."},
        ],
        user_id="asha",
    )
    assert [item.content for item in added] == ["Book the 9 am train.", "Booked."]
    assert added.refused == 1
    assert added.screened == (Screened(1, None, True, (Finding("card", 9, 28),)),)
    assert [item.content for item in memory.get_all(user_id="asha")] == [
        "Book the 9 am train.",
        "Booked.",
    ]
    only = memory.add(f"{VISA}", user_id="asha")
    assert only == [] and only.refused == 1


def test_a_screen_of_your_own_may_return_text_none_or_a_result():
    def shout(text: str) -> str:
        return text.replace("secret sauce", "[ours]")

    memory = Memory(screen=shout)
    added = memory.add(["the secret sauce is paprika", "nothing here"], user_id="a")
    assert [item.content for item in added] == ["the [ours] is paprika", "nothing here"]
    assert added.screened == (Screened(0, added[0].id, False, ()),)  # changed, with nothing to list

    def refuse_health(text: str):
        return None if "mcg" in text else ScreenResult(text)

    health = Memory(screen=refuse_health)
    result = health.add(["Thyronorm 50 mcg every morning", "tea at 8"], user_id="a")
    assert [item.content for item in result] == ["tea at 8"]
    assert result.screened == (Screened(0, None, True, ()),)

    def with_findings(text: str) -> ScreenResult:
        start = text.index("Thyronorm")
        return ScreenResult(
            text.replace("Thyronorm", "[medicine]"), [Finding("medicine", start, start + 9)]
        )

    noted = Memory(screen=with_findings).add("take Thyronorm daily", user_id="a")
    assert noted[0].content == "take [medicine] daily"
    assert noted.screened[0].found == {"medicine": 1}

    emptied = Memory(screen=lambda text: "   ").add("anything", user_id="a")
    assert emptied == [] and emptied.screened == (Screened(0, None, True, ()),)

    with pytest.raises(TypeError, match="a screen must return text, None or a ScreenResult"):
        Memory(screen=lambda text: 42).add("anything", user_id="a")


def test_nothing_of_a_call_is_stored_when_the_screen_fails():
    def broken(text: str) -> str:
        if "second" in text:
            raise RuntimeError("the screen broke")
        return text

    memory = Memory(screen=broken)
    with pytest.raises(RuntimeError):
        memory.add(["first", "second"], user_id="a")
    assert memory.get_all(user_id="a") == []


def test_update_screens_the_new_text():
    memory = Memory()
    item = memory.add("The gate code changes weekly.", user_id="a")[0]
    updated = memory.update(item.id, "The wifi password is BlueFern42 now.")
    assert (
        updated is not None and updated.content == "The wifi password is [REDACTED:password] now."
    )
    kept = memory.update(item.id, "password: hunter2xyz9", screen=False)
    assert kept is not None and kept.content == "password: hunter2xyz9"
    tagged = memory.update(item.id, metadata={"topic": "wifi"})  # no text, nothing to screen
    assert tagged is not None and tagged.content == "password: hunter2xyz9"

    strict = Memory(screen=Screen(refuse={"card"}))
    turn = strict.add("Paid by card.", user_id="a")[0]
    with pytest.raises(ValueError, match=r"the screen refused the new text \(card\)") as raised:
        strict.update(turn.id, f"Paid with {VISA}.")
    assert VISA not in str(raised.value)
    assert strict.get(turn.id).content == "Paid by card."
    own = Memory(screen=lambda text: None)
    with pytest.raises(ValueError, match="its own rule"):
        own.update(turn.id, "anything")


def test_the_mem0_shaped_memory_screens_too():
    memory = Mem0Memory()
    result = memory.add("my password is hunter2xyz9", user_id="a")
    assert result["results"][0]["memory"] == "my password is [REDACTED:password]"
    off = Mem0Memory(screen=False)
    assert off.add("my password is hunter2xyz9", user_id="a")["results"][0]["memory"].endswith(
        "xyz9"
    )


# --------------------------------------------------------------------------- llmslim import


def _jsonl(path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    return path


def test_import_masks_the_newer_kinds_and_counts_them(tmp_path):
    path = _jsonl(
        tmp_path / "chat.jsonl",
        [
            {"role": "user", "content": "The wifi password is kite-ember-42 if you need it."},
            {"role": "user", "content": f"I used my card {VISA} for the course."},
            {"role": "user", "content": "My PAN is ZZKPA9876Q."},
        ],
    )
    memory = Memory()
    report = import_history(path, memory)
    assert report.imported == 3 and report.redactions == {"card": 1, "password": 1}
    text = "\n".join(item.content for item in memory.get_all(user_id="default"))
    assert "kite-ember-42" not in text and VISA not in text and "ZZKPA9876Q" in text

    personal = Memory()
    report = import_history(path, personal, redact=PERSONAL)
    assert report.redactions == {"card": 1, "in-pan": 1, "password": 1}
    assert "ZZKPA9876Q" not in "\n".join(i.content for i in personal.get_all(user_id="default"))

    raw = Memory()
    assert import_history(path, raw, redact=False).redactions == {}
    assert "kite-ember-42" in "\n".join(i.content for i in raw.get_all(user_id="default"))


def test_import_skips_and_counts_the_turns_a_screen_refuses(tmp_path):
    path = _jsonl(
        tmp_path / "chat.jsonl",
        [
            {"role": "user", "content": f"I used my card {VISA} for the course."},
            {"role": "user", "content": "The course is on distributed systems."},
        ],
    )
    memory = Memory()
    report = import_history(path, memory, redact=Screen(refuse={"card"}))
    assert report.imported == 1 and report.skipped == {"screened": 1}
    assert report.redactions == {"card": 1}
    assert [item.content for item in memory.get_all(user_id="default")] == [
        "The course is on distributed systems."
    ]
    with pytest.raises(TypeError, match="screen must be"):
        import_history(path, Memory(), redact="yes")  # type: ignore[arg-type]


def test_an_imported_turns_id_is_made_from_its_text_as_stored(tmp_path):
    # A turn with no id of its own in the source gets one from its text. From the text as stored, never as read: an
    # id made from "PIN is 4821" would let anyone who holds the store find the PIN in ten thousand guesses.
    path = _jsonl(
        tmp_path / "chat.jsonl",
        [
            {"role": "user", "content": "My ATM PIN is 4821."},
            {"role": "user", "content": "I moved to Pune last month."},
        ],
    )
    screened, raw = Memory(), Memory()
    import_history(path, screened)
    import_history(path, raw, redact=False)
    masked, clean = screened.get_all(user_id="default")
    raw_masked, raw_clean = raw.get_all(user_id="default")
    assert masked.content == "My ATM PIN is [REDACTED:pin]." and masked.id != raw_masked.id
    assert clean.id == raw_clean.id  # a turn the screen leaves alone has one id either way
    again = import_history(path, screened)
    assert again.imported == 0 and again.duplicates == 2  # and importing again adds nothing
    wider = import_history(
        path, screened, redact=PERSONAL
    )  # nor does a screen that masks these turns the same
    assert wider.imported == 0 and wider.duplicates == 2


def test_import_command_takes_a_screen(tmp_path, capsys):
    path = _jsonl(
        tmp_path / "chat.jsonl",
        [{"role": "user", "content": "My PAN is ZZKPA9876Q and the password is kite-ember-42."}],
    )
    assert cli_main(["import", "jsonl", str(path), "--db", str(tmp_path / "a.db"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["redactions"] == {"password": 1}
    command = ["import", "jsonl", str(path), "--db", str(tmp_path / "b.db")]
    assert cli_main([*command, "--screen", "personal"]) == 0
    out = capsys.readouterr().out
    assert "redacted:    2 values (in-pan 1, password 1)" in out
    assert cli_main([*command[:-1], str(tmp_path / "c.db"), "--screen", "off", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["redactions"] == {}
    assert cli_main([*command[:-1], str(tmp_path / "d.db"), "--no-redact", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["redactions"] == {}
    with pytest.raises(SystemExit):
        cli_main([*command, "--no-redact", "--screen", "personal"])
    assert "can't be combined" in capsys.readouterr().err


def test_import_command_reads_the_screen_from_the_environment(tmp_path, capsys, monkeypatch):
    path = _jsonl(tmp_path / "chat.jsonl", [{"role": "user", "content": "My PAN is ZZKPA9876Q."}])
    monkeypatch.setenv("LLMSLIM_SCREEN", "personal")
    assert cli_main(["import", "jsonl", str(path), "--db", str(tmp_path / "a.db"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["redactions"] == {"in-pan": 1}
    monkeypatch.setenv("LLMSLIM_SCREEN", "strict")
    with pytest.raises(SystemExit):
        cli_main(["import", "jsonl", str(path), "--db", str(tmp_path / "b.db")])
    assert "LLMSLIM_SCREEN must be one of default, personal, all, off" in capsys.readouterr().err


# --------------------------------------------------------------------------- llmslim serve


@pytest.fixture
def http():
    pytest.importorskip("starlette")
    pytest.importorskip("httpx")
    from starlette.testclient import TestClient

    from llmslim.server import create_app

    key = "k" * 32

    def client(memory: Memory):
        test_client = TestClient(create_app(memory, api_keys=[key]))
        test_client.headers.update({"Authorization": f"Bearer {key}"})
        return test_client

    return client


def test_the_server_masks_what_it_stores_and_says_what_it_masked(http):
    memory = Memory()
    client = http(memory)
    response = client.post(
        "/v1/memories",
        json={
            "messages": [
                {"role": "user", "content": "The wifi password is kite-ember-42 if you need it."},
                {"role": "assistant", "content": "I will not keep the password."},
            ],
            "user_id": "neel",
        },
    )
    assert response.status_code == 201 and "kite-ember-42" not in response.text
    body = response.json()
    assert body["items"][0]["content"] == "The wifi password is [REDACTED:password] if you need it."
    assert body["screened"] == [
        {
            "index": 0,
            "id": body["items"][0]["id"],
            "refused": False,
            "found": {"password": 1},
            "findings": [{"kind": "password", "start": 21, "end": 34}],
        }
    ]
    clean = client.post("/v1/memories", json={"messages": "I moved to Pune.", "user_id": "neel"})
    assert "screened" not in clean.json()  # the answer is as it was when there is nothing to say
    listed = client.get("/v1/memories", params={"user_id": "neel"}).text
    searched = client.post(
        "/v1/memories/search", json={"query": "What is the wifi password?", "user_id": "neel"}
    ).text
    assert "kite-ember-42" not in listed + searched
    # A request can't switch the screen off: the field is not read.
    tried = client.post(
        "/v1/memories",
        json={"messages": "password: hunter2xyz9", "user_id": "neel", "screen": False},
    )
    assert tried.json()["items"][0]["content"] == "password: [REDACTED:password]"


def test_the_server_reports_refusals_and_screens_corrections(http):
    memory = Memory(screen=Screen(refuse={"card"}))
    client = http(memory)
    response = client.post(
        "/v1/memories",
        json={"messages": [f"Pay with {VISA}.", "Book the 9 am train."], "user_id": "asha"},
    )
    body = response.json()
    assert response.status_code == 201 and VISA not in response.text
    assert [item["content"] for item in body["items"]] == ["Book the 9 am train."]
    assert body["screened"] == [
        {
            "index": 0,
            "id": None,
            "refused": True,
            "found": {"card": 1},
            "findings": [{"kind": "card", "start": 9, "end": 28}],
        }
    ]
    memory_id = body["items"][0]["id"]
    patched = client.patch(f"/v1/memories/{memory_id}", json={"content": "password: hunter2xyz9"})
    assert (
        patched.status_code == 200 and patched.json()["content"] == "password: [REDACTED:password]"
    )
    refused = client.patch(f"/v1/memories/{memory_id}", json={"content": f"Pay with {VISA}."})
    assert refused.status_code == 400 and VISA not in refused.text
    assert "the screen refused the new text (card)" in refused.json()["error"]["message"]
    assert memory.get(memory_id).content == "password: [REDACTED:password]"


def test_serve_and_mcp_take_the_screen_from_a_flag_or_the_environment(tmp_path, monkeypatch):
    pytest.importorskip("starlette")
    from llmslim import server

    assert server.screen_from(None, {}) is True
    assert server.screen_from("off", {"LLMSLIM_SCREEN": "all"}) is False
    assert server.screen_from(None, {"LLMSLIM_SCREEN": " Personal "}) == PRESETS["personal"]
    assert server.screen_from("all", {}) == Screen(mask=Screen.ALL)
    with pytest.raises(ValueError, match="LLMSLIM_SCREEN must be one of"):
        server.screen_from(None, {"LLMSLIM_SCREEN": "strict"})
    assert server.build_parser().parse_args(["--screen", "personal"]).screen == "personal"
    with pytest.raises(SystemExit):
        server.build_parser().parse_args(["--screen", "strict"])

    opened = server.open_memory(
        str(tmp_path / "m.db"), budget=100, program="test", screen=PRESETS["personal"]
    )
    assert opened.add("PAN: ABCPX1234F", user_id="a")[0].content == "PAN: [REDACTED:in-pan]"
    opened.store.close()

    served = {}
    monkeypatch.setattr(server, "create_app", lambda memory, **_: served.update(memory=memory))
    monkeypatch.setattr("uvicorn.run", lambda *args, **kwargs: None, raising=False)
    monkeypatch.setattr("uvicorn.Server.run", lambda self, *a, **k: None, raising=False)
    assert server.main(["--db", str(tmp_path / "s.db"), "--screen", "off"]) == 0
    assert served["memory"].screen is False
    served["memory"].store.close()
    monkeypatch.setenv("LLMSLIM_SCREEN", "strict")
    with pytest.raises(SystemExit, match="LLMSLIM_SCREEN must be one of"):
        server.main(["--db", str(tmp_path / "s.db")])


# --------------------------------------------------------------------------- llmslim mcp


def _call(server, tool, arguments):
    from mcp import Client

    async def run():
        async with Client(server) as client:
            result = await client.call_tool(tool, arguments)
            return "\n".join(b.text for b in result.content if getattr(b, "text", None))

    return asyncio.run(run())


def test_the_mcp_tools_mask_and_tell_the_model_only_the_kind():
    pytest.importorskip("mcp")
    from llmslim.mcp_server import build_server

    memory = Memory()
    server = build_server(memory, user_id="neel")
    said = _call(server, "remember", {"text": "The wifi password is kite-ember-42 if you need it."})
    assert "sensitive values masked (1 password)" in said and "kite-ember-42" not in said
    assert _call(server, "remember", {"text": "I moved to Pune."}).endswith(".")
    assert "masked" not in _call(server, "remember", {"text": "I like tea."})
    recalled = _call(server, "recall", {"query": "What is the wifi password?"})
    listed = _call(server, "list_memories", {})
    assert "kite-ember-42" not in recalled + listed and "[REDACTED:password]" in listed

    strict = build_server(Memory(screen=Screen(refuse={"card"})), user_id="neel")
    refused = _call(strict, "remember", {"text": f"Pay with {VISA}."})
    assert refused == "Not stored: the screen refused the message (1 card)."
    own = build_server(Memory(screen=lambda text: None), user_id="neel")
    assert _call(own, "remember", {"text": "anything"}) == (
        "Not stored: the screen refused the message (its own rule)."
    )
    changed = build_server(Memory(screen=lambda text: text.upper()), user_id="neel")
    assert "changed by the screen" in _call(changed, "remember", {"text": "anything"})


def test_mcp_command_takes_a_screen(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from llmslim import mcp_server

    built = {}
    monkeypatch.setattr(
        mcp_server,
        "build_server",
        lambda memory, **_: (
            built.update(memory=memory) or type("S", (), {"run": lambda *a: None})()
        ),
    )
    assert mcp_server.main(["--db", str(tmp_path / "m.db"), "--screen", "personal"]) == 0
    assert built["memory"].screen == PRESETS["personal"]
    built["memory"].store.close()
    monkeypatch.setenv("LLMSLIM_SCREEN", "nope")
    with pytest.raises(SystemExit):
        mcp_server.main(["--db", str(tmp_path / "m.db")])
