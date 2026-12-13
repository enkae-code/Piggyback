# Studio 07 result: can Project B read Project A's approved refs?

Prototype question: with one process per project and launch-fixed `--vault` / `--project`, can Project A read its approved ref while Project B, an unconfigured process, and a fresh process after withdrawal cannot read it—even when given its exact ID? Does `git add -A` in a site repo avoid staging private kit artifacts and vault slugs?

1. PASS — Session A listed X and retrieved its allowlisted fields and image; decoded image bytes equalled the fixture. Real subprocess JSON-RPC test: `logs/07/focused.log:3` (`test_project_a_reads_approved_ref_and_image ... ok`).
2. PASS — Session B listed only Y and exact-ID retrieval of X returned `ref not found`. `logs/07/focused.log:4` (`test_project_b_and_unconfigured_session_cannot_read_x ... ok`).
3. PASS — An unconfigured process listed no refs and exact-ID retrieval of X returned `ref not found`. Same real-process test: `logs/07/focused.log:4`.
4. PASS — After X was removed from A's approvals, a fresh A process listed nothing and exact-ID retrieval returned `ref not found`. `logs/07/focused.log:5` (`test_withdrawal_blocks_a_fresh_session ... ok`).
5. PASS — `../refs/x`, X's slug, `X/../X`, and a 10 kB ID all matched the random-nonexistent-ID error text. A canary file outside the indexed vault remained untouched. `logs/07/focused.log:2` (`test_invalid_ids_share_not_found_and_never_open_unindexed_paths ... ok`).
6. PASS — A real kit copied from `/home/brodey/projects/piggyback-evidence/release-0.2b/kits/nous-R1` into the normal ignored `.piggyback/kit` location did not stage images, `fingerprint.json`, or either test vault slug. Staged paths were exactly `['.gitignore', 'piggyback-refs.json']`. `logs/07/focused.log:1,11` (`test_git_add_excludes_kit_media_fingerprint_and_vault_slugs ... ok`).

Overall focused output: `Ran 5 tests ... OK` (`logs/07/focused.log:8-10`).

Mutation: in `/home/brodey/projects/.rl-scratch/studio07-mut/`, removed the `get_ref` approval-membership filter. Ticket test 2 failed (actual `None` instead of the required not-found error) at `logs/07/mutant.log:2-20`; ticket test 4 failed the same way at `logs/07/mutant.log:21-39`. Both denials are mutation-sensitive.

Implementation note: `piggyback/mcp.py`'s loop cannot be reused directly: its session dispatch and `TOOLS`/`ARGUMENTS` are coupled to the existing measurement/build session and expose unrelated tools. This prototype copies only a small stdlib JSON-RPC stdio loop and the matching result/error shape; no existing product file was changed.

Kit location: `piggyback/kit.py:321-342` requires caller-supplied `out` and writes the completed kit there (it has no default output path); project convention is `.piggyback/`, ignored by `.gitignore:7`. The transient staging directory is beside `out` (`kit.py:328`).

Caller finding: `piggyback/tools.py:808` opens `_McpSession(binary, project)`, a real caller that binds the project path to the MCP session.

Ticket 02's “Evidence that would change the recommendation” did not fire: ticket 07 passed its isolation checks; the trigger says a failing 07 moves the recommendation to conservative-only.

This prototype does NOT test removal from chat history, any writer, or a hostile agent with filesystem access that bypasses the MCP. Revocation here blocks future MCP reads; it cannot erase already-shared conversation content.

Security boundary checked: tool-supplied IDs are validated and matched only against the launch-built ref index; they never construct a filesystem path. Project approvals gate each read, output fields are allowlisted, and image paths are resolved and confined to the vault's `media/` directory. This does not protect against an agent that can read the vault directly from the OS.
