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
from ..core.enums import CompanyType, GovernmentType, LedgerEntryKind, PolicyScope
from ..core.errors import InvalidInput
from ..core.ledger import Ledger, Leg
from ..core.models import Policy, Project, ProjectType, Proposal, RuleChange, RuleDef
from ..core.policy_engine import SCOPES, PolicyDef, evaluate, validate_context
from ..core.rules import describe, parse_rule
from ..core.rules_store import reset_rule, set_rule
from ..domain import catalog, companies, countries, government, politics
from .base import (
    COMPONENTS_V2,
    matching_choices,
    parse_json,
    reply,
)
from .policy_wizard import PolicyWizard, open_wizard
from .sector_guide import SectorControls, SectorGuide


class GovernmentBundle(PolicyWizard, SectorControls, name="Government"):
    """Government commands for decrees, policies, elections, referendums, and domestic development."""

    @group("gov", "Country government", fallback="status")
    async def gov(self, ctx: Context) -> None:
        """Government and national development status."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            pts = await government.development_points(s, info.id)
            have = sorted(await countries.unlocked_sectors(s, info.id))
            projects = (
                await s.execute(
                    select(ProjectType.key, Project.status, Project.finish_cycle)
                    .join(ProjectType, ProjectType.id == Project.project_type_id)
                    .where(Project.country_id == info.id)
                )
            ).all()
            rep = (
                f"<@{info.representative_id}>"
                if info.representative_id
                else "unassigned"
            )
            term = (
                f" (term ends after cycle {info.term_end_cycle})"
                if info.term_end_cycle is not None
                else ""
            )
            msg = (
                f"🏛️ Government **{info.government_type}**{term} · Representative: {rep}\nDevelopment points: **{pts}**\nSectors: {', '.join(have)}\n"
                f"Projects: {', '.join(f'{k} ({st}, cycle {f})' for k, st, f in projects) or 'none'}\n"
                f"Treasury: {info.fmt(await Ledger.balance(s, info.treasury_id))}"
            )
        await reply(ctx, msg)

    @gov.duet(
        name="representative",
        description="Appoint the country's representative (admin)",
    )
    async def representative(
        self, ctx: Context, *, member: rcrd.Member | None = None
    ) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await government.set_representative(s, info, member.id if member else None)
        await reply(ctx, f"✅ Representative: {member.mention if member else 'vacant'}")

    @gov.duet(
        name="type",
        description="Change the government system: appointed or elected (admin)",
    )
    async def government_type(self, ctx: Context, *, gtype: str) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await politics.set_government_type(
                s, info, await self.eco.rules(s, info), gtype
            )
        await reply(ctx, f"✅ Government system: **{gtype}**.")

    @government_type.autocomplete("gtype")
    async def government_type_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            (
                (value.title(), value)
                for value in (
                    GovernmentType.APPOINTED.value,
                    GovernmentType.ELECTED.value,
                )
            ),
        )

    # ---- decrees (condiciones of the country: hours, shifts, fees…)
    @gov.group("decrees", fallback="list")
    async def decrees(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rules = await self.eco.rules(s, info)
            lines = [
                f"`{k}` = **{describe(spec, rules[k], info.fmt)}**{'' if rules.is_set(k) else ' (default)'} — {spec.description}"
                for k, spec in rules.specs.items()
            ]
        for i in range(0, len(lines), 12):
            await reply(ctx, "\n".join(lines[i : i + 12]))

    @decrees.duet(
        name="set", description="Set a country rule, e.g. labor.max_hours_per_cycle 6"
    )
    async def decree(self, ctx: Context, key: str, *, value: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            rules = await self.eco.rules(s, info)
            spec = rules.spec(key)
            parsed = parse_rule(spec, value, info.decimals)
            await set_rule(
                s, info.id, key, parsed, author_id=ctx.author.id, cycle=info.cycle_now()
            )
            msg = f"📜 Decree `{key}` = **{describe(spec, parsed, info.fmt)}**. It takes effect immediately, including for existing contracts."
        await reply(ctx, msg)

    @decree.autocomplete("key")
    async def decree_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.rule_choices(interaction, current)

    @decrees.duet(name="reset", description="Reset a decree to its default value")
    async def decree_reset(self, ctx: Context, *, key: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await reset_rule(
                s, info.id, key, author_id=ctx.author.id, cycle=info.cycle_now()
            )
        await reply(ctx, f"✅ `{key}` reset to its default.")

    @decree_reset.autocomplete("key")
    async def decree_reset_key_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.rule_choices(interaction, current)

    @decrees.duet(name="logs", description="View decree history")
    async def decree_log(self, ctx: Context, *, limit: int = 10) -> None:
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
                f"Cycle {c}: `{k}` {o} → {n} ({v}, <@{a}>)" for k, o, n, v, c, a in rows
            )
            or "No changes recorded.",
        )

    # ---- elecciones
    @gov.group("elections", "Start an election (government elected)", fallback="start")
    async def elections(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            if info.representative_id != ctx.author.id:
                await self.eco.require_admin(ctx)
            eid = await politics.start_election(s, info, await self.eco.rules(s, info))
        await reply(
            ctx,
            f"🗳️ Election #{eid} is open. Register with `gov candidate` and vote with `gov vote`.",
        )

    @elections.duet(name="status", description="Current election status")
    async def election_status(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            lines = await politics.election_lines(s, info.id)
        await reply(ctx, "\n".join(lines))

    @elections.duet(name="candidate", description="Run as a candidate")
    async def election_candidate(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.register_candidate(s, info.id, cid)
        await reply(ctx, "✅ Your candidacy has been registered.")

    @elections.duet(
        name="vote",
        description="Vote for a candidate (secret ballot; one vote per citizen)",
    )
    async def vote(self, ctx: Context, candidate: rcrd.Member) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.vote_candidate(s, info.id, cid, candidate.id)
        await reply(ctx, "✅ Your vote has been recorded.")

    # ---- referendums
    @gov.group("proposals", "Open and recent referendums", fallback="list")
    async def proposals(self, ctx: Context) -> None:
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
            "\n".join(f"`#{i}` {t} — {st}, until cycle {e}" for i, t, st, e in rows)
            or "There are no proposals.",
        )

    @proposals.duet(
        name="decree", description="Submit a decree to a citizen referendum"
    )
    async def proposal_decree(self, ctx: Context, key: str, *, value: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            pid = await politics.create_proposal(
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
            f"🗳️ Referendum #{pid} is open. Vote with `gov proposals vote {pid} True/False`.",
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
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            pid = await politics.create_proposal(
                s,
                info,
                await self.eco.rules(s, info),
                kind="policy_toggle",
                policy_id=policy_id,
                active=active,
                title=f"policy #{policy_id} {'on' if active else 'off'}",
                proposer=ctx.author.id,
            )
        await reply(ctx, f"🗳️ Referendum #{pid} open.")

    @proposals.duet(name="vote", description="Vote on a proposal (True = in favor)")
    async def proposal_vote(
        self, ctx: Context, proposal_id: int, *, approve: bool
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            cid, _ = await self.actor(s, info, ctx)
            await politics.vote_proposal(s, info.id, proposal_id, cid, approve)
        await reply(ctx, "✅ Your vote has been recorded.")

    # ---- desarrollo
    @gov.group("sectors", "Sector catalogue and costs", fallback="list")
    async def sectors(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            have = await countries.unlocked_sectors(s, info.id)
            sectors = await catalog.get_sectors(s)
            points = await government.development_points(s, info.id)
            goods = await catalog.get_goods(s)
            recipes = await catalog.get_recipes(s)
            milestones = await catalog.get_milestones(s)
        await ctx.respond(
            components=SectorGuide(
                ctx.author.id, sectors, have, points, goods, recipes, milestones
            ).render(),
            flags=COMPONENTS_V2,
            ephemeral=True,
        )

    @sectors.duet(name="unlock", description="Unlock a sector with Development Points")
    async def sectors_unlock(self, ctx: Context, *, sector: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            cost = await government.unlock_sector(s, info, sector)
        await reply(
            ctx,
            f"✅ Sector `{sector}` unlocked (−{cost} pts). Authorize companies with `gov sectors license`.",
        )

    @sectors_unlock.autocomplete("sector")
    async def unlock_sector_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.sector_choices(interaction, current, unlocked_only=False)

    @sectors.duet(name="projects", description="National project catalogue")
    async def sectors_projects(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            projects = await catalog.get_projects(s)
        await reply(
            ctx,
            "\n".join(
                f"`{k}` {p.name}: {info.fmt(p.cost_major * 10**info.decimals)} + {p.cost_points} pts, {p.duration_cycles} cycles, bonus production {p.production_bonus}, freight −{p.freight_discount}, trade {'yes' if p.trade_enabled else 'no'}"
                for k, p in projects.items()
            ),
        )

    @gov.group("projects", "Start a national development project")
    async def projects(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            await self.eco.country(s, ctx)
            projects = await catalog.get_projects(s)
        await reply(ctx, "\n".join(f"`{k}` {p.name}" for k, p in projects.items()))

    @projects.duet(name="start", description="Start a domestic development project")
    async def project_start(self, ctx: Context, *, key: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            cycles = await government.start_project(
                s, info, key, info.cycle_now(), ctx.author.id
            )
        await reply(
            ctx, f"🏗️ Project `{key}` started; it will finish in {cycles} cycles."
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
        await reply(ctx, f"✅ License for `{sector}` granted to company #{company_id}.")

    @license.autocomplete("sector")
    async def license_sector_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return await self.sector_choices(interaction, current)

    @sectors.duet(name="fund", description="Fund a public company from the Treasury")
    async def fund(self, ctx: Context, company_id: int, *, amount: str) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            company = await companies.get_company(s, info, company_id)
            if company.company_type is not CompanyType.PUBLIC:
                raise InvalidInput(
                    "Only public companies can receive government funding."
                )
            value = info.parse(amount)
            await Ledger.post(
                s,
                LedgerEntryKind.TRANSFER,
                [
                    Leg(
                        value,
                        LedgerEntryKind.TRANSFER,
                        info.treasury_id,
                        company.account_id,
                        "company",
                        company.id,
                        "public funding",
                    )
                ],
                key=self.eco.key(ctx, "fund"),
                actor_id=ctx.author.id,
            )
        await reply(
            ctx,
            f"✅ Transferred {info.fmt(value)} from the treasury to “{company.name}”.",
        )

    async def _company_id_autocomplete(
        self, interaction: rcrd.Interaction, current: int
    ) -> list[Choice]:
        return await self.company_choices(interaction, current)

    license.autocomplete("company_id")(_company_id_autocomplete)
    fund.autocomplete("company_id")(_company_id_autocomplete)

    # ---- policies
    @gov.group("policies", "List the country's policies", fallback="list")
    async def policies(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = await ps.list_policies(s, info.id)
        await reply(
            ctx,
            "\n".join(
                f"`#{i}` {'🟢' if a else '⚪'} {n} — {sc}, priority {p}, v{v}"
                for i, n, sc, p, v, a in rows
            )
            or "No policies. Try `gov policies wizard` or `gov policies template`.",
        )

    @policies.duet(
        name="scopes", description="Available policy scopes, variables, and effects"
    )
    async def scopes(self, ctx: Context) -> None:
        lines = [
            f"**{k}** — {v.description}: {', '.join(v.variables)}"
            for k, v in SCOPES.items()
        ]
        await reply(
            ctx,
            "\n".join(lines)
            + "\nEffects: tax, tariff, subsidy, prohibit, limit, exempt. Templates: "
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
            f"✅ Policy `#{pid}` created from template `{template}`: {ps.TEMPLATES[template][2]}",
        )

    @policy_template.autocomplete("template")
    async def policy_template_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            ((f"{key}: {value[2]}", key) for key, value in ps.TEMPLATES.items()),
        )

    @policies.duet(
        name="add",
        description="Create a policy from validated JSON (no code execution)",
    )
    async def policy_add(
        self, ctx: Context, name: str, scope: str, priority: int, *, definition: str
    ) -> None:
        """Amounts are in minor currency units. See `gov scopes` and `docs/POLICIES.md`."""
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
        await reply(ctx, f"✅ Policy `#{pid}` created and enabled.")

    @policy_add.autocomplete("scope")
    async def policy_scope_autocomplete(
        self, interaction: rcrd.Interaction, current: str
    ) -> list[Choice]:
        return matching_choices(
            current,
            ((f"{key}: {value.description}", key) for key, value in SCOPES.items()),
        )

    @policies.duet(
        name="edit", description="Edit a policy definition (creates a new version)"
    )
    async def policy_edit(
        self, ctx: Context, policy_id: int, *, definition: str
    ) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            v = await ps.edit_policy(
                s, info.id, policy_id, definition=definition, author_id=ctx.author.id
            )
        await reply(ctx, f"✅ Policy `#{policy_id}` updated to version {v}.")

    @policies.duet(name="toggle", description="Enable or disable a policy")
    async def policy_toggle(self, ctx: Context, policy_id: int, active: bool) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            await ps.set_active(s, info.id, policy_id, active)
        await reply(
            ctx, f"✅ Policy `#{policy_id}` {'enabled' if active else 'disabled'}."
        )

    @policies.duet(name="rollback", description="Restore an earlier policy version")
    async def policy_rollback(self, ctx: Context, policy_id: int, version: int) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            government.assert_government(info, ctx.author.id)
            v = await ps.rollback_policy(s, info.id, policy_id, version, ctx.author.id)
        await reply(
            ctx,
            f"✅ Restored version {version} of policy `#{policy_id}` as new version {v}.",
        )

    @policies.duet(
        name="simulate",
        description="Simulate a policy with JSON context without enabling it",
    )
    async def policy_simulate(
        self, ctx: Context, policy_id: int, *, context: str
    ) -> None:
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
                raise InvalidInput("Policy not found.")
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
            msg = f"🧪 Simulation of “{p.name}”:\n{ev.explain(info.fmt)}"
        await reply(ctx, msg)
