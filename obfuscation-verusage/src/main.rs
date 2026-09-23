use serde_json::{json, Value};
mod boolean;
use sha2::{Digest, Sha256};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process;
use syn_verus::spanned::Spanned;
use syn_verus::visit::Visit;
use syn_verus::{
    Attribute, BinOp, Ensures, Expr, File, FnMode, ImplItemFn, ItemFn, ItemMacro, Macro,
    TraitItemFn,
};

const SCHEMA_VERSION: &str = "verusage-obfuscation-manifest-v1";
const RULE_ID: &str = "spec-imply-to-not-or-v1";
const PARSER_ID: &str = "syn_verus-2.0.96";

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
enum SpecContext {
    None,
    Ensures,
    SpecBody,
}

impl SpecContext {
    fn label(self) -> &'static str {
        match self {
            SpecContext::None => "none",
            SpecContext::Ensures => "ensures",
            SpecContext::SpecBody => "spec_body",
        }
    }
}

#[derive(Debug)]
struct Candidate {
    index: usize,
    context: SpecContext,
    before: String,
    after: String,
    byte_start: usize,
    byte_end: usize,
    nested_macros: Vec<String>,
}

#[derive(Debug)]
struct MacroUse {
    name: String,
    byte_start: usize,
    byte_end: usize,
}

#[derive(Debug)]
struct Analysis {
    candidates: Vec<Candidate>,
    macros: Vec<MacroUse>,
    attributes: Vec<String>,
}

fn line_column_offset(source: &str, line: usize, column: usize) -> Option<usize> {
    if line == 0 {
        return None;
    }
    let mut offset = 0usize;
    for (index, segment) in source.split_inclusive('\n').enumerate() {
        if index + 1 == line {
            return (column <= segment.len()).then_some(offset + column);
        }
        offset += segment.len();
    }
    if line == source.lines().count() + 1 && column == 0 {
        Some(source.len())
    } else {
        None
    }
}

fn is_spec_mode(mode: &FnMode) -> bool {
    matches!(mode, FnMode::Spec(_) | FnMode::SpecChecked(_))
}

fn path_name(path: &syn_verus::Path) -> String {
    path.segments
        .iter()
        .map(|segment| segment.ident.to_string())
        .collect::<Vec<_>>()
        .join("::")
}

fn allowed_attribute(name: &str) -> bool {
    name == "allow"
        || name == "cfg"
        || name == "cfg_attr"
        || name == "derive"
        || name == "doc"
        || name == "inline"
        || name == "is_variant"
        || name == "macro_export"
        || name == "repr"
        || name == "trigger"
        || name == "verifier"
        || name.starts_with("verifier::")
}

fn dangerous_source_observer(name: &str) -> bool {
    matches!(
        name,
        "column"
            | "concat"
            | "env"
            | "file"
            | "include"
            | "include_bytes"
            | "include_str"
            | "line"
            | "module_path"
            | "option_env"
    )
}

struct CandidateCollector<'source> {
    source: &'source str,
    context: SpecContext,
    candidates: Vec<Candidate>,
    macros: Vec<MacroUse>,
    attributes: Vec<String>,
    unknown_attributes: Vec<String>,
}

impl<'source> CandidateCollector<'source> {
    fn new(source: &'source str) -> Self {
        Self {
            source,
            context: SpecContext::None,
            candidates: Vec::new(),
            macros: Vec::new(),
            attributes: Vec::new(),
            unknown_attributes: Vec::new(),
        }
    }

    fn visit_verus_macro(&mut self, mac: &Macro) {
        let parsed: File = syn_verus::parse2(mac.tokens.clone())
            .unwrap_or_else(|error| panic!("cannot parse verus! body: {error}"));
        self.visit_file(&parsed);
    }

    fn visit_function_body(&mut self, mode: &FnMode, block: &syn_verus::Block) {
        let previous = self.context;
        self.context = if is_spec_mode(mode) {
            SpecContext::SpecBody
        } else {
            SpecContext::None
        };
        self.visit_block(block);
        self.context = previous;
    }
}

