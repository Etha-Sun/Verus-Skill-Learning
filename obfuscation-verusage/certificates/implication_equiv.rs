use vstd::prelude::*;

fn main() {}

verus! {

proof fn implication_equiv(p: bool, q: bool)
    ensures
        (p ==> q) <==> (!p || q),
{
}
}
