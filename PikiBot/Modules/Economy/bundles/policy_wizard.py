"""
PikiBot Noncommercial License 1.1.0

(c) Copyright 2026-present, DA-344
"""

from __future__ import annotations

from time import time
from typing import Any
from uuid import uuid4

import msgspec
import rcrd

from PikiBot.API import Context

from ..core.enums import ConditionOperator, PolicyScope, PolicyValueKind
from ..core.errors import EconomyError, InvalidInput
from ..core.i18n import tr, tr_value
from ..core.money import to_minor
from ..core.policy_engine import EFFECTS_BY_SCOPE, SCOPES, validate_definition
from ..core.policy_store import create_policy
from ..domain.government import assert_government
from .base import (
    COMPONENTS_V2,
    EcoBundle,
    component_state,
    economy_card,
    respond_error,
)

__all__ = ("open_wizard",)

_OPS = {
    "=": ConditionOperator.EQ,
    "==": ConditionOperator.EQ,
    "!=": ConditionOperator.NE,
    ">": ConditionOperator.GT,
    ">=": ConditionOperator.GTE,
    "<": ConditionOperator.LT,
    "<=": ConditionOperator.LTE,
}


def _parse_condition(text: str, scope: str) -> dict[str, Any] | None:
    """Parse ``variable operator value`` (e.g. ``good.category = food``); interpret the value using the variable's type."""
    text = text.strip()
    if not text:
        return None
    parts = text.split(None, 2)
    if len(parts) != 3 or (
        parts[1] not in _OPS
        and parts[1] not in (ConditionOperator.IN.value, ConditionOperator.NOT_IN.value)
    ):
        raise InvalidInput(
            tr(
                "Expected `variable operator value` (operators: = != > >= < <= in not_in)."
            )
        )
    var, op, raw = parts
    vtype = SCOPES[PolicyScope(scope)].variables.get(var)
    if vtype is None:
        raise InvalidInput(
            tr(
                "Variable `{var}` does not exist in scope `{scope}`.",
                var=var,
                scope=scope,
            )
        )
    operator = _OPS[op] if op in _OPS else ConditionOperator(op)

    def conv(v: str) -> Any:
        v = v.strip()
        if vtype is PolicyValueKind.BOOL:
            normalized = v.lower()
            if normalized in ("true", "yes", "1"):
                return True
            if normalized in ("false", "no", "0"):
                return False
            raise InvalidInput(
                tr("`{value}` is not a valid boolean; use true or false.", value=v)
            )
        return v if vtype is PolicyValueKind.STRING else msgspec.json.decode(v)

    value: Any = (
        [conv(v) for v in raw.split(",")]
        if operator in (ConditionOperator.IN, ConditionOperator.NOT_IN)
        else conv(raw)
    )
    return {"var": var, "op": operator.value, "value": value}


def _parse_amount(text: str, decimals: int) -> dict[str, Any]:
    """Parse ``5%`` as a rate or ``fixed 12.50`` as a fixed amount in major currency units."""
    t = text.strip().lower()
    if t.endswith("%"):
        return {"rate": str(round(float(t[:-1]) / 100, 6))}
    if t.startswith("fixed"):
        return {"fixed": to_minor(t.removeprefix("fixed").strip(), decimals)}
    raise InvalidInput(
        tr("Enter an amount as `5%` (rate) or `fixed 12.50` (fixed amount).")
    )


def _effect_fields(effect: str) -> list[rcrd.Label]:
    param_label = {
        "tax": tr("Amount: 5% or fixed 12.50"),
        "tariff": tr("Amount: 5% or fixed 12.50"),
        "subsidy": tr("Amount: 5% or fixed 12.50"),
        "prohibit": tr("Prohibition message"),
        "limit": tr("Variable, max/min and value"),
        "exempt": tr("Tags to exempt (comma-separated)"),
    }[effect]
    return [
        rcrd.Label(tr("Policy name"), rcrd.TextInput("name", max_length=48)),
        rcrd.Label(
            tr("Condition: variable operator value"),
            rcrd.TextInput("condition", required=False, max_length=120),
        ),
        rcrd.Label(
            param_label,
            rcrd.TextInput("param", required=effect != "prohibit", max_length=120),
        ),
        rcrd.Label(
            tr("Extra: tag (or payer/payee and tag)"),
            rcrd.TextInput("extra", required=False, max_length=60),
        ),
    ]


