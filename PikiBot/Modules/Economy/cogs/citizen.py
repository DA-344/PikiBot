class CitizenCog(EcoCog, name="Economy"):
    """Citizenship, accounts, statistics, and rankings."""
    
    @eco_group.command(name="join", description="Register (or return) as a citizen")
    async def join(self, ctx: Context) -> None:
        async with self.eco.session(ctx) as s:
            info = await self.eco.country(s, ctx)
            await countries.register_citizen(s, info, await self.eco.rules(s, info), ctx.author.id)
        await reply(ctx, "✅ You are now a citizen. Look for a job (`company jobs`) or create a company (`company create`).")
