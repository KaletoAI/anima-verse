// Every English text the React sources put through t(), as JSON on stdout:
// {"files": n, "texts": {text: ["file:line", ...]}, "built": ["file:line", ...], "open": {"file  expression or field": ["file:line", ...]}}
// built: put together inside the call. open: where a value leaves what can be followed, with the t() calls it reaches.
//
// Usage:  node scripts/i18n_ts_texts.cjs [root ...]      (default: frontend/src packages hud/src)
// Read by scripts/smoke_i18n_missing.py, which describes the rules.
const fs = require('fs')
const path = require('path')
const ts = require('typescript')

const REPO = path.resolve(__dirname, '..')
const ROOTS = process.argv.length > 2 ? process.argv.slice(2) : ['frontend/src', 'packages', 'hud/src']

const files = []
function walk(dir) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === 'node_modules' || entry.name === 'dist') continue
    const full = path.join(dir, entry.name)
    if (entry.isDirectory()) walk(full)
    else if (/\.tsx?$/.test(entry.name) && !/\.(test|d)\.tsx?$/.test(entry.name)) files.push(full)
  }
}
for (const root of ROOTS) walk(path.resolve(REPO, root))

const program = ts.createProgram(files, {
  target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext, moduleResolution: ts.ModuleResolutionKind.Bundler,
  jsx: ts.JsxEmit.ReactJSX, strict: true, noEmit: true, skipLibCheck: true, types: [],
})
const checker = program.getTypeChecker()
const sources = files.map((file) => program.getSourceFile(file)).filter(Boolean)

const texts = {}
const built = []
function place(node) {
  const source = node.getSourceFile()
  return path.relative(REPO, source.fileName) + ':' + (source.getLineAndCharacterOfPosition(node.getStart()).line + 1)
}
function add(text, node) {
  if (!text.trim()) return
  hits += 1
  const at = place(node)
  const places = (texts[text] ??= [])
  if (!places.includes(at)) places.push(at)
}

function bare(node) {
  while (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node)) node = node.expression
  return node
}

function symbolOf(node) {
  let symbol = checker.getSymbolAtLocation(node)
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol)
  return symbol
}

const ANY = '*'
const takes = (step, name) => step === ANY || String(step) === name || (/^\*./.test(step) && name.endsWith(step.slice(1)))
const ours = (node) => !node.getSourceFile().fileName.includes('node_modules')
const isFunction = (node) => ts.isArrowFunction(node) || ts.isFunctionExpression(node) || ts.isFunctionDeclaration(node) || ts.isMethodDeclaration(node)
let seen = new Map()
function first(node, way) {
  const keys = seen.get(node) ?? seen.set(node, new Set()).get(node)
  const key = way.join('/')
  return !keys.has(key) && !!keys.add(key)
}

const open = {} // what nobody can follow to a text of ours: {"file  expression": [places of the t()]}
let from = ''
let quiet = false // the second look at a field: only what it finds counts
let hits = 0
function lost(node, name) {
  if (quiet) return
  const key = name ?? path.relative(REPO, node.getSourceFile().fileName) + '  ' + node.getText().replace(/\s+/g, ' ').slice(0, 90)
  const places = (open[key] ??= [])
  if (from && !places.includes(from)) places.push(from)
}

const fields = new Map() // declarations of typed fields and component props that reach t(): the ways into their values, the t(), what was given

