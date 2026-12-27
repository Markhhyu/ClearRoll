"""Return an in-memory Q5 test. Never edit the desktop or Q4 test in place."""

from hashlib import sha256
from pathlib import Path

FROZEN = "303b2a040da38a201b0cada5408b6f1972973fb8155b9fc0bf7854adc884447b"
Q4 = Path(__file__).resolve().parents[1] / "ownership" / "ownership.test.ts"
RECORDS = """
function fixture(kind: string): Obj {
  const root = recipe(0.125);
  const active = recipe(0.125);
  if (kind === 'extra') active.onlyHere = 8;
  if (kind === 'newer') delete root.processVersion;
  if (kind === 'older') delete active.processVersion;
  if (kind === 'turn') active.geometry.quarterTurns = 2;
  if (kind === 'mask') {
    for (const sc of [active, root]) sc.adjustments.local = [{kind:'future-mask'}];
  }
  root.activeVariantId = 'second';
  root.variants = [
    {id:'first', name:'first', recipe:recipe(-0.5)},
    {id:'second', name:'second', recipe:active},
  ];
  root.snapshots = [{id:'snap', name:'snap', variantId:'first', createdAt:'2026-01-01T00:00:00Z', recipe:recipe(-0.75)}];
  return root;
}

function answers(before: Obj, kind: string, route: string): Obj[] {
  const edited = pack(before);
  const row = edited.variants[1].recipe;
  for (const side of [row, edited]) {
    side.adjustments.exposure = 0.75;
    side.state = {stale:{}};
  }
  const choices = [pack(edited)];
  if (kind !== 'same' && route !== 'library') {
    if (kind === 'extra') delete row.onlyHere;
    if (kind === 'newer') delete row.processVersion;
    if (kind === 'older') row.processVersion = 2;
    if (kind === 'turn') row.geometry.quarterTurns = 0;
    if (kind === 'mask') {
      row.adjustments.local = [];
      edited.adjustments.local = [];
    }
    choices.push(edited);
  }
  return choices;
}

"""


def generate():
    base = Q4.read_text("utf8")
    if sha256(base.encode()).hexdigest() != FROZEN:
        raise ValueError("Q4 test changed")

    def cut(start, stop, add):
        nonlocal base
        i = base.index(start)
        j = base.index(stop, i + 1)
        base = base[:i] + add + base[j:]

    def change(anchor, replacement):
        nonlocal base
        if base.count(anchor) != 1:
            raise ValueError("unexpected Q4 test")
        base = base.replace(anchor, replacement)

    cut(
        "const normal =",
        "async function until",
        "const cases = ['same','extra','newer','older','mask','turn'];\n\n",
    )
    cut("function fixture(", "async function checkCase(", RECORDS)
    change("expect(['M','R','W','X']).toContain(arm);", "expect(['M','R']).toContain(arm);")
    change(
        "    const fullGuard =",
        """    // A separate control call on a fresh document, before the actual action.
    const permitted = shared.canSyncRecipe(basic.decodeSidecar(pack(before)), [1,2]);
    eq(permitted, true);
    const fullGuard =""",
    )
    cut(
        "    if (normal.includes(kind))",
        "    const full =",
        """    eq(writes.length, 1);
    expect(answers(before, kind, route)).toContainEqual(after);
""",
    )
    change("origin, loads, verified:", "origin, loads, permitted, verified:")
    change("smoke ? ['plain']", "smoke ? ['same']")
    change("it('ownership '", "it('fields '")
    return base.encode()
