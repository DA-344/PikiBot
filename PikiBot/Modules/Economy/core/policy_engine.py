from typing import Any, Mapping, Sequence
from .schemas import PolicyDef, Evaluation, AppliedPolicy, Charge

def evaluate(
    policies: Sequence[PolicyDef], scope: str, ctx: Mapping[str, Any], *, cycle: int | None = None
) -> Evaluation:
    """Evaluates the applicable policies. Explicit order: priority descending and then id.

    Exemptions are resolved at the end by tag, so they do not depend on the order.
    """
    spec = SCOPES[scope]
    result = Evaluation()
    exempt: set[str] = set()

    def in_force(p: PolicyDef) -> bool:
        if not p.active or p.scope != scope:
            return False
        if cycle is None:
            return True
        return (p.valid_from_cycle is None or cycle >= p.valid_from_cycle) and (
            p.valid_until_cycle is None or cycle <= p.valid_until_cycle
        )

    for p in sorted((p for p in policies if in_force(p)), key=lambda p: (-p.priority, p.id)):
        d = p.definition
        matched = _eval_node(d.when, ctx, spec) if d.when is not None else True
        applied = AppliedPolicy(p.id, p.version, p.name, matched)
        result.applied.append(applied)
        if not matched:
            continue
        for effect in d.effects:
            if isinstance(effect, (sc.Tax, sc.Tariff, sc.Subsidy)):
                name = _effect_name(effect)
                amount = _compute(effect, ctx, spec)
                if amount <= 0:
                    applied.notes.append(f"{name} of amount 0")
                    continue
                if isinstance(effect, sc.Tariff):
                    borne = "payer" if scope == "import" else "payee"
                elif isinstance(effect, sc.Subsidy):
                    borne = "payee"
                else:
                    borne = effect.borne_by or "payee"
                label = effect.label or p.name
                result.charges.append(Charge(p.id, name, amount, borne, effect.tag, label))
                applied.notes.append(f"{label}: {amount}")
            elif isinstance(effect, sc.Prohibit):
                result.denials.append(effect.message or f"Prohibited by «{p.name}»")
            elif isinstance(effect, sc.Limit):
                try:
                    value = _num(ctx.get(effect.var, 0))
                except (ValueError, InvalidOperation):
                    continue
                if effect.max is not None and value > effect.max:
                    result.denials.append(effect.message or f"{effect.var} exceeds the maximum {effect.max} («{p.name}»)")
                if effect.min is not None and value < effect.min:
                    result.denials.append(effect.message or f"{effect.var} does not reach the minimum {effect.min} («{p.name}»)")
            elif isinstance(effect, sc.Exempt):
                exempt.update(effect.tags)

    if exempt:
        kept: list[Charge] = []
        for c in result.charges:
            if c.kind != "subsidy" and c.tag in exempt:
                result.exempted.append(f"{c.label} (tag {c.tag})")
            else:
                kept.append(c)
        result.charges = kept
    result.allowed = not result.denials
    return result
