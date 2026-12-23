# Generated from Skrix.g4 by ANTLR 4.13.2
from antlr4 import *

if "." in __name__:
    from .SkrixParser import SkrixParser
else:
    from SkrixParser import SkrixParser

# This class defines a complete generic visitor for a parse tree produced by SkrixParser.


class SkrixVisitor(ParseTreeVisitor):
    # Visit a parse tree produced by SkrixParser#program.
    def visitProgram(self, ctx: SkrixParser.ProgramContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#snippet.
    def visitSnippet(self, ctx: SkrixParser.SnippetContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#interpolation.
    def visitInterpolation(self, ctx: SkrixParser.InterpolationContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#declaration.
    def visitDeclaration(self, ctx: SkrixParser.DeclarationContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#automationDeclaration.
    def visitAutomationDeclaration(self, ctx: SkrixParser.AutomationDeclarationContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#automationItem.
    def visitAutomationItem(self, ctx: SkrixParser.AutomationItemContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#descriptionDeclaration.
    def visitDescriptionDeclaration(
        self, ctx: SkrixParser.DescriptionDeclarationContext
    ):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#triggerDeclaration.
    def visitTriggerDeclaration(self, ctx: SkrixParser.TriggerDeclarationContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#eventHandler.
    def visitEventHandler(self, ctx: SkrixParser.EventHandlerContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#eventPattern.
    def visitEventPattern(self, ctx: SkrixParser.EventPatternContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#eventWord.
    def visitEventWord(self, ctx: SkrixParser.EventWordContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#block.
    def visitBlock(self, ctx: SkrixParser.BlockContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#statement.
    def visitStatement(self, ctx: SkrixParser.StatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#setStatement.
    def visitSetStatement(self, ctx: SkrixParser.SetStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#letStatement.
    def visitLetStatement(self, ctx: SkrixParser.LetStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#sendStatement.
    def visitSendStatement(self, ctx: SkrixParser.SendStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#messageStatement.
    def visitMessageStatement(self, ctx: SkrixParser.MessageStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#stopStatement.
    def visitStopStatement(self, ctx: SkrixParser.StopStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#expressionStatement.
    def visitExpressionStatement(self, ctx: SkrixParser.ExpressionStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#typeReference.
    def visitTypeReference(self, ctx: SkrixParser.TypeReferenceContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#ifStatement.
    def visitIfStatement(self, ctx: SkrixParser.IfStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#elseIfClause.
    def visitElseIfClause(self, ctx: SkrixParser.ElseIfClauseContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#elseClause.
    def visitElseClause(self, ctx: SkrixParser.ElseClauseContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#forStatement.
    def visitForStatement(self, ctx: SkrixParser.ForStatementContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#expression.
    def visitExpression(self, ctx: SkrixParser.ExpressionContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#orExpression.
    def visitOrExpression(self, ctx: SkrixParser.OrExpressionContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#andExpression.
    def visitAndExpression(self, ctx: SkrixParser.AndExpressionContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#NotExpr.
    def visitNotExpr(self, ctx: SkrixParser.NotExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#NotPass.
    def visitNotPass(self, ctx: SkrixParser.NotPassContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#comparison.
    def visitComparison(self, ctx: SkrixParser.ComparisonContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#comparisonOperator.
    def visitComparisonOperator(self, ctx: SkrixParser.ComparisonOperatorContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#OfExpr.
    def visitOfExpr(self, ctx: SkrixParser.OfExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Call.
    def visitCall(self, ctx: SkrixParser.CallContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Index.
    def visitIndex(self, ctx: SkrixParser.IndexContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Unary.
    def visitUnary(self, ctx: SkrixParser.UnaryContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#DurationExpr.
    def visitDurationExpr(self, ctx: SkrixParser.DurationExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Multiplicative.
    def visitMultiplicative(self, ctx: SkrixParser.MultiplicativeContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Additive.
    def visitAdditive(self, ctx: SkrixParser.AdditiveContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#MemberAccess.
    def visitMemberAccess(self, ctx: SkrixParser.MemberAccessContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Parenthesized.
    def visitParenthesized(self, ctx: SkrixParser.ParenthesizedContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#NewExpr.
    def visitNewExpr(self, ctx: SkrixParser.NewExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#LiteralExpr.
    def visitLiteralExpr(self, ctx: SkrixParser.LiteralExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#VariableExpr.
    def visitVariableExpr(self, ctx: SkrixParser.VariableExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#ListExpr.
    def visitListExpr(self, ctx: SkrixParser.ListExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#PathExpr.
    def visitPathExpr(self, ctx: SkrixParser.PathExprContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#Power.
    def visitPower(self, ctx: SkrixParser.PowerContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#path.
    def visitPath(self, ctx: SkrixParser.PathContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#variableReference.
    def visitVariableReference(self, ctx: SkrixParser.VariableReferenceContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#argumentList.
    def visitArgumentList(self, ctx: SkrixParser.ArgumentListContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#arguments.
    def visitArguments(self, ctx: SkrixParser.ArgumentsContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#positionalArgument.
    def visitPositionalArgument(self, ctx: SkrixParser.PositionalArgumentContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#keywordArgument.
    def visitKeywordArgument(self, ctx: SkrixParser.KeywordArgumentContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#listLiteral.
    def visitListLiteral(self, ctx: SkrixParser.ListLiteralContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#duration.
    def visitDuration(self, ctx: SkrixParser.DurationContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#literal.
    def visitLiteral(self, ctx: SkrixParser.LiteralContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#identifier.
    def visitIdentifier(self, ctx: SkrixParser.IdentifierContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#softKeyword.
    def visitSoftKeyword(self, ctx: SkrixParser.SoftKeywordContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#anyName.
    def visitAnyName(self, ctx: SkrixParser.AnyNameContext):
        return self.visitChildren(ctx)

    # Visit a parse tree produced by SkrixParser#keyword.
    def visitKeyword(self, ctx: SkrixParser.KeywordContext):
        return self.visitChildren(ctx)


del SkrixParser
