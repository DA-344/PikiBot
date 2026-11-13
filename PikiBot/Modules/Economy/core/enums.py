"""Shared, closed vocabularies used inside the Economy module.

The string values are the stable representation used by SQL, JSON, and Discord commands.
"""

from __future__ import annotations

from enum import StrEnum


class RuleKind(StrEnum):
    INT                 = "int"
    BOOL                = "bool"
    MONEY               = "money"
    PCT                 = "pct"
    IDLIST              = "idlist"


class AccountKind(StrEnum):
    CITIZEN             = "citizen"
    COMPANY             = "company"
    TREASURY            = "treasury"
    BANK                = "bank"
    CLEARING            = "clearing"


class GovernmentType(StrEnum):
    APPOINTED           = "appointed"
    ELECTED             = "elected"


class CompanyType(StrEnum):
    PRIVATE             = "private"
    PUBLIC              = "public"
    COOPERATIVE         = "cooperative"


class PolicyScope(StrEnum):
    TRANSACTION         = "transaction"
    IMPORT              = "import"
    EXPORT              = "export"
    COMPANY_PERIOD      = "company_period"
    LABOR               = "labor"
    ACTIVITY            = "activity"


class PolicyValueKind(StrEnum):
    NUMBER              = "number"
    STRING              = "string"
    BOOL                = "bool"


class ConditionOperator(StrEnum):
    EQ                  = "eq"
    NE                  = "ne"
    GT                  = "gt"
    GTE                 = "gte"
    LT                  = "lt"
    LTE                 = "lte"
    IN                  = "in"
    NOT_IN              = "not_in"


class BracketMode(StrEnum):
    MARGINAL            = "marginal"
    FLAT                = "flat"


class PolicyEffect(StrEnum):
    TAX                 = "tax"
    TARIFF              = "tariff"
    SUBSIDY             = "subsidy"
    PROHIBIT            = "prohibit"
    LIMIT               = "limit"
    EXEMPT              = "exempt"


class ChargeBearer(StrEnum):
    PAYEE               = "payee"
    PAYER               = "payer"


class TradeScope(StrEnum):
    DOMESTIC            = "domestic"
    EXPORT              = "export"
    IMPORT              = "import"


class ProposalKind(StrEnum):
    DECREE              = "decree"
    POLICY_TOGGLE       = "policy_toggle"


class FraudKind(StrEnum):
    CIRCULAR_TRADE      = "circular_trade"
    BUYER_CONCENTRATION = "buyer_concentration"


class OfferStatus(StrEnum):
    OPEN                = "open"
    CLOSED              = "closed"
    CANCELLED           = "cancelled"


class LoanStatus(StrEnum):
    ACTIVE              = "active"
    REPAID              = "repaid"
    DEFAULTED           = "defaulted"


class ProjectStatus(StrEnum):
    BUILDING            = "building"
    DONE                = "done"


class ElectionStatus(StrEnum):
    OPEN                = "open"
    CLOSED              = "closed"


class ProposalStatus(StrEnum):
    OPEN                = "open"
    PASSED              = "passed"
    REJECTED            = "rejected"
    VOID                = "void"


class LedgerEntryKind(StrEnum):
    MINT                = "mint"
    BURN                = "burn"
    DEPOSIT             = "deposit"
    DIVIDEND            = "dividend"
    FEE                 = "fee"
    FREIGHT             = "freight"
    INTEREST            = "interest"
    LOAN_DISBURSEMENT   = "loan_disbursement"
    LOAN_INSTALLMENT    = "loan_installment"
    LOAN_RECOVERY       = "loan_recovery"
    LOAN_REPAYMENT      = "loan_repayment"
    PERIOD_CLOSE        = "period_close"
    SALE                = "sale"
    SUBSIDY             = "subsidy"
    TARIFF              = "tariff"
    TAX                 = "tax"
    TRANSFER            = "transfer"
    WAGE                = "wage"
    WITHDRAWAL          = "withdrawal"
    FX_IN               = "fx_in"
