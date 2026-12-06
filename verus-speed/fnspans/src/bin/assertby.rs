//! For each function with a body, print the facts `assert_lemma.py` needs to
//! hoist its `assert(P) by { B }` and `assert forall|x: T| A implies P by { B }`
//! blocks into standalone proof lemmas: the signature pieces (generics,
//! receiver, typed parameters, requires clauses), the identifiers bound by
//! `let` anywhere in the body, and for each assert-by its spans and the
//! identifiers it mentions. All spans are [line (1-based), column (0-based
//! chars)] pairs, start inclusive, end exclusive. One JSON line per file.

use proc_macro2::LineColumn;
use quote::ToTokens;
use serde_json::{json, Value};
use std::collections::BTreeSet;
use std::str::FromStr;
use syn_verus::spanned::Spanned;
use syn_verus::visit::{self, Visit};
use syn_verus::{
    Block, Expr, FnArgKind, FnMode, ImplItem, Item, Local, Pat, Signature, Stmt, TraitItem,
};

fn pos(s: LineColumn) -> Value {
    json!([s.line, s.column])
}

fn span_of<T: Spanned>(t: &T) -> Value {
    json!([pos(t.span().start()), pos(t.span().end())])
}

/// Single-segment path identifiers and method-call receivers mentioned in a node.
#[derive(Default)]
struct Idents(BTreeSet<String>);

impl<'ast> Visit<'ast> for Idents {
    fn visit_expr_path(&mut self, e: &'ast syn_verus::ExprPath) {
        if e.qself.is_none() && e.path.segments.len() == 1 {
            self.0.insert(e.path.segments[0].ident.to_string());
        }
        visit::visit_expr_path(self, e);
    }
    fn visit_macro(&mut self, m: &'ast syn_verus::Macro) {
        // identifiers inside macro calls are invisible to the walk; mark them
        self.0.insert("<macro>".to_string());
        visit::visit_macro(self, m);
    }
}

fn idents<'a, F: FnOnce(&mut Idents)>(f: F) -> Vec<String> {
    let mut v = Idents::default();
    f(&mut v);
    v.0.into_iter().collect()
}

/// Identifiers bound by `let` patterns anywhere in the body (outside closures too).
#[derive(Default)]
struct Lets(BTreeSet<String>);

impl<'ast> Visit<'ast> for Lets {
    fn visit_local(&mut self, l: &'ast Local) {
        let mut p = PatIdents::default();
        p.visit_pat(&l.pat);
        self.0.extend(p.0);
        visit::visit_local(self, l);
    }
    fn visit_expr_for_loop(&mut self, f: &'ast syn_verus::ExprForLoop) {
        let mut p = PatIdents::default();
        p.visit_pat(&f.pat);
        self.0.extend(p.0);
        visit::visit_expr_for_loop(self, f);
    }
    fn visit_arm(&mut self, a: &'ast syn_verus::Arm) {
        let mut p = PatIdents::default();
        p.visit_pat(&a.pat);
        self.0.extend(p.0);
        visit::visit_arm(self, a);
    }
    fn visit_expr_let(&mut self, l: &'ast syn_verus::ExprLet) {
        let mut p = PatIdents::default();
        p.visit_pat(&l.pat);
        self.0.extend(p.0);
        visit::visit_expr_let(self, l);
    }
}

#[derive(Default)]
struct PatIdents(BTreeSet<String>);

impl<'ast> Visit<'ast> for PatIdents {
    fn visit_pat_ident(&mut self, p: &'ast syn_verus::PatIdent) {
        self.0.insert(p.ident.to_string());
        visit::visit_pat_ident(self, p);
    }
}

/// JSON for an assert-by expression, or None if `e` is not one we hoist.
fn assert_json(e: &Expr) -> Option<Value> {
    match e {
        Expr::Assert(a) if a.body.is_some() && a.prover.is_none() && a.requires.is_none() => {
            let body = a.body.as_ref().unwrap();
            Some(json!({
                "kind": "plain",
                "span": span_of(e),
                "expr": span_of(&*a.expr),
                "body": span_of(&**body),
                "idents": idents(|v| { v.visit_expr(&a.expr); v.visit_block(body); }),
                "attrs": a.attrs.len(),
            }))
        }
        Expr::AssertForall(a) => {
            let mut binders = Vec::new();
            for p in a.inputs.iter() {
                match p {
                    Pat::Type(t) => binders.push(json!({
                        "name": t.pat.to_token_stream().to_string(),
                        "span": span_of(p),
                    })),
                    _ => binders.push(json!({"name": p.to_token_stream().to_string(), "untyped": true})),
                }
            }
            Some(json!({
                "kind": "forall",
                "span": span_of(e),
                "binders": binders,
                "expr": span_of(&*a.expr),
                "implies": a.implies.as_ref().map(|(_, q)| span_of(&**q)),
                "body": span_of(&*a.body),
                "idents": idents(|v| {
                    v.visit_expr(&a.expr);
                    if let Some((_, q)) = &a.implies { v.visit_expr(q); }
                    v.visit_block(&a.body);
                }),
                "attrs": a.attrs.len(),
            }))
        }
        _ => None,
    }
}

