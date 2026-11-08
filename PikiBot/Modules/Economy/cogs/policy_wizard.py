"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import discord

from PikiBot.API import Context

from ..core.errors import EconomyError, InvalidInput
from ..core.money import to_minor
from ..core.policy_engine import SCOPES, validate_definition
from ..core.policy_store import create_policy

if TYPE_CHECKING:
    from .government import GovernmentCog

__all__ = ("open_wizard",)

_EFFECTS = {
    "transaction": ["tax", "subsidy", "prohibit", "limit", "exempt"],
    "import": ["tariff", "prohibit", "limit", "exempt"],
    "export": ["tariff", "prohibit", "limit", "exempt"],
    "company_period": ["tax", "subsidy", "prohibit", "limit", "exempt"],
    "labor": ["tax", "subsidy", "prohibit", "limit", "exempt"],
    "activity": ["prohibit", "limit", "exempt"],
}
_OPS = {"=": "eq", "==": "eq", "!=": "ne", ">": "gt", ">=": "gte", "<": "lt", "<=": "lte"}


def _parse_condition(text: str, scope: str) -> dict[str, Any] | None:
    """``variable operador valor`` (p. ej. ``good.category = food``); el valor se interpreta según el tipo de la variable."""
    text = text.strip()
    if not text:
        return None
    parts = text.split(None, 2)
    if len(parts) != 3 or parts[1] not in _OPS and parts[1] not in ("in", "not_in"):
        raise InvalidInput("Condición: `variable operador valor` (operadores: = != > >= < <= in not_in).")
    var, op, raw = parts
    vtype = SCOPES[scope].variables.get(var)
    if vtype is None:
        raise InvalidInput(f"Variable `{var}` inexistente en `{scope}`.")
    op = _OPS.get(op, op)

    def conv(v: str) -> Any:
        v = v.strip()
        if vtype == "bool":
            return v.lower() in ("true", "si", "sí", "1", "yes")
        return v if vtype == "string" else json.loads(v)

    value: Any = [conv(v) for v in raw.split(",")] if op in ("in", "not_in") else conv(raw)
    return {"var": var, "op": op, "value": value}


def _parse_amount(text: str, decimals: int) -> dict[str, Any]:
    """``5%`` → tasa; ``fixed 12.50`` → importe fijo en unidades mayores."""
    t = text.strip().lower()
    if t.endswith("%"):
        return {"rate": str(round(float(t[:-1]) / 100, 6))}
    if t.startswith("fixed"):
        return {"fixed": to_minor(t.removeprefix("fixed").strip(), decimals)}
    raise InvalidInput("Importe: `5%` (tasa) o `fixed 12.50` (fijo).")


class _EffectModal(discord.ui.Modal):
    def __init__(self, wizard: _Wizard, effect: str) -> None:
        super().__init__(title=f"Política: {effect} en {wizard.scope}"[:45])
        self.wizard, self.effect = wizard, effect
        self.name_in = discord.ui.TextInput(label="Nombre de la política", max_length=48)
        self.when_in = discord.ui.TextInput(label="Condición (opcional): variable operador valor", required=False, max_length=120)
        self.param_in = discord.ui.TextInput(label=self._param_label(effect), required=effect != "prohibit", max_length=120)
        self.extra_in = discord.ui.TextInput(label="Extra: etiqueta (o `payer`/`payee` + etiqueta)", required=False, max_length=60)
        for item in (self.name_in, self.when_in, self.param_in, self.extra_in):
            self.add_item(item)

    @staticmethod
    def _param_label(effect: str) -> str:
        return {
            "tax": "Importe: 5% o fixed 12.50", "tariff": "Importe: 5% o fixed 12.50", "subsidy": "Importe: 5% o fixed 12.50",
            "prohibit": "Mensaje de prohibición", "limit": "variable max|min valor (p. ej. unit_price max 50)",
            "exempt": "Etiquetas a eximir (separadas por coma)",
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
                eff["message"] = p or "Prohibido por política"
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
            f"Vista previa de **{w.name}** (ámbito `{w.scope}`):\n```json\n{json.dumps(w.definition, ensure_ascii=False, indent=1)}\n```¿Crear la política?",
            view=_Confirm(w), ephemeral=True,
        )


class _Confirm(discord.ui.View):
    def __init__(self, wizard: _Wizard) -> None:
        super().__init__(timeout=180)
        self.wizard = wizard

    @discord.ui.button(label="Crear", style=discord.ButtonStyle.success)
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        w = self.wizard
        try:
            async with w.cog.eco.session(w.ctx) as s:
                info = await w.cog.eco.country(s, w.ctx)
                pid = await create_policy(s, w.cog.eco.settings, info.id, name=w.name, scope=w.scope, priority=0, definition=w.definition, author_id=interaction.user.id)
        except EconomyError as exc:
            await interaction.response.edit_message(content=f"❌ {exc}", view=None)
            return
        await interaction.response.edit_message(content=f"✅ Política `#{pid}` «{w.name}» creada y activa. Ajusta su prioridad con `gov policy-edit`.", view=None)

    @discord.ui.button(label="Cancelar", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button[Any]) -> None:
        await interaction.response.edit_message(content="Cancelado.", view=None)


class _Wizard(discord.ui.View):
    """Paso 1: ámbito. Paso 2: efecto. Paso 3: formulario. Paso 4: vista previa y confirmación."""

    def __init__(self, cog: GovernmentCog, ctx: Context, decimals: int) -> None:
        super().__init__(timeout=300)
        self.cog, self.ctx, self.decimals = cog, ctx, decimals
        self.scope = ""
        self.name = ""
        self.definition: dict[str, Any] = {}
        select = discord.ui.Select(placeholder="1) ¿Dónde se aplica?", options=[discord.SelectOption(label=k, description=v.description[:90]) for k, v in SCOPES.items()])
        select.callback = self._on_scope  # type: ignore[assignment]
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.ctx.author.id

    async def _on_scope(self, interaction: discord.Interaction) -> None:
        self.scope = interaction.data["values"][0]  # type: ignore[index]
        self.clear_items()
        select = discord.ui.Select(placeholder="2) ¿Qué efecto?", options=[discord.SelectOption(label=e) for e in _EFFECTS[self.scope]])
        select.callback = self._on_effect  # type: ignore[assignment]
        self.add_item(select)
        await interaction.response.edit_message(content=f"Ámbito `{self.scope}`. Elige el efecto:", view=self)

    async def _on_effect(self, interaction: discord.Interaction) -> None:
        await interaction.response.send_modal(_EffectModal(self, interaction.data["values"][0]))  # type: ignore[index]


async def open_wizard(cog: GovernmentCog, ctx: Context, decimals: int) -> None:
    await ctx.send("🧙 **Asistente de políticas** — para reglas con varias condiciones usa `gov policy-add` con JSON.", view=_Wizard(cog, ctx, decimals))