impl<'ast> Visit<'ast> for CandidateCollector<'_> {
    fn visit_item_macro(&mut self, node: &'ast ItemMacro) {
        if node.mac.path.is_ident("verus") {
            self.visit_verus_macro(&node.mac);
        } else {
            syn_verus::visit::visit_item_macro(self, node);
        }
    }

    fn visit_macro(&mut self, node: &'ast Macro) {
        let span = node.span();
        let start = span.start();
        let end = span.end();
        let byte_start = line_column_offset(self.source, start.line, start.column)
            .unwrap_or_else(|| panic!("cannot map macro start span to source bytes"));
        let byte_end = line_column_offset(self.source, end.line, end.column)
            .unwrap_or_else(|| panic!("cannot map macro end span to source bytes"));
        self.macros.push(MacroUse {
            name: path_name(&node.path),
            byte_start,
            byte_end,
        });
    }

    fn visit_attribute(&mut self, node: &'ast Attribute) {
        let name = path_name(node.path());
        self.attributes.push(name.clone());
        if !allowed_attribute(&name) {
            self.unknown_attributes.push(name);
        }
    }

    fn visit_item_fn(&mut self, node: &'ast ItemFn) {
        for attribute in &node.attrs {
            self.visit_attribute(attribute);
        }
        self.visit_signature(&node.sig);
        self.visit_function_body(&node.sig.mode, &node.block);
    }

    fn visit_impl_item_fn(&mut self, node: &'ast ImplItemFn) {
        for attribute in &node.attrs {
            self.visit_attribute(attribute);
        }
        self.visit_signature(&node.sig);
        self.visit_function_body(&node.sig.mode, &node.block);
    }

    fn visit_trait_item_fn(&mut self, node: &'ast TraitItemFn) {
        for attribute in &node.attrs {
            self.visit_attribute(attribute);
        }
        self.visit_signature(&node.sig);
        if let Some(block) = &node.default {
            self.visit_function_body(&node.sig.mode, block);
        }
    }

    fn visit_ensures(&mut self, node: &'ast Ensures) {
        let previous = self.context;
        self.context = SpecContext::Ensures;
        syn_verus::visit::visit_ensures(self, node);
        self.context = previous;
    }

    fn visit_expr(&mut self, node: &'ast Expr) {
        syn_verus::visit::visit_expr(self, node);
        if self.context == SpecContext::None {
            return;
        }
        if let Expr::Binary(binary) = node {
            if matches!(binary.op, BinOp::Imply(_)) {
                let span = node.span();
                let start = span.start();
                let end = span.end();
                let byte_start = line_column_offset(self.source, start.line, start.column)
                    .unwrap_or_else(|| panic!("cannot map candidate start span to source bytes"));
                let byte_end = line_column_offset(self.source, end.line, end.column)
                    .unwrap_or_else(|| panic!("cannot map candidate end span to source bytes"));
                let before = self.source[byte_start..byte_end].to_owned();
                let left_start = binary.left.span().start();
                let left_end = binary.left.span().end();
                let left_byte_start =
                    line_column_offset(self.source, left_start.line, left_start.column)
                        .unwrap_or_else(|| {
                            panic!("cannot map left operand start span to source bytes")
                        });
                let left_byte_end = line_column_offset(self.source, left_end.line, left_end.column)
                    .unwrap_or_else(|| panic!("cannot map left operand end span to source bytes"));
                let right_start = binary.right.span().start();
                let right_end = binary.right.span().end();
                let right_byte_start =
                    line_column_offset(self.source, right_start.line, right_start.column)
                        .unwrap_or_else(|| {
                            panic!("cannot map right operand start span to source bytes")
                        });
                let right_byte_end =
                    line_column_offset(self.source, right_end.line, right_end.column)
                        .unwrap_or_else(|| {
                            panic!("cannot map right operand end span to source bytes")
                        });
                let nested_macros = self
                    .macros
                    .iter()
                    .filter(|mac| mac.byte_start >= byte_start && mac.byte_end <= byte_end)
                    .map(|mac| mac.name.clone())
                    .collect();
                let after = format!(
                    "!({}) || ({})",
                    &self.source[left_byte_start..left_byte_end],
                    &self.source[right_byte_start..right_byte_end]
                );
                self.candidates.push(Candidate {
                    index: self.candidates.len(),
                    context: self.context,
                    before,
                    after,
                    byte_start,
                    byte_end,
                    nested_macros,
                });
            }
        }
    }
}

struct ParsedFile {
    source: String,
    ast: File,
}

fn parse_file(path: &Path) -> Result<ParsedFile, String> {
    let source = fs::read_to_string(path)
        .map_err(|error| format!("cannot read {}: {error}", path.display()))?;
    let ast = syn_verus::parse_file(&source)
        .map_err(|error| format!("cannot parse {} as Rust/Verus: {error}", path.display()))?;
    Ok(ParsedFile { source, ast })
}

