# GitHub accounts

Many developers use more than one GitHub account, for example a personal one and a work
one. Each repository must commit with the right name and email, and push with the right
login. mobile-harness keeps a short list of your accounts on your computer, and each
project picks one.

## Setting it up

`mobile-harness setup global` asks for your accounts, and `mobile-harness setup project`
asks which one the project uses. You can do the same with commands:

```bash
# Once per computer. Sign gh in to each account you push to over HTTPS.
gh auth login
mobile-harness account add personal --login me --name "My Name" \
  --email me@example.com --ssh-key ~/.ssh/id_ed25519
mobile-harness account add work --login me-at-acme --name "My Name" \
  --email me@acme.example

# In each project.
mobile-harness account use work
mobile-harness account check
```

| Command | What it does |
|---|---|
| `account list` | Your accounts, the one this project uses, and the accounts gh is signed in to. |
| `account add <id> --login --name --email [--ssh-key] [--host]` | Adds or updates an account in your global config. |
| `account use <id>` | Shows the changes to this repository's git config, then makes them. |
| `account use none` | Gives back what the repository had before. |
| `account check` | Checks the commit identity, the key or the token helper, and gh. |
| `account remove <id>` | Removes an account that the current project does not use. |

Agents may run `account list` and `account check`. Adding, removing or using an account
asks you first.

## What changes

`account use` changes only this repository's own git config (`.git/config`), never your
global one. You see each change first, and `.git/config` is backed up to
`.mobile-harness/backups/`.

| Setting | When | Value |
|---|---|---|
| `user.name`, `user.email` | always | the account's commit name and email |
| `core.sshCommand` | the remote uses SSH on the account's host, and the account has a key | `ssh -i "<key>" -o IdentitiesOnly=yes` |
| `credential.https://github.com.helper` | the remote uses HTTPS | an empty entry, so your global helpers are not used here, then the mobile-harness helper for this login |
| `credential.https://github.com.username` | the remote uses HTTPS | the account's login |

If your remote uses a host alias from `~/.ssh/config`, such as
`git@github.com-work:acme/app.git`, your SSH config already picks the key, so only the
name and email are set.

## No tokens are stored

The GitHub CLI (gh) keeps your sign-ins, in your system's credential store. When git
needs a password for an HTTPS remote, it asks the helper `mobile-harness git-credential`.
The helper asks gh for that account's token (`gh auth token --user <login>`) and gives it
to git only. Nothing is written to disk or logged.

gh's own helper always answers with gh's active account, so two accounts on one host
would need `gh auth switch` before each push. The mobile-harness helper answers with the
project's account, whichever account is active.

Agents never see a token. The guard denies `gh auth token`, `git credential`, git's
credential helpers, `mobile-harness git-credential`, and reading the keychain or keyring.

## Switching and giving back

mobile-harness remembers what each setting was before it changed it
(`.mobile-harness/account.json`). Picking another account changes what that account
needs and gives the rest back. `account use none` and `mobile-harness uninstall` give
everything back.

A setting you change by hand afterwards is yours: mobile-harness leaves it alone and
tells you.

## gh in your terminal

The gh commands that you or an agent run use gh's active account. Doctor tells you when
it is not the project's account, with the fix:

```text
⚠ account: gh in your terminal acts as me, and this project uses me-at-acme
    fix: gh auth switch --hostname github.com --user me-at-acme
```

When mobile-harness runs gh itself, for example to read a pull request for a review, it
uses the project's account.

## Doctor

```text
✓ account: commits as My Name <me@acme.example> (work)
✓ account: pushes as me-at-acme (the token stays in gh)
```

A problem comes with its fix: a commit email that is not the account's, a missing SSH
key, a helper that is not set, or gh not signed in to the account.

## Settings

```toml
# ~/.mobile-harness/config.toml
[accounts.personal]
login = "me"
name = "My Name"
email = "me@example.com"
host = "github.com"
ssh_key = "~/.ssh/id_ed25519"

[accounts.work]
login = "me-at-acme"
name = "My Name"
email = "me@acme.example"
host = "github.com"
```

```toml
# .mobile-harness/project.toml
[git]
account = "work"
```
