//! Certified Boolean abstraction: freeze domain atoms, rewrite their composition.
//! The generator is untrusted. Reconstruct every bundle from the frozen source.
use super::*;
use proc_macro2::{TokenStream, TokenTree};
use syn_verus::{Block, Lit, ReturnType, Signature, Stmt, Type, UnOp};

const SCHEMA: &str = "verusage-boolean-abstraction-v1";
const MAX_ATOMS: usize = 12;
const MAX_NODES: usize = 511;

#[derive(Clone, Debug, PartialEq)]
enum Formula {
    Atom(usize),
    Const(bool),
    Not(Box<Formula>),
    And(Box<Formula>, Box<Formula>),
    Or(Box<Formula>, Box<Formula>),
    If(Box<Formula>, Box<Formula>, Box<Formula>),
}

impl Formula {
    fn value(&self) -> Value {
        match self {
            Self::Atom(i) => json!(["atom", i]),
            Self::Const(b) => json!(b),
            Self::Not(a) => json!(["not", a.value()]),
            Self::And(a, b) => json!(["and", a.value(), b.value()]),
            Self::Or(a, b) => json!(["or", a.value(), b.value()]),
            Self::If(c, a, b) => json!(["if", c.value(), a.value(), b.value()]),
        }
    }

    fn read(v: &Value, atoms: usize, budget: &mut usize, depth: usize) -> Result<Self, String> {
        if *budget == 0 || depth > 32 {
            return Err("formula exceeds node/depth budget".into());
        }
        *budget -= 1;
        if let Some(b) = v.as_bool() {
            return Ok(Self::Const(b));
        }
        let a = v
            .as_array()
            .ok_or("formula must be a boolean or prefix array")?;
        let op = a
            .first()
            .and_then(Value::as_str)
            .ok_or("missing formula operator")?;
        if op == "atom" && a.len() == 2 {
            let i = a[1].as_u64().ok_or("invalid atom index")?;
            return if i < atoms as u64 {
                Ok(Self::Atom(i as usize))
            } else {
                Err("unknown atom index".into())
            };
        }
        let arity = match op {
            "not" => 1,
            "and" | "or" => 2,
            "if" => 3,
            _ => return Err("unsupported formula operator (no code or calls allowed)".into()),
        };
        if a.len() != arity + 1 {
            return Err("wrong formula arity".into());
        }
        let mut child = |i| Self::read(&a[i], atoms, budget, depth + 1).map(Box::new);
        Ok(match op {
            "not" => Self::Not(child(1)?),
            "and" => Self::And(child(1)?, child(2)?),
            "or" => Self::Or(child(1)?, child(2)?),
            _ => Self::If(child(1)?, child(2)?, child(3)?),
        })
    }

    fn eval(&self, bits: usize) -> bool {
        match self {
            Self::Atom(i) => bits & (1 << i) != 0,
            Self::Const(b) => *b,
            Self::Not(a) => !a.eval(bits),
            Self::And(a, b) => a.eval(bits) && b.eval(bits),
            Self::Or(a, b) => a.eval(bits) || b.eval(bits),
            Self::If(c, a, b) => {
                if c.eval(bits) {
                    a.eval(bits)
                } else {
                    b.eval(bits)
                }
            }
        }
    }

    fn render(&self, atoms: &[String]) -> String {
        match self {
            Self::Atom(i) => format!("({})", atoms[*i]),
            Self::Const(b) => b.to_string(),
            Self::Not(a) => format!("!({})", a.render(atoms)),
            Self::And(a, b) => format!("({} && {})", a.render(atoms), b.render(atoms)),
            Self::Or(a, b) => format!("({} || {})", a.render(atoms), b.render(atoms)),
            Self::If(c, a, b) => format!(
                "(if {} {{ {} }} else {{ {} }})",
                c.render(atoms),
                a.render(atoms),
                b.render(atoms)
            ),
        }
    }

