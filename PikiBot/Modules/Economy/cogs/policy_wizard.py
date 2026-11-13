"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import discord
import msgspec

from PikiBot.API import Context

from ..core.enums import ConditionOperator, PolicyScope, PolicyValueKind
from ..core.errors import EconomyError, InvalidInput
from ..core.money import to_minor
from ..core.policy_engine import EFFECTS_BY_SCOPE, SCOPES, validate_definition
from ..core.policy_store import create_policy
from .base import text_view

if TYPE_CHECKING:
    from .government import GovernmentCog

__all__ = ("open_wizard",)

_OPS = {"=": ConditionOperator.EQ, "==": ConditionOperator.EQ, "!=": ConditionOperator.NE, ">": ConditionOperator.GT, ">=": ConditionOperator.GTE, "<": ConditionOperator.LT, "<=": ConditionOperator.LTE}


def _parse_condition(text: str, scope: str) -> dict[str, Any] | None:
    """Parse ``variable operator value`` (e.g. ``good.category = food``); interpret the value using the variable's type."""
    text = text.strip()
    if not text:
        return None
    parts = text.split(None, 2)
    if len(parts) != 3 or (parts[1] not in _OPS and parts[1] not in (ConditionOperator.IN.value, ConditionOperator.NOT_IN.value)):
        raise InvalidInput("Expected `variable operator value` (operators: = != > >= < <= in not_in).")
    var, op, raw = parts
    vtype = SCOPES[PolicyScope(scope)].variables.get(var)
    if vtype is None:
        raise InvalidInput(f"Variable `{var}` does not exist in scope `{scope}`.")
    operator = _OPS[op] if op in _OPS else ConditionOperator(op)

    def conv(v: str) -> Any:
        v = v.strip()
        if vtype is PolicyValueKind.BOOL:
            normalized = v.lower()
            if normalized in ("true", "yes", "1"):
                return True
            if normalized in ("false", "no", "0"):
                return False
            raise InvalidInput(f"`{v}` is not a valid boolean; use true or false.")
        return v if vtype is PolicyValueKind.STRING else msgspec.json.decode(v)

    value: Any = [conv(v) for v in raw.split(",")] if operator in (ConditionOperator.IN, ConditionOperator.NOT_IN) else conv(raw)
    return {"var": var, "op": operator.value, "value": value}


def _parse_amount(text: str, decimals: int) -> dict[str, Any]:
    """Parse ``5%`` as a rate or ``fixed 12.50`` as a fixed amount in major currency units."""
    t = text.strip().lower()
    if t.endswith("%"):
        return {"rate": str(round(float(t[:-1]) / 100, 6))}
    if t.startswith("fixed"):
        return {"fixed": to_minor(t.removeprefix("fixed").strip(), decimals)}
    raise InvalidInput("Enter an amount as `5%` (rate) or `fixed 12.50` (fixed amount).")