/// Facts that hold where an assert-by sits, collected along the path from the
/// function entry: earlier asserts ("req"), branch conditions ("req" or
/// "neg"), match arms ("matches"), and earlier proof-mode call statements
/// ("stmt", replayed at the start of the lemma body). `complete` is false when
/// the walk passed through a construct it does not model (loops, closures,
/// let initializers, ...), so the context may miss facts.
struct Walker {
    out: Vec<Value>,
    ctx: Vec<Value>,
}

impl Walker {
    fn record(&mut self, e: &Expr, complete: bool) {
        if let Some(mut j) = assert_json(e) {
            j["context"] = json!(self.ctx.clone());
            j["complete"] = json!(complete);
            self.out.push(j);
        }
    }

    fn block(&mut self, b: &Block, in_proof: bool) {
        let n = self.ctx.len();
        for st in &b.stmts {
            match st {
                Stmt::Expr(e, _) => self.stmt(e, in_proof),
                Stmt::Local(l) => {
                    if let Some(init) = &l.init {
                        self.opaque(&init.expr);
                        if let Some((_, d)) = &init.diverge {
                            self.opaque(d);
                        }
                    }
                }
                Stmt::Macro(m) => {
                    if in_proof {
                        self.ctx.push(json!({"kind": "stmt", "span": span_of(m)}));
                    }
                }
                Stmt::Item(_) => {}
            }
        }
        self.ctx.truncate(n);
    }

    fn stmt(&mut self, e: &Expr, in_proof: bool) {
        match e {
            Expr::Assert(a) => {
                if assert_json(e).is_some() {
                    self.record(e, true);
                }
                self.ctx.push(json!({"kind": "req", "span": span_of(&*a.expr)}));
            }
            Expr::AssertForall(_) => self.record(e, true),
            Expr::If(i) => {
                let is_let = matches!(&*i.cond, Expr::Let(_));
                if !is_let {
                    self.ctx.push(json!({"kind": "req", "span": span_of(&*i.cond)}));
                }
                self.block(&i.then_branch, in_proof);
                if !is_let {
                    self.ctx.pop();
                }
                if let Some((_, els)) = &i.else_branch {
                    if !is_let {
                        self.ctx.push(json!({"kind": "neg", "span": span_of(&*i.cond)}));
                    }
                    self.stmt(els, in_proof);
                    if !is_let {
                        self.ctx.pop();
                    }
                }
            }
            Expr::Match(m) => {
                for arm in &m.arms {
                    let mut pushed = 0;
                    if arm.guard.is_none() {
                        self.ctx.push(json!({"kind": "matches", "span": span_of(&*m.expr),
                                             "pat": span_of(&arm.pat)}));
                        pushed += 1;
                    }
                    self.stmt(&arm.body, in_proof);
                    for _ in 0..pushed {
                        self.ctx.pop();
                    }
                }
            }
            Expr::Block(b) => self.block(&b.block, in_proof),
            Expr::Unary(u) if matches!(u.op, syn_verus::UnOp::Proof(_)) => self.stmt(&u.expr, true),
            Expr::Call(_) | Expr::MethodCall(_) | Expr::Macro(_) => {
                self.opaque(e);
                if in_proof {
                    self.ctx.push(json!({"kind": "stmt", "span": span_of(e)}));
                }
            }
            _ => self.opaque(e),
        }
    }

    /// Asserts inside constructs the walk does not model.
    fn opaque(&mut self, e: &Expr) {
        let mut v = Opaque(Vec::new());
        v.visit_expr(e);
        for a in v.0 {
            self.record(a, false);
        }
    }
}

struct Opaque<'a>(Vec<&'a Expr>);

impl<'ast> Visit<'ast> for Opaque<'ast> {
    fn visit_expr(&mut self, e: &'ast Expr) {
        if assert_json(e).is_some() {
            self.0.push(e);
            return;
        }
        visit::visit_expr(self, e);
    }
}

