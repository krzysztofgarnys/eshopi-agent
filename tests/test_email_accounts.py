import warnings
from getpass import GetPassWarning

import pytest

from eshopi_agent.worker import email_accounts
from eshopi_agent.worker.email_accounts import AccountConfig


def test_normalized_endpoint_and_exact_login() -> None:
    config = AccountConfig.parse(" Shop ", "MAIL.Example.Test.", None, "CaseUser")
    assert (
        config.alias,
        config.host,
        config.port,
        config.login,
    ) == (
        "shop",
        "mail.example.test",
        993,
        "CaseUser",
    )


@pytest.mark.parametrize("host", ["mail.test\n", "https://mail.test", "localhost:993"])
def test_unsafe_host_is_rejected(host: str) -> None:
    with pytest.raises(ValueError):
        AccountConfig.parse("shop", host, 993, "case-user")


def test_operator_input_aborts_if_terminal_cannot_mask(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unprotected(_prompt: str) -> str:
        warnings.warn("No echo-free terminal", GetPassWarning, stacklevel=1)
        pytest.fail("The fallback must never be reached.")

    monkeypatch.setattr(email_accounts, "getpass", unprotected)
    with pytest.raises(GetPassWarning):
        email_accounts.protected_input("IMAP password: ")
