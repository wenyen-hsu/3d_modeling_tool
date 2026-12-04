# HI-005 Undo/Redo Mac Acceptance

Run the native verifier from a clean checkout of the exact source revision used
to build the packaged Mac workbench:

```text
python3 packaging/macos/tests/smoke_undo_redo.py
```

Use the same Python environment and pinned geometry dependencies as the Mac
build. The verifier uses the normal `safe.py` geometry path: it checks
`usd-brep` when available and otherwise uses the documented OCP/OCCT fallback.
It does not change the kernel interface.

The verifier prints the clean checkout's Git `source_sha`, macOS version, and
build, machine architecture, native backend, and kernel/solver dependency
versions. It explicitly labels itself source-only: it does not launch or verify
the packaged application or its UI. Retain the complete output with the
packaged-build evidence; the `source_sha` must identify the implementation
being tested, not the inventory's reference revision
`05878172d41efb4c7499b7b37014a6460549167f`. The script refuses a dirty
checkout so the reported source revision is unambiguous.

The benign fixture is `scripts/phase1/fixtures/hi005-box.cadworkbench.json`:
a 4 × 3 × 2 mm box with an exact native volume of 24 mm³. The verifier records
node count and native B-Rep volume after three modeling commands: edit to
30 mm³ (1 node), press-pull to 40 mm³ (2 nodes), and edit the press-pull
distance to 2.5 mm for 45 mm³ (2 nodes). It checks two undos and one redo
against the nominal states `(1, 30)`, `(2, 40)`, `(2, 45)`, a failed edit
rollback, and save/reopen with the undo/redo stacks still usable. The Python
tests additionally cover failed
apply and sketch commands, branch invalidation, no-op commands, reset, legacy
v1 documents, malformed undo/redo blocks, depth eviction, and byte-budget
eviction.

The optional `undo_redo` JSON block has a default serialized-size budget of
8 MiB, including its version and stack envelope, and each direction is limited
to 50 snapshots. When recording a command or history travel would exceed either
limit, the oldest/farthest snapshots are evicted first so nearby undo/redo
states remain available. History is discarded if necessary to keep an
otherwise valid model document saveable.

For a live source-server smoke test of the undo/redo POST routes and static
helper route, run `bash scripts/phase1/test_undo_redo_http.sh` from the repo
with the required Python geometry dependencies available.

Pass requires a zero exit status and every behavioral result line marked
`PASS`, including save/reopen and reopened undo/redo; retain the source, macOS,
and backend metadata lines as well. A failure, missing native backend, dirty
source checkout, or changed volume/count is a failed acceptance run. This
source runner is a native state verifier, not a substitute for recording the
packaged UI walkthrough or its English/Traditional Chinese labels.