fn analyze_file(file: &ParsedFile) -> Result<Analysis, String> {
    let mut collector = CandidateCollector::new(&file.source);
    collector.visit_file(&file.ast);
    let mut dangerous: Vec<String> = collector
        .macros
        .iter()
        .filter(|mac| dangerous_source_observer(&mac.name))
        .map(|mac| mac.name.clone())
        .collect();
    dangerous.sort();
    dangerous.dedup();
    if !dangerous.is_empty() {
        return Err(format!(
            "source-observing macro invocation(s) are unsupported: {}",
            dangerous.join(", ")
        ));
    }
    collector.unknown_attributes.sort();
    collector.unknown_attributes.dedup();
    if !collector.unknown_attributes.is_empty() {
        return Err(format!(
            "unknown attribute(s) may affect expansion and are unsupported: {}",
            collector.unknown_attributes.join(", ")
        ));
    }
    collector.attributes.sort();
    collector.attributes.dedup();
    Ok(Analysis {
        candidates: collector.candidates,
        macros: collector.macros,
        attributes: collector.attributes,
    })
}

fn splice_candidate(source: &str, candidate: &Candidate) -> Result<String, String> {
    if !candidate.nested_macros.is_empty() {
        return Err(format!(
            "selected implication contains unsupported macro invocation(s): {}",
            candidate.nested_macros.join(", ")
        ));
    }
    if candidate.before.contains("//") || candidate.before.contains("/*") {
        return Err("selected implication contains a comment; this prototype rejects comment-bearing candidates".to_owned());
    }
    let mut output =
        String::with_capacity(source.len() - candidate.before.len() + candidate.after.len());
    output.push_str(&source[..candidate.byte_start]);
    output.push_str(&candidate.after);
    output.push_str(&source[candidate.byte_end..]);
    Ok(output)
}

