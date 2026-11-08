"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import discord
import msgspec
from discord.ext import commands
from sqlalchemy import func, select

from PikiBot.API import Context, Database, hybrid_group

from ..core.errors import InvalidInput
from ..core.ledger import Ledger, Leg
from ..core.models import Citizen, Company, Employment, FraudFlag
from ..domain import countries, stats
from .base import EcoCog, reply


class CitizenCog(EcoCog, name="Economy"):
    """Ciudadanía, cuentas, estadísticas y clasificaciones."""

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        """Si un ciudadano abandona el servidor se suspende su participación (conserva cuenta y propiedades)."""
        from ..core.models import Country

        async with Database.acquire() as s:
            cid = (await s.execute(select(Country.id).where(Country.guild_id == member.guild.id))).scalar_one_or_none()
            if cid is not None:
                await countries.deactivate_citizen(s, cid, member.id)

    @hybrid_group(name="eco", description="Economía del servidor", fallback="info", invoke_without_command=True)
    async def eco_group(self, ctx: Context) -> None:
        """Resumen económico del país."""
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            last = await stats.latest_snapshot(s, info.id)
            citizens = (await s.execute(select(func.count()).select_from(Citizen).where(Citizen.country_id == info.id, Citizen.active.is_(True)))).scalar_one()
            companies = (await s.execute(select(func.count()).select_from(Company).where(Company.country_id == info.id, Company.active.is_(True)))).scalar_one()
            employed = (await s.execute(select(func.count(func.distinct(Employment.citizen_id))).join(Company, Company.id == Employment.company_id).where(Company.country_id == info.id, Employment.active.is_(True)))).scalar_one()
            msg = (
                f"🏛️ **{info.name}** — {info.code} ({info.symbol}) · ciclo de {info.cycle_seconds // 3600} h · ciclo actual {info.cycle_now()}\n"
                f"Gobierno: {info.government_type} · Ciudadanos {citizens} · Empresas {companies} · Empleados {employed}\n"
                f"Oferta monetaria {info.fmt(await Ledger.supply(s, info.currency_id))} · Tesoro {info.fmt(await Ledger.balance(s, info.treasury_id))}"
            )
            if last:
                msg += (
                    f"\n📊 Ciclo {last.cycle}: PIB {info.fmt(last.gdp)} ({last.gdp_growth_pct:+.2f}%) · inflación {last.inflation_pct:+.2f}% · "
                    f"paro {last.unemployment_pct:.1f}% · poder adquisitivo {last.purchasing_power:.1f}"
                )
        await reply(ctx, msg)

    @eco_group.command(name="found", description="Funda la economía del servidor (admin)")
    async def found(
        self, ctx: Context, name: str, code: str, symbol: str, decimals: int = 2, cycle_hours: int = 24, currency_name: str | None = None
    ) -> None:
        """Funda el país: nombre, código de moneda (ej. PKB), símbolo, decimales y duración del ciclo/día en horas (inmutable)."""
        await self.eco.require_admin(ctx)
        if ctx.guild is None:
            raise InvalidInput("Solo en servidores.")
        code = code.upper()
        async with self.eco.session(ctx) as s:
            info = await countries.found_country(
                s, self.eco.settings, guild_id=ctx.guild.id, name=name, code=code, symbol=symbol, decimals=decimals,
                currency_name=currency_name or code, cycle_hours=cycle_hours,
            )
            msg = (
                f"✅ Economía de **{info.name}** fundada con moneda {info.code} ({info.symbol}); el día económico dura {cycle_hours} h.\n"
                "Todos los datos de este país quedan aislados por servidor. Siguientes pasos: `eco join`, `gov representative`, `eco mint` y `gov decrees`."
            )
        await reply(ctx, msg)

    @eco_group.command(name="join", description="Regístrate (o vuelve) como ciudadano")
    async def join(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await countries.register_citizen(s, info, await self.eco.rules(s, info), ctx.author.id)
        await reply(ctx, "✅ Eres ciudadano. Busca trabajo (`company jobs`) o funda una empresa (`company create`).")

    @eco_group.command(name="balance", description="Consulta tu saldo")
    async def balance(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, acc = await self.actor(s, info, ctx)
            msg = f"💰 Saldo: **{info.fmt(await Ledger.balance(s, acc))}**"
        await reply(ctx, msg)

    @eco_group.command(name="history", description="Tus últimos movimientos")
    async def history(self, ctx: Context, limit: int = 10) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, acc = await self.actor(s, info, ctx)
            rows = await Ledger.history(s, acc, max(1, min(limit, 20)))
            lines = [f"`#{r.id}` {r.created_at:%d/%m %H:%M} {r.kind:<10} {info.fmt(r.signed_amount):>14} {r.memo or ''}" for r in rows]
        await reply(ctx, "📜 **Movimientos**\n" + ("\n".join(lines) if lines else "Sin movimientos."))

    @eco_group.command(name="pay", description="Transfiere dinero a otro ciudadano")
    async def pay(self, ctx: Context, member: discord.Member, amount: str, memo: str = "") -> None:
        if member.id == ctx.author.id:
            raise InvalidInput("No puedes pagarte a ti mismo.")
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            _, src = await self.actor(s, info, ctx)
            _, dst = await countries.get_citizen(s, info, member.id)
            value = info.parse(amount)
            await Ledger.post(s, "transfer", [Leg(value, "transfer", src, dst, memo=memo or None)], key=self.eco.key(ctx, "pay"), actor_id=ctx.author.id)
            msg = f"✅ Enviaste {info.fmt(value)} a {member.display_name}."
        await reply(ctx, msg)

    @eco_group.command(name="mint", description="Emite dinero hacia el Tesoro (admin, limitado por ciclo)")
    async def mint(self, ctx: Context, amount: str, reason: str = "emisión") -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            value = info.parse(amount)
            await countries.mint(s, self.eco.settings, info, amount=value, actor_id=ctx.author.id, reason=reason,
                                 unlimited=await self.bot.is_owner(ctx.author), key=self.eco.key(ctx, "mint"))
            msg = f"🏦 Emitidos {info.fmt(value)} al Tesoro. Motivo: {reason}"
        await reply(ctx, msg)

    @eco_group.command(name="audit", description="Concilia saldos con el libro mayor (admin)")
    async def audit(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            problems = await Ledger.reconcile(s, info.currency_id)
        await reply(ctx, "✅ Libro mayor consistente." if not problems else "⚠️ Discrepancias:\n" + "\n".join(problems[:15]))

    @eco_group.command(name="stats", description="Indicadores del último ciclo cerrado")
    async def stats_cmd(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            d = await stats.latest_snapshot(s, info.id)
            if not d:
                raise InvalidInput("Aún no hay ciclos cerrados con estadísticas.")
            f = info.fmt
            msg = (
                f"📊 **Ciclo {d.cycle}** (valores simulados)\n"
                f"PIB {f(d.gdp)} ({d.gdp_growth_pct:+.2f}%) · productividad {f(d.productivity)}/empleado · diversidad {d.diversity} bienes\n"
                f"Precios: índice {d.price_index:.2f} · inflación {d.inflation_pct:+.2f}% · poder adquisitivo {d.purchasing_power:.1f}\n"
                f"Empleo: {d.employed}/{d.population} · paro {d.unemployment_pct:.1f}%\n"
                f"Comercio: nacional {f(d.domestic_volume)} · exportaciones {f(d.exports)} · importaciones {f(d.imports)}\n"
                f"Finanzas: tesoro {f(d.treasury)} · deuda {f(d.debt)} · recaudación {f(d.tax_revenue)} · oferta monetaria {f(d.supply)}"
            )
        await reply(ctx, msg)

    @eco_group.command(name="ranking", description="Clasificación de países por un criterio")
    async def ranking(self, ctx: Context, criterion: str = "gdp") -> None:
        async with self.eco.session(ctx) as s:
            rows = await stats.ranking(s, criterion)
        title = stats.RANKINGS[criterion][0]
        lines = [f"{i}. **{n}** ({c}) — {v:,.2f}" for i, (n, c, v) in enumerate(rows, 1)]
        await reply(ctx, f"🏆 **{title}**\n" + ("\n".join(lines) or "Aún no hay datos.") + f"\nCriterios: {', '.join(stats.RANKINGS)}")

    @eco_group.command(name="diagnostics", description="Desigualdad, concentración y velocidad del dinero (admin)")
    async def diagnostics(self, ctx: Context) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            d = await stats.diagnostics(s, info)
        await reply(ctx, f"🩺 Ciudadanos {d['citizens']} · Gini {d['gini']} · 10% más rico posee {d['top10_share'] * 100:.1f}% · velocidad del dinero {d['money_velocity']} · oferta {info.fmt(d['supply'])}")

    @eco_group.command(name="flags", description="Señales de posible abuso pendientes de revisión (admin)")
    async def flags(self, ctx: Context, limit: int = 10) -> None:
        await self.eco.require_admin(ctx)
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            rows = (await s.execute(select(FraudFlag.id, FraudFlag.cycle, FraudFlag.kind, FraudFlag.detail).where(FraudFlag.country_id == info.id, FraudFlag.reviewed.is_(False)).order_by(FraudFlag.id.desc()).limit(min(limit, 20)))).all()
        await reply(ctx, "\n".join(f"`#{i}` ciclo {c} {k}: {msgspec.to_builtins(d)}" for i, c, k, d in rows) or "Sin señales pendientes.")
