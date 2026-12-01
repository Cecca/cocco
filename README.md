## Deploying

Production is two systemd units (`cocco-web`, `cocco-judge`) running a wheel built on your laptop.

- One-time server setup: [`deploy/bootstrap.md`](deploy/bootstrap.md).
- Moving an existing clone-and-terminals setup over: [`deploy/cutover.md`](deploy/cutover.md).
- Every release after that: `just deploy <host>` (an ssh alias; clean tree, commit pushed). It
  builds, ships, migrates and restarts. `just rollback <host> [sha]` flips back to the previous
  release.