    fn simplify(self) -> Self {
        use Formula::*;
        match self {
            Not(a) => match a.simplify() {
                Const(b) => Const(!b),
                Not(b) => *b,
                a => Not(Box::new(a)),
            },
            And(a, b) => match (a.simplify(), b.simplify()) {
                (Const(false), _) | (_, Const(false)) => Const(false),
                (Const(true), x) | (x, Const(true)) => x,
                (a, b) => And(Box::new(a), Box::new(b)),
            },
            Or(a, b) => match (a.simplify(), b.simplify()) {
                (Const(true), _) | (_, Const(true)) => Const(true),
                (Const(false), x) | (x, Const(false)) => x,
                (a, b) => Or(Box::new(a), Box::new(b)),
            },
            If(c, a, b) => match c.simplify() {
                Const(true) => a.simplify(),
                Const(false) => b.simplify(),
                c => If(Box::new(c), Box::new(a.simplify()), Box::new(b.simplify())),
            },
            x => x,
        }
    }

    fn cofactor(&self, pivot: usize, value: bool) -> Self {
        use Formula::*;
        match self {
            Atom(i) if *i == pivot => Const(value),
            Atom(_) | Const(_) => self.clone(),
            Not(a) => Not(Box::new(a.cofactor(pivot, value))),
            And(a, b) => And(
                Box::new(a.cofactor(pivot, value)),
                Box::new(b.cofactor(pivot, value)),
            ),
            Or(a, b) => Or(
                Box::new(a.cofactor(pivot, value)),
                Box::new(b.cofactor(pivot, value)),
            ),
            If(c, a, b) => If(
                Box::new(c.cofactor(pivot, value)),
                Box::new(a.cofactor(pivot, value)),
                Box::new(b.cofactor(pivot, value)),
            ),
        }
        .simplify()
    }

    fn shannon(&self, pivots: &[usize]) -> Self {
        if let Some((pivot, rest)) = pivots.split_first() {
            // Invert the guard to change branch orientation as well as factoring.
            Self::If(
                Box::new(Self::Not(Box::new(Self::Atom(*pivot)))),
                Box::new(self.cofactor(*pivot, false).shannon(rest)),
                Box::new(self.cofactor(*pivot, true).shannon(rest)),
            )
        } else {
            self.clone()
        }
    }
}

fn span_range(source: &str, span: proc_macro2::Span) -> Result<(usize, usize), String> {
    let start = span.start();
    let end = span.end();
    let lo = line_column_offset(source, start.line, start.column).ok_or("invalid start span")?;
    let hi = line_column_offset(source, end.line, end.column).ok_or("invalid end span")?;
    source.get(lo..hi).ok_or("invalid source range")?;
    Ok((lo, hi))
}

fn tail(block: &Block) -> Option<&Expr> {
    match block.stmts.as_slice() {
        [Stmt::Expr(e, None)] => Some(e),
        _ => None,
    }
}

fn abstract_expr(e: &Expr, source: &str, atoms: &mut Vec<String>) -> Result<Formula, String> {
    use Formula::*;
    let pair = |a: &Expr, b: &Expr, atoms: &mut Vec<String>| -> Result<_, String> {
        Ok((
            Box::new(abstract_expr(a, source, atoms)?),
            Box::new(abstract_expr(b, source, atoms)?),
        ))
    };
    Ok(match e {
        Expr::Paren(p) if p.attrs.is_empty() => abstract_expr(&p.expr, source, atoms)?,
        Expr::Block(b) if b.attrs.is_empty() && b.label.is_none() && tail(&b.block).is_some() => {
            abstract_expr(tail(&b.block).unwrap(), source, atoms)?
        }
        Expr::Unary(u) if u.attrs.is_empty() && matches!(u.op, UnOp::Not(_)) => {
            Not(Box::new(abstract_expr(&u.expr, source, atoms)?))
        }
        Expr::Binary(b)
            if b.attrs.is_empty()
                && matches!(
                    b.op,
                    BinOp::And(_) | BinOp::Or(_) | BinOp::Imply(_) | BinOp::Equiv(_)
                ) =>
        {
            let (a, c) = pair(&b.left, &b.right, atoms)?;
            match b.op {
                BinOp::And(_) => And(a, c),
                BinOp::Or(_) => Or(a, c),
                BinOp::Imply(_) => Or(Box::new(Not(a)), c),
                _ => If(a, c.clone(), Box::new(Not(c))),
            }
        }
        Expr::BigAnd(b) => {
            let mut f = Const(true);
            for x in &b.exprs {
                f = And(
                    Box::new(f),
                    Box::new(abstract_expr(&x.expr, source, atoms)?),
                );
            }
            f.simplify()
        }
        Expr::BigOr(b) => {
            let mut f = Const(false);
            for x in &b.exprs {
                f = Or(
                    Box::new(f),
                    Box::new(abstract_expr(&x.expr, source, atoms)?),
                );
            }
            f.simplify()
        }
        Expr::If(i)
            if i.attrs.is_empty() && tail(&i.then_branch).is_some() && i.else_branch.is_some() =>
        {
            If(
                Box::new(abstract_expr(&i.cond, source, atoms)?),
                Box::new(abstract_expr(tail(&i.then_branch).unwrap(), source, atoms)?),
                Box::new(abstract_expr(
                    &i.else_branch.as_ref().unwrap().1,
                    source,
                    atoms,
                )?),
            )
        }
        Expr::Lit(l) if l.attrs.is_empty() && matches!(l.lit, Lit::Bool(_)) => {
            if let Lit::Bool(b) = &l.lit {
                Const(b.value)
            } else {
                unreachable!()
            }
        }
        _ => {
            let (lo, hi) = span_range(source, e.span())?;
            let text = source[lo..hi].to_owned();
            let index = atoms.iter().position(|a| a == &text).unwrap_or_else(|| {
                atoms.push(text);
                atoms.len() - 1
            });
            Atom(index)
        }
    })
}

