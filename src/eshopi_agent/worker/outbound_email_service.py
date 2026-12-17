"""Run one approved SMTP job alongside existing scheduled work."""

import asyncio
import logging
from dataclasses import asdict

from eshopi_agent.worker.credential_crypto import CredentialCipher
from eshopi_agent.worker.outbound_email_repository import (
    OutboundClaim,
    PostgresOutboundWorker,
)
from eshopi_agent.worker.smtp_transport import SmtpFailure, smtp_child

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
        data = await self._store.prepare(claim, self._cipher)
        if data is None:
            return
        permitted = False
        result = "connection_failed"
        try:
            async with smtp_child() as child:
                result = await child.begin(
                    {
                        "id": str(claim.id),
                        "endpoint": asdict(data.endpoint),
                        "password": data.password,
                        "from_address": data.from_address,
                        "content": data.content.model_dump_json(),
                    }
                )
                if result == "ready":
                    permitted = await self._store.permit(claim)
                    if not permitted:
                        return
                    result = await child.submit()
        except SmtpFailure as error:
            result = str(error)
        saved = await self._store.finish(claim, result, permitted=permitted)
        LOG.info(
            "job=%s actor=%s operation=smtp_submit result=%s",
            claim.id,
            claim.actor,
            "settled" if saved else "unverified",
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
