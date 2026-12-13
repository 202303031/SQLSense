# Changelog

## [Unreleased] — v2 upgrade (`upgrade/sqlsense-v2`)

### Fixed
- Auth: register/login crashed because passlib is incompatible with bcrypt ≥ 4.1; now uses bcrypt directly.

### Added
- `docs/ARCHITECTURE_CURRENT.md`, `docs/DECISIONS.md`.