#[derive(Debug)]
struct Site {
    name: String,
    lo: usize,
    hi: usize,
    atoms: Vec<String>,
    formula: Formula,
}

impl Site {
    fn packet(&self, source: &str) -> Value {
        json!({"schema_version":SCHEMA,"source_sha256":sha256_bytes(source.as_bytes()),
            "site":self.lo,"function":self.name,"body_end":self.hi,
            "atoms":self.atoms,"formula":self.formula.value(),
            "instructions":"Return a JSON object containing schema_version, source_sha256, site, formula. Rewrite the complete Boolean composition using only atom/not/and/or/if and true/false. Preserve the result for EVERY valuation of the frozen atoms. No Rust code, assumptions, or new atoms. Aim for a different branch/factoring structure; hardness is measured separately."})
    }
}

struct BodySafety<'a> {
    function: &'a str,
    reason: Option<String>,
}
impl<'ast> Visit<'ast> for BodySafety<'_> {
    fn visit_macro(&mut self, _: &'ast Macro) {
        self.reason = Some("macro in selected body".into());
    }
    fn visit_item(&mut self, _: &'ast syn_verus::Item) {
        self.reason = Some("local item in selected body".into());
    }
    fn visit_expr_call(&mut self, call: &'ast syn_verus::ExprCall) {
        if let Expr::Path(p) = call.func.as_ref() {
            if p.path
                .segments
                .last()
                .map(|s| s.ident == self.function)
                .unwrap_or(false)
            {
                self.reason = Some("recursive or ambiguous self call".into());
            }
        }
        syn_verus::visit::visit_expr_call(self, call);
    }
    fn visit_expr_method_call(&mut self, call: &'ast syn_verus::ExprMethodCall) {
        if call.method == self.function {
            self.reason = Some("recursive or ambiguous self method".into());
        }
        syn_verus::visit::visit_expr_method_call(self, call);
    }
    fn visit_expr(&mut self, e: &'ast Expr) {
        // Proof blocks, early returns, assignment and control effects are not atoms.
        if matches!(
            e,
            Expr::Assert(_)
                | Expr::Assume(_)
                | Expr::AssertForall(_)
                | Expr::Return(_)
                | Expr::Break(_)
                | Expr::Continue(_)
                | Expr::Assign(_)
                | Expr::Loop(_)
                | Expr::While(_)
                | Expr::ForLoop(_)
                | Expr::Unsafe(_)
                | Expr::Verbatim(_)
                | Expr::Let(_)
                | Expr::Matches(_)
                | Expr::RevealHide(_)
                | Expr::Try(_)
                | Expr::TryBlock(_)
                | Expr::Async(_)
                | Expr::Await(_)
                | Expr::Yield(_)
        ) || matches!(e,Expr::Unary(u) if matches!(u.op,UnOp::Proof(_)|UnOp::Choose(_)))
        {
            self.reason = Some("effectful/proof/control expression in selected body".into());
        }
        syn_verus::visit::visit_expr(self, e);
    }
}

