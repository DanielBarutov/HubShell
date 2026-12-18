"""Read confirmed financial checkpoints without exposing V2 persistence to delivery."""

import typing
import uuid

from gameclub_backend.modules.eventing_v2.application.ports import V2SessionChainRepository
from gameclub_backend.modules.sessions.application.v2_transfer import V2TransferCheckpoint


class CommittedTransferCheckpoints(typing.Protocol):
    async def latest_committed_source_checkpoint(
        self, session_id: uuid.UUID, source_workstation_id: uuid.UUID
    ) -> V2TransferCheckpoint | None: ...


class V2ClientUpdateReadiness:
    def __init__(
        self,
        chains: V2SessionChainRepository,
        transfers: CommittedTransferCheckpoints | None = None,
    ) -> None:
        self._chains = chains
        self._transfers = transfers

    async def is_confirmed(
        self,
        device_id: str,
        session_id: uuid.UUID,
        last_sequence: int,
        last_payload_hash: str | None,
        *,
        workstation_id: uuid.UUID | None = None,
    ) -> bool:
        chain = await self._chains.get(session_id)
        if chain is None:
            return last_sequence == 0 and last_payload_hash is None
        if chain.device_id == device_id:
            return (
                chain.last_sequence == last_sequence
                and chain.last_payload_hash == last_payload_hash
            )
        if workstation_id is None or self._transfers is None:
            return False
        checkpoint = await self._transfers.latest_committed_source_checkpoint(
            session_id, workstation_id
        )
        return (
            checkpoint is not None
            and checkpoint.sequence == last_sequence
            and checkpoint.payload_hash == last_payload_hash
        )