def _definition(
    scope: str, effect: str, decimals: int, condition: str, param: str, extra: str
) -> dict[str, Any]:
    eff: dict[str, Any] = {"type": effect}
    param = param.strip()
    if effect in ("tax", "tariff", "subsidy"):
        eff.update(_parse_amount(param, decimals))
        for token in extra.split():
            if token in ("payer", "payee") and effect == "tax":
                eff["borne_by"] = token
            else:
                eff["tag"] = token
    elif effect == "prohibit":
        eff["message"] = param or tr("Prohibited by policy")
    elif effect == "limit":
        var, bound, value = param.split()
        eff.update({"var": var, bound: msgspec.json.decode(value)})
    else:
        eff["tags"] = [tag.strip() for tag in param.split(",") if tag.strip()]
    definition = {"effects": [eff]}
    if parsed := _parse_condition(condition, scope):
        definition["when"] = parsed
    errors = validate_definition(scope, definition)
    if errors:
        raise InvalidInput("\n".join(errors))
    return definition


def _select(
    custom_id: str, options: list[rcrd.SelectOption], placeholder: str, data: dict
):
    return rcrd.ActionRow(
        [
            rcrd.StringSelect(
                custom_id, options, placeholder=placeholder, cache_data=data
            )
        ]
    )


class PolicyWizard(EcoBundle):
    """Wizard listeners bound to the government bundle for its lifetime."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pending_policies: dict[str, dict] = {}

    @rcrd.component_listener("economy:policy:scope")
    async def choose_policy_scope(
        self, interaction: rcrd.Interaction, _select_menu: rcrd.StringSelect
    ) -> None:
        data = await component_state(
            interaction, tr("Open your own wizard with `/gov policies wizard`.")
        )
        if data is None:
            return
        scope = PolicyScope(interaction.values[0])
        data = {**data, "scope": scope.value}
        options = [
            rcrd.SelectOption(tr_value(effect), effect.value)
            for effect in EFFECTS_BY_SCOPE[scope]
        ]
        await interaction.update(
            components=[
                *economy_card(
                    tr(
                        "Applies to: **{scope}**\nChoose what it does.",
                        scope=tr(SCOPES[scope].description),
                    ),
                    title=tr("📑 New policy · step 2 of 3"),
                ),
                _select("economy:policy:effect", options, tr("2) What effect?"), data),
            ],
            flags=COMPONENTS_V2,
        )

    @rcrd.component_listener("economy:policy:effect")
    async def choose_policy_effect(
        self, interaction: rcrd.Interaction, _select_menu: rcrd.StringSelect
    ) -> None:
        data = await component_state(
            interaction, tr("Open your own wizard with `/gov policies wizard`.")
        )
        if data is None:
            return
        effect = interaction.values[0]
        scope = data["scope"]
        if effect not in {item.value for item in EFFECTS_BY_SCOPE[PolicyScope(scope)]}:
            await interaction.respond(
                tr("Choose an effect listed for this scope."), ephemeral=True
            )
            return
        await interaction.send_modal(
            f"economy:policy:form:{uuid4().hex}",
            tr("Policy: {effect} in {scope}", effect=tr_value(effect), scope=scope)[
                :45
            ],
            _effect_fields(effect),
            cache_data={**data, "effect": effect},
        )

    @rcrd.modal_listener("economy:policy:form:{form_id}")
    async def submit_policy(
        self,
        interaction: rcrd.Interaction,
        form_id: str,
        name: str,
        condition: str | None,
        param: str | None,
        extra: str | None,
    ) -> None:
        data = await component_state(
            interaction, tr("Open your own wizard with `/gov policies wizard`.")
        )
        if data is None or interaction.guild_id != data["guild_id"]:
            return
        try:
            definition = _definition(
                data["scope"],
                data["effect"],
                data["decimals"],
                condition or "",
                param or "",
                extra or "",
            )
            name = name.strip()
            if not name:
                raise InvalidInput(tr("Enter a policy name."))
        except (
            EconomyError,
            ValueError,
            msgspec.DecodeError,
            msgspec.ValidationError,
        ) as exc:
            await interaction.respond(
                components=economy_card(f"❌ {exc}"),
                flags=COMPONENTS_V2,
                ephemeral=True,
            )
            return

        now = time()
        self._pending_policies = {
            key: value
            for key, value in self._pending_policies.items()
            if value["expires"] >= now
        }
        token = uuid4().hex
        self._pending_policies[token] = {
            **data,
            "expires": now + 180,
            "name": name,
            "definition": definition,
        }
        encoded = msgspec.json.encode(definition).decode("utf-8")
        preview = tr(
            "Preview **{name}** (scope `{scope}`):\n"
            "```json\n"
            "{definition}\n"
            "```Create this policy?",
            name=name,
            scope=data["scope"],
            definition=encoded,
        )
        buttons = rcrd.ActionRow(
            [
                rcrd.Button(
                    custom_id=f"economy:policy:confirm:{token}:create",
                    label=tr("Create"),
                    style=rcrd.ButtonStyle.SUCCESS,
                ),
                rcrd.Button(
                    custom_id=f"economy:policy:confirm:{token}:cancel",
                    label=tr("Cancel"),
                    style=rcrd.ButtonStyle.SECONDARY,
                ),
            ]
        )
        await interaction.respond(
            components=[
                *economy_card(preview, title=tr("📑 Check the policy")),
                buttons,
            ],
            flags=COMPONENTS_V2,
            ephemeral=True,
        )

    @rcrd.component_listener("economy:policy:confirm:{token}:{action}")
    async def confirm_policy(
        self,
        interaction: rcrd.Interaction,
        _button: rcrd.Button,
        token: str,
        action: str,
    ) -> None:
        data = self._pending_policies.get(token)
        if data is None or data["expires"] < time():
            self._pending_policies.pop(token, None)
            await interaction.respond(
                tr("This confirmation expired. Open the policy wizard again."),
                ephemeral=True,
            )
            return
        if (
            interaction.author is None
            or interaction.author.id != data["user_id"]
            or interaction.guild_id != data["guild_id"]
        ):
            await interaction.respond(
                tr("Open your own wizard with `/gov policies wizard`."), ephemeral=True
            )
            return
        del self._pending_policies[token]
        text = tr("Cancelled.")
        try:
            await interaction.defer()
        except Exception:
            self._pending_policies[token] = data
            raise
        if action == "create":
            try:
                async with self.eco.session(interaction) as session:
                    info = await self.eco.country(session, interaction)
                    assert_government(info, interaction.author.id)
                    policy_id = await create_policy(
                        session,
                        self.eco.settings,
                        info.id,
                        name=data["name"],
                        scope=data["scope"],
                        priority=0,
                        definition=data["definition"],
                        author_id=interaction.author.id,
                    )
                text = tr(
                    "✅ Policy `#{id}` “{name}” created and enabled. Change its priority with `gov policies edit`.",
                    id=policy_id,
                    name=data["name"],
                )
            except EconomyError as exc:
                text = f"❌ {exc}"
            except Exception as exc:
                self._pending_policies[token] = data
                await respond_error(interaction, exc, deferred=True)
                return
        await interaction.edit_original_response(
            components=economy_card(text), flags=COMPONENTS_V2
        )


async def open_wizard(ctx: Context, decimals: int) -> None:
    data = {
        "user_id": ctx.author.id,
        "guild_id": ctx.guild_id,
        "decimals": decimals,
        "expires": time() + 300,
    }
    options = [
        rcrd.SelectOption(
            scope.value, scope.value, description=tr(spec.description)[:90]
        )
        for scope, spec in SCOPES.items()
    ]
    await ctx.respond(
        components=[
            *economy_card(
                tr("Choose where the policy applies."),
                title=tr("📑 New policy · step 1 of 3"),
            ),
            _select(
                "economy:policy:scope", options, tr("1) Where does it apply?"), data
            ),
        ],
        flags=COMPONENTS_V2,
    )