struct Sites<'a> {
    source: &'a str,
    sites: Vec<Site>,
    rejected: Vec<Value>,
    scope: Vec<String>,
    error: Option<String>,
}
impl Sites<'_> {
    fn add(&mut self, sig: &Signature, block: &Block, attrs: &[Attribute]) {
        if !matches!(sig.mode, FnMode::Spec(_)) {
            return;
        }
        let is_bool = matches!(&sig.output,ReturnType::Type(_,_,_,t) if matches!(t.as_ref(),Type::Path(p) if p.path.is_ident("bool")));
        if !is_bool {
            return;
        }
        let name = if self.scope.is_empty() {
            sig.ident.to_string()
        } else {
            format!("{}::{}", self.scope.join("::"), sig.ident)
        };
        let result = (|| -> Result<Site, String> {
            if !attrs.is_empty() || matches!(sig.publish, syn_verus::Publish::Uninterp(_)) {
                return Err("attributed or uninterpreted function is unsupported".into());
            }
            if sig.spec.recommends.is_some() || sig.spec.decreases.is_some() {
                return Err("recommended/recursive definitions are unsupported".into());
            }
            let expr = tail(block).ok_or("function body is not a single expression")?;
            let (lo, hi) = span_range(self.source, expr.span())?;
            if self.source[lo..hi].contains("//") || self.source[lo..hi].contains("/*") {
                return Err("comment-bearing body".into());
            }
            let function = sig.ident.to_string();
            let mut safety = BodySafety {
                function: &function,
                reason: None,
            };
            safety.visit_expr(expr);
            if let Some(reason) = safety.reason {
                return Err(reason);
            }
            let mut atoms = Vec::new();
            let formula = abstract_expr(expr, self.source, &mut atoms)?;
            if atoms.len() < 2 || atoms.len() > MAX_ATOMS {
                return Err(format!(
                    "requires 2..={MAX_ATOMS} atoms; found {}",
                    atoms.len()
                ));
            }
            let mut budget = MAX_NODES;
            Formula::read(&formula.value(), atoms.len(), &mut budget, 0)?;
            Ok(Site {
                name: name.clone(),
                lo,
                hi,
                atoms,
                formula,
            })
        })();
        match result {
            Ok(s) => self.sites.push(s),
            Err(e) => self.rejected.push(json!({"function":name,"reason":e})),
        }
    }
}

impl<'ast> Visit<'ast> for Sites<'_> {
    fn visit_file(&mut self, n: &'ast File) {
        if n.attrs
            .iter()
            .any(|a| path_name(a.path()).starts_with("verifier"))
        {
            self.error = Some("enclosing verifier attributes are unsupported".into());
            return;
        }
        syn_verus::visit::visit_file(self, n);
    }
    fn visit_item_macro(&mut self, n: &'ast ItemMacro) {
        if n.mac.path.is_ident("verus") {
            if !n.attrs.is_empty() {
                self.error = Some("attributed verus blocks are unsupported".into());
                return;
            }
            match syn_verus::parse2::<File>(n.mac.tokens.clone()) {
                Ok(f) => self.visit_file(&f),
                Err(e) => self.error = Some(e.to_string()),
            }
        }
    }
    fn visit_item_mod(&mut self, n: &'ast syn_verus::ItemMod) {
        if n.content.is_none() {
            self.error = Some("external source modules are unsupported".into());
            return;
        }
        if !n.attrs.is_empty() {
            return;
        }
        self.scope.push(n.ident.to_string());
        syn_verus::visit::visit_item_mod(self, n);
        self.scope.pop();
    }
    fn visit_item_impl(&mut self, n: &'ast syn_verus::ItemImpl) {
        if n.trait_.is_some() || !n.attrs.is_empty() {
            return;
        } // Inherent methods only.
        self.scope
            .push(format!("impl@{}", n.impl_token.span.start().line));
        syn_verus::visit::visit_item_impl(self, n);
        self.scope.pop();
    }
    fn visit_item_fn(&mut self, n: &'ast ItemFn) {
        self.add(&n.sig, &n.block, &n.attrs);
    }
    fn visit_impl_item_fn(&mut self, n: &'ast ImplItemFn) {
        self.add(&n.sig, &n.block, &n.attrs);
    }
    fn visit_trait_item_fn(&mut self, _: &'ast TraitItemFn) {}
}

