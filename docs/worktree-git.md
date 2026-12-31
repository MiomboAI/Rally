# Inspect a Linux worktree order

A Rally editing order runs in its assigned linked checkout. Inside the
confined lane, use ordinary `git status`, `git add` and `git commit`. Keep
the assigned branch and the Git environment that the launcher supplies.
The canonical checkout retains its own branch tip, index, objects and
worktree registration. Rally does not publish or merge commits.

## Read the result on the worker

From the Rally checkout on the execution host, set the project and
worktree name. For an automatically assigned checkout use `order-$task_id`.
For a preallocated checkout use the original `--worktree` value.

```sh
project=sample
worktree="order-$task_id"
python3 -I -B tools/dispatcher/worktree_git.py "$project" "$worktree" log
python3 -I -B tools/dispatcher/worktree_git.py "$project" "$worktree" status
python3 -I -B tools/dispatcher/worktree_git.py "$project" "$worktree" diff
```

| View | Contents |
| --- | --- |
| `log` | Private commits since the original base |
| `status` | Private branch and working file status, including untracked files |
| `diff` | Committed patch from the original base to private HEAD, including binary changes |
| `staged` | Changes in the private index awaiting commit |
| `unstaged` | Tracked file changes since staging |

These views use fixed read-only Git commands. A plain host `git -C` in
the checkout sees the canonical index and branch. It may describe changes
already committed privately as uncommitted. Use the helper to inspect
the actual result. Keep the output private. A successful lane exit alone
does not imply a commit, publication or a clean worktree.

## State and retries

Each worker keeps private state in
`~/.local/state/rally-lanes/worktree-git/<project>/<worktree>/`. The `git/`
directory contains the index, refs, logs and new objects. It reads existing
objects from the canonical repository through a Git alternate. The worker
keeps the original binding and a fixed inspection configuration outside
the lane's write grant. The lane starts with a copy of the linked index
and the assigned branch at its original tip. The worker disables hooks
and does not copy canonical remotes or credential helpers.

Retries and saved-session resumes in the same editing checkout reuse the
private state. Keep the linked checkout and original branch intact.
A changed base, replaced checkout or changed private branch blocks
continuation with the existing state preserved. Inspect the original
result and use a separate worktree for unrelated work. A private commit
is local to the execution host. It is neither a portable checkpoint nor
a replacement for a reviewed publication step.