class _EffectModal(discord.ui.Modal):
    def __init__(self, wizard: _Wizard, effect: str) -> None:
        super().__init__(title=f"Policy: {effect} in {wizard.scope}"[:45])
        self.wizard, self.effect = wizard, effect
        self.name_in = discord.ui.TextInput(label="Policy name", max_length=48)
        self.when_in = discord.ui.TextInput(label="Condition (optional): variable operator value", required=False, max_length=120)
        self.param_in = discord.ui.TextInput(label=self._param_label(effect), required=effect != "prohibit", max_length=120)
        self.extra_in = discord.ui.TextInput(label="Extra: etiqueta (o `payer`/`payee` + etiqueta)", required=False, max_length=60)
        for item in (self.name_in, self.when_in, self.param_in, self.extra_in):
            self.add_item(item)

    @staticmethod
    def _param_label(effect: str) -> str:
        return {
            "tax": "Amount: 5% o fixed 12.50", "tariff": "Amount: 5% o fixed 12.50", "subsidy": "Amount: 5% o fixed 12.50",
            "prohibit": "Prohibition message", "limit": "variable max|min value (e.g. unit_price max 50)",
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
                eff.update({"var": var, bound: msgspec.json.decode(value)})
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
        except (EconomyError, ValueError, msgspec.DecodeError, msgspec.ValidationError) as exc:
            await interaction.response.send_message(view=text_view(f"❌ {exc}"), ephemeral=True)
            return
        preview = f"Preview **{w.name}** (scope `{w.scope}`):\n```json\n{msgspec.json.encode(w.definition).decode('utf-8')}\n```Create this policy?"
        await interaction.response.send_message(view=_Confirm(w, preview), ephemeral=True)


class _Confirm(discord.ui.LayoutView):
    def __init__(self, wizard: _Wizard, preview: str) -> None:
        super().__init__(timeout=180)
        self.wizard = wizard
        self.add_item(discord.ui.TextDisplay(preview))
        self.add_item(_ConfirmActions(self))

    async def create_policy(self, interaction: discord.Interaction) -> None:
        w = self.wizard
        try:
            async with w.cog.eco.session(w.ctx) as s:
                info = await w.cog.eco.country(s, w.ctx)
                pid = await create_policy(s, w.cog.eco.settings, info.id, name=w.name, scope=w.scope, priority=0, definition=w.definition, author_id=interaction.user.id)
        except EconomyError as exc:
            await interaction.response.edit_message(view=text_view(f"❌ {exc}"))
            return
        await interaction.response.edit_message(view=text_view(f"✅ Policy `#{pid}` “{w.name}” created and enabled. Change its priority with `gov policies edit`."))

    async def cancel_policy(self, interaction: discord.Interaction) -> None:
        await interaction.response.edit_message(view=text_view("Cancelled."))


class _ConfirmActions(discord.ui.ActionRow):
    def __init__(self, confirmation: _Confirm) -> None:
        self.confirmation = confirmation
        super().__init__()

    @discord.ui.button(label="Create", style=discord.ButtonStyle.success, custom_id="policy:create")
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button["_ConfirmActions"]) -> None:
        await self.confirmation.create_policy(interaction)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, custom_id="policy:cancel")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button["_ConfirmActions"]) -> None:
        await self.confirmation.cancel_policy(interaction)


class _ScopeSelectRow(discord.ui.ActionRow):
    def __init__(self, wizard: _Wizard) -> None:
        self.wizard = wizard
        super().__init__()
        self.scope_select.options = [
            discord.SelectOption(label=key, description=value.description[:90])
            for key, value in SCOPES.items()
        ]

    @discord.ui.select(placeholder="1) Where does it apply?")
    async def scope_select(self, interaction: discord.Interaction, select: discord.ui.Select["_ScopeSelectRow"]) -> None:
        await self.wizard._on_scope(interaction, select.values[0])


class _EffectSelectRow(discord.ui.ActionRow):
    def __init__(self, wizard: _Wizard) -> None:
        self.wizard = wizard
        super().__init__()
        self.effect_select.options = [discord.SelectOption(label=effect.value) for effect in EFFECTS_BY_SCOPE[PolicyScope(wizard.scope)]]

    @discord.ui.select(placeholder="2) What effect?")
    async def effect_select(self, interaction: discord.Interaction, select: discord.ui.Select["_EffectSelectRow"]) -> None:
        await self.wizard._on_effect(interaction, select.values[0])


class _Wizard(discord.ui.LayoutView):
    """Wizard steps: choose a scope, choose an effect, fill in the form, and review before creating."""

    def __init__(self, cog: GovernmentCog, ctx: Context, decimals: int) -> None:
        super().__init__(timeout=300)
        self.cog, self.ctx, self.decimals = cog, ctx, decimals
        self.scope = ""
        self.name = ""
        self.definition: dict[str, Any] = {}
        self.add_item(discord.ui.TextDisplay("Choose a policy scope, then choose an effect."))
        self.add_item(_ScopeSelectRow(self))

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.ctx.author.id

    async def _on_scope(self, interaction: discord.Interaction, scope: str) -> None:
        self.scope = scope
        self.clear_items()
        self.add_item(discord.ui.TextDisplay(f"Scope `{self.scope}`. Choose an effect:"))
        self.add_item(_EffectSelectRow(self))
        await interaction.response.edit_message(view=self)

    async def _on_effect(self, interaction: discord.Interaction, effect: str) -> None:
        await interaction.response.send_modal(_EffectModal(self, effect))


async def open_wizard(cog: GovernmentCog, ctx: Context, decimals: int) -> None:
    await ctx.send(view=_Wizard(cog, ctx, decimals))
