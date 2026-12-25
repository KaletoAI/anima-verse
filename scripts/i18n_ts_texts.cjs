// Every English text the React sources put through t(), as JSON on stdout:
// {"files": n, "texts": {text: ["file:line", ...]}, "built": ["file:line", ...]} (built: put together inside the call).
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
  const at = place(node)
  const places = (texts[text] ??= [])
  if (!places.includes(at)) places.push(at)
}

function bare(node) {
  while (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isNonNullExpression(node) || ts.isSatisfiesExpression(node)) node = node.expression
  return node
}

/** The literal texts an expression can be, and the parts that are not literal. */
function parts(node) {
  node = bare(node)
  if (ts.isStringLiteralLike(node)) return { texts: [node.text], rest: [] }
  const join = (a, b) => ({ texts: [...a.texts, ...b.texts], rest: [...a.rest, ...b.rest] })
  if (ts.isConditionalExpression(node)) return join(parts(node.whenTrue), parts(node.whenFalse))
  if (ts.isBinaryExpression(node)) {
    const op = node.operatorToken.kind
    if (op === ts.SyntaxKind.PlusToken) {
      const a = parts(node.left)
      const b = parts(node.right)
      if (!a.rest.length && !b.rest.length) return { texts: a.texts.flatMap((x) => b.texts.map((y) => x + y)), rest: [] }
      return { texts: [], rest: [node] }
    }
    if (op === ts.SyntaxKind.AmpersandAmpersandToken) return parts(node.right)
    if (op === ts.SyntaxKind.QuestionQuestionToken || op === ts.SyntaxKind.BarBarToken) {
      // LABELS[key] || key: the right side is the id an unknown key falls back to, no text.
      const left = bare(node.left)
      if (ts.isElementAccessExpression(left) && bare(left.argumentExpression).getText() === bare(node.right).getText()) return parts(left)
      return join(parts(left), parts(node.right))
    }
  }
  return { texts: [], rest: [node] }
}

function symbolOf(node) {
  let symbol = checker.getSymbolAtLocation(node)
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol)
  return symbol
}

const ours = (node) => !node.getSourceFile().fileName.includes('node_modules')
const seen = new Set()
const fields = new Set() // declarations of typed fields and component props whose value goes through t()

/** Every text of a label table: the values of an object or a list, at any depth. */
function table(node) {
  node = bare(node)
  if (ts.isObjectLiteralExpression(node)) for (const p of node.properties) { if (ts.isPropertyAssignment(p)) table(p.initializer) }
  else if (ts.isArrayLiteralExpression(node)) node.elements.forEach(table)
  else use(node)
}

function declared(symbol, whole) {
  for (const d of symbol?.declarations ?? []) {
    if (!ours(d)) continue
    if (ts.isPropertySignature(d)) fields.add(d)
    else if (ts.isBindingElement(d)) {
      const type = checker.getTypeAtLocation(d.parent)
      const name = (d.propertyName ?? d.name).getText()
      const prop = type.getProperty(name)
      if (prop && prop !== symbol) declared(prop, whole)
      if (ts.isArrayBindingPattern(d.parent) && !seen.has(d)) {
        seen.add(d)
        state(d.parent)
      }
    } else if (ts.isFunctionDeclaration(d) && d.body && !seen.has(d)) {
      seen.add(d)
      returned(d.body)
    } else if ((ts.isVariableDeclaration(d) || ts.isPropertyAssignment(d)) && d.initializer) {
      if (seen.has(d)) continue
      seen.add(d)
      const value = bare(d.initializer)
      if (ts.isArrowFunction(value) || ts.isFunctionExpression(value)) returned(value.body)
      else if (whole) table(value)
      else use(value)
    }
  }
}

/** The texts behind an expression whose value goes through t(). */
function use(node) {
  const found = parts(node)
  for (const text of found.texts) add(text, node)
  for (const rest of found.rest) {
    if (ts.isElementAccessExpression(rest)) declared(symbolOf(ts.isPropertyAccessExpression(rest.expression) ? rest.expression.name : rest.expression), true)
    else if (ts.isPropertyAccessExpression(rest)) declared(symbolOf(rest.name), false)
    else if (ts.isIdentifier(rest)) declared(symbolOf(rest), false)
    else if (ts.isCallExpression(rest) && ts.isIdentifier(rest.expression)) declared(symbolOf(rest.expression), false)
  }
}

/** What a function gives back. */
function returned(body) {
  if (!ts.isBlock(body)) return use(body)
  const down = (node) => {
    if (ts.isFunctionLike(node)) return
    if (ts.isReturnStatement(node) && node.expression) use(node.expression)
    ts.forEachChild(node, down)
  }
  ts.forEachChild(body, down)
}

/** `const [error, setError] = useState('')`: what the setter is called with. */
function state(pattern) {
  const setter = pattern.elements[1]
  if (!setter || !ts.isBindingElement(setter)) return
  const symbol = checker.getSymbolAtLocation(setter.name)
  const down = (node) => {
    if (ts.isCallExpression(node) && ts.isIdentifier(node.expression) && node.arguments.length
        && node.expression.text === setter.name.getText() && checker.getSymbolAtLocation(node.expression) === symbol) use(node.arguments[0])
    ts.forEachChild(node, down)
  }
  down(pattern.getSourceFile())
}

function each(visit) {
  const down = (node) => { visit(node); ts.forEachChild(node, down) }
  sources.forEach(down)
}

each((node) => {
  if (!ts.isCallExpression(node) || !node.arguments.length) return
  const callee = node.expression
  if ((ts.isIdentifier(callee) && callee.text === 't') || (ts.isPropertyAccessExpression(callee) && callee.name.text === 't')) {
    use(node.arguments[0])
    for (const rest of parts(node.arguments[0]).rest) if (ts.isTemplateExpression(rest) || ts.isBinaryExpression(rest)) built.push(place(rest))
  }
})

// The values given to those fields and props. A value can name a further field, so until nothing new comes.
for (let before = -1; before !== fields.size;) {
  before = fields.size
  each((node) => {
    const isField = ts.isPropertyAssignment(node) && ts.isObjectLiteralExpression(node.parent)
    const isProp = ts.isJsxAttribute(node) && node.initializer
    if (!isField && !isProp) return
    const value = isProp && ts.isJsxExpression(node.initializer) ? node.initializer.expression : node.initializer
    if (!value) return
    const owner = checker.getContextualType(node.parent)
    const name = node.name.getText().replace(/^['"]|['"]$/g, '')
    const props = owner ? (owner.isUnion() ? owner.types : [owner]).map((type) => type.getProperty(name)) : []
    if (props.some((prop) => prop?.declarations?.some((d) => fields.has(d)))) use(value)
  })
}

process.stdout.write(JSON.stringify({ files: sources.length, texts, built }))
