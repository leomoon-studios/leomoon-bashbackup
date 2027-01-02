# Changelog

## 4.0.2 (2027-01-01)

- Make `-q` / `--quiet` suppress all stdout and stderr on success and failure, including invalid arguments, configuration errors, missing dependencies and failed notification delivery. Preserve exit codes and configured failure-email attempts.
- Apply quiet mode regardless of argument order and keep the calling shell's output streams unchanged.

## 4.0.1 (2027-01-01)

- Show preparation, file collection, archive creation/validation, publication, upload and retention progress during normal runs.
- Add `-v` / `--verbose` to list included paths, with terminal control characters escaped and excluded files omitted. File contents, credentials and raw tool diagnostics remain hidden.
- Keep `-q` / `--quiet` silent on success, including when combined with verbose mode in either order; failures and configured alerts remain enabled.

## 4.0.0 (2027-01-01)

- Publish self-contained Linux amd64/ARM64 gzip releases containing all pinned tools, checksum manifests and redistribution notices. Target installation is offline, checks architecture/integrity first and preserves jobs/backups; only build-time preparation downloads dependencies.
- Pin a private xz 5.8.4 static bootstrap from therootcompany/xz-static, downloaded as checksum-verified gzip data, so installing 7-Zip no longer requires host xz.
- Include checksum-verified rclone v1.76.1 in the private tools installer; rclone jobs default to the sibling `bin/rclone` while retaining an explicit executable override and existing credential files.
- Use one self-contained `/bashbackup` layout on VPS and shared-hosting virtual filesystems: `bb`, pinned yq/jq/7-Zip in `bin/`, protected `jobs/` and configurable backup storage defaulting to `/bashbackup/backups`. Tool selection affects only the backup process; no system-wide binaries or PATH configuration are changed.
- Replace legacy job flags and implicit `.env` loading with one protected YAML file per job: `bb --config FILE`, with optional CLI-only `-q`.
- Check for yq, jq, timeout, curl and either 7zz or 7z before reading the job or starting backup work; list missing tools and exit with status 2 while keeping help/version independent of those tools.
- Keep archive passwords on stdin, database credentials in private client option files, and Dropbox/FTP credentials in private curl config files; suppress raw provider/parser diagnostics and inherited tracing.
- Create and validate AES-256 ZIP archives before non-overwriting publication. Preserve old ZipCrypto readability and root-relative file/database layouts.
- Check every upload before retention and prepared-snapshot cleanup; retain local backups and snapshots after failures, send stage-only alerts, and clean bounded commands/private storage on handled termination.
- Add reviewed yq v4.55.1 and 7-Zip 26.06 installation with pinned amd64/ARM64 hashes, complete generic example jobs, config-only cron and safe recovery instructions.
- Gate release publication on credential, archive, database, upload and packaged-artifact regressions, including real MariaDB dump/restore tests in CI; publish an allowlisted versioned tarball and SHA-256 checksum.

### Migration notes

This is a breaking release with no legacy CLI compatibility. Migrate existing cron/configuration and recovery readers before replacing the executable; the previous environment variables and secret flags are not accepted. New encrypted ZIPs require AES-capable extraction, and archive passwords must be 1–99 printable ASCII characters. Existing credentials are not automatically rotated or rewritten. Retain old archives and verify their recovery before switching scheduled jobs.

## 3.1.1 (2026-10-23)

- Add tag-triggered GitHub releases

## 3.1.0 (2026-04-03)

- Added rclone support for uploading backups to any rclone remote

## 3.0.0 (2023-04-15)

- Rewrite of bashbackup
