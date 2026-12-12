import assert from "node:assert/strict";
import { generateKeyPairSync, sign } from "node:crypto";
import { test } from "node:test";
import { sha256, verifyPortableArtifact, verifyReleaseManifest } from "./release_identity.mjs";

const { privateKey, publicKey } = generateKeyPairSync("ed25519");
const publicPem = Buffer.from(publicKey.export({ type: "spki", format: "pem" }));
const fingerprint = sha256(publicKey.export({ type: "spki", format: "der" }));
const manifest = { schema: 4, manifest_key_sha256: fingerprint };
const bytes = Buffer.from(JSON.stringify(manifest));
const signature = sign(null, bytes, privateKey);

test("verifies and parses the same signed manifest bytes", () => {
  assert.deepEqual(verifyReleaseManifest(bytes, signature, publicPem, fingerprint), manifest);
});

test("rejects changed bytes, signature, or unapproved key", () => {
  assert.throws(() => verifyReleaseManifest(Buffer.concat([bytes, Buffer.from("\n")]), signature, publicPem, fingerprint));
  const changedSignature = Buffer.from(signature);
  changedSignature[0] ^= 1;
  assert.throws(() => verifyReleaseManifest(bytes, changedSignature, publicPem, fingerprint));
  assert.throws(() => verifyReleaseManifest(bytes, signature, publicPem, "0".repeat(64)));
});

test("rejects signed metadata claiming a different key and truncated signatures", () => {
  const mismatched = Buffer.from(JSON.stringify({ ...manifest, manifest_key_sha256: "f".repeat(64) }));
  assert.throws(() => verifyReleaseManifest(mismatched, sign(null, mismatched, privateKey), publicPem, fingerprint));
  assert.throws(() => verifyReleaseManifest(bytes, signature.subarray(0, 63), publicPem, fingerprint));
});

test("binds executable bytes to the signed portable artifact inventory", () => {
  const artifact = Buffer.from("synthetic executable");
  const signedManifest = { ...manifest, portable_files: { "aw-engine.exe": { size: artifact.length, sha256: sha256(artifact) } } };
  const raw = Buffer.from(JSON.stringify(signedManifest));
  const approved = verifyReleaseManifest(raw, sign(null, raw, privateKey), publicPem, fingerprint);
  assert.doesNotThrow(() => verifyPortableArtifact(approved, "aw-engine.exe", artifact));
  const altered = Buffer.from(artifact);
  altered[0] ^= 1;
  assert.throws(() => verifyPortableArtifact(approved, "aw-engine.exe", altered), /digest mismatch/);
  assert.throws(() => verifyPortableArtifact(approved, "aw-engine.exe", artifact.subarray(1)), /size mismatch/);
  assert.throws(() => verifyPortableArtifact(approved, "aw-agent.exe", artifact), /Missing signed portable artifact/);
});