fn scan_observers(tokens: TokenStream) -> Result<(), String> {
    let ts: Vec<_> = tokens.into_iter().collect();
    for (i, t) in ts.iter().enumerate() {
        match t {
            TokenTree::Group(g) => scan_observers(g.stream())?,
            TokenTree::Ident(id)
                if dangerous_source_observer(&id.to_string())
                    && matches!(ts.get(i+1),Some(TokenTree::Punct(p)) if p.as_char()=='!') =>
            {
                return Err("source-observing macro, including inside macro definitions".into())
            }
            _ => {}
        }
    }
    Ok(())
}

fn sites(file: &ParsedFile) -> Result<Sites<'_>, String> {
    // proc_macro2 source locations are only consumed in an ASCII subset here.
    if !file.source.is_ascii() {
        return Err("non-ASCII source is unsupported by this span adapter".into());
    }
    let analysis = analyze_file(file)?; // Existing whole-file macro/attribute policy.
    if analysis
        .attributes
        .iter()
        .any(|a| a == "cfg_attr" || a == "cfg")
    {
        return Err("conditional compilation may hide selected code".into());
    }
    if file
        .ast
        .attrs
        .iter()
        .any(|a| path_name(a.path()).starts_with("verifier"))
    {
        return Err("crate-level verifier attributes are unsupported".into());
    }
    scan_observers(
        file.source
            .parse::<TokenStream>()
            .map_err(|e| e.to_string())?,
    )?;
    let mut s = Sites {
        source: &file.source,
        sites: Vec::new(),
        rejected: Vec::new(),
        scope: Vec::new(),
        error: None,
    };
    s.visit_file(&file.ast);
    if let Some(e) = s.error.take() {
        return Err(e);
    }
    Ok(s)
}

fn equivalent(a: &Formula, b: &Formula, n: usize) -> Result<(), String> {
    for bits in 0..(1 << n) {
        if a.eval(bits) != b.eval(bits) {
            let values: Vec<_> = (0..n).map(|i| bits & (1 << i) != 0).collect();
            return Err(format!("not equivalent over independent atoms: {values:?}; abstract valuation, not necessarily a reachable program counterexample"));
        }
    }
    Ok(())
}

fn certificate(site: &Site, candidate: &Formula) -> String {
    let names: Vec<_> = (0..site.atoms.len()).map(|i| format!("a{i}")).collect();
    let args = names
        .iter()
        .map(|n| format!("{n}: bool"))
        .collect::<Vec<_>>()
        .join(", ");
    format!("use vstd::prelude::*;\nfn main() {{}}\nverus! {{\nproof fn obfs_equivalence({args})\n    ensures\n        ({}) <==> ({}),\n{{\n}}\n}}\n",site.formula.render(&names),candidate.render(&names))
}

fn build(file: &ParsedFile, proposal: &Value) -> Result<(String, String, String, Value), String> {
    if proposal["schema_version"] != SCHEMA
        || proposal["source_sha256"] != sha256_bytes(file.source.as_bytes())
    {
        return Err("proposal schema or frozen source hash mismatch".into());
    }
    let offset = proposal["site"].as_u64().ok_or("missing site")?;
    let analysis = sites(file)?;
    let site = analysis
        .sites
        .iter()
        .find(|s| s.lo as u64 == offset)
        .ok_or("site is not eligible")?;
    let mut budget = MAX_NODES;
    let candidate = Formula::read(&proposal["formula"], site.atoms.len(), &mut budget, 0)?;
    equivalent(&site.formula, &candidate, site.atoms.len())?;
    if candidate == site.formula {
        return Err("unchanged formula".into());
    }
    let replacement = candidate.render(&site.atoms);
    if replacement.len() > (site.hi - site.lo) * 8 + 256 {
        return Err("candidate exceeds source expansion budget".into());
    }
    let output = format!(
        "{}{}{}",
        &file.source[..site.lo],
        replacement,
        &file.source[site.hi..]
    );
    syn_verus::parse_file(&output).map_err(|e| format!("rendered output is invalid: {e}"))?;
    // Explicitly typecheck EVERY abstracted atom, even if a proposal drops it.
    // Wildcards introduce no names and do not capture references inside atoms.
    let type_checks = site
        .atoms
        .iter()
        .map(|a| format!("let _: bool = ({a});\n"))
        .collect::<String>();
    let typed = format!(
        "{}{{\n{}{}\n}}{}",
        &file.source[..site.lo],
        type_checks,
        &file.source[site.lo..site.hi],
        &file.source[site.hi..]
    );
    let cert = certificate(site, &candidate);
    let manifest = json!({"schema_version":SCHEMA,"status":"structural_and_boolean_checked_verus_pending",
        "source_sha256":sha256_bytes(file.source.as_bytes()),"output_sha256":sha256_bytes(output.as_bytes()),
        "certificate_sha256":sha256_bytes(cert.as_bytes()),"parser":PARSER_ID,
        "typed_source_sha256":sha256_bytes(typed.as_bytes()),
        "site":site.packet(&file.source),"candidate_formula":candidate.value(),
        "valuations_checked":1<<site.atoms.len(),"source_lines":file.source.lines().count(),
        "certificate_lines":cert.lines().count(),"source_expression_bytes":site.hi-site.lo,
        "candidate_expression_bytes":replacement.len(),
        "trust_policy":"assumption-free Boolean certificate; no benchmark imports; frozen atoms substituted at original scope",
        "interface_policy":"all bytes outside selected spec body expression frozen",
        "effective_triggers":"unobserved"});
    Ok((output, typed, cert, manifest))
}

