"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from decimal import Decimal
from math import ceil

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core import (
    policy_store,
    schemas as sc,
)
from ..core.enums import ElectionStatus, GovernmentType, ProposalKind, ProposalStatus
from ..core.errors import InvalidInput, NotFound, PermissionDenied
from ..core.i18n import tr
from ..core.models import (
    Ballot,
    Candidate,
    Citizen,
    Country,
    Election,
    Proposal,
    ProposalVote,
)
from ..core.rules import Rules, parse_rule
from ..core.rules_store import set_rule
from .countries import CountryInfo

__all__ = (
    "close_elections",
    "close_proposals",
    "create_proposal",
    "election_lines",
    "register_candidate",
    "set_government_type",
    "start_election",
    "vote_candidate",
    "vote_proposal",
)


async def set_government_type(
    session: AsyncSession, info: CountryInfo, rules: Rules, gtype: GovernmentType | str
) -> None:
    try:
        gtype = GovernmentType(gtype)
    except ValueError:
        raise InvalidInput(
            tr("Government types are `appointed` or `elected`.")
        ) from None
    term = (
        info.cycle_now() + rules["gov.term_cycles"]
        if gtype is GovernmentType.ELECTED
        else None
    )
    await session.execute(
        update(Country)
        .where(Country.id == info.id)
        .values(government_type=gtype.value, term_end_cycle=term)
    )


async def start_election(session: AsyncSession, info: CountryInfo, rules: Rules) -> int:
    if info.government_type is not GovernmentType.ELECTED:
        raise PermissionDenied(
            tr("Elections are only available under an `elected` government.")
        )
    if (
        await session.execute(
            select(Election.id).where(
                Election.country_id == info.id, Election.status == ElectionStatus.OPEN
            )
        )
    ).first():
        raise InvalidInput(tr("An election is already in progress."))
    cycle = info.cycle_now()
    e = Election(
        country_id=info.id,
        start_cycle=cycle,
        ends_cycle=cycle + rules["gov.election_cycles"],
    )
    session.add(e)
    await session.flush()
    return e.id


async def _open_election(session: AsyncSession, country_id: int) -> Election:
    e = (
        await session.execute(
            select(Election).where(
                Election.country_id == country_id,
                Election.status == ElectionStatus.OPEN,
            )
        )
    ).scalar_one_or_none()
    if e is None:
        raise NotFound(tr("There is no open election."))
    return e


async def register_candidate(
    session: AsyncSession, country_id: int, citizen_id: int
) -> None:
    e = await _open_election(session, country_id)
    try:
        async with session.begin_nested():
            session.add(Candidate(election_id=e.id, citizen_id=citizen_id))
            await session.flush()
    except IntegrityError:
        raise InvalidInput(tr("You are already a candidate.")) from None


async def vote_candidate(
    session: AsyncSession,
    country_id: int,
    voter_citizen_id: int,
    candidate_discord_id: int,
) -> None:
    e = await _open_election(session, country_id)
    cand = (
        await session.execute(
            select(Candidate.id)
            .join(Citizen, Citizen.id == Candidate.citizen_id)
            .where(
                Candidate.election_id == e.id,
                Citizen.discord_id == candidate_discord_id,
            )
        )
    ).scalar_one_or_none()
    if cand is None:
        raise NotFound(tr("That person is not a candidate."))
    try:
        async with session.begin_nested():
            session.add(
                Ballot(
                    election_id=e.id,
                    voter_citizen_id=voter_citizen_id,
                    candidate_id=cand,
                )
            )
            await session.flush()
    except IntegrityError:
        raise InvalidInput(
            tr(
                "You have already voted in this election. Votes are final and cannot be changed."
            )
        ) from None


async def election_lines(session: AsyncSession, country_id: int) -> list[str]:
    e = (
        await session.execute(
            select(Election).where(
                Election.country_id == country_id,
                Election.status == ElectionStatus.OPEN,
            )
        )
    ).scalar_one_or_none()
    if e is None:
        return [tr("There are no open elections.")]
    rows = (
        await session.execute(
            select(Citizen.discord_id, func.count(Ballot.id))
            .select_from(Candidate)
            .join(Citizen, Citizen.id == Candidate.citizen_id)
            .outerjoin(Ballot, Ballot.candidate_id == Candidate.id)
            .where(Candidate.election_id == e.id)
            .group_by(Citizen.discord_id)
        )
    ).all()
    return [tr("Election #{id} until cycle {cycle}", id=e.id, cycle=e.ends_cycle)] + [
        f"<@{d}>" for d, _ in rows
    ]  # the count is hidden until it closes


