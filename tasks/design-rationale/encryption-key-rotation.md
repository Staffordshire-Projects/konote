# Design Rationale: Encryption Key Rotation

**Status:** Decided
**Date:** 2026-03-07, revised 2026-12-28
**Context:** KoNote encrypts all PII fields using Fernet (AES-128-CBC + HMAC-SHA256). Key rotation is needed when keys may be compromised, staff with key access depart, or as part of a regular security policy.

---

## Architecture

### Key Hierarchy

```
FIELD_ENCRYPTION_KEY (master, from env var)
    |
    +-- TenantKey per agency (encrypted by master key)
            |
            +-- PII fields encrypted by tenant key (or master if no tenant key)
```

### Multi-Key Support

`FIELD_ENCRYPTION_KEY` accepts comma-separated keys. The first key encrypts new data; all keys can decrypt existing data. This allows a rolling migration period.

---

## When to Rotate

| Trigger | Urgency | Action |
|---------|---------|--------|
| Key compromise suspected | Immediate | Rotate + re-encrypt all records |
| Staff with key access departs | Within 1 week | Rotate master key |
| Tenant key compromise | Per-tenant | Rotate only that tenant's key |

---

## Rotation Procedure

### Master Key Rotation

The steps are in [Security Operations](../../docs/security-operations.md#rotating-the-encryption-key).

**Decision (2026-12-28):** the new key is listed beside the old one, KoNote restarts, and only then is data moved. The earlier order moved the data first. KoNote kept running on the old key in between, so staff saw unreadable names and could save over them.

- The command takes its keys from `FIELD_ENCRYPTION_KEY` only. This proves the running site can read both, and keeps keys out of the process list.
- Rows are locked and moved in small batches, so staff can keep working. Passes repeat until one finds nothing, because a page can save text it read before the move.
- Any value that cannot be opened makes the command fail.
- Text that cannot be read is never replaced by "[DECRYPTION ERROR]" or a blank. The stored value is kept until someone types a new one.
- The startup check refuses to start only when most of a sample cannot be opened, which means the key is wrong. A few unreadable values give a warning.
- No scheduled rotation. It adds risk and does not protect old backups.

### Tenant Key Rotation

Tenant keys are encrypted by the master key. To rotate a tenant key:

1. Generate a new Fernet key
2. Decrypt all PII in that tenant's schema with the old tenant key
3. Re-encrypt with the new tenant key
4. Update the `TenantKey` record (encrypted by master key)
5. Clear the tenant key cache: call `clear_tenant_key_cache()` or restart

**Note:** `rotate_encryption_key` moves the stored tenant keys to a new master key, and the data of agencies that have no key of their own. Tenant key rotation requires manual steps or a future enhancement to the command.

---

## Models and Fields Affected

Every encrypted field, found automatically by `encrypted_fields()` in `konote/fields.py`.

---

## Failure Modes and Recovery

| Failure | Symptom | Recovery |
|---------|---------|----------|
| Rotation interrupted mid-way | Some records encrypted with new key, some with old | Keep both keys listed and run the command again |
| Wrong old key provided | `InvalidToken` errors in dry-run output | Verify current key matches `.env` and retry |
| New key lost after rotation | `DecryptionError` on all PII fields after restart | Restore database from pre-rotation backup |
| Key mismatch after deploy | Startup check fails, container won't start | Fix `FIELD_ENCRYPTION_KEY` in `.env` and restart |

### Critical Safety Rule

**Always back up the database before rotating.** If the new key is lost or the rotation fails partway, the only recovery path is restoring from backup.

---

## Anti-Patterns

- **Never delete the old key before verifying rotation succeeded.** Use multi-key mode during the transition period.
- **Never rotate keys without a database backup.** Key loss = permanent data loss.
- **Never share rotation keys via email or chat.** Use a secrets manager or secure out-of-band channel.
- **Never run rotation on production without a dry run first.** The dry run verifies every encrypted field can be decrypted.

---

## Deferred Enhancements

- **Tenant key rotation command**: Extend `rotate_encryption_key` to support `--tenant <schema_name>` for per-agency rotation
- **Automated rotation schedule**: Add an ops cron job that alerts when the key age exceeds a configurable threshold
- **Key age tracking**: Store key creation date in the environment or database to support age-based alerts
