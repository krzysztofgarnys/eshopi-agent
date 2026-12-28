"""Run one approved SMTP job alongside existing scheduled work."""

import asyncio
import logging
from dataclasses import asdict

from eshopi_agent.integrations.smtp import SmtpFailure, smtp_child
from eshopi_agent.persistence.email.outbound_execution import (
    OutboundClaim,
    PostgresOutboundWorker,
)
from eshopi_agent.worker.credential_crypto import CredentialCipher

LOG = logging.getLogger("eshopi_agent.outbound_email")


class OutboundEmailService:
    def __init__(
        self,
        store: PostgresOutboundWorker,
        actor: int,
        bot: int,
        cipher: CredentialCipher | None,
    ) -> None:
        self._store = store
        self._actor = actor
        self._bot = bot
        self._cipher = cipher

    async def _deliver(self, claim: OutboundClaim) -> None:
        submission = await self._store.prepare(claim, self._cipher)
        if submission is None:
            return
        permitted = False
        smtp_result = "connection_failed"
        try:
            async with smtp_child() as child:
                smtp_result = await child.begin(
                    {
                        "id": str(claim.id),
                        "endpoint": asdict(submission.endpoint),
                        "password": submission.password,
                        "from_address": submission.from_address,
                        "content": submission.content.model_dump_json(),
                    }
                )
                if smtp_result == "ready":
                    permitted = await self._store.permit(claim)
                    if not permitted:
                        return
                    smtp_result = await child.submit()
        except SmtpFailure as error:
            smtp_result = str(error)
        outcome_recorded = await self._store.finish(
            claim, smtp_result, permitted=permitted
        )
        LOG.info(
            "job=%s actor=%s operation=smtp_submit result=%s",
            claim.id,
            claim.actor,
            "settled" if outcome_recorded else "unverified",
        )

    async def run_one(self, stop: asyncio.Event) -> bool:
        recovered = await self._store.recover()
        if stop.is_set():
            return bool(recovered)
        claim = await self._store.claim(self._actor, self._bot)
        if claim is None:
            return bool(recovered)
        LOG.info(
            "job=%s actor=%s operation=smtp_submit result=claimed",
            claim.id,
            claim.actor,
        )
        if stop.is_set():
            return True
        delivery = asyncio.create_task(self._deliver(claim))
        stopping = asyncio.create_task(stop.wait())
        try:
            await asyncio.wait(
                (delivery, stopping), return_when=asyncio.FIRST_COMPLETED
            )
            if not delivery.done():
                delivery.cancel()
            await asyncio.gather(delivery, return_exceptions=False)
        except asyncio.CancelledError:
            if not stop.is_set():
                raise
        finally:
            stopping.cancel()
            if not delivery.done():
                delivery.cancel()
            await asyncio.gather(delivery, stopping, return_exceptions=True)
        return True
