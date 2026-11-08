import discord
from typing import Any
import json
from .errors import InvalidInput, EconomyError
from .schemas import create_policy

class _EffectModal(discord.ui.Modal):
    def __init__(self, wizard: _Wizard, effect: str) -> None:
        super().__init__(title=f"Policy: {effect} in {wizard.scope}"[:45])
        self.wizard, self.effect = wizard, effect
        self.name_in = discord.ui.TextInput(label="Policy Name", max_length=48)
        self.when_in = discord.ui.TextInput(label="Condition (optional): variable operator value", required=False, max_length=120)
        self.param_in = discord.ui.TextInput(label=self._param_label(effect), required=effect != "prohibit", max_length=120)
        self.extra_in = discord.ui.TextInput(label="Extra: tag (or `payer`/`payee` + tag)", required=False, max_length=60)
        for item in (self.name_in, self.when_in, self.param_in, self.extra_in):
            self.add_item(item)

    @staticmethod
    def _param_label(effect: str) -> str:
        return {
            "tax": "Amount: 5% or fixed 12.50", "tariff": "Amount: 5% or fixed 12.50", "subsidy": "Amount: 5% or fixed 12.50",
            "prohibit": "Prohibition message", "limit": "variable max|min value (e.g., unit_price max 50)",
            "exempt": "Tags to exempt (comma-separated)",
        }[effect]

    async def on_submit(self, interaction: discord.Interaction) -> None:
        w, decimals = self.wizard, self.wizard.decimals
        try:
            eff: dict[str, Any] = {"type": self.effect}
            p, extra = self.param_in.value.strip(), self.extra_in.value.strip().split()
            if self.effect in ("tax", "tariff", "subsidy"):
                eff.update(_parse_amount(p, decimals))
                for token in extra:
                    if token in ("payer", "payee") and self.effect == "tax":
                        eff["borne_by"] = token
                    else:
                        eff["tag"] = token
            elif self.effect == "prohibit":
                eff["message"] = p or "Prohibited by policy"
            elif self.effect == "limit":
                var, bound, value = p.split()
                eff.update({"var": var, bound: json.loads(value)})
            else:
                eff["tags"] = [t.strip() for t in p.split(",") if t.strip()]
            definition: dict[str, Any] = {"effects": [eff]}
            cond = _parse_condition(self.when_in.value, w.scope)
            if cond:
                definition["when"] = cond
            errors = validate_definition(w.scope, definition)
            if errors:
                raise InvalidInput("\n".join(errors))
            w.name, w.definition = self.name_in.value.strip(), definition
        except (EconomyError, ValueError, json.JSONDecodeError) as exc:
            await interaction.response.send_message(f"❌ {exc}", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Preview of **{w.name}** (scope `{w.scope}`):\n```json\n{json.dumps(w.definition, ensure_ascii=False, indent=1)}\n```Create the policy?",
            view=_Confirm(w), ephemeral=True,
        )

class _Confirm(discord.ui.View):
    def __init__(self, wizard: _Wizard) -> None:
        super().__init__(timeout=180)
        self.wizard = wizard

    @discord.ui.button(label="Create", style=discord.ButtonStyle.success)
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        w = self.wizard
        try:
            async with w.cog.eco.session(w.ctx) as s:
                info = await w.cog.eco.country(s, w.ctx)
                pid = await create_policy(s, w.cog.eco.settings, info.id, name=w.name, scope=w.scope, priority=0, definition=w.definition, author_id=interaction.user.id)
        except EconomyError as exc:
            await interaction.response.edit_message(content=f"❌ {exc}", view=None)
            return
        await interaction.response.edit_message(content=f"✅ Policy `#{pid}` «{w.name}» created and active. Adjust its priority with `gov policy-edit`.", view=None)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        await interaction.response.edit_message(content="Cancelled.", view=None)

class _Wizard(discord.ui.View):
    """Step 1: scope. Step 2: effect. Step 3: form. Step 4: preview and confirmation."""

    def __init__(self, cog: GovernmentCog, ctx: Context, decimals: int) -> None:
        super().__init__(timeout=300)
        self.cog, self.ctx, self.decimals = cog, ctx, decimals
        self.scope = ""
        self.name = ""
        self.definition: dict[str, Any] = {}
        select = discord.ui.Select(placeholder="1) Where does it apply?", options=[discord.SelectOption(label=k, description=v.description[:90]) for k, v in SCOPES.items()])
        select.callback = self._on_scope  # type: ignore[assignment]
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.ctx.author.id

    async def _on_scope(self, interaction: discord.Interaction) -> None:
        self.scope = interaction.data["values"][0]  # type: ignore[index]
        self.clear_items()
        select = discord.ui.Select(placeholder="2) What effect?", options=[discord.SelectOption(label=e) for e in _EFFECTS[self.scope]])
        select.callback = self._on_effect  # type: ignore[assignment]
        self.add_item(select)
        await interaction.response.edit_message(content=f"Scope `{self.scope}`. Choose the effect:", view=self)

    async def _on_effect(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_EffectModal(self, interaction.data["values"][0]))  # type: ignore[index]
