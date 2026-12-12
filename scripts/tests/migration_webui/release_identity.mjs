import assert from "node:assert/strict";
import { createHash, createPublicKey, verify } from "node:crypto";

export const sha256 = (bytes) => createHash("sha256").update(bytes).digest("hex");

export function verifyPortableArtifact(manifest, name, bytes) {
  assert.equal(manifest.schema, 4, "Unsupported native release manifest");
  const entry = manifest.portable_files?.[name];
  assert.ok(entry && Number.isSafeInteger(entry.size) && entry.size > 0, "Missing signed portable artifact identity");
  assert.match(entry.sha256, /^[0-9a-f]{64}$/);
  assert.equal(bytes.length, entry.size, "Portable artifact size mismatch");
  assert.equal(sha256(bytes), entry.sha256, "Portable artifact digest mismatch");
}

// Verify the exact bytes that the smoke test subsequently parses. The key
// fingerprint is independently supplied by the release acceptance operator.
export function verifyReleaseManifest(manifestBytes, signature, publicKeyBytes, expectedKey) {
  assert.match(expectedKey, /^[0-9a-f]{64}$/, "Expected approved Ed25519 public key SHA-256");
  assert.equal(signature.length, 64, "Expected a detached Ed25519 signature");
  const pem = publicKeyBytes.toString("ascii").trim();
  assert.match(pem, /^-----BEGIN PUBLIC KEY-----\r?\n[A-Za-z0-9+/=\r\n]+\r?\n-----END PUBLIC KEY-----$/, "Expected a PEM public key");
  const key = createPublicKey({ key: publicKeyBytes, format: "pem" });
  assert.equal(key.asymmetricKeyType, "ed25519");
  const actualKey = sha256(key.export({ type: "spki", format: "der" }));
  assert.equal(actualKey, expectedKey, "Release manifest key fingerprint mismatch");
  assert.equal(verify(null, manifestBytes, key, signature), true, "Invalid release manifest signature");
  const manifest = JSON.parse(manifestBytes.toString("utf8"));
  assert.equal(manifest.manifest_key_sha256, expectedKey, "Signed manifest identifies a different key");
  return manifest;
}