fn sha256_bytes(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn sha256_file(path: &Path) -> Result<String, String> {
    let bytes =
        fs::read(path).map_err(|error| format!("cannot read {}: {error}", path.display()))?;
    Ok(sha256_bytes(&bytes))
}

fn file_name(path: &Path) -> String {
    path.file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("<non-utf8>")
        .to_owned()
}

fn read_manifest(path: &Path) -> Result<Value, String> {
    let text = fs::read_to_string(path)
        .map_err(|error| format!("cannot read manifest {}: {error}", path.display()))?;
    serde_json::from_str(&text)
        .map_err(|error| format!("invalid manifest {}: {error}", path.display()))
}

fn manifest_index(manifest: &Value) -> Result<usize, String> {
    manifest
        .get("candidate_index")
        .and_then(Value::as_u64)
        .map(|value| value as usize)
        .ok_or_else(|| "manifest candidate_index is missing or invalid".to_owned())
}

fn check_pair(
    source_path: &Path,
    output_path: &Path,
    selected: usize,
) -> Result<Candidate, String> {
    let source = parse_file(source_path)?;
    let output = parse_file(output_path)?;
    let analysis = analyze_file(&source)?;
    let candidate = analysis
        .candidates
        .into_iter()
        .find(|candidate| candidate.index == selected)
        .ok_or_else(|| format!("candidate index {selected} is out of range"))?;
    let expected = splice_candidate(&source.source, &candidate)?;
    if expected != output.source {
        return Err(
            "structural check failed: output bytes differ outside the selected AST-spanned implication rewrite"
                .to_owned(),
        );
    }
    Ok(candidate)
}

fn inventory(path: &Path) -> Result<(), String> {
    let file = parse_file(path)?;
    let analysis = analyze_file(&file)?;
    let values: Vec<Value> = analysis
        .candidates
        .iter()
        .map(|candidate| {
            json!({
                "index": candidate.index,
                "context": candidate.context.label(),
                "before": candidate.before,
                "after": candidate.after,
                "nested_macros": candidate.nested_macros,
                "supported": candidate.nested_macros.is_empty()
                    && !candidate.before.contains("//")
                    && !candidate.before.contains("/*"),
            })
        })
        .collect();
    println!(
        "{}",
        serde_json::to_string_pretty(&json!({
            "schema_version": SCHEMA_VERSION,
            "rule_id": RULE_ID,
            "parser": PARSER_ID,
            "source_file": file_name(path),
            "source_sha256": sha256_file(path)?,
            "candidate_count": values.len(),
            "candidates": values,
            "frozen_macro_inventory": analysis.macros.iter().map(|mac| mac.name.as_str()).collect::<Vec<_>>(),
            "attribute_inventory": analysis.attributes,
        }))
        .unwrap()
    );
    Ok(())
}

fn transform(
    source_path: &Path,
    output_path: &Path,
    manifest_path: &Path,
    selected: usize,
) -> Result<(), String> {
    if output_path == source_path {
        return Err("refusing to overwrite the source file".to_owned());
    }
    let source = parse_file(source_path)?;
    let analysis = analyze_file(&source)?;
    let candidate = analysis
        .candidates
        .iter()
        .find(|candidate| candidate.index == selected)
        .ok_or_else(|| {
            format!(
                "candidate index {selected} is out of range; found {}",
                analysis.candidates.len()
            )
        })?;
    let rendered = splice_candidate(&source.source, candidate)?;
    if let Some(parent) = output_path.parent() {
        fs::create_dir_all(parent)
            .map_err(|error| format!("cannot create {}: {error}", parent.display()))?;
    }
    fs::write(output_path, rendered)
        .map_err(|error| format!("cannot write {}: {error}", output_path.display()))?;
    check_pair(source_path, output_path, selected)?;

    let manifest = json!({
        "schema_version": SCHEMA_VERSION,
        "status": "structurally_certified_unverified",
        "rule_id": RULE_ID,
        "parser": PARSER_ID,
        "source_file": file_name(source_path),
        "output_file": file_name(output_path),
        "source_sha256": sha256_file(source_path)?,
        "output_sha256": sha256_file(output_path)?,
        "candidate_index": selected,
        "candidate_count": analysis.candidates.len(),
        "context": candidate.context.label(),
        "before": candidate.before,
        "after": candidate.after,
        "nested_macros": candidate.nested_macros,
        "structural_certificate": "output bytes equal source bytes except for one AST-spanned selected rule application",
        "rule_certificate": "certificates/implication_equiv.rs",
        "requires_policy": "frozen",
        "executable_body_policy": "frozen",
        "proof_body_policy": "frozen",
        "trusted_interface_policy": "all bytes outside the selected AST span frozen",
        "effective_triggers": "unobserved",
        "frozen_macro_inventory": analysis.macros.iter().map(|mac| mac.name.as_str()).collect::<Vec<_>>(),
        "attribute_inventory": analysis.attributes,
        "verification": {
            "clean_endpoint": "not_run",
            "transformed_endpoint": "not_run",
            "rule_certificate": "not_run"
        }
    });
    if let Some(parent) = manifest_path.parent() {
        fs::create_dir_all(parent)
            .map_err(|error| format!("cannot create {}: {error}", parent.display()))?;
    }
    fs::write(
        manifest_path,
        format!("{}\n", serde_json::to_string_pretty(&manifest).unwrap()),
    )
    .map_err(|error| format!("cannot write {}: {error}", manifest_path.display()))?;
    println!("wrote {}", output_path.display());
    println!("wrote {}", manifest_path.display());
    Ok(())
}

fn check(source_path: &Path, output_path: &Path, manifest_path: &Path) -> Result<(), String> {
    let manifest = read_manifest(manifest_path)?;
    if manifest.get("schema_version").and_then(Value::as_str) != Some(SCHEMA_VERSION) {
        return Err("manifest schema_version mismatch".to_owned());
    }
    if manifest.get("rule_id").and_then(Value::as_str) != Some(RULE_ID) {
        return Err("manifest rule_id mismatch".to_owned());
    }
    if manifest.get("parser").and_then(Value::as_str) != Some(PARSER_ID) {
        return Err("manifest parser mismatch".to_owned());
    }
    for (field, expected) in [
        ("status", "structurally_certified_unverified"),
        ("requires_policy", "frozen"),
        ("executable_body_policy", "frozen"),
        ("proof_body_policy", "frozen"),
        (
            "trusted_interface_policy",
            "all bytes outside the selected AST span frozen",
        ),
        ("effective_triggers", "unobserved"),
    ] {
        if manifest.get(field).and_then(Value::as_str) != Some(expected) {
            return Err(format!("manifest {field} mismatch"));
        }
    }
    let expected_source_hash = manifest
        .get("source_sha256")
        .and_then(Value::as_str)
        .ok_or_else(|| "manifest source_sha256 is missing".to_owned())?;
    let expected_output_hash = manifest
        .get("output_sha256")
        .and_then(Value::as_str)
        .ok_or_else(|| "manifest output_sha256 is missing".to_owned())?;
    if sha256_file(source_path)? != expected_source_hash {
        return Err("source hash does not match manifest".to_owned());
    }
    if sha256_file(output_path)? != expected_output_hash {
        return Err("output hash does not match manifest".to_owned());
    }
    let selected = manifest_index(&manifest)?;
    let candidate = check_pair(source_path, output_path, selected)?;
    let source = parse_file(source_path)?;
    let analysis = analyze_file(&source)?;
    let macro_inventory: Vec<Value> = analysis
        .macros
        .iter()
        .map(|mac| Value::String(mac.name.clone()))
        .collect();
    let attribute_inventory: Vec<Value> = analysis
        .attributes
        .iter()
        .map(|attribute| Value::String(attribute.clone()))
        .collect();
    let nested_macros: Vec<Value> = candidate
        .nested_macros
        .iter()
        .map(|mac| Value::String(mac.clone()))
        .collect();
    if manifest.get("before").and_then(Value::as_str) != Some(candidate.before.as_str())
        || manifest.get("after").and_then(Value::as_str) != Some(candidate.after.as_str())
        || manifest.get("context").and_then(Value::as_str) != Some(candidate.context.label())
        || manifest.get("candidate_count").and_then(Value::as_u64)
            != Some(analysis.candidates.len() as u64)
        || manifest
            .get("frozen_macro_inventory")
            .and_then(Value::as_array)
            != Some(&macro_inventory)
        || manifest
            .get("attribute_inventory")
            .and_then(Value::as_array)
            != Some(&attribute_inventory)
        || manifest.get("nested_macros").and_then(Value::as_array) != Some(&nested_macros)
    {
        return Err("manifest candidate details do not match parsed source".to_owned());
    }
    println!("PASS: source/output pair matches {RULE_ID} at candidate {selected}");
    Ok(())
}

fn usage() -> ! {
    eprintln!("usage:");
    eprintln!("  verusage-obfuscator inventory SOURCE.rs");
    eprintln!("  verusage-obfuscator transform SOURCE.rs OUTPUT.rs MANIFEST.json CANDIDATE_INDEX");
    eprintln!("  verusage-obfuscator check SOURCE.rs OUTPUT.rs MANIFEST.json");
    process::exit(2);
}

fn path_arg(value: Option<String>) -> PathBuf {
    value.map(PathBuf::from).unwrap_or_else(|| usage())
}

fn run() -> Result<(), String> {
    let mut args = env::args().skip(1);
    match args.next().as_deref() {
        Some(command) if command.starts_with("bool-") => boolean::cli(command, args.collect()),
        Some("inventory") => {
            let source = path_arg(args.next());
            if args.next().is_some() {
                usage();
            }
            inventory(&source)
        }
        Some("transform") => {
            let source = path_arg(args.next());
            let output = path_arg(args.next());
            let manifest = path_arg(args.next());
            let selected: usize = args
                .next()
                .unwrap_or_else(|| usage())
                .parse()
                .map_err(|_| "candidate index must be a non-negative integer".to_owned())?;
            if args.next().is_some() {
                usage();
            }
            transform(&source, &output, &manifest, selected)
        }
        Some("check") => {
            let source = path_arg(args.next());
            let output = path_arg(args.next());
            let manifest = path_arg(args.next());
            if args.next().is_some() {
                usage();
            }
            check(&source, &output, &manifest)
        }
        _ => usage(),
    }
}

fn main() {
    if let Err(error) = run() {
        eprintln!("ERROR: {error}");
        process::exit(1);
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn parsed(source: &str) -> ParsedFile {
        ParsedFile {
            source: source.to_owned(),
            ast: syn_verus::parse_file(source).unwrap(),
        }
    }

    fn temp_dir(label: &str) -> PathBuf {
        let nonce = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let path = env::temp_dir().join(format!(
            "verusage-obfuscator-{label}-{}-{nonce}",
            process::id()
        ));
        fs::create_dir_all(&path).unwrap();
        path
    }

    #[test]
    fn only_spec_bodies_and_ensures_are_candidates() {
        let source = r#"
verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
proof fn target(p: bool, q: bool)
    requires p ==> q,
    ensures p ==> q,
{
    assert(p ==> q);
}
}
"#;
        let candidates = analyze_file(&parsed(source)).unwrap().candidates;
        assert_eq!(candidates.len(), 2);
        assert_eq!(candidates[0].context, SpecContext::SpecBody);
        assert_eq!(candidates[1].context, SpecContext::Ensures);
    }

    #[test]
    fn exact_splice_changes_only_selected_expression() {
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool {
    p ==> q
}
}
"#;
        let parsed = parsed(source);
        let candidates = analyze_file(&parsed).unwrap().candidates;
        let output = splice_candidate(source, &candidates[0]).unwrap();
        assert_eq!(
            output,
            r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool {
    !(p) || (q)
}
}
"#
        );
        syn_verus::parse_file(&output).unwrap();
    }

    #[test]
    fn macros_outside_selected_span_are_frozen_and_inventoried() {
        let allowed = r#"verus! {
#[verifier::external_body]
proof fn helper() { unimplemented!() }
proof fn other() { mystery!() }
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        let analysis = analyze_file(&parsed(allowed)).unwrap();
        assert_eq!(analysis.candidates.len(), 1);
        let macro_names: Vec<&str> = analysis
            .macros
            .iter()
            .map(|mac| mac.name.as_str())
            .collect();
        assert!(macro_names.contains(&"unimplemented"));
        assert!(macro_names.contains(&"mystery"));
        assert!(splice_candidate(allowed, &analysis.candidates[0]).is_ok());
    }

    #[test]
    fn macro_inside_selected_span_is_rejected() {
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> mystery!(q) }
}
"#;
        let analysis = analyze_file(&parsed(source)).unwrap();
        assert!(splice_candidate(source, &analysis.candidates[0])
            .unwrap_err()
            .contains("mystery"));
    }

    #[test]
    fn source_observer_and_unknown_attribute_are_rejected() {
        let source_observer = r#"verus! {
proof fn helper() { let _name = file!(); }
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        assert!(analyze_file(&parsed(source_observer))
            .unwrap_err()
            .contains("source-observing"));

        let unknown_attribute = r#"verus! {
#[custom_transform]
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        assert!(analyze_file(&parsed(unknown_attribute))
            .unwrap_err()
            .contains("custom_transform"));
    }

    #[test]
    fn comment_bearing_candidate_is_rejected() {
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p /* keep */ ==> q }
}
"#;
        let parsed = parsed(source);
        let candidates = analyze_file(&parsed).unwrap().candidates;
        assert!(splice_candidate(source, &candidates[0])
            .unwrap_err()
            .contains("comment"));
    }

    #[test]
    fn checker_rejects_any_extra_edit() {
        let directory = temp_dir("extra-edit");
        let source_path = directory.join("source.rs");
        let output_path = directory.join("output.rs");
        let manifest_path = directory.join("manifest.json");
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        fs::write(&source_path, source).unwrap();
        transform(&source_path, &output_path, &manifest_path, 0).unwrap();
        let mut output = fs::read_to_string(&output_path).unwrap();
        output.push_str("// unrelated edit\n");
        fs::write(&output_path, output).unwrap();
        assert!(check_pair(&source_path, &output_path, 0)
            .unwrap_err()
            .contains("outside"));
    }

    #[test]
    fn manifest_hashes_reject_stale_source() {
        let directory = temp_dir("stale-source");
        let source_path = directory.join("source.rs");
        let output_path = directory.join("output.rs");
        let manifest_path = directory.join("manifest.json");
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        fs::write(&source_path, source).unwrap();
        transform(&source_path, &output_path, &manifest_path, 0).unwrap();
        fs::write(&source_path, format!("{source}\n")).unwrap();
        assert!(check(&source_path, &output_path, &manifest_path)
            .unwrap_err()
            .contains("source hash"));
    }

    #[test]
    fn checker_rejects_tampered_policy_manifest() {
        let directory = temp_dir("tampered-manifest");
        let source_path = directory.join("source.rs");
        let output_path = directory.join("output.rs");
        let manifest_path = directory.join("manifest.json");
        let source = r#"verus! {
pub open spec fn predicate(p: bool, q: bool) -> bool { p ==> q }
}
"#;
        fs::write(&source_path, source).unwrap();
        transform(&source_path, &output_path, &manifest_path, 0).unwrap();
        let mut manifest: Value =
            serde_json::from_str(&fs::read_to_string(&manifest_path).unwrap()).unwrap();
        manifest["requires_policy"] = Value::String("changed".to_owned());
        fs::write(
            &manifest_path,
            serde_json::to_string_pretty(&manifest).unwrap(),
        )
        .unwrap();
        assert!(check(&source_path, &output_path, &manifest_path)
            .unwrap_err()
            .contains("requires_policy"));
    }
}
