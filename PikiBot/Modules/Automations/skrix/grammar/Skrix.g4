grammar Skrix;

tokens {
    INDENT,
    DEDENT
}

// ============================================================================
// entrypoints
// ============================================================================

program
    : declaration* EOF
    ;

snippet
    : statement* EOF
    ;

interpolation
    : expression EOF
    ;

// ============================================================================
// upper level declarations
// ============================================================================

declaration
    : automationDeclaration
    ;

automationDeclaration
    : AUTOMATION automationName=identifier COLON NEWLINE
      INDENT automationItem+ DEDENT
    ;

automationItem
    : descriptionDeclaration
    | triggerDeclaration
    ;

descriptionDeclaration
    : DESCRIPTION COLON STRING NEWLINE
    ;

triggerDeclaration
    : TRIGGER COLON NEWLINE
      INDENT eventHandler+ DEDENT
    ;

eventHandler
    : ON eventPattern COLON block
    ;

eventPattern
    : eventWord+
    ;

eventWord
    : anyName
    ;

// ============================================================================
// blocks & stmts
// ============================================================================

block
    : NEWLINE INDENT statement+ DEDENT
    ;

statement
    : setStatement
    | letStatement
    | sendStatement
    | messageStatement
    | stopStatement
    | ifStatement
    | forStatement
    | expressionStatement
    ;

setStatement
    : SET target=expression TO value=expression NEWLINE
    ;

letStatement
    : LET identifier (COLON typeReference)? ASSIGN expression NEWLINE
    ;

sendStatement
    : SEND content=expression TO recipient=expression NEWLINE
    ;

messageStatement
    : MESSAGE content=expression NEWLINE
    ;

stopStatement
    : STOP TRIGGER NEWLINE
    ;

expressionStatement
    : expression NEWLINE
    ;

typeReference
    : path
    ;

// ============================================================================
// flow control
// ============================================================================

ifStatement
    : IF expression COLON block elseIfClause* elseClause?
    ;

elseIfClause
    : ELSE IF expression COLON block
    ;

elseClause
    : ELSE COLON block
    ;

forStatement
    : FOR identifier IN expression COLON block
    ;

// ============================================================================
// exprs
//
// precendence order from less to more (or however it is said in english)
//   or  <  and  <  not  <  comparison  <  + -  <  * / %  <  unary
//       <  **  <  `X of Y`  <  .  ()  []  <  primary
// ============================================================================

expression
    : orExpression
    ;

orExpression
    : andExpression (OR andExpression)*
    ;

andExpression
    : notExpression (AND notExpression)*
    ;

notExpression
    : NOT notExpression                                  # NotExpr
    | comparison                                         # NotPass
    ;

comparison
    : left=valueExpression (comparisonOperator right=valueExpression)?
    ;

comparisonOperator
    : EQ
    | NEQ
    | LTE
    | GTE
    | LT
    | GT
    | IS NOT EQUAL TO
    | IS NOT
    | IS LESS THAN OR EQUAL TO
    | IS LESS THAN
    | IS GREATER THAN OR EQUAL TO
    | IS GREATER THAN
    | IS EQUAL TO
    | IS
    ;

valueExpression
    : valueExpression DOT anyName                                     # MemberAccess
    | valueExpression argumentList                                    # Call
    | valueExpression LBRACK expression RBRACK                        # Index
    | identifier OF valueExpression                                   # OfExpr
    | <assoc=right> valueExpression POWER valueExpression             # Power
    | op=(PLUS | MINUS) valueExpression                               # Unary
    | valueExpression op=(MULTIPLY | DIVIDE | MODULO) valueExpression # Multiplicative
    | valueExpression op=(PLUS | MINUS) valueExpression               # Additive
    | NEW path argumentList                                           # NewExpr
    | path                                                            # PathExpr
    | variableReference                                               # VariableExpr
    | LPAREN expression RPAREN                                        # Parenthesized
    | listLiteral                                                     # ListExpr
    | duration                                                        # DurationExpr
    | literal                                                         # LiteralExpr
    ;

// ============================================================================
// ns & variables
// ============================================================================
path
    : identifier (SCOPE anyName)*
    ;

variableReference
    : LBRACE path RBRACE
    ;

// ============================================================================
// calls
// ============================================================================

argumentList
    : LPAREN arguments? RPAREN
    ;

