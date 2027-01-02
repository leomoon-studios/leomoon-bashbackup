# LeoMoon BashBackup

BashBackup 4.0.2 backs up Linux files and MySQL/MariaDB databases into validated ZIP archives, with optional delivery to rclone remotes, Dropbox or FTP. Each job uses one protected YAML configuration file. Passwords and tokens stay out of child-process arguments; deployed runtime logic is Bash.

Version 4.0.0 changes the configuration and CLI. Existing 3.x jobs must be migrated before replacing their executable. The 4.0.2 release is being prepared; installation commands referencing its release assets become usable once published.

## What it does

Each run reads one protected YAML job, backs up selected files and/or a database, creates and validates an encrypted ZIP, and saves it in `archive.directory`. It can upload that archive to one or more destinations. Only after every upload succeeds does it prune older local backups and clean up a prepared snapshot. Failed uploads keep the local archive and previous backups; configured email alerts report execution failures. Passwords and tokens are kept out of child-process arguments.

Each architecture-specific release already contains these pinned Linux binaries. Release preparation verifies upstream download checksums; the offline installer verifies bundled checksums and copies them to `/bashbackup/bin`:

| Binary | Pinned version | Purpose |
| --- | --- | --- |
| `yq` (Mike Farah) | `4.55.1` | Parse YAML jobs |
| `jq` | `1.8.2` | Validate and read job settings |
| `7zz` (7-Zip) | `26.06` | Create, validate and extract ZIP archives |
| `rclone` | `1.76.1` | Upload to configured rclone remotes |
| `xz` | `5.8.4` | Private XZ extraction utility; not needed to unpack the gzip release |

These private tools are used by BashBackup without replacing system packages or changing the system-wide PATH. The offline installer runs on VPS or restricted hosting wherever `/bashbackup` is writable. The following tools come from the host and are **not downloaded by the installer**. Package names below are for Ubuntu/Debian; restricted hosting must expose the corresponding commands in its shell.

