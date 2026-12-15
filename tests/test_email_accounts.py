import pytest

from eshopi_agent.worker.email_accounts import AccountConfig


def test_normalized_endpoint_and_exact_login() -> None:
    config = AccountConfig.parse(
        " Shop ", "MAIL.Example.Test.", None, "CaseUser", " ref_1 "
    )
    assert (
        config.alias,
        config.host,
        config.port,
        config.login,
        config.credential_ref,
    ) == (
        "shop",
        "mail.example.test",
        993,
        "CaseUser",
        "REF_1",
    )


@pytest.mark.parametrize("host", ["mail.test\n", "https://mail.test", "localhost:993"])
def test_unsafe_host_is_rejected(host: str) -> None:
    with pytest.raises(ValueError):
        AccountConfig.parse("shop", host, 993, "case-user", "SHOP")
