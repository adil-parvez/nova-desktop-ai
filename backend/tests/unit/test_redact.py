"""Secrets the user types into an instruction are hidden everywhere."""

from nova.security.redact import CARD_HIDDEN, HIDDEN, find_secrets, redact, redact_obj


def test_finds_values_after_secret_words():
    text = "Sign in as bob with password: Tr0ub4dor! and PIN 4821, otp is 'x9y8'"
    assert set(find_secrets(text)) == {"Tr0ub4dor!", "Tr0ub4dor", "4821", "x9y8"}
    assert redact(text, find_secrets(text)).count(HIDDEN) == 3 and "!" not in redact(text, find_secrets(text))


def test_ordinary_words_are_not_secrets():
    assert find_secrets("Click the password field, then the password reset link") == []
    assert redact("This is a password field; NOVA never types passwords.") == \
        "This is a password field; NOVA never types passwords."


def test_hides_found_values_and_card_numbers_everywhere():
    secrets = find_secrets("password hunter22")
    assert redact("typed hunter22 into the box", secrets) == f"typed {HIDDEN} into the box"
    assert redact("card 4242 4242 4242 4242 exp 12/30") == f"card {CARD_HIDDEN} exp 12/30"
    assert redact("order 1234567890123") == "order 1234567890123"  # not a valid card number
    assert redact_obj({"text": ["hunter22", 5]}, secrets) == {"text": [HIDDEN, 5]}
