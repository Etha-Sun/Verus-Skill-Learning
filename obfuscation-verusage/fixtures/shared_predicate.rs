use vstd::prelude::*;
fn main() {}
verus! {
// Two callers share this predicate; only its Boolean composition is rewritten.
pub open spec fn accepted(owner: bool, api: bool, request: bool, external: bool) -> bool {
    owner && ((api && request) || (!api && external))
}

proof fn api_path(owner: bool, api: bool, request: bool, external: bool)
    requires owner, api, request,
    ensures accepted(owner, api, request, external),
{}

proof fn external_path(owner: bool, api: bool, request: bool, external: bool)
    requires owner, !api, external,
    ensures accepted(owner, api, request, external),
{}
}
