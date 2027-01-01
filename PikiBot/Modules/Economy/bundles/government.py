"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import rcrd
from rcrd.commands import Choice
from sqlalchemy import select

from PikiBot.API import Context, group

from ..core import policy_store as ps
from ..core.enums import PolicyScope, ProposalStatus
from ..core.errors import InvalidInput
from ..core.i18n import N_, tr, tr_value
from ..core.models import Policy, Proposal, RuleChange, RuleDef
from ..core.policy_engine import SCOPES, PolicyDef, evaluate, validate_context
from ..core.rules import describe, parse_rule
from ..core.rules_store import reset_rule, set_rule
from ..domain import catalog, government, politics
from .base import (
    matching_choices,
    matching_id_choices,
    parse_json,
    private,
    quiet,
    reply,
)
from .panels import open_page
from .policy_wizard import PolicyWizard, open_wizard
from .sector_guide import SectorControls, open_sectors

VOTES = ("votes", N_("Open votes"))


class GovernmentBundle(PolicyWizard, SectorControls, name="Government"):
    """Government commands for decrees, policies, elections, referendums, and domestic development."""

    @group("gov", "The government of the country", fallback="menu")
    @private
    async def gov(self, ctx: Context) -> None:
        """See the country, its rules and its votes, with buttons to take part."""
        await open_page(self.eco, ctx, "country")

    # ---- decrees: the rules of the country, such as hours, shifts and fees
    @gov.group("decrees", "Rules of the country", fallback="list")
    @private
    async def decrees(self, ctx: Context) -> None:
        """The rules of the country. The leader can change them with a menu."""
        await open_page(self.eco, ctx, "rules")

    @decrees.duet(
        name="set", description="Set a country rule, e.g. labor.max_hours_per_cycle 6"
    )
    async def decree(self, ctx: Context, key: str, *, value: str) -> None:
        """
        Parameters
        ----------
        key:
            The decree
        value:
            Such as 10%, 250 or yes
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            rules = await self.eco.rules(s, info)
            spec = rules.spec(key)
            parsed = parse_rule(spec, value, info.decimals)
            await set_rule(
                s, info.id, key, parsed, author_id=ctx.author.id, cycle=info.cycle_now()
            )
            msg = tr(
                "📜 Decree `{key}` = **{value}**. It takes effect immediately, including for existing contracts.",
                key=key,
                value=describe(spec, parsed, info.fmt),
            )
        await reply(ctx, msg)

    @decree.autocomplete("key")
    async def decree_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.rule_choices(interaction, current)

    @decrees.duet(name="reset", description="Reset a decree to its default value")
    async def decree_reset(self, ctx: Context, *, key: str) -> None:
        """
        Parameters
        ----------
        key:
            The decree
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await reset_rule(
                s, info.id, key, author_id=ctx.author.id, cycle=info.cycle_now()
            )
        await reply(ctx, tr("✅ `{key}` reset to its default.", key=key))

    @decree_reset.autocomplete("key")
    async def decree_reset_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.rule_choices(interaction, current)

    @decrees.duet(name="logs", description="View decree history")
    async def decree_log(self, ctx: Context, *, limit: int = 10) -> None:
        """
        Parameters
        ----------
        limit:
            How many to show, up to 20
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (
                await s.execute(
                    select(
                        RuleDef.key,
                        RuleChange.old,
                        RuleChange.new,
                        RuleChange.via,
                        RuleChange.cycle,
                        RuleChange.author_id,
                    )
                    .join(RuleDef, RuleDef.id == RuleChange.rule_def_id)
                    .where(RuleChange.country_id == info.id)
                    .order_by(RuleChange.id.desc())
                    .limit(min(limit, 20))
                )
            ).all()
        await reply(
            ctx,
            "\n".join(
                tr(
                    "Cycle {cycle}: `{key}` {old} → {new} ({via}, <@{author}>)",
                    cycle=c,
                    key=k,
                    old=o,
                    new=n,
                    via=v,
                    author=a,
                )
                for k, o, n, v, c, a in rows
            )
            or tr("No changes recorded."),
        )

    # ---- elections
    @gov.group("elections", "Elections of the leader", fallback="status")
    @private
    async def elections(self, ctx: Context) -> None:
        """The election that is open, with buttons to run for leader and to vote."""
        await open_page(self.eco, ctx, "votes")

    @elections.duet(name="start", description="Start an election")
    async def election_start(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            if info.representative_id != ctx.author.id:
                await self.eco.require_admin(ctx)
            await politics.start_election(s, info, await self.eco.rules(s, info))
        await reply(
            ctx,
            tr("🗳️ The election is open. Run for leader or vote with the button below."),
            page=VOTES,
        )

    @elections.duet(name="candidate", description="Run as a candidate")
    async def election_candidate(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.register_candidate(s, info.id, cid)
        await reply(ctx, tr("✅ Your candidacy has been registered."))

    @elections.duet(
        name="vote",
        description="Vote for a candidate (secret ballot; one vote per citizen)",
    )
    async def vote(self, ctx: Context, candidate: rcrd.Member) -> None:
        """
        Parameters
        ----------
        candidate:
            Who to vote for
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.vote_candidate(s, info.id, cid, candidate.id)
        await reply(ctx, tr("✅ Your vote has been recorded."))

    # ---- referendums
    @gov.group("proposals", "Referendums of the country", fallback="list")
    async def proposals(self, ctx: Context) -> None:
        """Open and recent referendums."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (
                await s.execute(
                    select(
                        Proposal.id,
                        Proposal.title,
                        Proposal.status,
                        Proposal.ends_cycle,
                    )
                    .where(Proposal.country_id == info.id)
                    .order_by(Proposal.id.desc())
                    .limit(10)
                )
            ).all()
        await reply(
            ctx,
            "\n".join(
                tr(
                    "**{title}** (#{id}) · {status}, until day {day}",
                    title=t,
                    id=i,
                    status=tr_value(st),
                    day=e + 1,
                )
                for i, t, st, e in rows
            )
            or tr("There are no referendums."),
            title=tr("🗳️ Referendums"),
            page=VOTES,
        )

    @proposals.duet(
        name="decree", description="Submit a decree to a citizen referendum"
    )
    async def proposal_decree(self, ctx: Context, key: str, *, value: str) -> None:
        """
        Parameters
        ----------
        key:
            The decree
        value:
            Such as 10%, 250 or yes
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await politics.create_proposal(
                s,
                info,
                await self.eco.rules(s, info),
                kind="decree",
                key=key,
                text=value,
                title=f"{key} = {value}",
                proposer=ctx.author.id,
            )
        await reply(
            ctx,
            tr("🗳️ The referendum is open."),
            page=VOTES,
        )

    @proposal_decree.autocomplete("key")
    async def proposal_decree_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.rule_choices(interaction, current)

    @proposals.duet(
        name="policy",
        description="Submit a policy activation or deactivation to a referendum",
    )
    async def proposal_policy(
        self, ctx: Context, policy_id: int, *, active: bool
    ) -> None:
        """
        Parameters
        ----------
        policy_id:
            The policy or its ID
        active:
            True to enable it, False to disable it
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await politics.create_proposal(
                s,
                info,
                await self.eco.rules(s, info),
                kind="policy_toggle",
                policy_id=policy_id,
                active=active,
                title=f"policy #{policy_id} {'on' if active else 'off'}",
                proposer=ctx.author.id,
            )
        await reply(ctx, tr("🗳️ The referendum is open."), page=VOTES)

    @proposals.duet(name="vote", description="Vote on a proposal (True = in favor)")
    async def proposal_vote(
        self, ctx: Context, proposal_id: int, *, approve: bool
    ) -> None:
        """
        Parameters
        ----------
        proposal_id:
            The referendum or its ID
        approve:
            True in favor, False against
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.vote_proposal(s, info.id, proposal_id, cid, approve)
        await reply(ctx, tr("✅ Your vote has been recorded."))

    @proposal_vote.autocomplete("proposal_id")
    @quiet
    async def proposal_id_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            rows = await s.execute(
                select(Proposal.title, Proposal.id).where(
                    Proposal.country_id == info.id,
                    Proposal.status == ProposalStatus.OPEN,
                )
            )
        return matching_id_choices(current, ((title, i) for title, i in rows))

    # ---- development
    @gov.group("sectors", "Sectors that companies can work in", fallback="list")
    @private
    async def sectors(self, ctx: Context) -> None:
        """What every sector makes, what it needs and what it costs."""
        await open_sectors(self.eco, ctx)

    @sectors.duet(name="unlock", description="Unlock a sector with Development Points")
    async def sectors_unlock(self, ctx: Context, *, sector: str) -> None:
        """
        Parameters
        ----------
        sector:
            The sector to unlock
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            cost = await government.unlock_sector(s, info, sector)
        await reply(
            ctx,
            tr(
                "✅ Sector `{sector}` unlocked (−{points} pts). Authorize companies with `gov sectors license`.",
                sector=sector,
                points=cost,
            ),
        )

    @sectors_unlock.autocomplete("sector")
    async def unlock_sector_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.sector_choices(interaction, current, unlocked_only=False)

    @gov.group("projects", "National development projects", fallback="list")
    async def projects(self, ctx: Context) -> None:
        """What every project costs, how long it takes and what it improves."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            projects = await catalog.get_projects(s)
        await reply(
            ctx,
            "\n".join(
                tr(
                    "`{key}` {name}: {cost} + {points} pts, {cycles} cycles, bonus production {production}, freight −{freight}, trade {trade}",
                    key=k,
                    name=p.name,
                    cost=info.fmt(p.cost_major * 10**info.decimals),
                    points=p.cost_points,
                    cycles=p.duration_cycles,
                    production=p.production_bonus,
                    freight=p.freight_discount,
                    trade=tr("yes") if p.trade_enabled else tr("no"),
                )
                for k, p in projects.items()
            ),
        )

    @projects.duet(name="start", description="Start a domestic development project")
    async def project_start(self, ctx: Context, *, key: str) -> None:
        """
        Parameters
        ----------
        key:
            The project to start
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            cycles = await government.start_project(
                s, info, key, info.cycle_now(), ctx.author.id
            )
        await reply(
            ctx,
            tr(
                "🏗️ Project `{key}` started; it will finish in {cycles} cycles.",
                key=key,
                cycles=cycles,
            ),
        )

    @project_start.autocomplete("key")
    async def project_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.catalog_choices(interaction, current, "projects")

    @sectors.duet(name="license", description="Grant a company a sector licence")
    async def license(
        self, ctx: Context, company_id: int, sector: str, cycles: int = 0
    ) -> None:
        """
        Parameters
        ----------
        company_id:
            The company or its ID
        sector:
            The sector to allow
        cycles:
            How long it lasts (default: forever)
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await government.grant_license(
                s,
                info,
                company_id,
                sector,
                ctx.author.id,
                info.cycle_now() + cycles if cycles > 0 else None,
            )
        await reply(
            ctx,
            tr(
                "✅ License for `{sector}` granted to company #{company}.",
                sector=sector,
                company=company_id,
            ),
        )

    @license.autocomplete("sector")
    async def license_sector_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.sector_choices(interaction, current)

    @license.autocomplete("company_id")
    async def license_company_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current)

    # ---- policies
    @gov.group(
        "policies", "Taxes, subsidies and limits of the country", fallback="list"
    )
    async def policies(self, ctx: Context) -> None:
        """The policies of the country, and which ones are enabled."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await ps.list_policies(s, info.id)
        await reply(
            ctx,
            "\n".join(
                tr(
                    "{mark} **{name}** (#{id}) · {scope}, priority {priority}, version {version}",
                    mark="🟢" if a else "⚪",
                    name=n,
                    id=i,
                    scope=sc,
                    priority=p,
                    version=v,
                )
                for i, n, sc, p, v, a in rows
            )
            or tr("There are no policies. Create one with `gov policies wizard`."),
            title=tr("📑 Policies"),
        )

    @policies.duet(
        name="scopes", description="Available policy scopes, variables, and effects"
    )
    async def scopes(self, ctx: Context) -> None:
        lines = [
            f"**{k}** — {tr(v.description)}: {', '.join(v.variables)}"
            for k, v in SCOPES.items()
        ]
        await reply(
            ctx,
            "\n".join(lines)
            + tr(
                "\nEffects: tax, tariff, subsidy, prohibit, limit, exempt. Templates: "
            )
            + ", ".join(ps.TEMPLATES),
        )

    @policies.duet(name="wizard", description="Visual step-by-step policy wizard")
    async def policy_wizard(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
        await open_wizard(ctx, info.decimals)

    @policies.duet(name="template", description="Create a policy from a template")
    async def policy_template(self, ctx: Context, *, template: str) -> None:
        """
        Parameters
        ----------
        template:
            The template to use
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            scope, prio, definition = ps.build_template(template, info.decimals)
            pid = await ps.create_policy(
                s,
                self.eco.settings,
                info.id,
                name=template,
                scope=scope,
                priority=prio,
                definition=definition,
                author_id=ctx.author.id,
            )
        await reply(
            ctx,
            tr(
                "✅ Policy `#{id}` created from template `{template}`: {description}",
                id=pid,
                template=template,
                description=tr(ps.TEMPLATES[template][2]),
            ),
        )

    @policy_template.autocomplete("template")
    async def policy_template_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            ((f"{key}: {tr(value[2])}", key) for key, value in ps.TEMPLATES.items()),
        )

    @policies.duet(
        name="add",
        description="Create a policy from validated JSON (no code execution)",
    )
    async def policy_add(
        self, ctx: Context, name: str, scope: str, priority: int, *, definition: str
    ) -> None:
        """Amounts are in minor currency units. See `gov policies scopes` for what can be used.

        Parameters
        ----------
        name:
            The name of the policy
        scope:
            What the policy applies to
        priority:
            Higher numbers are applied first
        definition:
            The rules, as JSON. Amounts in minor units
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            pid = await ps.create_policy(
                s,
                self.eco.settings,
                info.id,
                name=name,
                scope=scope,
                priority=priority,
                definition=definition,
                author_id=ctx.author.id,
            )  # msgspec valida el JSON
        await reply(ctx, tr("✅ Policy `#{id}` created and enabled.", id=pid))

    @policy_add.autocomplete("scope")
    async def policy_scope_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            ((f"{key}: {tr(value.description)}", key) for key, value in SCOPES.items()),
        )

    @policies.duet(
        name="edit", description="Edit a policy definition (creates a new version)"
    )
    async def policy_edit(
        self, ctx: Context, policy_id: int, *, definition: str
    ) -> None:
        """
        Parameters
        ----------
        policy_id:
            The policy or its ID
        definition:
            The rules, as JSON. Amounts in minor units
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            v = await ps.edit_policy(
                s, info.id, policy_id, definition=definition, author_id=ctx.author.id
            )
        await reply(
            ctx,
            tr(
                "✅ Policy `#{id}` updated to version {version}.",
                id=policy_id,
                version=v,
            ),
        )

    @policies.duet(name="toggle", description="Enable or disable a policy")
    async def policy_toggle(self, ctx: Context, policy_id: int, active: bool) -> None:
        """
        Parameters
        ----------
        policy_id:
            The policy or its ID
        active:
            True to enable it, False to disable it
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await ps.set_active(s, info.id, policy_id, active)
        await reply(
            ctx,
            tr(
                "✅ Policy `#{id}` {state}.",
                id=policy_id,
                state=tr("enabled") if active else tr("disabled"),
            ),
        )

    @policies.duet(name="rollback", description="Restore an earlier policy version")
    async def policy_rollback(self, ctx: Context, policy_id: int, version: int) -> None:
        """
        Parameters
        ----------
        policy_id:
            The policy or its ID
        version:
            The version to restore
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            v = await ps.rollback_policy(s, info.id, policy_id, version, ctx.author.id)
        await reply(
            ctx,
            tr(
                "✅ Restored version {old} of policy `#{id}` as new version {version}.",
                old=version,
                id=policy_id,
                version=v,
            ),
        )

    @policies.duet(
        name="simulate",
        description="Simulate a policy with JSON context without enabling it",
    )
    async def policy_simulate(
        self, ctx: Context, policy_id: int, *, context: str
    ) -> None:
        """
        Parameters
        ----------
        policy_id:
            The policy or its ID
        context:
            The values to test, as JSON (see scopes)
        """
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            p = (
                await s.execute(
                    select(Policy).where(
                        Policy.id == policy_id, Policy.country_id == info.id
                    )
                )
            ).scalar_one_or_none()
            if p is None:
                raise InvalidInput(tr("Policy not found."))
            simulation_context = validate_context(p.scope, parse_json(context))
            ev = evaluate(
                [
                    PolicyDef(
                        p.id,
                        p.name,
                        PolicyScope(p.scope),
                        p.priority,
                        p.version,
                        p.definition,
                        True,
                    )
                ],
                p.scope,
                simulation_context,
            )
            msg = tr(
                "🧪 Simulation of “{name}”:\n{result}",
                name=p.name,
                result=ev.explain(info.fmt),
            )
        await reply(ctx, msg)

    @quiet
    async def _policy_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        async with self.eco.session(interaction) as s:
            info = await self.eco.country(s, interaction)
            rows = await ps.list_policies(s, info.id)
        return matching_id_choices(
            current, ((f"{row[1]} (#{row[0]})", row[0]) for row in rows)
        )

    for _command in (
        proposal_policy,
        policy_edit,
        policy_toggle,
        policy_rollback,
        policy_simulate,
    ):
        _command.autocomplete("policy_id")(_policy_autocomplete)
    del _command