fn json_text(v: &Value) -> String {
    format!("{}\n", serde_json::to_string_pretty(v).unwrap())
}

fn output_root(path: &Path) -> Result<(), String> {
    let root = env::var("VERUS_SKILL_RUN_ROOT")
        .map_err(|_| "set VERUS_SKILL_RUN_ROOT for bundle outputs")?;
    let root = Path::new(&root)
        .canonicalize()
        .map_err(|_| "run root must already exist")?;
    let parent = path
        .parent()
        .ok_or("output needs an existing parent")?
        .canonicalize()
        .map_err(|_| "output parent must exist")?;
    if !parent.starts_with(root) || path.file_name().is_none() {
        return Err("bundle must be below VERUS_SKILL_RUN_ROOT".into());
    }
    if path.exists() || path.symlink_metadata().is_ok() {
        return Err("refusing to overwrite existing bundle".into());
    }
    Ok(())
}

pub(super) fn cli(command: &str, args: Vec<String>) -> Result<(), String> {
    let usage="bool-inventory SOURCE | bool-propose SOURCE SITE SEED | bool-bundle SOURCE PROPOSAL NEW_DIR | bool-check SOURCE BUNDLE";
    match (command, args.as_slice()) {
        ("bool-inventory", [source]) => {
            let f = parse_file(Path::new(source))?;
            let a = sites(&f)?;
            println!(
                "{}",
                json_text(
                    &json!({"schema_version":SCHEMA,"source_lines":f.source.lines().count(),"sites":a.sites.iter().map(|s|s.packet(&f.source)).collect::<Vec<_>>(),"rejected":a.rejected})
                )
            );
            Ok(())
        }
        ("bool-propose", [source, offset, seed]) => {
            let f = parse_file(Path::new(source))?;
            let a = sites(&f)?;
            let offset: usize = offset.parse().map_err(|_| "invalid site")?;
            let seed: usize = seed.parse().map_err(|_| "invalid seed")?;
            let s = a
                .sites
                .iter()
                .find(|s| s.lo == offset)
                .ok_or("site not found")?;
            let mut pivots = vec![seed % s.atoms.len()];
            if s.atoms.len() >= 4 {
                pivots.push((seed % s.atoms.len() + 1) % s.atoms.len());
            }
            println!(
                "{}",
                json_text(
                    &json!({"schema_version":SCHEMA,"source_sha256":sha256_bytes(f.source.as_bytes()),"site":s.lo,"formula":s.formula.shannon(&pivots).value()})
                )
            );
            Ok(())
        }
        ("bool-bundle", [source, proposal, directory]) => {
            let dir = Path::new(directory);
            output_root(dir)?;
            let f = parse_file(Path::new(source))?;
            let p = read_manifest(Path::new(proposal))?;
            let (out, typed, cert, m) = build(&f, &p)?;
            fs::create_dir(dir).map_err(|e| e.to_string())?;
            for (name, text) in [
                ("transformed.rs", out),
                ("typed_source.rs", typed),
                ("certificate.rs", cert),
                ("manifest.json", json_text(&m)),
                ("proposal.json", json_text(&p)),
            ] {
                fs::write(dir.join(name), text).map_err(|e| e.to_string())?;
            }
            println!("{}", dir.display());
            Ok(())
        }
        ("bool-check", [source, directory]) => {
            let dir = Path::new(directory);
            let f = parse_file(Path::new(source))?;
            let p = read_manifest(&dir.join("proposal.json"))?;
            let (out, typed, cert, m) = build(&f, &p)?;
            for (name, expected) in [
                ("transformed.rs", out),
                ("typed_source.rs", typed),
                ("certificate.rs", cert),
                ("manifest.json", json_text(&m)),
            ] {
                let got = fs::read_to_string(dir.join(name)).map_err(|e| e.to_string())?;
                if got != expected {
                    return Err(format!(
                        "bundle {name} does not match regenerated source-bound artifact"
                    ));
                }
            }
            println!("PASS: source-bound Boolean abstraction, exact certificate and output");
            Ok(())
        }
        _ => Err(usage.into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    fn fixture() -> ParsedFile {
        let source =
            "verus! { pub open spec fn f(p: bool, q: bool, r: bool) -> bool { p && (q || r) } }"
                .to_owned();
        ParsedFile {
            ast: syn_verus::parse_file(&source).unwrap(),
            source,
        }
    }
    #[test]
    fn shannon_preserves_all_valuations() {
        let f = fixture();
        let ss = sites(&f).unwrap();
        let s = &ss.sites[0];
        for i in 0..3 {
            equivalent(&s.formula, &s.formula.shannon(&[i]), 3).unwrap();
        }
    }
    #[test]
    fn rejects_wrong_formula_and_code_injection() {
        let f = fixture();
        let ss = sites(&f).unwrap();
        let s = &ss.sites[0];
        let mut p = s.packet(&f.source);
        p["formula"] = json!(true);
        assert!(build(&f, &p).unwrap_err().contains("not equivalent"));
        p["formula"] = json!(["assume", true]);
        assert!(build(&f, &p).is_err());
        p["formula"] = json!(["atom", 99]);
        assert!(build(&f, &p).is_err());
    }
    #[test]
    fn source_binding_and_full_certificate_regeneration() {
        let f = fixture();
        let ss = sites(&f).unwrap();
        let s = &ss.sites[0];
        let mut p = s.packet(&f.source);
        p["formula"] = s.formula.shannon(&[0]).value();
        let (out, typed, c, m) = build(&f, &p).unwrap();
        assert!(typed.contains("let _: bool"));
        assert!(out.starts_with(&f.source[..s.lo]));
        assert!(out.ends_with(&f.source[s.hi..]));
        assert!(!c.contains("requires"));
        assert!(!c.contains("external"));
        assert!(!c.contains("spec fn f"));
        assert_eq!(m["valuations_checked"], 8);
        p["source_sha256"] = json!("stale");
        assert!(build(&f, &p).is_err());
    }
    #[test]
    fn supports_verus_big_boolean_operators() {
        let source =
            "verus! { spec fn f(p:bool,q:bool,r:bool)->bool { &&& p &&& { ||| q ||| r } } }"
                .to_owned();
        let f = ParsedFile {
            ast: syn_verus::parse_file(&source).unwrap(),
            source,
        };
        let ss = sites(&f).unwrap();
        let s = &ss.sites[0];
        assert_eq!(s.atoms.len(), 3);
        for i in 0..8 {
            assert_eq!(s.formula.eval(i), i & 1 != 0 && (i & 2 != 0 || i & 4 != 0));
        }
    }
    #[test]
    fn macros_recursion_and_nonboolean_functions_excluded() {
        let source="verus! { spec fn f(p:bool,q:bool)->bool { p && f(p,q) } spec fn g(p:bool,q:bool)->bool { p && m!(q) } spec fn h(p:int)->int { p } }".to_owned();
        let f = ParsedFile {
            ast: syn_verus::parse_file(&source).unwrap(),
            source,
        };
        let s = sites(&f).unwrap();
        assert!(s.sites.is_empty());
        assert_eq!(s.rejected.len(), 2);
    }
    #[test]
    fn observer_inside_macro_definition_rejected() {
        let source="macro_rules! loc { () => { std::line!() }; } verus! { spec fn f(p:bool,q:bool)->bool { p && q } }".to_owned();
        let f = ParsedFile {
            ast: syn_verus::parse_file(&source).unwrap(),
            source,
        };
        assert!(sites(&f).is_err());
    }
}
