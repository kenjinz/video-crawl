# idm-crawl project instructions

## Branching

Before editing for a feature or bug fix, check the current branch. Work on a branch dedicated to that task. If the current worktree already has a branch for the task, reuse it. Otherwise, create and switch to a dedicated branch before editing. Keep `master` free of direct feature and bug-fix edits and commits.

## Project guardrails

Live crawls of real sites, real IDM downloads, and deletion of downloaded files need the user's explicit authorization. Pushing needs the user's approval too.

When running inside the Orca app, feature work follows the global `orca-feature-workflow` skill (repo: kenjinz/agent-workflows). Outside Orca, ignore it.