XZ is the third-party [therootcompany/xz-static build](https://github.com/therootcompany/xz-static/releases/tag/v5.8.4); the other four binaries come from their upstream releases. Every package includes source/provenance links and direct/embedded-library license notices under `DEPENDENCIES.md` and `licenses/`.

| Host tool | Ubuntu/Debian package | When needed |
| --- | --- | --- |
| `bash` | `bash` | Every run |
| `timeout`, `stat`, `mktemp`, `cp`, `sort` and other core utilities | `coreutils` | Every run; `timeout` must be GNU-compatible |
| `find` | `findutils` | File staging and temporary cleanup |
| `sed`, `cmp` | `sed`, `diffutils` | Rclone environment cleanup and prepared-snapshot validation, respectively |
| `curl` | `curl` | Downloading a release if done on-host, and every backup's startup check; not needed by the offline installer itself |
| `tar`, `sha256sum`, `install` | `tar`, `coreutils` | Release extraction, bundle verification and offline installation |
| `gzip` | `gzip` | Release packaging/extraction |
| `mariadb-dump` or `mysqldump` | `mariadb-client` or a compatible MySQL client package | Only jobs with a `database` section |
| `mail` and a working mail transport | For example, `mailutils` plus configured delivery | Only jobs with `notifications.email` |

BashBackup checks its required startup tools before reading a job. Database dumps and email delivery additionally require the corresponding host integration to work; those services and credentials are not provisioned by the installer.

## Run a job

```bash
/bashbackup/bb --config /bashbackup/jobs/website.yaml
/bashbackup/bb --config /bashbackup/jobs/website.yaml -v
/bashbackup/bb --config /bashbackup/jobs/website.yaml -q
/bashbackup/bb --help
/bashbackup/bb --version
```

Use `/bashbackup/bb` on both VPS and shared-hosting installations. Its pinned tools live in `/bashbackup/bin`, protected jobs in `/bashbackup/jobs`, and example backups in `/bashbackup/backups`. The job's `archive.directory` controls the actual backup location; uploads copy that local archive and successful runs apply `archive.keep`.

Normal runs print stage progress. Add `-v` or `--verbose` to list included paths; excluded files and file contents are not printed, and terminal control characters in paths are escaped. `-q` or `--quiet` suppresses all stdout and stderr on success and failure, even when combined with verbose mode in either order. These flags are CLI options, never YAML settings. Job execution failures still return nonzero and send configured alerts. Startup/configuration failures return status `2`; they are printed only without quiet mode and occur before trusted email settings are available. No `.env` is sourced, no secret environment fallback is used, and old job/credential flags are rejected.

Example website backup:

```yaml
name: website-backup
backup:
  paths:
    - /var/www/example.com
    - /etc/nginx
  exclude:
    - "*/cache/*"
    - "*.tmp"
archive:
  directory: /bashbackup/backups
  keep: 7
  compression: 5
  password: "CHANGE_ME_archive_password"
upload:
  type: rclone
  remote: "backup-remote:/website"
  config: /etc/rclone/rclone.conf
```

Replace the paths, password and remote with your own. Omit `upload` for a local-only backup. The file must belong to the executing account with mode `0600` or `0400`; its directory must belong to that account with mode `0700` or `0500`. Symlink configs, unknown keys, duplicate keys, YAML aliases/anchors, custom tags and multiple documents are rejected. Paths inside YAML are absolute and never expand `~` or shell expressions.

Jobs can share credentials/settings or use different values. Write one complete file per job; there is no runtime include/inheritance system. Complete generic examples are included:

| Job | Example | Settings to replace |
| --- | --- | --- |
| Local file backup | [files.yaml](examples/files.yaml) | Sources, exclusions, archive directory and password |
| MySQL/MariaDB dump | [database.yaml](examples/database.yaml) | Host, port, database name, account and both passwords |
| Rclone delivery | [rclone.yaml](examples/rclone.yaml) | Existing remote and protected config path; optional executable `path` |
| Dropbox delivery | [dropbox.yaml](examples/dropbox.yaml) | Token and remote directory |
| FTP/FTPS delivery | [ftp.yaml](examples/ftp.yaml) | Server/directory URL, username and password |

A job can combine `backup` and `database` to produce one archive, with the SQL dump under `database/<name>.sql`. `upload` can contain a single provider or a list; every destination must succeed before retention or prepared-source cleanup. Sources retain their root-relative layout, and symbolic links are stored as links.

For example, this job puts the website folder, nginx configuration and a MySQL/MariaDB dump into **one ZIP**:

```yaml
name: website-complete
backup:
  paths:
    - /var/www/example.com
    - /etc/nginx
database:
  name: website
  user: backup
  password: "CHANGE_ME_database_password"
archive:
  directory: /bashbackup/backups
  keep: 7
  password: "CHANGE_ME_archive_password"
```

That ZIP contains `var/www/example.com/...`, `etc/nginx/...` and `database/website.sql`. Any combination of files, folders, a database dump and a prepared snapshot can share the same job/archive; omit input sections you do not need.

Optional failure email uses the installed `mail` command and local mail delivery configuration:

```yaml
notifications:
  email:
    from: backup@example.com
    to:
      - alerts@example.com
```

## Configuration reference

The machine-readable [job schema](schema/job.schema.json) defines accepted fields. The loader applies these defaults and rejects unknown keys; at least one of `backup`, `database` or `prepare` is required. Configuration is limited to 1 MiB. Credential fields must be quoted strings, not numbers or booleans, and cannot contain NUL or line breaks.

| Section | Fields and defaults |
| --- | --- |
| `name` | Required archive prefix, 1–96 characters: a letter/digit followed by letters, digits, `.`, `_` or `-` |
| `backup` | Required nonempty `paths` list of absolute paths; optional `exclude` list of glob patterns. Duplicate paths/patterns are rejected |
| `archive` | Required mapping. `directory: /bashbackup/backups`, `keep: 7`, `compression: 5` (0–9), `encryption: aes256`; `password` required unless encryption is explicitly `none` |
| `database` | Required `name`, `user`, `password`; defaults `type: mysql`, `host: localhost`, `port: 3306`. The dump includes routines, events, triggers and binary values |
| `upload` | Optional provider mapping or nonempty list. Rclone requires `type: rclone`, `remote`, `config`, with `path: /bashbackup/bin/rclone` by default. Dropbox requires `type: dropbox`, `token`, with `directory: /` by default. FTP requires `type: ftp`, `url`, `username`, `password` |
| `notifications.email` | Optional mapping; when configured, requires a `from` address and a nonempty `to` address list |
| `prepare` | Required `command` array and `source_from_stdout: true`; `cleanup_on_success: true`, `timeout_seconds: 1200` (1–86400) by default |

Source exclusions include `*/.well-known/*`, `*/Thumbs.db`, `*/.DS_Store` and `*/_gsdata_/*` plus your patterns; matching parent directories excludes their descendants. Special files such as sockets/devices/FIFOs require explicit exclusion. File names containing CR/LF and source selections enclosing the output/workspace are rejected even if exclusion patterns would match them. Symbolic link targets are not implicitly included. Staging needs sufficient local Linux filesystem space for selected source copies and the archive.

FTP URLs describe a directory and must use `ftp://` or `ftps://` with no embedded user/password, query or fragment. Hiding FTP credentials from process arguments does not add network encryption to plain FTP. Dropbox uses its fixed HTTPS single-request upload endpoint, limited here to **150,000,000 bytes**; larger archives fail while retaining the local backup. Use rclone for larger archives. Uploads have bounded connection/operation timeouts, and provider responses are not printed. Curl reads credentials from a private config file with inherited `.curlrc` disabled. Rclone reads the selected protected file with inherited `RCLONE_*` overrides removed.

For application-consistent snapshots, use a trusted installed helper that prints exactly one newline-terminated absolute path to a nonempty regular file owned by the running account with mode `0600`/`0400`. It must not return a symlink or extra stdout. The array is executed directly without shell evaluation:

```yaml
prepare:
  command:
    - /usr/local/sbin/application-snapshot
    - create
  source_from_stdout: true
  cleanup_on_success: true
  timeout_seconds: 1200
```

`application-snapshot create` above is a placeholder for your own installed helper; BashBackup does not supply that command. This optional hook can produce a consistent snapshot of a live SQLite database or another application's related data. The built-in `database` section supports MySQL/MariaDB, not SQLite. Ordinary file backups and built-in database dumps do not require `prepare`.

The prepared file becomes an additional root-relative archive member and can be combined with `backup` and `database` in the same ZIP. If exclusions would omit it, the job fails and keeps it. Cleanup removes only that snapshot, after publication, every upload and retention succeed, and only if its device/inode still matches. Ordinary `backup.paths` are never removed. Set `cleanup_on_success: false` to retain successful snapshots. Failed helpers, invalid output or timeouts cannot publish an empty prepared-source backup.

The runner validates the candidate archive and its destination copy before publishing it under a new UTC timestamped name. It never updates an existing archive in place. Database credentials use a private client option file, archive passwords use stdin, and provider credentials use private files. Handled HUP/INT/TERM terminate active bounded commands and clean temporary files; SIGKILL cannot run cleanup. This protects ordinary process listings and logs, while the backup account and root retain access to private files and running processes.

## Dependencies

Use Linux with Bash, GNU coreutils/findutils/tar, gzip, curl, pinned jq 1.8.2, **Mike Farah yq v4.55.1**, and official **7-Zip 26.06** (`7zz` or `7z`). The unrelated Python program named `yq` is not supported. Python is only used by the development tests.

Before reading a job, every run checks for local `bin/yq`, `bin/jq` and either `bin/7zz` or `bin/7z`, plus host `timeout` and `curl`. Missing tools return status `2`; their names are printed only without quiet mode. The loader verifies yq v4.55.1. Help/version skip these checks. The backup runner does not install tools automatically.

Additional tools are needed only by jobs using them:

| Feature | Tool |
| --- | --- |
| MySQL/MariaDB | `mariadb-dump` or `mysqldump` |
| Rclone | Included `bin/rclone` (or explicit executable override) and existing private config, owned by the executing account with mode `0600`/`0400` |
| Failure email | `mail` and a working local mail transport |

On Ubuntu/Debian, install the base packages and any optional integrations you use:

```bash
sudo apt-get update
sudo apt-get install bash coreutils findutils tar gzip curl sed diffutils
# Optional: choose the integrations used by your jobs.
sudo apt-get install mariadb-client mailutils
```

Releases include pinned tools for Linux x86-64 or ARM64. Select the package matching the target host; no package manager or dependency download is required during installation.

## Install the self-contained release

Choose the package matching the **target host**, using `uname -m`: `x86_64` means `amd64`; `aarch64`/`arm64` means `arm64`. These are Linux packages. Each includes `bb`, all five pinned binaries, their redistribution notices, sample jobs, checksums and an offline installer. No dependency downloads, compiler or system xz are needed on the target host.

```text
/bashbackup/
├── bb
├── bin/       # yq, jq, 7zz, rclone, xz
├── jobs/      # private YAML files
├── backups/   # default; configurable per job
└── licenses/  # bundled tool notices
```

Download the correct tarball and checksum on the server or your own computer. Version 4.0.2 is being prepared; release URLs work once published. If hosting blocks downloads, upload these two files with SFTP/cPanel instead:

```bash
(
set -euo pipefail
version=4.0.2
arch=amd64  # Use arm64 for an ARM64 target.
package="bashbackup-${version}-linux-${arch}"
curl --fail --location --remote-name "https://github.com/leomoon-studios/leomoon-bashbackup/releases/download/v${version}/${package}.tar.gz"
curl --fail --location --remote-name "https://github.com/leomoon-studios/leomoon-bashbackup/releases/download/v${version}/${package}.tar.gz.sha256"
sha256sum --check "${package}.tar.gz.sha256"
tar --extract --gzip --file "${package}.tar.gz" --no-same-owner
)
```

From the extracted directory, run the installer as the account that owns the writable `/bashbackup` tree. Use a root shell on a VPS or the owning SSH account on shared hosting. Keep the extracted release outside `/bashbackup`:

```bash
cd bashbackup-4.0.2-linux-amd64  # Or bashbackup-4.0.2-linux-arm64.
./install.sh /bashbackup
```

Installation is **offline**. It checks the host architecture and every bundled file's checksum before copying binaries, creates private `jobs/` and `backups/`, and installs the bundled licenses. It does not change system packages, system-wide PATH, existing job files, backups or rclone credentials. Reinstalling updates the executable/tools; migrate existing 3.x jobs and suspend affected schedules first, then activate the executable/config/cron together. A package cannot bypass executable restrictions or guarantee compatibility with every kernel/hosting environment; verify a real backup and restore on the target.

For a new installation only, copy and edit an example job:

```bash
install -m 0600 examples/files.yaml /bashbackup/jobs/website.yaml
# Edit /bashbackup/jobs/website.yaml with your preferred editor.
/bashbackup/bb --config /bashbackup/jobs/website.yaml
```

The runtime uses its own `bin/`, affecting only its process and children. Host curl, GNU-compatible timeout and basic filesystem utilities are still required; database/email integrations are needed only when configured. Shared-host sources must use paths visible within that account's virtual filesystem. Keep jobs and archives outside web-served directories and choose `archive.directory` outside selected backup sources. `/bashbackup/backups` is the default, not a required storage location.

Rclone jobs use `/bashbackup/bin/rclone` by default. Keep using your existing protected config and remote names; no credential rotation is needed. To find the config filename without printing its contents, run your existing `rclone config file` or `/bashbackup/bin/rclone config file`. `upload.path` can still select another absolute executable path when needed.

Schedule as the account owning the config. Preserve an existing job's schedule; this daily schedule is only an example:

```cron
0 2 * * * /bashbackup/bb --config /bashbackup/jobs/website.yaml -q
```

In cPanel, place only the command in the command field and set the schedule separately. No private-tool PATH setting, `.env` sourcing or secret arguments are needed. If the provider requires a private temporary directory, set `TMPDIR` to an account-owned `0700` directory outside backup sources. After all uploads succeed, local retention applies to matching archives only. Failed uploads preserve the new local archive and older backups; remote files are never pruned.

Exit status: `0` success/help/version; `1` job failure; `2` invalid arguments/configuration or missing startup dependencies; `129`/`130`/`143` handled HUP/INT/TERM. Startup/configuration errors precede trusted email settings; execution failures send configured stage-only alerts.

## Archive format and recovery

New encrypted backups use WinZip AES-256 ZIP, readable by the reviewed 7-Zip interface. InfoZip `unzip` cannot be assumed to support them. Retained older ZipCrypto backups remain readable with their original passwords. No existing archive is rewritten during migration.

The reviewed ZIP writer accepts **1–99 printable ASCII characters** as an archive password, preserving spaces, quotes and backslashes. Unsupported Unicode/control/overlong archive passwords are rejected; they are not trimmed, changed or replaced. This restriction does not apply to database/provider credentials, although the receiving tool/protocol may reject unsupported values. Plaintext requires explicit `archive.encryption: none` and no password field.

For a disposable test restore, run these commands in Bash as the account that owns the backup (the owning VPS or hosting account). They keep the password out of external command arguments and environment variables:

```bash
(
set +x
set +v
set +a
set -euo pipefail
umask 077
archive=/bashbackup/backups/website-backup_YYYYMMDD-HHMMSS-NANOSECONDS.zip
archiver=/bashbackup/bin/7zz
restore_dir=$(mktemp -d /tmp/bashbackup-restore.XXXXXXXXXX)
unset archive_password
IFS= read -r -s -p 'Archive password: ' archive_password
printf '\n'
if printf '%s\n' "$archive_password" | "$archiver" t "$archive" &&
   printf '%s\n' "$archive_password" | "$archiver" x -y "-o$restore_dir" "$archive"; then
    printf 'Validated extraction: %s\n' "$restore_dir"
else
    printf 'Validation or extraction failed; do not activate this restore.\n' >&2
    exit 1
fi
unset archive_password
)
```

Never use `-pPASSWORD` or bare `-p` for testing/extraction, and do not enable unsafe symlink extraction. Inspect recovered files in the private directory before activating them, apply the target application's ownership/permissions, and stop it when its restore procedure requires that. A database dump is a logical SQL backup; restore it with the database client's own protected credential file. Temporary plaintext needs storage space and should be removed after the test. A full-filesystem or in-flight database consistency guarantee is not provided by ordinary file copying; use a trusted preparer for application-consistent snapshots.

## Migrate from 3.x

1. Disable the affected scheduled job and keep protected copies of its current executable and configuration. Ensure no backup/update is active.
2. Create one protected YAML job per existing command, preserving sources, exclusions, schedules, passwords, destinations and retention. No credential rotation is required. Replace shared `.env` loading and command-line secret flags with values in each job.
3. Install the required tools. Stage 4.0.0 separately and test it against a separate archive directory; restore a new archive and a retained old one with the original passwords.
4. Update every recovery integration to support the new AES ZIPs and non-argument password input. Replace the executable and cron command together, then re-enable the original schedule and check its next run.

Use a versioned release and verified checksum. Do not let an automatic raw-branch downloader install 4.x under unmigrated 3.x cron commands. If reverting the executable, restore the corresponding job configuration/cron as well; keep the validated archives for recovery. There is no legacy CLI compatibility layer.

## Development and release checks

Only release preparation needs network access and build tools. The source repo contains Bash scripts, examples, schema and tests, not the pinned binaries. Release packages include the verified binaries and collected licenses/notices for the exact Go modules embedded in yq/rclone. `DEPENDENCIES.md` inside each package records versions and upstream sources. XZ is the third-party static build noted above. Target installation uses none of these preparation tools.

On a Linux build machine, provide Go, jq, curl, unzip, system xz, tar/gzip and the usual filesystem tools. Prepare a new output directory for each target:

```bash
scripts/prepare-tools.sh amd64 /tmp/bashbackup-bundle-amd64
scripts/prepare-tools.sh arm64 /tmp/bashbackup-bundle-arm64
```

Preparation verifies fixed upstream download checksums, extracts target binaries without running them, collects redistribution notices and emits `TOOLS.sha256`. Go modules are downloaded at their embedded versions and checked against their embedded module sums. ARM64 can be prepared on an amd64 build host; native execution tests must run on the matching architecture.

For amd64 tests (use the arm64 bundle on an ARM64 test host):

```bash
python3 -m venv /tmp/bashbackup-test-venv
/tmp/bashbackup-test-venv/bin/pip install -r tests/requirements.txt
PYTHONDONTWRITEBYTECODE=1 \
BASHBACKUP_BUNDLE=/tmp/bashbackup-bundle-amd64 \
BASHBACKUP_YQ=/tmp/bashbackup-bundle-amd64/bin/yq \
BASHBACKUP_7ZIP=/tmp/bashbackup-bundle-amd64/bin/7zz \
BASHBACKUP_RCLONE=/tmp/bashbackup-bundle-amd64/bin/rclone \
BASHBACKUP_XZ=/tmp/bashbackup-bundle-amd64/bin/xz \
  /tmp/bashbackup-test-venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

Supply `BASHBACKUP_MARIADB_BASE` for real database round trips: a prefix with `bin/mariadb`, `bin/mariadb-dump`, `bin/mariadb-install-db`, either `bin/mariadbd` or `sbin/mariadbd`, and support files. The tests initialize/stop a disposable loopback database without changing existing services. Without it, database integrations are explicitly skipped. Cloud-provider/email tests use local fixtures/stubs; the packaged rclone also delivers to a real disposable local destination.

Build the two gzip packages and portable checksums:

```bash
scripts/package-release.sh v4.0.2 /tmp/bashbackup-release amd64 /tmp/bashbackup-bundle-amd64
scripts/package-release.sh v4.0.2 /tmp/bashbackup-release arm64 /tmp/bashbackup-bundle-arm64
(cd /tmp/bashbackup-release && sha256sum --check bashbackup-*.tar.gz.sha256)
```

The builder uses a file allowlist, rejects changed bundle files and produces reproducible archives. Packages exclude local jobs, credentials, tests, preparation scripts and planning documents. The workflow runs native amd64/ARM64 regression jobs, including mandatory database and offline-install checks, before producing either release artifact. Tag-only publication waits for both architectures. Local preparation does not commit, tag, deploy or publish anything.