arguments
    : positionalArgument (COMMA positionalArgument)* (COMMA keywordArgument)* COMMA?
    | keywordArgument (COMMA keywordArgument)* COMMA?
    ;

positionalArgument
    : expression
    ;

keywordArgument
    : anyName COLON expression
    ;

// ============================================================================
// literals
// ============================================================================

listLiteral
    : LBRACK (expression (COMMA expression)* COMMA?)? RBRACK
    ;

// timedeltas: `7 days`, `10 seconds`, `1 hour 30 minutes`
duration
    : (NUMBER IDENTIFIER)+
    ;

literal
    : NUMBER
    | STRING
    | TRUE
    | FALSE
    | NULL
    ;

// ============================================================================
// ids
// ============================================================================

identifier
    : IDENTIFIER
    | softKeyword
    ;

softKeyword
    : AUTOMATION
    | DESCRIPTION
    | TRIGGER
    | ON
    | MESSAGE
    | SEND
    | STOP
    ;

anyName
    : IDENTIFIER
    | keyword
    ;

keyword
    : AUTOMATION | DESCRIPTION | TRIGGER | ON
    | SET | TO | LET | SEND | MESSAGE | STOP
    | IF | ELSE | FOR | IN | WHILE
    | NEW
    | AND | OR | NOT
    | IS | OF | LESS | GREATER | THAN | EQUAL
    | TRUE | FALSE | NULL
    ;

// ============================================================================
// LEXER
// ============================================================================

// ---- keywords (as ids, but are preferred when choosing its weight) -------------

AUTOMATION  : 'automation';
DESCRIPTION : 'description';
TRIGGER     : 'trigger';
ON          : 'on';

SET         : 'set';
TO          : 'to';
LET         : 'let';
SEND        : 'send';
MESSAGE     : 'message';
STOP        : 'stop';

IF          : 'if';
ELSE        : 'else';
FOR         : 'for';
IN          : 'in';

// reserve the keywords for future proof
WHILE       : 'while';

NEW         : 'new';

AND         : 'and';
OR          : 'or';
NOT         : 'not';

IS          : 'is';
OF          : 'of';
LESS        : 'less';
GREATER     : 'greater';
THAN        : 'than';
EQUAL       : 'equal';

TRUE        : 'true';
FALSE       : 'false';
NULL        : 'null';

// ---- Ops and seps ----------------------------------------------

SCOPE       : '::';

EQ          : '==';
NEQ         : '!=';
LTE         : '<=';
GTE         : '>=';
LT          : '<';
GT          : '>';

ASSIGN      : '=';
PLUS        : '+';
MINUS       : '-';
POWER       : '**';
MULTIPLY    : '*';
DIVIDE      : '/';
MODULO      : '%';

COLON       : ':';
COMMA       : ',';
DOT         : '.';

LPAREN      : '(';
RPAREN      : ')';
LBRACK      : '[';
RBRACK      : ']';
LBRACE      : '{';
RBRACE      : '}';

// ---- Literals --------------------------------------------------------------

NUMBER
    : DIGIT+ ('.' DIGIT+)?
    ;

// Interpolation á la Python "hello {name of member}!"
//   Can contain nested keys
//     ("{f("a")}", "{{user::count}}")
STRING
    : DQ_STRING
    | SQ_STRING
    ;

fragment DQ_STRING
    : '"' ( ESCAPE | INTERP | ~["\\{}\r\n] )* '"'
    ;

fragment SQ_STRING
    : '\'' ( ESCAPE | INTERP | ~['\\{}\r\n] )* '\''
    ;

fragment INTERP
    : '{' INTERP_PART* '}'
    ;

fragment INTERP_PART
    : DQ_STRING
    | SQ_STRING
    | INTERP
    | ~[{}"'\r\n]
    ;

fragment ESCAPE
    : '\\' [nrtbf"'\\{}]
    ;

// ---- ids (ASCII) --------

IDENTIFIER
    : [a-zA-Z_] [a-zA-Z_0-9]*
    ;

// ---- line jumps & spaces --------------------------------------------

NEWLINE
    : ( '\r'? '\n' | '\r' ) [ \t]*
    ;

COMMENT
    : '#' ~[\r\n]* -> skip
    ;

LINE_CONTINUATION
    : '\\' ( '\r'? '\n' | '\r' ) [ \t]* -> skip
    ;

WS
    : [ \t]+ -> skip
    ;

fragment DIGIT
    : [0-9]
    ;