async def close_elections(
    session: AsyncSession, info: CountryInfo, rules: Rules, cycle: int
) -> None:
    for e in (
        (
            await session.execute(
                select(Election).where(
                    Election.country_id == info.id,
                    Election.status == ElectionStatus.OPEN,
                    Election.ends_cycle <= cycle,
                )
            )
        )
        .scalars()
        .all()
    ):
        tally = (
            await session.execute(
                select(Candidate.citizen_id, Citizen.discord_id, func.count(Ballot.id))
                .select_from(Candidate)
                .join(Citizen, Citizen.id == Candidate.citizen_id)
                .outerjoin(Ballot, Ballot.candidate_id == Candidate.id)
                .where(Candidate.election_id == e.id)
                .group_by(Candidate.citizen_id, Citizen.discord_id)
                .order_by(
                    func.count(Ballot.id).desc(), Candidate.citizen_id
                )  # Ties go to the earlier candidacy.
            )
        ).all()
        e.status = ElectionStatus.CLOSED.value
        if tally and tally[0][2] > 0:
            e.winner_citizen_id = tally[0][0]
            await session.execute(
                update(Country)
                .where(Country.id == info.id)
                .values(
                    representative_citizen_id=tally[0][0],
                    term_end_cycle=cycle + rules["gov.term_cycles"],
                )
            )
        else:
            await session.execute(
                update(Country)
                .where(Country.id == info.id)
                .values(term_end_cycle=cycle + rules["gov.term_cycles"])
            )
    if (
        info.government_type is GovernmentType.ELECTED
        and info.term_end_cycle is not None
        and info.term_end_cycle <= cycle
    ):
        if not (
            await session.execute(
                select(Election.id).where(
                    Election.country_id == info.id,
                    Election.status == ElectionStatus.OPEN,
                )
            )
        ).first():
            session.add(
                Election(
                    country_id=info.id,
                    start_cycle=cycle,
                    ends_cycle=cycle + rules["gov.election_cycles"],
                )
            )


async def create_proposal(
    session: AsyncSession,
    info: CountryInfo,
    rules: Rules,
    *,
    kind: ProposalKind | str,
    key: str | None = None,
    text: str | None = None,
    policy_id: int | None = None,
    active: bool | None = None,
    title: str,
    proposer: int,
) -> int:
    """Create a referendum. The payload is a msgspec ``Struct`` (``DecreeProposal`` | ``PolicyToggleProposal``)."""
    try:
        kind = ProposalKind(kind)
    except ValueError:
        raise InvalidInput(tr("Proposal types: decree or policy_toggle.")) from None
    payload: sc.DecreeProposal | sc.PolicyToggleProposal
    if kind is ProposalKind.DECREE:
        spec = rules.spec(str(key))
        payload = sc.DecreeProposal(
            key=spec.key,
            text=str(text),
            value=parse_rule(spec, str(text), info.decimals),
        )  # Validate before voting.
    elif kind is ProposalKind.POLICY_TOGGLE:
        if policy_id is None or active is None:
            raise InvalidInput(tr("Both policy_id and active are required."))
        payload = sc.PolicyToggleProposal(policy_id=policy_id, active=active)
    else:
        raise InvalidInput(tr("Proposal types: decree or policy_toggle."))
    p = Proposal(
        country_id=info.id,
        kind=kind.value,
        payload=payload,
        title=title[:80],
        proposer_discord_id=proposer,
        ends_cycle=info.cycle_now() + rules["gov.referendum_cycles"],
    )
    session.add(p)
    await session.flush()
    return p.id


async def vote_proposal(
    session: AsyncSession,
    country_id: int,
    proposal_id: int,
    citizen_id: int,
    approve: bool,
) -> None:
    p = (
        await session.execute(
            select(Proposal.id).where(
                Proposal.id == proposal_id,
                Proposal.country_id == country_id,
                Proposal.status == ProposalStatus.OPEN,
            )
        )
    ).first()
    if p is None:
        raise NotFound(tr("Proposal not found or already closed."))
    try:
        async with session.begin_nested():
            session.add(
                ProposalVote(
                    proposal_id=proposal_id, citizen_id=citizen_id, approve=approve
                )
            )
            await session.flush()
    except IntegrityError:
        raise InvalidInput(tr("You have already voted on this proposal.")) from None


async def close_proposals(
    session: AsyncSession, info: CountryInfo, rules: Rules, cycle: int
) -> list[str]:
    results: list[str] = []
    population = (
        await session.execute(
            select(func.count())
            .select_from(Citizen)
            .where(Citizen.country_id == info.id, Citizen.active.is_(True))
        )
    ).scalar_one()
    for p in (
        (
            await session.execute(
                select(Proposal).where(
                    Proposal.country_id == info.id,
                    Proposal.status == ProposalStatus.OPEN,
                    Proposal.ends_cycle <= cycle,
                )
            )
        )
        .scalars()
        .all()
    ):
        yes = (
            await session.execute(
                select(func.count())
                .select_from(ProposalVote)
                .where(ProposalVote.proposal_id == p.id, ProposalVote.approve.is_(True))
            )
        ).scalar_one()
        no = (
            await session.execute(
                select(func.count())
                .select_from(ProposalVote)
                .where(
                    ProposalVote.proposal_id == p.id, ProposalVote.approve.is_(False)
                )
            )
        ).scalar_one()
        total = yes + no
        quorum = ceil(Decimal(population) * rules["gov.referendum_quorum"])
        if total < max(quorum, 1):
            p.status = ProposalStatus.VOID.value
        elif Decimal(yes) / Decimal(total) > rules["gov.referendum_threshold"]:
            p.status = ProposalStatus.PASSED.value
            payload = p.payload
            if isinstance(payload, sc.DecreeProposal):
                await set_rule(
                    session,
                    info.id,
                    payload.key,
                    payload.value,
                    author_id=p.proposer_discord_id,
                    cycle=cycle,
                    via="referendum",
                )
            elif isinstance(payload, sc.PolicyToggleProposal):
                try:
                    await policy_store.set_active(
                        session, info.id, payload.policy_id, payload.active
                    )
                except NotFound:
                    p.status = ProposalStatus.VOID.value
        else:
            p.status = ProposalStatus.REJECTED.value
        results.append(f"#{p.id} {p.title}: {p.status} ({yes} yes / {no} no)")
    return results