/** Follows a value to the texts it can be. way: the steps still to take into it (a property, a place in a list, ANY). */
function follow(node, way = []) {
  node = bare(node)
  if (way.length > 8) return lost(node)
  if (!first(node, way)) return
  const [step, ...rest] = way
  if (ts.isStringLiteralLike(node)) { if (!way.length) add(node.text, node); return }
  if (node.kind === ts.SyntaxKind.NullKeyword || node.kind === ts.SyntaxKind.TrueKeyword || node.kind === ts.SyntaxKind.FalseKeyword
      || ts.isNumericLiteral(node) || (ts.isIdentifier(node) && node.text === 'undefined')) return
  if (ts.isConditionalExpression(node)) { follow(node.whenTrue, way); follow(node.whenFalse, way); return }
  if (ts.isAwaitExpression(node)) return lost(node)
  if (ts.isBinaryExpression(node)) {
    const op = node.operatorToken.kind
    if (op === ts.SyntaxKind.AmpersandAmpersandToken) return follow(node.right, way)
    if (op === ts.SyntaxKind.QuestionQuestionToken || op === ts.SyntaxKind.BarBarToken) {
      follow(node.left, way)
      if (!looked(node.left, bare(node.right).getText())) follow(node.right, way)
      return
    }
    if (op === ts.SyntaxKind.PlusToken) {
      const whole = joined(node)
      return whole ? whole.forEach((text) => add(text, node)) : lost(node)
    }
    return lost(node)
  }
  if (ts.isObjectLiteralExpression(node)) {
    for (const p of node.properties) {
      if (ts.isSpreadAssignment(p)) follow(p.expression, way)
      else if (takes(step, p.name.getText().replace(/^['"]|['"]$/g, ''))) {
        if (ts.isPropertyAssignment(p)) follow(p.initializer, rest)
        else if (ts.isShorthandPropertyAssignment(p)) declared(checker.getShorthandAssignmentValueSymbol(p), rest, p.name)
      }
    }
    return
  }
  if (ts.isArrayLiteralExpression(node)) {
    node.elements.forEach((one, i) => {
      if (ts.isSpreadElement(one)) follow(one.expression, [ANY, ...rest])
      else if (step === ANY || String(step) === String(i)) follow(one, rest)
    })
    return
  }
  if (ts.isElementAccessExpression(node)) {
    const passed = ts.isIdentifier(node.expression) && symbolOf(node.expression)?.declarations?.some(ts.isParameter)
    for (const step of steps(bare(node.argumentExpression), passed)) follow(node.expression, [step, ...way])
    return
  }
  if (ts.isIdentifier(node)) return declared(symbolOf(node), way, node)
  if (ts.isPropertyAccessExpression(node)) return symbolOf(node.name)?.declarations?.some((d) => !ts.isTypeParameterDeclaration(d) && !ts.isMappedTypeNode(d)) ? declared(symbolOf(node.name), way, node) : follow(node.expression, [node.name.text, ...way])
  if (ts.isNewExpression(node) && node.expression.getText() === 'Set' && node.arguments?.length) return follow(node.arguments[0], way)
  if (ts.isCallExpression(node)) return called(node, way)
  literal(node, way) || lost(node)
}

/** LABELS[key] || key, tab.label || tab.id, ROWS.find((row) => row.id === key)?.label ?? key: the right side is the id an unknown key falls back to, no text. */
function looked(node, id) {
  node = bare(node)
  if (/^['"`]/.test(id)) return false
  if (ts.isBinaryExpression(node)) return looked(node.left, id) || looked(node.right, id)
  if (ts.isPropertyAccessExpression(node)) return id === node.expression.getText() + '.id' || looked(node.expression, id)
  if (ts.isCallExpression(node) && node.arguments.some((one) => id === one.getText() + '.id')) return true
  const key = ts.isElementAccessExpression(node) ? node.argumentExpression
    : ts.isCallExpression(node) && /\.(find|get)$/.test(node.expression.getText()) ? node.arguments[0] : null
  return !!key && new RegExp('(^|[^\\w.])' + id.replace(/[^\w\s]/g, '\\$&') + '($|[^\\w])').test(key.getText())
}

/** What object[key] can take: the key, every name with an ending (`${key}_de`) or ANY; of a passed object each name the type allows. */
function steps(key, passed) {
  if (ts.isStringLiteralLike(key) || ts.isNumericLiteral(key)) return [key.text]
  if (ts.isTemplateExpression(key)) return [ANY + key.templateSpans.at(-1).literal.text]
  if (!passed) return [ANY]
  const type = checker.getTypeAtLocation(key)
  const all = type.isUnion() ? type.types : [type]
  return all.length && all.every((one) => one.isStringLiteral()) ? all.map((one) => one.value) : [ANY]
}

/** "a" + "b", with ternaries: every text it can be; null when a part is no literal. */
function joined(node) {
  node = bare(node)
  if (ts.isStringLiteralLike(node)) return [node.text]
  const pair = ts.isConditionalExpression(node) ? [node.whenTrue, node.whenFalse]
    : ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.PlusToken ? [node.left, node.right] : null
  const [a, b] = pair ? pair.map(joined) : []
  if (!a || !b) return null
  return ts.isConditionalExpression(node) ? [...a, ...b] : a.flatMap((x) => b.map((y) => x + y))
}

/** The type names the texts itself ('left' | 'right'). */
function literal(node, way) {
  if (way.length) return false
  const type = checker.getTypeAtLocation(node)
  const all = type.isUnion() ? type.types : [type]
  const texts = all.filter((one) => one.isStringLiteral())
  if (!texts.length || all.some((one) => one.flags & ts.TypeFlags.String)) return false
  texts.forEach((one) => add(one.value, node))
  return true
}

/** t('...').replace(...): translated already. */
function translated(node) {
  while (ts.isCallExpression(node) || ts.isPropertyAccessExpression(node)) {
    if (ts.isCallExpression(node) && /^(\w+\.)?t$/.test(node.expression.getText())) return true
    node = node.expression
  }
  return false
}

const PASS = new Set(['filter', 'slice', 'sort', 'reverse', 'concat', 'toSorted', 'toReversed'])
const EACH = new Set(['map', 'forEach', 'filter', 'find', 'flatMap', 'some', 'every', 'sort'])
function called(node, way) {
  const callee = bare(node.expression)
  const [step, ...rest] = way
  const [arg] = node.arguments
  if (ts.isPropertyAccessExpression(callee)) {
    const name = callee.name.text
    const owner = callee.expression
    if (owner.getText() === 'Object' && arg) {
      if (name === 'entries') return rest[0] === '0' || rest[0] === 0 ? keys(arg) : follow(arg, [ANY, ...rest.slice(1)])
      if (name === 'values') return follow(arg, [ANY, ...rest])
      if (name === 'keys') return keys(arg)
      if (name === 'fromEntries') return follow(arg, [ANY, 1, ...rest])
    }
    if (PASS.has(name) && step !== undefined) { follow(owner, way); if (name === 'concat') node.arguments.forEach((one) => follow(one, way)); return }
    if (name === 'find' || name === 'at' || name === 'pop') return follow(owner, [ANY, ...way])
    if (name === 'map' && arg && isFunction(bare(arg))) return returned(bare(arg), rest)
    if (name === 'flatMap' && arg && isFunction(bare(arg))) return returned(bare(arg), way)
    if (name === 'from' && owner.getText() === 'Array') return follow(arg, way)
    if (translated(node)) return
  }
  const name = ts.isIdentifier(callee) ? callee.text : callee.name?.text
  if (name === 't') return
  if (name === 'String' && arg && !way.length) return follow(arg)
  if (name === 'useMemo' && isFunction(bare(arg))) return returned(bare(arg), way)
  if (name === 'useRef' && step === 'current' && arg) return follow(arg, rest)
  if (name === 'useState' && String(step) === '0') {
    if (arg) isFunction(bare(arg)) ? returned(bare(arg), rest) : follow(arg, rest)
    const setter = ts.isVariableDeclaration(node.parent) && ts.isArrayBindingPattern(node.parent.name) && node.parent.name.elements[1]
    if (setter && ts.isBindingElement(setter)) given(symbolOf(setter.name), 0, rest)
    return
  }
  const body = bodyOf(symbolOf(ts.isPropertyAccessExpression(callee) ? callee.name : callee))
  if (body) return returned(body, way)
  literal(node, way) || lost(node)
}

/** The ids of an object: the texts of t(id) in Object.entries(...). */
function keys(node) {
  node = bare(node)
  if (ts.isIdentifier(node)) {
    const d = symbolOf(node)?.declarations?.[0]
    if (d && ts.isVariableDeclaration(d) && d.initializer) return keys(d.initializer)
  }
  if (!ts.isObjectLiteralExpression(node)) return lost(node)
  for (const p of node.properties) if (p.name) add(p.name.getText().replace(/^['"]|['"]$/g, ''), p)
}

function bodyOf(symbol) {
  for (const d of symbol?.declarations ?? []) {
    if (!ours(d)) continue
    if ((ts.isFunctionDeclaration(d) || ts.isMethodDeclaration(d)) && d.body) return d
    if ((ts.isVariableDeclaration(d) || ts.isPropertyAssignment(d)) && d.initializer) {
      let value = bare(d.initializer)
      if (ts.isCallExpression(value) && /useCallback$/.test(value.expression.getText())) value = bare(value.arguments[0])
      if (isFunction(value)) return value
    }
  }
}

/** What a function gives back. */
function returned(fn, way) {
  if (!ts.isBlock(fn.body)) return follow(fn.body, way)
  const down = (node) => {
    if (ts.isFunctionLike(node)) return
    if (ts.isReturnStatement(node) && node.expression) follow(node.expression, way)
    ts.forEachChild(node, down)
  }
  ts.forEachChild(fn.body, down)
}

/** What the calls of a function give it in this place. A state setter also takes a function: its result counts. */
let calls
function given(symbol, place, way) {
  if (!calls) {
    calls = new Map()
    each((node) => {
      if (!ts.isCallExpression(node)) return
      const callee = bare(node.expression)
      const to = ts.isIdentifier(callee) ? symbolOf(callee) : ts.isPropertyAccessExpression(callee) ? symbolOf(callee.name) : null
      if (to) (calls.get(to) ?? calls.set(to, []).get(to)).push(node)
    })
  }
  const all = calls.get(symbol) ?? []
  const passed = references(symbol)
  for (const one of passed) {
    const call = one.parent
    const callee = ts.isCallExpression(call) && bare(call.expression)
    if (callee && ts.isPropertyAccessExpression(callee) && EACH.has(callee.name.text)) {
      if (place === 0 || callee.name.text === 'sort') follow(callee.expression, [ANY, ...way])
    } else lost(one)
  }
  for (const call of all) {
    const value = call.arguments[place]
    if (!value) continue
    isFunction(bare(value)) ? returned(bare(value), way) : follow(value, way)
  }
  return all.length + passed.length > 0
}

/** Where a function is handed on as a value (rows.map(fn), a prop, a field) instead of being called. */
let handed = null
function references(symbol) {
  if (!handed) {
    handed = new Map()
    each((node) => {
      if (!ts.isIdentifier(node)) return
      let at = node
      while (ts.isParenthesizedExpression(at.parent) || ts.isAsExpression(at.parent) || ts.isNonNullExpression(at.parent)) at = at.parent
      const up = at.parent
      if (ts.isCallExpression(up) && up.expression === at) return
      const value = ts.isCallExpression(up) || ts.isJsxExpression(up) || ts.isArrayLiteralExpression(up) || ts.isConditionalExpression(up)
        || ts.isReturnStatement(up) || ts.isShorthandPropertyAssignment(up) || (ts.isPropertyAssignment(up) && up.initializer === at)
        || (ts.isVariableDeclaration(up) && up.initializer === at) || (ts.isBinaryExpression(up) && up.right === at)
      if (!value) return
      const to = ts.isShorthandPropertyAssignment(up) ? checker.getShorthandAssignmentValueSymbol(up) : symbolOf(node)
      if (to) (handed.get(to) ?? handed.set(to, []).get(to)).push(at)
    })
  }
  return handed.get(symbol) ?? []
}

/** list.push(...): what else is put into a list. */
let pushes
function pushed(symbol, way) {
  if (!pushes) {
    pushes = new Map()
    each((node) => {
      if (!ts.isCallExpression(node) || !ts.isPropertyAccessExpression(node.expression) || !['push', 'unshift'].includes(node.expression.name.text)) return
      const to = ts.isIdentifier(node.expression.expression) && symbolOf(node.expression.expression)
      if (to) (pushes.get(to) ?? pushes.set(to, []).get(to)).push(...node.arguments)
    })
  }
  for (const one of pushes.get(symbol) ?? []) ts.isSpreadElement(one) ? follow(one.expression, way) : follow(one, way.slice(1))
}

function parameter(d, way, node) {
  const fn = d.parent
  const place = fn.parameters.indexOf(d)
  if (d.initializer) follow(d.initializer, way)
  let outer = fn.parent
  while (ts.isParenthesizedExpression(outer)) outer = outer.parent
  if (ts.isCallExpression(outer) && outer.arguments.some((one) => bare(one) === fn)) {
    const callee = bare(outer.expression)
    if (ts.isPropertyAccessExpression(callee) && EACH.has(callee.name.text)) return place === 0 || callee.name.text === 'sort' ? follow(callee.expression, [ANY, ...way]) : undefined
    if (/useCallback$/.test(callee.getText())) outer = outer.parent
  }
  const name = ts.isFunctionDeclaration(fn) || ts.isMethodDeclaration(fn) ? fn.name
    : ts.isVariableDeclaration(outer) || ts.isPropertyAssignment(outer) ? outer.name : null
  if (name && given(checker.getSymbolAtLocation(name), place, way)) return
  literal(node, way) || lost(node)
}

function declared(symbol, way, node) {
  let found = false
  for (const d of symbol?.declarations ?? []) {
    if (!ours(d)) continue
    if (ts.isPropertySignature(d)) {
      found = true
      field(d, way, () => { if (ts.isPropertyAccessExpression(node)) follow(node.expression, [node.name.text, ...way]) })
    }
    else if (ts.isParameter(d)) { found = true; parameter(d, way, node) }
    else if (ts.isBindingElement(d)) { found = true; bound(d, way, node) }
    else if (ts.isShorthandPropertyAssignment(d)) { found = true; declared(checker.getShorthandAssignmentValueSymbol(d), way, node) }
    else if (ts.isPropertyAssignment(d)) { found = true; follow(d.initializer, way) }
    else if (ts.isVariableDeclaration(d)) {
      const loop = d.parent.parent
      if (ts.isForOfStatement(loop)) { found = true; follow(loop.expression, [ANY, ...way]) }
      else if (d.initializer) { found = true; follow(d.initializer, way) }
      if (way.length) pushed(symbol, way)
      if (d.parent.flags & ts.NodeFlags.Let) found = assigned(symbol, way, d) || found
    }
  }
  if (!found && !literal(node, way)) {
    const d = symbol?.declarations?.[0]
    lost(node, d && !ours(d) && ts.isPropertySignature(d) ? 'library  ' + d.parent.name?.text + '.' + d.name.getText() : undefined)
  }
}

/** let x; x = ... */
function assigned(symbol, way, d) {
  let found = false
  const down = (node) => {
    if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isIdentifier(node.left) && symbolOf(node.left) === symbol) {
      found = true
      follow(node.right, way)
    }
    ts.forEachChild(node, down)
  }
  down(d.getSourceFile())
  return found
}

/** const [a, { b }] = value: the way from the value to this name. */
function bound(d, way, node) {
  if (d.initializer) follow(d.initializer, way)
  let at = d
  while (ts.isBindingElement(at)) {
    const pattern = at.parent
    const name = (at.propertyName ?? at.name).getText().replace(/^['"]|['"]$/g, '')
    if (ts.isObjectBindingPattern(pattern)) {
      const signature = at.dotDotDotToken ? null : checker.getTypeAtLocation(pattern).getProperty(name)?.declarations?.find((one) => ts.isPropertySignature(one) && ours(one))
      if (signature) return field(signature, way, () => outward(pattern.parent, [name, ...way], node))
    }
    way = [ts.isArrayBindingPattern(pattern) ? pattern.elements.indexOf(at) : name, ...way]
    at = pattern.parent
  }
  outward(at, way, node)
}

/** From a destructured parameter, variable or nested name to its value. */
function outward(at, way, node) {
  if (ts.isBindingElement(at)) return bound(at, way, node)
  if (ts.isParameter(at)) return parameter(at, way, node)
  const loop = at.parent.parent
  if (ts.isForOfStatement(loop)) return follow(loop.expression, [ANY, ...way])
  if (at.initializer) return follow(at.initializer, way)
  lost(node)
}

/** A typed field or prop: its values are looked up by its type below; trace goes on from the object it was read from. */
function field(d, way, trace) {
  if (quiet) { for (const node of values.get(d) ?? []) giving(node, way); return trace() }
  const known = fields.get(d) ?? fields.set(d, { ways: new Map(), given: 0 }).get(d)
  const key = way.join('/')
  if (!known.ways.has(key)) known.ways.set(key, { way, from, traces: [] })
  known.ways.get(key).traces.push(trace)
}

function giving(node, way) {
  if (ts.isShorthandPropertyAssignment(node)) return declared(checker.getShorthandAssignmentValueSymbol(node), way, node.name)
  if (ts.isBinaryExpression(node)) return follow(node.right, way)
  follow(ts.isJsxAttribute(node) && ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer, way)
}

function each(visit) {
  const down = (node) => { visit(node); ts.forEachChild(node, down) }
  sources.forEach(down)
}

each((node) => {
  if (!ts.isCallExpression(node) || !node.arguments.length) return
  const callee = node.expression
  if ((ts.isIdentifier(callee) && callee.text === 't') || (ts.isPropertyAccessExpression(callee) && callee.name.text === 't')) {
    const arg = bare(node.arguments[0])
    from = place(node)
    if (ts.isTemplateExpression(arg) || (ts.isBinaryExpression(arg) && arg.operatorToken.kind === ts.SyntaxKind.PlusToken && !joined(arg))) built.push(place(arg))
    else follow(arg)
  }
})

// The values given to those fields and props. A value can lead to a further field, so until nothing new comes.
const values = new Map()
each((node) => {
  if (ts.isBinaryExpression(node) && node.operatorToken.kind === ts.SyntaxKind.EqualsToken && ts.isPropertyAccessExpression(node.left)) {
    for (const d of symbolOf(node.left.name)?.declarations ?? []) (values.get(d) ?? values.set(d, new Set()).get(d)).add(node)
    return
  }
  const isField = (ts.isPropertyAssignment(node) || ts.isShorthandPropertyAssignment(node)) && ts.isObjectLiteralExpression(node.parent)
  const isProp = ts.isJsxAttribute(node) && node.initializer
  if (!isField && !isProp) return
  const value = ts.isShorthandPropertyAssignment(node) ? node.name : isProp && ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer
  const owner = value && checker.getContextualType(node.parent)
  if (!owner) return
  const name = node.name.getText().replace(/^['"]|['"]$/g, '')
  for (const type of owner.isUnion() ? owner.types : [owner]) {
    for (const d of type.getProperty(name)?.declarations ?? []) (values.get(d) ?? values.set(d, new Set()).get(d)).add(node)
  }
})
for (let more = true; more;) {
  more = false
  for (const [d, known] of [...fields]) {
    for (const one of known.ways.values()) {
      if (one.done) continue
      one.done = more = true
      from = one.from
      for (const node of values.get(d) ?? []) {
        known.given += 1
        giving(node, one.way)
      }
    }
  }
}
// An object without a type of its own (const LISTS = [{ label: ... }]) gives the field no value above: follow the object instead.
quiet = true
for (const known of fields.values()) {
  for (const one of known.ways.values()) {
    hits = 0
    seen = new Map()
    for (const trace of one.traces) trace()
    known.given += hits
  }
}
quiet = false
for (const [d, known] of fields) {
  if (known.given) continue
  const names = []
  for (let at = d; at; at = at.parent) if (at.name && ts.isIdentifier(at.name) && !ts.isParameter(at)) names.unshift(at.name.getText())
  for (const one of known.ways.values()) { from = one.from; literal(d, one.way) || lost(d, path.relative(REPO, d.getSourceFile().fileName) + '  ' + names.join('.')) }
}

process.stdout.write(JSON.stringify({ files: sources.length, texts, built, open }))
