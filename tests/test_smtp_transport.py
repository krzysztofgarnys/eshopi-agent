import ssl
from unittest.mock import MagicMock

import pytest

from eshopi_agent.integrations import smtp as smtp_transport
from eshopi_agent.integrations.smtp import SmtpFailure, connect
from eshopi_agent.shared.email_accounts import SmtpEndpoint


def test_starttls_required_and_ehlo_repeated_before_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = MagicMock()
    client.ehlo.return_value = (250, b"")
    client.has_extn.return_value = True
    client.starttls.return_value = (220, b"")
    client.login.return_value = (235, b"")
    monkeypatch.setattr(smtp_transport, "StrictSMTP", lambda *args, **kwargs: client)
    endpoint = SmtpEndpoint("smtp.example.test", 587, "starttls", "shop")
    with connect(endpoint, "fixture"):
        pass
    assert [call[0] for call in client.method_calls] == [
        "ehlo",
        "has_extn",
        "starttls",
        "ehlo",
        "login",
        "close",
    ]
    context = client.starttls.call_args.kwargs["context"]
    assert context.check_hostname
    assert context.verify_mode == ssl.CERT_REQUIRED


@pytest.mark.parametrize("offer_starttls", [False, True])
def test_no_authentication_when_starttls_is_missing_or_invalid(
    monkeypatch: pytest.MonkeyPatch, offer_starttls: bool
) -> None:
    client = MagicMock()
    client.ehlo.return_value = (250, b"")
    client.has_extn.return_value = offer_starttls
    client.starttls.side_effect = ssl.SSLCertVerificationError("private response")
    monkeypatch.setattr(smtp_transport, "StrictSMTP", lambda *args, **kwargs: client)
    with (
        pytest.raises(SmtpFailure, match="^tls_failed$"),
        connect(SmtpEndpoint("smtp.example.test", 587, "starttls", "shop"), "fixture"),
    ):
        pytest.fail("Insecure connection")
    client.login.assert_not_called()
    client.mail.assert_not_called()
    client.data.assert_not_called()


def test_implicit_tls_uses_certificate_and_hostname_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector = MagicMock(side_effect=ssl.SSLCertVerificationError("private response"))
    monkeypatch.setattr(smtp_transport, "StrictSMTPSSL", connector)
    with (
        pytest.raises(SmtpFailure, match="^tls_failed$"),
        connect(
            SmtpEndpoint("smtp.example.test", 465, "implicit-tls", "shop"), "fixture"
        ),
    ):
        pytest.fail("Untrusted certificate")
    context = connector.call_args.kwargs["context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