fn record(out: &mut Vec<Value>, sig: &Signature, block: &Block, item_start: LineColumn,
          impl_ctx: Option<(bool, LineColumn)>, in_verus: bool) {
    let in_proof = !matches!(sig.mode, FnMode::Default | FnMode::Exec(_));
    let mut walker = Walker { out: Vec::new(), ctx: Vec::new() };
    walker.block(block, in_proof);
    if walker.out.is_empty() {
        return;
    }
    let mode = match &sig.mode {
        FnMode::Spec(_) | FnMode::SpecChecked(_) => "spec",
        FnMode::Proof(_) | FnMode::ProofAxiom(_) => "proof",
        _ => "exec",
    };
    let mut params = Vec::new();
    let mut receiver = Value::Null;
    for arg in sig.inputs.iter() {
        let tracked = arg.tracked.is_some();
        match &arg.kind {
            FnArgKind::Receiver(r) => {
                receiver = json!({
                    "span": span_of(r),
                    "ref": r.reference.is_some(),
                    "mut": r.mutability.is_some(),
                    "tracked": tracked,
                });
            }
            FnArgKind::Typed(t) => {
                let mut p = PatIdents::default();
                p.visit_pat(&t.pat);
                params.push(json!({
                    "names": p.0.into_iter().collect::<Vec<_>>(),
                    "pat_is_ident": matches!(&*t.pat, Pat::Ident(_)),
                    "span": span_of(t),
                    "ty": span_of(&*t.ty),
                    "tracked": tracked,
                    "mut_ref": matches!(&*t.ty, syn_verus::Type::Reference(r) if r.mutability.is_some()),
                }));
            }
        }
    }
    let requires: Vec<Value> = sig.spec.requires.as_ref()
        .map(|r| r.exprs.exprs.iter().map(|e| span_of(e)).collect())
        .unwrap_or_default();
    let mut lets = Lets::default();
    lets.visit_block(block);
    let g = &sig.generics;
    out.push(json!({
        "name": sig.ident.to_string(),
        "mode": mode,
        "in_verus": in_verus,
        "item_start": pos(item_start),
        "body": span_of(block),
        "impl": impl_ctx.map(|(is_trait, start)| json!({"trait": is_trait, "start": pos(start)})),
        "generics": if g.params.is_empty() { Value::Null } else { span_of(g) },
        "where": g.where_clause.as_ref().map(|w| span_of(w)),
        "receiver": receiver,
        "params": params,
        "requires": requires,
        "has_ensures": sig.spec.ensures.is_some(),
        "lets": lets.0.into_iter().collect::<Vec<_>>(),
        "asserts": walker.out,
    }));
}

fn item_start<T: Spanned>(attrs: &[syn_verus::Attribute], node: &T) -> LineColumn {
    attrs.first().map(|a| a.span().start()).unwrap_or_else(|| node.span().start())
}

fn visit_items(items: &[Item], in_verus: bool, out: &mut Vec<Value>) {
    for item in items {
        match item {
            Item::Fn(f) => record(out, &f.sig, &f.block, item_start(&f.attrs, &f.sig), None, in_verus),
            Item::Impl(i) => {
                let ctx = Some((i.trait_.is_some(), i.span().start()));
                for ii in &i.items {
                    if let ImplItem::Fn(f) = ii {
                        record(out, &f.sig, &f.block, item_start(&f.attrs, &f.sig), ctx, in_verus);
                    }
                }
            }
            Item::Trait(t) => {
                for ti in &t.items {
                    if let TraitItem::Fn(f) = ti {
                        if let Some(b) = &f.default {
                            record(out, &f.sig, b, item_start(&f.attrs, &f.sig),
                                   Some((true, t.span().start())), in_verus);
                        }
                    }
                }
            }
            Item::Mod(m) => {
                if let Some((_, inner)) = &m.content {
                    visit_items(inner, in_verus, out);
                }
            }
            Item::Macro(m) if m.mac.path.is_ident("verus") => {
                if let Ok(f) = syn_verus::parse2::<syn_verus::File>(m.mac.tokens.clone()) {
                    visit_items(&f.items, true, out);
                }
            }
            _ => {}
        }
    }
}

fn main() {
    for path in std::env::args().skip(1) {
        let code = std::fs::read_to_string(&path).unwrap_or_default();
        let parsed = proc_macro2::TokenStream::from_str(&code)
            .map_err(|e| e.to_string())
            .and_then(|ts| syn_verus::parse2::<syn_verus::File>(ts).map_err(|e| e.to_string()));
        let line = match parsed {
            Ok(file) => {
                let mut fns = Vec::new();
                visit_items(&file.items, false, &mut fns);
                json!({"file": path, "functions": fns})
            }
            Err(e) => json!({"file": path, "error": e, "functions": []}),
        };
        println!("{}", line);
    }
}
